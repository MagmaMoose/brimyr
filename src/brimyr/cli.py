"""Brimyr command-line interface.

Subcommands:

* ``brimyr coverage`` — the pure patch-coverage computation (coverage file(s) +
  base/head → patch coverage % + a gate exit code). Decoupled from GitHub Actions
  and unit-tested in isolation.
* ``brimyr ci`` — the full CI flow (detect ecosystem, run tests with coverage,
  compute patch coverage, gate, run sonar-scanner, ship). Given ``--quality-counts``
  (or ``--quality-scan-broken``) it also decides the net-new *quality* half and folds
  that verdict into the SAME job summary and the SAME PR comment — one consolidated
  view, which is the reason to prefer it over a separate ``brimyr lint`` run.
* ``brimyr local`` — the same flow against a locally inferred base, to check a
  branch before pushing.
* ``brimyr lint`` — gate on the net-new *quality* findings Chargate classified
  (``chargate filter-sarif`` writes them; brimyr decides pass/fail). Report-only
  unless ``--fail-on`` says otherwise. Standalone, so it comments under its own
  marker rather than touching the consolidated one.
* ``brimyr version`` — print the version.

Exit codes: ``0`` pass · ``1`` patch coverage below threshold, or blocking net-new
quality findings · ``2`` broken test run / setup / usage error, a quality input the
gate could not evaluate, or a quality scan that did not complete. A run that does
both halves exits with the worse of the two.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from brimyr import __version__, broker_client, html_report, sonar_dotnet
from brimyr import git as bgit
from brimyr import github_comment as comment_mod
from brimyr import prove as prove_mod
from brimyr import report as report_mod
from brimyr import sonar as sonar_mod
from brimyr.coverage.diff import DiffIndex
from brimyr.coverage.gocover import is_gocover
from brimyr.coverage.jacoco import is_jacoco
from brimyr.coverage.model import CoverageReport, merge_reports
from brimyr.coverage.patch import PatchPolicy, compute_patch_coverage, compute_total_coverage
from brimyr.detect import (
    CoverageFormat,
    Ecosystem,
    SonarStrategy,
    detect_ecosystems,
    ecosystem,
    for_repo,
)
from brimyr.gate import (
    DEFAULT_MIN_LINES,
    DEFAULT_THRESHOLD,
    EXIT_ERROR,
    GateDecision,
    decide_gate,
)
from brimyr.local import resolve_local_base
from brimyr.modes import Mode, resolve_mode
from brimyr.quality import (
    DEFAULT_FAIL_ON,
    FAIL_ON_CHOICES,
    QualityDecision,
    QualityInputError,
    broken_decision,
    check_findings_consistent,
    count_sarif_results,
    decide_quality_gate,
    parse_counts,
    read_finding_lines,
)
from brimyr.runner import (
    DEFAULT_TEST_TIMEOUT,
    IngestError,
    RunResult,
    ingest_file,
    run_command,
    run_tests,
)

_EXT_FORMAT = {
    ".info": CoverageFormat.LCOV,
    ".lcov": CoverageFormat.LCOV,
}

# `.xml` is deliberately NOT in the map above: it is not a format. Cobertura (coverage.py,
# coverlet, ReportGenerator) and JaCoCo (the whole JVM) both write `.xml`, and guessing
# wrong is SILENT rather than loud — the Cobertura parser finds no `<class filename=...>`
# in a JaCoCo file, returns an empty report, and every changed Java file then contributes
# nothing to the denominator. That reads as a comfortable pass over completely untested
# code. So `.xml` is resolved by looking at the root element instead.
_XML_HEAD_BYTES = 8192


def _eprint(message: str) -> None:
    print(message, file=sys.stderr)


def _fail(message: str) -> int:
    _eprint(f"brimyr: error: {message}")
    return EXIT_ERROR


def _parse_coverage_arg(spec: str) -> tuple[Path, CoverageFormat]:
    """Parse ``path[:format]`` (format ``lcov``|``cobertura``|``jacoco``|``gocover``).

    Without a format it is inferred: from the extension where that decides it, from the
    content where it does not (``.xml`` is two formats; a Go profile has no extension of
    its own and is conventionally ``coverage.out``).
    """
    path_part, sep, fmt_part = spec.rpartition(":")
    # rpartition splits on the LAST ':'; on Windows a drive letter has a ':' too,
    # so only treat the tail as a format when it names one.
    if sep and fmt_part.strip().lower() in (f.value for f in CoverageFormat):
        return Path(path_part), CoverageFormat(fmt_part.strip().lower())
    path = Path(spec)
    fmt = _EXT_FORMAT.get(path.suffix.lower())
    if fmt is None and path.suffix.lower() == ".xml":
        fmt = _sniff_xml_format(path)
    if fmt is None and _is_go_profile(path):
        fmt = CoverageFormat.GOCOVER
    if fmt is None:
        raise ValueError(
            f"cannot infer coverage format for {path} — append ':lcov', ':cobertura', "
            "':jacoco' or ':gocover'"
        )
    return path, fmt


def _is_go_profile(path: Path) -> bool:
    """True if ``path`` opens with a Go profile's ``mode:`` line.

    An unreadable ``.out`` resolves to a Go profile for the reason an unreadable
    ``.xml`` resolves to Cobertura: `.out` is what `go test -coverprofile` is
    conventionally pointed at, and `ingest_file` raises the real "could not read"
    moments later, which beats an error about formats.
    """
    try:
        head = path.read_bytes()[:_XML_HEAD_BYTES].decode("utf-8", errors="replace")
    except OSError:
        return path.suffix.lower() == ".out"
    return is_gocover(head)


def _sniff_xml_format(path: Path) -> CoverageFormat:
    """Tell JaCoCo XML from Cobertura XML by its root element.

    Reads only the head of the file — a multi-module JaCoCo report runs to megabytes
    and the root element is in the first line or two, after the XML declaration and
    the DOCTYPE that JaCoCo always emits.

    An unreadable or missing file resolves to Cobertura, which is not a guess so much
    as a deferral: `ingest_file` opens it moments later and raises the real
    "could not read" error, and that is a far better message than one about formats.
    """
    try:
        head = path.read_bytes()[:_XML_HEAD_BYTES].decode("utf-8", errors="replace")
    except OSError:
        return CoverageFormat.COBERTURA
    return CoverageFormat.JACOCO if is_jacoco(head) else CoverageFormat.COBERTURA


def _write_json(path: str, payload: dict[str, object], what: str) -> None:
    """Write one JSON artifact. Never changes the verdict — deliberately.

    The gate has already been decided by the time any of these run, so a failed write
    costs a *file*, while raising would cost the summary, the PR comment, the step
    outputs and the exit code that were about to be produced from a verdict that was
    computed correctly. Losing the answer because its receipt could not be filed is the
    worse trade, and it is the same failure-isolation rule the HTML report, the PR
    comment and the Sonar leg already follow: an output sink never fails the gate.

    That is safe here in a way it would NOT be for an input. A missing artifact cannot
    be mistaken for a clean one, because `action.yml` guards its upload on `hashFiles`
    and skips a file that is not there. It is a `_warn`, not a bare stderr line, for the
    same reason the Sonar skips are: an unnoticed gap reads as success.

    Parent directories are created because `--json-out reports/x.json` is a request to
    put a file there, and refusing over the directory half of that request helps nobody.
    """
    target = Path(path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    except OSError as exc:
        _warn(
            f"could not write the {what} JSON to {target}: {exc}. The verdict below is "
            "unaffected; only the artifact is missing."
        )


def _patch_policy(args: argparse.Namespace, extra_prefixes: tuple[str, ...] = ()) -> PatchPolicy:
    return PatchPolicy(
        strip_prefixes=tuple(args.strip_prefix or ()) + extra_prefixes,
        exclude_globs=tuple(getattr(args, "exclude", None) or ()),
    )


def counts_to_dict(decision: GateDecision) -> dict[str, object]:
    patch = decision.patch
    return {
        "patch_coverage": round(patch.percent, 2),
        "covered_lines": patch.covered_lines,
        "total_lines": patch.total_lines,
        "missing_lines": patch.missing_lines,
        "threshold": decision.threshold,
        # Deliberately NOT "total_lines" — that key already ships meaning the PATCH
        # denominator, and silently changing it would break every consumer.
        "total_coverage": (
            None
            if decision.total is None or not decision.total.measured
            else round(decision.total.percent, 2)
        ),
        "total_covered_lines": None if decision.total is None else decision.total.covered_lines,
        "total_executable_lines": (
            None if decision.total is None else decision.total.executable_lines
        ),
        # Mirror _emit_outputs: a broken run is an error, not a 0%/pass result, and a
        # run that measured nothing is "skipped" rather than a clean bill of health.
        # (`no_ecosystem` has reported "pass" here since it shipped and is deliberately
        # left alone: this action is consumed fleet-wide on a pinned tag, and quietly
        # changing a value in the artifact would break whoever tests it for equality.)
        "gate_result": (
            "error"
            if decision.broken
            else ("fail" if decision.failed else ("skipped" if decision.no_coverage else "pass"))
        ),
        # Which ecosystems ran clean and measured nothing. The line that explains a
        # `total_lines` of 0 without anyone having to guess which of its four causes
        # this was.
        "unmeasured": list(decision.unmeasured),
        "files": [
            {
                "path": f.path,
                "covered": f.covered,
                "total": f.total,
                "percent": round(f.percent, 2),
                "missing_lines": list(f.missing_lines),
            }
            for f in patch.files
        ],
    }


def _print_summary(decision: GateDecision, *, broken: bool) -> None:
    if broken:
        _eprint(
            "brimyr: BROKEN test run — tests failed or produced no coverage. "
            "This is a tool error (build red), not 0% patch coverage."
        )
        return
    if decision.no_coverage:
        # Not "0%" and not "100% of nothing": the suite ran, it passed, and this
        # ecosystem does not measure. Printing a percentage here would invent one.
        _eprint(
            f"brimyr: tests passed, but no coverage was measured "
            f"({', '.join(decision.unmeasured)}) — nothing to gate on."
        )
        return
    patch = decision.patch
    _eprint(
        f"brimyr: patch coverage {patch.percent:.1f}% "
        f"({patch.covered_lines}/{patch.total_lines} changed executable lines covered)"
    )
    if not decision.gated:
        _eprint("brimyr: baseline run (report-only); not gating")
    elif not patch.has_measurable:
        _eprint("brimyr: no changed executable lines — vacuous pass")
    elif decision.failed:
        _eprint(f"brimyr: BELOW threshold {decision.threshold:.1f}% — uncovered changed lines:")
        for file_result in patch.files:
            if file_result.missing_lines:
                shown = ", ".join(str(n) for n in file_result.missing_lines[:15])
                more = " …" if len(file_result.missing_lines) > 15 else ""
                _eprint(f"  - {file_result.path}: {shown}{more}")
    else:
        if decision.below_min_lines:
            _eprint(
                f"brimyr: {decision.patch.total_lines} changed executable line(s) is below "
                f"the {decision.min_lines}-line minimum — threshold not applied"
            )
        else:
            _eprint(f"brimyr: meets threshold {decision.threshold:.1f}%")


def _emit_outputs(decision: GateDecision, *, mode: Mode | None, broken: bool) -> None:
    patch = decision.patch
    pairs = {
        "patch_coverage": f"{patch.percent:.2f}",
        "covered_lines": str(patch.covered_lines),
        "total_lines": str(patch.total_lines),
        "threshold": f"{decision.threshold:.2f}",
        "gate_result": (
            "error"
            if broken
            else (
                "fail"
                if decision.failed
                else ("skipped" if (decision.no_ecosystem or decision.no_coverage) else "pass")
            )
        ),
        "gate_failed": "true" if (broken or decision.failed) else "false",
    }
    # Empty string when nothing was measured, never "0.00" — an unmeasured run and a
    # genuinely zero-covered one must not look the same to a downstream `if`.
    if decision.total is not None:
        pairs["total_coverage"] = f"{decision.total.percent:.2f}" if decision.total.measured else ""
    if mode is not None:
        pairs["mode"] = mode.value
    report_mod.write_outputs(pairs)


# ── quality: gate on the net-new findings Chargate classified ────────────────


def _load_json(path: Path, what: str) -> Any:
    """Read a JSON document, turning every failure into one usable message."""
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise QualityInputError(f"could not read {what} {path}: {exc}") from exc
    try:
        return json.loads(raw)
    except ValueError as exc:
        raise QualityInputError(f"{what} {path} is not valid JSON: {exc}") from exc


def _resolve_quality(
    counts_path: str,
    findings_path: str,
    fail_on: str,
    *,
    gate: bool,
    scan_broken: bool = False,
    scan_note: str = "",
) -> QualityDecision:
    """Read chargate's two output files and decide the quality verdict.

    Raises :class:`QualityInputError` on anything it cannot evaluate — an unreadable
    file, an unrecognised ``schema_version``, or a filtered SARIF whose result count
    contradicts the counts JSON. The caller maps that to exit 2, never to a pass.

    ``scan_broken`` short-circuits every read. `chargate ci` writes its counts JSON
    before it decides whether the scan produced anything, so a failed scan can leave a
    well-formed row of zeros behind — and reading it would report a clean quality half
    over a scan that never happened.
    """
    if scan_broken:
        return broken_decision(fail_on)
    counts = parse_counts(_load_json(Path(counts_path), "counts JSON"))
    listing: tuple[str, ...] = ()
    if findings_path:
        sarif = _load_json(Path(findings_path), "findings SARIF")
        check_findings_consistent(counts, count_sarif_results(sarif))
        listing = read_finding_lines(sarif)
    return decide_quality_gate(counts, fail_on, gate=gate, listing=listing, scan_note=scan_note)


def quality_to_dict(decision: QualityDecision) -> dict[str, object]:
    counts = decision.counts
    return {
        "net_new_count": counts.net_new,
        "total_count": counts.total,
        "pre_existing_count": counts.pre_existing,
        "suppressed_count": counts.suppressed,
        "per_level_net_new": dict(counts.per_level_net_new),
        "per_level_total": dict(counts.per_level_total),
        "fail_on": decision.fail_on,
        "blocking_count": decision.blocking,
        "gated": decision.gated,
        "gate_result": "error" if decision.broken else ("fail" if decision.failed else "pass"),
        "scan_note": decision.scan_note,
        # The chargate schema this verdict was read from, echoed so a consumer of the
        # brimyr artifact can tell which side of the boundary produced the numbers.
        "counts_schema_version": counts.schema_version,
    }


def _print_quality_summary(decision: QualityDecision) -> None:
    if decision.broken:
        _eprint(
            "brimyr: quality: BROKEN scan — Chargate errored or produced no report. "
            "This is a tool error (build red), not zero net-new findings."
        )
        return
    counts = decision.counts
    _eprint(
        f"brimyr: quality: net-new {counts.net_new} / {counts.total} total "
        f"({counts.pre_existing} pre-existing, never blocking)"
    )
    if counts.per_level_net_new:
        by_level = ", ".join(
            f"{name}={count}" for name, count in sorted(counts.per_level_net_new.items())
        )
        _eprint(f"brimyr: quality: net-new by level: {by_level}")
    if decision.scan_note:
        _warn(f"quality scan was not complete — these linters did not run: {decision.scan_note}")
    if not decision.gated:
        _eprint(f"brimyr: quality: report-only (fail_on={decision.fail_on}); not gating")
    elif decision.failed:
        _eprint(
            f"brimyr: quality: BLOCKING {decision.blocking} net-new finding(s) "
            f"at or above {decision.fail_on}:"
        )
        for entry in decision.listing:
            _eprint(f"  - {entry}")
        if decision.listing_truncated:
            _eprint(f"  - … and {decision.listing_truncated} more")
    else:
        _eprint(f"brimyr: quality: no net-new findings at or above {decision.fail_on}")


def _emit_quality_outputs(decision: QualityDecision) -> None:
    result = "error" if decision.broken else ("fail" if decision.failed else "pass")
    report_mod.write_outputs(
        {
            "quality_gate_result": result,
            "quality_gate_failed": "true" if (decision.broken or decision.failed) else "false",
            "quality_net_new_count": str(decision.counts.net_new),
            "quality_total_count": str(decision.counts.total),
            "quality_blocking_count": str(decision.blocking),
            # Echoed so a downstream `if` can tell a report-only run from a passing
            # one — with `fail_on: none` both report `pass`, and they are not the
            # same thing.
            "quality_fail_on": decision.fail_on,
        }
    )


def cmd_lint(args: argparse.Namespace) -> int:
    # Not an argparse `required=True`: --scan-broken reads nothing, so demanding a path
    # to a file that a failed scan may never have written would be a usage error raised
    # at exactly the moment the tool is being told the scan failed.
    if not args.counts and not args.scan_broken:
        return _fail("--counts is required (or --scan-broken, if the scan never ran)")
    try:
        decision = _resolve_quality(
            args.counts,
            args.findings or "",
            args.fail_on,
            gate=not args.no_gate,
            scan_broken=args.scan_broken,
            scan_note=args.scan_note,
        )
    except QualityInputError as exc:
        return _fail(str(exc))

    if args.json_out:
        _write_json(args.json_out, quality_to_dict(decision), "quality")

    summary = report_mod.render_quality_summary(decision)
    report_mod.append_step_summary(summary)
    comment_message = _maybe_post_comment(args, summary, marker=comment_mod.QUALITY_MARKER)
    if not args.quiet:
        if comment_message:
            _eprint(f"brimyr: {comment_message}")
        _print_quality_summary(decision)
    _emit_quality_outputs(decision)
    return decision.exit_code


# ── coverage: the pure patch-coverage computation ────────────────────────────


def _expand_coverage_specs(
    specs: list[tuple[Path, CoverageFormat]], repo: str | Path = "."
) -> list[tuple[Path, CoverageFormat]]:
    """Expand any glob in a `--coverage-file` path.

    `dotnet test` writes each test project's report to `TestResults/<random-guid>/
    coverage.cobertura.xml`, so the paths are not knowable ahead of time. Without glob
    support a consumer cannot name them, which means they cannot feed Brimyr the reports
    their pipeline ALREADY produced and must let it re-run the whole suite instead: on a
    1200-file solution that doubles the PR's CI time. An action input is interpolated
    into YAML, so the shell never expands it for them either.

    A glob matching nothing is an ERROR, not an empty list. Silently contributing no
    reports is the vacuous-100% failure this tool exists to prevent.
    """
    out: list[tuple[Path, CoverageFormat]] = []
    for path, fmt in specs:
        text = str(path)
        if not any(ch in text for ch in "*?["):
            out.append((path, fmt))
            continue
        if path.is_absolute():
            matches = sorted(Path(p) for p in glob.glob(text, recursive=True))
        else:
            matches = sorted(Path(repo).glob(text))
        if not matches:
            raise ValueError(
                f"coverage-file pattern {text!r} matched no files. That would silently "
                "contribute no coverage and pass, so it is an error."
            )
        out.extend((m, fmt) for m in matches)
    return out


def cmd_coverage(args: argparse.Namespace) -> int:
    try:
        specs = _expand_coverage_specs(
            [_parse_coverage_arg(s) for s in args.coverage_file], args.repo
        )
    except ValueError as exc:
        return _fail(str(exc))

    reports: list[CoverageReport] = []
    for path, fmt in specs:
        try:
            reports.append(ingest_file(path, fmt, args.repo))
        except IngestError as exc:
            return _fail(str(exc))
    report = merge_reports(reports)
    # Same rule as the run-the-tests path: a report naming zero files is a broken
    # report, not 0% and not a vacuous pass.
    if not report:
        return _fail(
            "the coverage report(s) named no files at all. That is a broken report, "
            "not 0% coverage — check the coverage tool actually instrumented the code."
        )

    try:
        diff = bgit.compute_changed_lines(
            args.base, args.head, args.repo, use_merge_base=not args.no_merge_base
        )
    except bgit.GitError as exc:
        return _fail(str(exc))

    policy = _patch_policy(args)
    patch = compute_patch_coverage(diff, report, policy)
    total = compute_total_coverage(report, policy)
    try:
        decision = decide_gate(
            patch, args.threshold, gate=not args.no_gate, total=total, min_lines=args.min_lines
        )
    except ValueError as exc:
        return _fail(str(exc))

    # `--html-report` is offered by `_add_shared_diff_args`, so it reaches this
    # subcommand too. Rendering it here is what stops the flag being a silent no-op:
    # accepting an option and then ignoring it is the same class of failure as a
    # coverage number that quietly means nothing.
    html_message = _maybe_render_html(args, [str(path) for path, _ in specs])
    if html_message and not args.quiet:
        _eprint(f"brimyr: html report: {html_message}")

    if args.json_out:
        _write_json(args.json_out, counts_to_dict(decision), "patch-coverage")
    if not args.quiet:
        _print_summary(decision, broken=False)
    _emit_outputs(decision, mode=None, broken=False)
    return decision.exit_code


# ── ci / local: the full flow ────────────────────────────────────────────────


#: Sonar's coverage property per report format, where the format determines it. Cobertura
#: is deliberately absent: Python and .NET both emit it and they use different properties,
#: so guessing would ship the coverage under a property Sonar ignores, which looks exactly
#: like success.
_FORMAT_SONAR_PROPERTY = {
    CoverageFormat.LCOV: "sonar.javascript.lcov.reportPaths",
    CoverageFormat.JACOCO: "sonar.coverage.jacoco.xmlReportPaths",
    CoverageFormat.GOCOVER: "sonar.go.coverage.reportPaths",
}


def _sonar_paths_for_specs(
    specs: list[tuple[Path, CoverageFormat]], args: argparse.Namespace
) -> dict[str, tuple[str, ...]]:
    """Sonar coverage properties for reports supplied via `--coverage-file`.

    Without this the escape hatch handed Sonar an empty mapping, so `coverage_file`
    together with `sonar_url` ran a full analysis that reported **no coverage at all** and
    said nothing about it. Sonar then shows the project at 0%, which reads as a real
    measurement rather than as a missing one.

    Cobertura cannot be resolved from the format alone (Python and .NET use different
    properties), so that case warns and names the way out instead of guessing.
    """
    if not getattr(args, "sonar_url", ""):
        return {}
    paths: dict[str, tuple[str, ...]] = {}
    ambiguous = False
    for path, fmt in specs:
        prop = _FORMAT_SONAR_PROPERTY.get(fmt)
        if prop is None:
            ambiguous = True
            continue
        paths[prop] = (*paths.get(prop, ()), str(path))
    if ambiguous:
        _warn(
            "coverage_file supplied Cobertura reports and Sonar's property for them "
            "depends on the language (sonar.python.coverage.reportPaths vs "
            "sonar.cs.cobertura.reportsPaths). Name it explicitly with "
            "`sonar_args: '-Dsonar.python.coverage.reportPaths=...'`, or Sonar will "
            "record this project as having no coverage."
        )
    return paths


@dataclass(frozen=True)
class Collected:
    """What one coverage collection produced, and how to read an empty one.

    An empty ``report`` is ambiguous on its own and the ambiguity is the dangerous
    part, so the ways of getting one are separate flags: ``broken`` (a suite ran
    and failed, or instrumented nothing) is red, ``no_ecosystem`` (there is no suite
    to run) is green, and ``unmeasured`` (a suite ran and passed but measures no
    coverage at all — bats with no kcov) is green too. None of them is "0% coverage",
    which is a real measurement.
    """

    report: CoverageReport = field(default_factory=lambda: CoverageReport(()))
    broken: bool = False
    ecosystems: list[Ecosystem] = field(default_factory=list)
    sonar_paths: dict[str, tuple[str, ...]] = field(default_factory=dict)
    coverage_paths: list[str] = field(default_factory=list)
    no_ecosystem: bool = False
    #: Ecosystems that ran clean and produced no coverage by nature. Reported, never a
    #: failure — but never silent either: their changed lines are absent from the
    #: denominator rather than uncovered in it.
    unmeasured: list[Ecosystem] = field(default_factory=list)
    #: Ecosystems whose run broke. Named in the summary: a repo of three projects that
    #: reports "broken test run" and nothing else leaves the reader three logs to read.
    failed: list[Ecosystem] = field(default_factory=list)


def _collect_coverage(
    args: argparse.Namespace,
) -> Collected | int:
    """Obtain coverage either from given files (escape hatch) or by running tests.

    Returns a :class:`Collected` or an error
    exit code. ``coverage_paths`` is every report file that was actually read, which the
    HTML renderer needs — ``sonar_paths`` is keyed by Sonar property and so drops any
    ecosystem without one.
    """
    # Escape hatch: ingest pre-made coverage file(s); never run tests.
    if args.coverage_file:
        try:
            specs = _expand_coverage_specs(
                [_parse_coverage_arg(s) for s in args.coverage_file], args.repo
            )
            reports = [ingest_file(path, fmt, args.repo) for path, fmt in specs]
        except (ValueError, IngestError) as exc:
            return _fail(str(exc))
        merged = merge_reports(reports)
        # An entirely empty report is a tool error, not 0% and not a vacuous pass. The
        # run-the-tests path decides this via RunOutcome.ok; the escape hatch has to
        # decide it here, or `coverage_file` pointed at a report that instrumented
        # nothing sails through as 100%.
        if not merged:
            _eprint(
                "brimyr: error: the coverage report(s) named no files at all. That is a "
                "broken report, not 0% coverage — check the coverage tool actually "
                "instrumented the code."
            )
            return EXIT_ERROR
        return Collected(
            report=merged,
            broken=False,
            ecosystems=[],
            sonar_paths=_sonar_paths_for_specs(specs, args),
            coverage_paths=[str(path) for path, _ in specs],
        )

    # Otherwise detect (or honour forced) ecosystems and run their tests.
    if args.ecosystem:
        ecosystems: list[Ecosystem] = []
        for key in args.ecosystem:
            eco = ecosystem(key)
            if eco is None:
                return _fail(f"unknown ecosystem {key!r}")
            # Tailored to THIS checkout, exactly as detection is: forcing an ecosystem
            # is what a consumer does when detection does not fire, and the table's
            # placeholder shell command would look for a suite in the wrong directory.
            ecosystems.append(for_repo(eco, args.repo))
    else:
        # An explicit `test_command` is the caller's own command, and it runs at the root
        # exactly as a forced ecosystem does: found below the root, it would be run once in
        # every project directory, where `make test` means something else or nothing.
        ecosystems = detect_ecosystems(args.repo, nested=not args.test_command)

    if not ecosystems:
        # Auto-detection only. A forced `--ecosystem` cannot reach here: every key
        # either resolved into the list or already returned `unknown ecosystem`.
        #
        # Finding nothing means a repo with no test suite, which is not a broken repo.
        # Failing it is what stopped Brimyr being provisionable fleet-wide: every repo
        # that is charts, Terraform, prompts or docs would go permanently red on a gate
        # it can never satisfy, so the gate had to be adopted one repo at a time. Pass —
        # but WARN and say so in the summary, because the same silence would hide a real
        # suite that stopped being detected.
        _warn(
            "no test suite detected, so nothing was run and nothing is gated. Add a "
            "marker file, set `ecosystem`, or supply `coverage_file` if this repo does "
            "have tests."
        )
        return Collected(no_ecosystem=True)

    result: RunResult = run_tests(
        ecosystems,
        args.repo,
        command=args.test_command or None,
        timeout=getattr(args, "test_timeout", DEFAULT_TEST_TIMEOUT),
        provision=getattr(args, "provision", True),
    )
    sonar_paths: dict[str, tuple[str, ...]] = {}
    coverage_paths: list[str] = []
    for outcome in result.outcomes:
        coverage_paths.extend(str(path) for path in outcome.coverage_paths)
        if outcome.provision_note:
            # Which environment the number was measured in is not a detail. A run that
            # silently fell back to the ambient interpreter and one that synced the
            # repo's own lockfile can report the same percentage from different code.
            _eprint(f"brimyr: {outcome.ecosystem.label}: {outcome.provision_note}")
        prop = outcome.ecosystem.sonar_property
        if prop and outcome.coverage_paths:
            # EVERY report, not one. sonar.*.reportPaths is a comma-separated list, and a
            # multi-project solution produces one report per test project — sending only
            # the first understates coverage in SonarQube exactly as it did in the gate.
            sonar_paths[prop] = (
                *sonar_paths.get(prop, ()),
                *(str(path) for path in outcome.coverage_paths),
            )
        if outcome.error:
            _eprint(f"brimyr: {outcome.ecosystem.label}: {outcome.error}")
        if outcome.unmeasured:
            # A warning and not a plain log line, for the same reason the Sonar skips
            # are: a gap nobody sees is a gap that reads as a pass. The changed lines of
            # an unmeasured ecosystem are ABSENT from the denominator, so the percentage
            # printed next to it is a number about the other half of the repo.
            why = outcome.ecosystem.coverage_note
            note = f" — {why}" if why else ""
            _warn(
                f"{outcome.ecosystem.label}: the tests passed but no coverage was "
                f"measured{note}. Changed {outcome.ecosystem.label} lines are not in the "
                "patch-coverage denominator."
            )
    return Collected(
        report=result.report,
        broken=result.broken,
        ecosystems=ecosystems,
        sonar_paths=sonar_paths,
        coverage_paths=coverage_paths,
        unmeasured=list(result.unmeasured),
        failed=list(result.failed),
    )


def _sonar_config(
    args: argparse.Namespace, sonar_paths: dict[str, tuple[str, ...]] | None = None
) -> sonar_mod.SonarConfig:
    return sonar_mod.SonarConfig(
        host_url=args.sonar_url,
        token=os.environ.get(args.sonar_token_env, ""),
        project_key=args.sonar_project_key or _default_project_key(),
        organization=args.sonar_organization,
        sources=args.sonar_sources,
        coverage_report_paths=sonar_paths or {},
        extra_args=tuple(args.sonar_arg or ()),
    )


def _default_project_key() -> str:
    """``owner/repo`` -> ``owner_repo``.

    Without a key `sonar-scanner` aborts, which is most of why the Sonar leg has never
    run for anyone. Sonar keys may not contain ``/``, so the slug cannot be used as-is.
    An explicit ``--sonar-project-key`` always wins.
    """
    return os.environ.get("GITHUB_REPOSITORY", "").replace("/", "_")


#: GitHub's workflow-command data escaping, in the ONE order that works. `%` has to go
#: first: run it after the others and the `%` of a just-written `%0A` is escaped again,
#: so the annotation displays the literal text `%250A` instead of a line break.
_ANNOTATION_ESCAPES = (("%", "%25"), ("\r", "%0D"), ("\n", "%0A"))


def _escape_annotation(message: str) -> str:
    """Make ``message`` safe to carry inside one ``::warning::`` command.

    A workflow command is parsed **one per line**, so a raw newline ends it: everything
    after the first line stops being an annotation and becomes ordinary log output. The
    messages that reach here are exactly the ones that carry newlines — `sonar.py`,
    `sonar_dotnet.py` and `html_report.py` all build theirs from up to 300 characters of
    a failed subprocess's stderr — so the multi-line diagnostic the warning exists to
    surface was the part being dropped. That is this function's own docstring failure
    ("plain stderr scrolls past in a green job and nobody sees it") one step later.
    """
    for raw, escaped in _ANNOTATION_ESCAPES:
        message = message.replace(raw, escaped)
    return message


def _warn(message: str) -> None:
    """Annotate the run, not just the log.

    Plain stderr scrolls past in a green job and nobody sees it — which is exactly how
    "Sonar is wired up" stayed believable while nothing was ever uploaded. On Actions
    this surfaces on the summary page; elsewhere it is an ordinary stderr line.

    Escaping is Actions-only on purpose: `%0A` is what makes a multi-line annotation
    render, and it is unreadable noise in a terminal, where a real newline is simply a
    newline.
    """
    if os.environ.get("GITHUB_ACTIONS") == "true":
        _eprint(f"::warning::{_escape_annotation(message)}")
        return
    _eprint(f"brimyr: warning: {message}")


def _missing_sonar_props(
    ecosystems: Sequence[Ecosystem], extra_args: Sequence[str]
) -> dict[str, tuple[str, ...]]:
    """Required Sonar properties an ecosystem needs that the caller did not supply."""
    # removeprefix, not lstrip: lstrip strips a character SET, so `/d:d.foo` would lose
    # its leading `d` as well and never match the required property name.
    supplied = {
        arg.split("=", 1)[0].removeprefix("-D").removeprefix("/d:").strip()
        for arg in extra_args
        if "=" in arg
    }
    missing: dict[str, tuple[str, ...]] = {}
    for eco in ecosystems:
        absent = tuple(p for p in eco.sonar_required_props if p not in supplied)
        if absent:
            missing[eco.label] = absent
    return missing


def _maybe_run_sonar(
    args: argparse.Namespace,
    sonar_paths: dict[str, tuple[str, ...]],
    ecosystems: Sequence[Ecosystem] = (),
) -> str | None:
    """Post-hoc `sonar-scanner` pass. Never raises; never changes the verdict."""
    if not args.sonar_url:
        return None
    if not os.environ.get(args.sonar_token_env, ""):
        _warn(
            f"SonarQube host is set but ${args.sonar_token_env} is empty — "
            "no analysis was uploaded."
        )
        return f"skipped (no token in ${args.sonar_token_env})"

    missing = _missing_sonar_props(ecosystems, args.sonar_arg or ())
    if missing:
        detail = "; ".join(f"{label} needs {', '.join(props)}" for label, props in missing.items())
        # Running anyway would not merely be useless: `sonar-scanner` over a Java repo
        # without sonar.java.binaries fails outright. A skip that says why beats a red
        # herring in the log.
        _warn(f"SonarQube analysis skipped — {detail} (pass it with --sonar-arg).")
        return f"skipped ({detail})"

    result = sonar_mod.run_scanner(_sonar_config(args, sonar_paths), args.repo)
    if not result.ok:
        _warn(f"SonarQube: {result.message}")
    return result.message


def _maybe_render_html(
    args: argparse.Namespace, coverage_paths: list[str], ecosystems: Sequence[Ecosystem] = ()
) -> str | None:
    """Render the coverage reports to a browsable HTML artifact. Never blocks.

    Off unless asked for: it costs a ReportGenerator (and therefore .NET) install, which
    is free on a GitHub-hosted runner and a `setup-dotnet` line anywhere else — not a
    price to charge a Python repo that never asked.
    """
    target = getattr(args, "html_report", "")
    if not target:
        return None
    result = html_report.render(
        coverage_paths,
        target,
        args.repo,
        title=os.environ.get("GITHUB_REPOSITORY", "") or "coverage",
        # A nested project's report names files relative to its own directory, so the
        # renderer is pointed there as well as at the root.
        source_dirs=(
            args.repo,
            *dict.fromkeys(
                str(Path(args.repo) / eco.project_dir)
                for eco in ecosystems
                if eco.project_dir != "."
            ),
        ),
    )
    if not result.ok:
        _warn(f"HTML coverage report: {result.message}")
    return result.message


def _maybe_post_comment(
    args: argparse.Namespace,
    summary: str,
    *,
    marker: str = comment_mod.SUMMARY_MARKER,
) -> str | None:
    """Post the PR comment when asked. Failure-isolated: never changes the verdict.

    ``marker`` decides which comment is claimed, and there is one comment per marker.
    The default :data:`~brimyr.github_comment.SUMMARY_MARKER` owns the consolidated
    comment ``brimyr ci`` writes — coverage, plus the quality block when that half ran.
    ``brimyr lint`` passes :data:`~brimyr.github_comment.QUALITY_MARKER` instead so a
    standalone run cannot overwrite it.
    """
    if not getattr(args, "pr_comment", False):
        return None

    slug = args.repo_slug or os.environ.get("GITHUB_REPOSITORY", "")
    number = args.pr_number if args.pr_number else _pr_number_from_event()
    if not number:
        return None
    token, byline = _comment_token(args, slug)
    config = comment_mod.CommentConfig(
        base_url=args.github_api_url
        or os.environ.get("GITHUB_API_URL")
        or "https://api.github.com",
        repo_slug=slug,
        pr_number=number or 0,
        token=token,
    )
    result = comment_mod.post_pr_comment(config, summary, marker=marker)
    return f"{result.message}{byline}"


def _comment_token(args: argparse.Namespace, slug: str) -> tuple[str, str]:
    """The token to comment with, and a suffix naming the identity it authors as.

    Tries the broker when one is configured and falls back to GITHUB_TOKEN on ANY
    failure — a broken broker costs a byline, never a comment and never a merge. The
    fallback is silent by design, which is what broker-smoke.yml exists to notice.
    """
    fallback = os.environ.get(args.github_token_env, "")
    broker_url = getattr(args, "token_broker_url", "") or ""
    if not broker_url:
        return fallback, ""

    owner, _, repo = slug.partition("/")
    result = broker_client.mint_bot_token(broker_url, owner, repo)
    if result.ok and result.token:
        return result.token, " as Brimyr[bot]"
    return fallback, f" as github-actions[bot] ({result.message})"


def _pr_number_from_event() -> int:
    """Read the PR number out of the Actions event payload, 0 when there isn't one."""
    path = os.environ.get("GITHUB_EVENT_PATH", "")
    if not path:
        return 0
    try:
        with open(path, encoding="utf-8") as handle:
            event = json.load(handle)
    except (OSError, ValueError):
        return 0
    number = (event.get("pull_request") or {}).get("number")
    return number if isinstance(number, int) else 0


def _resolved_ecosystems(args: argparse.Namespace) -> list[Ecosystem]:
    """The ecosystems this run is operating on, honouring `--ecosystem`.

    `_wants_dotnet_scanner` already respected the override, but the wrap's build command
    and coverage globs called `detect_ecosystems` directly. On a repo where detection
    does not fire (projects in subdirectories, no solution file at the root) the wrap
    would start, run no build, pass no coverage glob, and `end` would upload an empty
    analysis from a green job.
    """
    if args.ecosystem:
        return [for_repo(e, args.repo) for e in (ecosystem(k) for k in args.ecosystem) if e]
    return detect_ecosystems(args.repo)


def _wants_dotnet_scanner(args: argparse.Namespace) -> bool:
    """True when this run should wrap itself in `dotnet sonarscanner begin/end`.

    Requires an actual test run: the .NET analysis comes from Roslyn analyzers injected
    into a compilation, so with `--coverage-file` (no build, no test run) there is
    nothing for `end` to collect and the whole wrap would upload an empty analysis.
    """
    if not args.sonar_url or args.coverage_file:
        return False
    return any(e.sonar_strategy is SonarStrategy.DOTNET for e in _resolved_ecosystems(args))


def _run_flow(args: argparse.Namespace, mode: Mode) -> int:
    # .NET is the one ecosystem whose scanner cannot follow the run — it has to wrap it,
    # because `end` collects analysis data the compilation produced. Everything else
    # stays a post-step.
    if _wants_dotnet_scanner(args):
        return _run_flow_wrapped(args, mode)
    return _run_flow_inner(args, mode)


def _run_flow_wrapped(args: argparse.Namespace, mode: Mode) -> int:
    globs = {
        eco.sonar_property: eco.sonar_report_globs
        for eco in _resolved_ecosystems(args)
        if eco.sonar_property and eco.sonar_report_globs
    }
    with sonar_dotnet.session(_sonar_config(args), args.repo, report_globs=globs) as outcome:
        if outcome.skipped:
            _warn(f"SonarQube analysis skipped — {outcome.skipped}.")
        elif outcome.begin is not None and not outcome.begin.ok:
            _warn(f"SonarQube: {outcome.begin.message}")
        elif outcome.started:
            # The compile has to happen INSIDE the window, and it has to be a real one:
            # an incremental build compiles nothing, so the analyzers `begin` injected
            # never run and `end` finds no analysis data.
            _run_sonar_build(args)
        code = _run_flow_inner(args, mode)
    message = outcome.message
    if message and not outcome.ok:
        _warn(f"SonarQube: {message}")
    return code


def _run_sonar_build(args: argparse.Namespace) -> None:
    """Run each detected ecosystem's `sonar_build_command`. Never fails the gate."""
    for eco in _resolved_ecosystems(args):
        if not eco.sonar_build_command:
            continue
        outcome = run_command(eco.sonar_build_command, args.repo)
        if not outcome.ok:
            _warn(
                f"SonarQube: `{' '.join(eco.sonar_build_command)}` failed "
                f"(exit {outcome.returncode}, non-blocking) — the analysis will be empty."
            )


def _run_flow_inner(args: argparse.Namespace, mode: Mode) -> int:
    collected = _collect_coverage(args)
    if isinstance(collected, int):
        return collected
    report = collected.report
    broken = collected.broken
    ecosystems = collected.ecosystems
    no_ecosystem = collected.no_ecosystem
    unmeasured = tuple(eco.label for eco in collected.unmeasured)
    # Deduplicated in order: two ecosystems can share a reason, and a sentence that
    # repeats itself reads as a rendering bug rather than as an explanation.
    unmeasured_note = "; ".join(
        dict.fromkeys(eco.coverage_note for eco in collected.unmeasured if eco.coverage_note)
    )
    # Nothing measurable came back at all, and it is not because the run broke or
    # because there was nothing to run: every suite that ran declares that it produces
    # no coverage. Without this the empty report falls through to the ordinary path and
    # renders "100% · 0/0 lines", which is what a well-tested PR looks like.
    no_coverage = bool(unmeasured) and not report and not broken
    html_message = _maybe_render_html(args, collected.coverage_paths, collected.ecosystems)

    # One policy for both numbers. Total coverage has to honour the same exclude globs
    # as the patch gate, or a PR comment shows two figures disagreeing by twenty points
    # because one of them still counts the EF migrations.
    repo_abs = str(Path(args.repo).resolve())
    policy = _patch_policy(args, (repo_abs,))

    # Patch coverage only in gate mode; baseline computes nothing to gate on.
    if mode.gates and not broken and not no_ecosystem and not no_coverage:
        if not args.base:
            return _fail("PR/gate mode needs --base (the PR target ref).")
        try:
            diff = bgit.compute_changed_lines(
                args.base, args.head, args.repo, use_merge_base=not args.no_merge_base
            )
        except bgit.GitError as exc:
            return _fail(str(exc))
        patch = compute_patch_coverage(diff, report, policy)
    else:
        patch = compute_patch_coverage(DiffIndex(()), report)

    try:
        total = compute_total_coverage(report, policy)
        decision = decide_gate(
            patch,
            args.threshold,
            broken=broken,
            gate=mode.gates,
            total=total,
            min_lines=args.min_lines,
            no_ecosystem=no_ecosystem,
            no_coverage=no_coverage,
            unmeasured=unmeasured,
            unmeasured_note=unmeasured_note,
        )
    except ValueError as exc:
        return _fail(str(exc))

    wrapped = any(e.sonar_strategy is SonarStrategy.DOTNET for e in ecosystems)
    # The .NET scanner analyses the whole tree; a second plain `sonar-scanner` run
    # against the same projectKey would overwrite what it just uploaded.
    sonar_message = (
        None
        if (broken or wrapped or no_ecosystem or no_coverage)
        else _maybe_run_sonar(args, collected.sonar_paths, ecosystems)
    )
    if html_message:
        _eprint(f"brimyr: html report: {html_message}")

    if args.json_out:
        _write_json(args.json_out, counts_to_dict(decision), "patch-coverage")

    # The quality half, when Chargate ran ahead of us and left its two files behind.
    # Rendered into the SAME summary and the SAME comment as coverage — one consolidated
    # view is the whole point of brimyr owning the quality product rather than chargate
    # growing a second gate.
    quality = None
    if getattr(args, "quality_counts", "") or getattr(args, "quality_scan_broken", False):
        try:
            quality = _resolve_quality(
                args.quality_counts,
                args.quality_findings or "",
                args.quality_fail_on,
                gate=mode.gates,
                scan_broken=args.quality_scan_broken,
                scan_note=args.quality_scan_note,
            )
        except QualityInputError as exc:
            # Exit 2, not a pass. An unreadable or self-contradicting input means the
            # gate cannot evaluate, and a gate that cannot evaluate must not go green.
            return _fail(str(exc))
        if args.quality_json_out:
            _write_json(args.quality_json_out, quality_to_dict(quality), "quality")

    summary = report_mod.render_summary(
        decision,
        mode,
        broken=broken,
        ecosystems=ecosystems,
        sonar_message=sonar_message,
        broken_in=tuple(eco.label for eco in collected.failed),
    )
    if quality is not None:
        summary = f"{summary}\n{report_mod.render_quality_summary(quality)}"
    report_mod.append_step_summary(summary)
    comment_message = _maybe_post_comment(args, summary)
    if not args.quiet:
        if comment_message:
            _eprint(f"brimyr: {comment_message}")
        _print_summary(decision, broken=broken)
        if quality is not None:
            _print_quality_summary(quality)
        if sonar_message:
            _eprint(f"brimyr: SonarQube: {sonar_message}")
    _emit_outputs(decision, mode=mode, broken=broken)
    if quality is not None:
        _emit_quality_outputs(quality)
    # Worst verdict wins, on the shared 0 < 1 < 2 scale: a broken test run still
    # reports 2 even when quality is clean, and clean coverage does not launder a
    # blocking quality finding.
    return max(decision.exit_code, quality.exit_code if quality else 0)


def cmd_ci(args: argparse.Namespace) -> int:
    mode = resolve_mode(args.mode, os.environ.get("GITHUB_EVENT_NAME"))
    return _run_flow(args, mode)


def cmd_local(args: argparse.Namespace) -> int:
    try:
        base = resolve_local_base(args.repo, args.base)
    except bgit.GitError as exc:
        # `None` means git ran and found no base branch. This means git never ran, and
        # the two need different advice — "pass --base explicitly" cannot fix a missing
        # git binary.
        return _fail(str(exc))
    if base is None:
        return _fail("could not infer a base branch to diff against — pass --base explicitly.")
    args.base = base
    if not args.quiet:
        _eprint(f"brimyr: local run against base {base!r}")
    return _run_flow(args, Mode.PR)


def cmd_prove(args: argparse.Namespace) -> int:
    """Fail before, pass after (:mod:`brimyr.prove`). ``1`` is a verdict, ``2`` a setup error."""
    if not args.select.strip():
        return _fail("--select needs the command that runs some test files")
    try:
        result = prove_mod.prove(
            base=args.base,
            head=args.head,
            repo=args.repo,
            select=args.select,
            globs=tuple(args.test_glob or prove_mod.DEFAULT_TEST_GLOBS),
            exclude=tuple(args.exclude or ()),
            merge_base=not args.no_merge_base,
            timeout=args.timeout,
        )
    except bgit.GitError as exc:
        return _fail(str(exc))
    if args.json_out:
        _write_json(args.json_out, result.to_dict(), "proof")
    summary = prove_mod.render(result)
    report_mod.append_step_summary(summary)
    if not args.quiet:
        print(summary)
    return result.exit_code


def cmd_version(_args: argparse.Namespace) -> int:
    print(__version__)
    return 0


# ── argument parser ──────────────────────────────────────────────────────────


def _add_shared_diff_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--head", default="HEAD", help="Head ref/SHA (default: HEAD).")
    parser.add_argument("--repo", default=".", help="Path to the git repository (default: .).")
    parser.add_argument(
        "--threshold",
        type=float,
        default=DEFAULT_THRESHOLD,
        help=f"Patch-coverage threshold that blocks below it (default: {DEFAULT_THRESHOLD}).",
    )
    parser.add_argument(
        "--min-lines",
        type=int,
        default=DEFAULT_MIN_LINES,
        help=(
            "Do not gate a diff with fewer than N changed executable lines — the "
            f"percentage is too coarse to mean anything (default: {DEFAULT_MIN_LINES}, "
            "matching SonarQube). 0 gates every diff."
        ),
    )
    parser.add_argument(
        "--test-timeout",
        type=float,
        default=DEFAULT_TEST_TIMEOUT,
        metavar="SECONDS",
        help=(
            # `%%`, not `%`: argparse runs every help string through `help % params` to
            # expand `%(default)s`, so a literal percent is read as a format spec and
            # `--help` dies with `TypeError: %c requires int or char` — the one place in
            # this file where the house style of writing "0% coverage" is a crash.
            f"Kill the test run after N seconds (default: {DEFAULT_TEST_TIMEOUT}). A "
            "timeout is a broken run (exit 2), never 0%% coverage. 0 waits forever."
        ),
    )
    parser.add_argument(
        "--no-provision",
        dest="provision",
        action="store_false",
        default=True,
        help=(
            "Do not install the repo's test dependencies first. By default brimyr uses "
            "the repo's own dependency manager (uv / poetry / npm) so a detected suite "
            "can actually be launched; pass this if the job installs them itself."
        ),
    )
    parser.add_argument(
        "--html-report",
        metavar="DIR",
        default="",
        help=(
            "Render the coverage reports to a browsable HTML report in DIR "
            "(requires ReportGenerator). Failure-isolated: never affects the gate."
        ),
    )
    parser.add_argument(
        "--strip-prefix",
        action="append",
        metavar="PREFIX",
        help="Path prefix to strip from coverage paths before matching (repeatable).",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        metavar="GLOB",
        help=(
            "Drop changed files matching this glob from the patch-coverage denominator "
            "entirely — for generated code (repeatable). e.g. '*Migrations*'."
        ),
    )
    parser.add_argument(
        "--no-merge-base",
        action="store_true",
        help="Diff base..head directly instead of merge-base(base, head)..head.",
    )
    parser.add_argument("--json-out", help="Write the patch-coverage summary as JSON here.")
    parser.add_argument("--quiet", action="store_true", help="Suppress the human summary.")


def _add_sonar_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--sonar-url", help="SonarQube host URL (enables a non-blocking sonar-scanner run)."
    )
    parser.add_argument(
        "--sonar-token-env", default="SONAR_TOKEN", help="Env var holding the Sonar token."
    )
    parser.add_argument("--sonar-project-key", help="Sonar project key.")
    parser.add_argument("--sonar-organization", help="Sonar organization (SonarCloud).")
    parser.add_argument("--sonar-sources", default=".", help="sonar.sources value (default: .).")
    parser.add_argument(
        "--sonar-arg",
        action="append",
        metavar="ARG",
        help="Extra raw sonar-scanner arg, e.g. -Dsonar.foo=bar (repeatable).",
    )


def _add_comment_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--pr-comment",
        action="store_true",
        help="Post/update one patch-coverage comment on the PR (non-blocking).",
    )
    parser.add_argument(
        "--github-token-env",
        default="GITHUB_TOKEN",
        help="Env var holding the token used to comment (default: GITHUB_TOKEN).",
    )
    parser.add_argument("--repo-slug", help="owner/repo (default: $GITHUB_REPOSITORY).")
    parser.add_argument("--pr-number", type=int, help="PR number (default: from the event).")
    parser.add_argument(
        "--token-broker-url",
        default="",
        help=(
            "Token broker base URL. When set, the comment is authored by Brimyr[bot] "
            "instead of github-actions[bot]. Falls back silently if the mint fails."
        ),
    )
    parser.add_argument(
        "--github-api-url",
        default="",
        help="GitHub API base URL (default: $GITHUB_API_URL, else api.github.com).",
    )


def _add_quality_args(parser: argparse.ArgumentParser) -> None:
    """Flags that fold a Chargate quality scan into the coverage run's one report."""
    parser.add_argument(
        "--quality-counts",
        default="",
        metavar="PATH",
        help=(
            "Chargate's `filter-sarif --counts-json` output. Supplying it turns on the "
            "quality gate and adds its verdict to the same summary and PR comment."
        ),
    )
    parser.add_argument(
        "--quality-findings",
        default="",
        metavar="PATH",
        help=(
            "Chargate's `filter-sarif --out` net-new SARIF. Optional, and read only to "
            "list findings in the summary — the verdict comes from --quality-counts. "
            "A result count that contradicts the counts JSON is a hard error (exit 2)."
        ),
    )
    parser.add_argument(
        "--quality-fail-on",
        choices=list(FAIL_ON_CHOICES),
        default=DEFAULT_FAIL_ON,
        help=(
            "SARIF level at or above which a net-new quality finding blocks "
            f"(default: {DEFAULT_FAIL_ON} = report-only). `any` blocks on every net-new "
            "finding, including unlevelled ones."
        ),
    )
    parser.add_argument(
        "--quality-scan-note",
        default="",
        metavar="TEXT",
        help=(
            "Linters the scan could not run, said out loud in the summary. A completed "
            "scan is not necessarily a full one, and a smaller scan reporting nothing "
            "looks exactly like a clean repo. Never gates."
        ),
    )
    parser.add_argument(
        "--quality-scan-broken",
        action="store_true",
        help=(
            "The quality scan did not complete. Skips every read and reports a tool "
            "error (exit 2) — the counts file a failed scan leaves behind is a row of "
            "zeros, which is what a clean PR looks like."
        ),
    )
    parser.add_argument(
        "--quality-json-out", default="", help="Write the quality summary as JSON here."
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="brimyr",
        description="Patch-coverage gate: run tests with coverage, gate on changed-line coverage.",
    )
    parser.add_argument("--version", action="version", version=f"brimyr {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    cov = sub.add_parser(
        "coverage",
        help="Compute patch coverage from coverage file(s) + base/head and gate on it.",
        description=(
            "Given coverage file(s) and a base/head, compute the coverage of the lines "
            "the diff introduced and decide pass/fail. Pure — runs no tests."
        ),
    )
    cov.add_argument(
        "--coverage-file",
        action="append",
        required=True,
        metavar="PATH[:FORMAT]",
        help="Coverage file (format lcov|cobertura; inferred from extension). Repeatable.",
    )
    cov.add_argument("--base", required=True, help="Base ref/SHA (PR target).")
    _add_shared_diff_args(cov)
    cov.add_argument("--no-gate", action="store_true", help="Always exit 0 (report only).")
    cov.set_defaults(func=cmd_coverage)

    ci = sub.add_parser(
        "ci",
        help="Full CI flow: detect ecosystem, run tests w/ coverage, gate, ship to Sonar.",
        description=(
            "Detect the repo's ecosystem(s), run the right test command with coverage, "
            "gate on patch coverage (PR events), and run sonar-scanner (non-blocking)."
        ),
    )
    ci.add_argument(
        "--mode",
        choices=["auto", *[m.value for m in Mode]],
        default="auto",
        help="auto (from GITHUB_EVENT_NAME), pr (patch gate), or baseline (no gate).",
    )
    ci.add_argument("--base", help="Base ref/SHA (required in PR/gate mode).")
    _add_shared_diff_args(ci)
    ci.add_argument(
        "--coverage-file",
        action="append",
        metavar="PATH[:FORMAT]",
        help="Escape hatch: ingest a pre-made coverage file instead of running tests. Repeatable.",
    )
    ci.add_argument(
        "--ecosystem",
        action="append",
        metavar="KEY",
        help=(
            "Force an ecosystem (python|javascript|vitest|node-test|dotnet|java|shell) "
            "instead of auto-detect. Repeatable."
        ),
    )
    ci.add_argument(
        "--test-command",
        help="Override the detected test command (a shell command string).",
    )
    _add_sonar_args(ci)
    _add_comment_args(ci)
    _add_quality_args(ci)
    ci.set_defaults(func=cmd_ci)

    local = sub.add_parser(
        "local",
        help="Run the patch-coverage gate against a locally inferred base (pre-push check).",
    )
    local.add_argument(
        "--base", help="Base ref to diff against (default: the repo's default branch)."
    )
    _add_shared_diff_args(local)
    local.add_argument(
        "--coverage-file",
        action="append",
        metavar="PATH[:FORMAT]",
        help="Ingest a pre-made coverage file instead of running tests. Repeatable.",
    )
    local.add_argument(
        "--ecosystem", action="append", metavar="KEY", help="Force an ecosystem. Repeatable."
    )
    local.add_argument("--test-command", help="Override the detected test command.")
    _add_sonar_args(local)
    _add_comment_args(local)
    _add_quality_args(local)
    local.set_defaults(func=cmd_local)

    lint = sub.add_parser(
        "lint",
        help="Gate on the net-new quality findings Chargate classified.",
        description=(
            "Read `chargate filter-sarif`'s counts JSON (and, optionally, its net-new "
            "SARIF) and decide pass/fail on brimyr's own threshold. Chargate reports; "
            "brimyr gates. Runs no linter and parses no diff."
        ),
    )
    lint.add_argument(
        "--counts",
        default="",
        metavar="PATH",
        help=(
            "Chargate's `filter-sarif --counts-json` output. The gate's only input, and "
            "required unless --scan-broken says there is nothing worth reading."
        ),
    )
    lint.add_argument(
        "--findings",
        default="",
        metavar="PATH",
        help=(
            "Chargate's `filter-sarif --out` net-new SARIF. Read only to list findings "
            "in the summary; a count that contradicts --counts is a hard error (exit 2)."
        ),
    )
    lint.add_argument(
        "--fail-on",
        choices=list(FAIL_ON_CHOICES),
        default=DEFAULT_FAIL_ON,
        help=(
            "SARIF level at or above which a net-new finding blocks "
            f"(default: {DEFAULT_FAIL_ON} = report-only)."
        ),
    )
    lint.add_argument(
        "--no-gate",
        action="store_true",
        help=(
            "Report only: findings never block. Does NOT suppress exit 2 — an input the "
            "gate cannot evaluate is a tool error either way."
        ),
    )
    lint.add_argument(
        "--scan-note",
        default="",
        metavar="TEXT",
        help="Linters the scan could not run, said out loud in the summary. Never gates.",
    )
    lint.add_argument(
        "--scan-broken",
        action="store_true",
        help=(
            "The scan that produced these files did not complete. Reports a tool error "
            "(exit 2) without reading them."
        ),
    )
    lint.add_argument("--json-out", help="Write the quality summary as JSON here.")
    lint.add_argument("--quiet", action="store_true", help="Suppress the human summary.")
    _add_comment_args(lint)
    lint.set_defaults(func=cmd_lint)

    prove = sub.add_parser(
        "prove",
        help="Fail before, pass after: a fix's new tests must fail without the fix.",
        description=(
            "Run the diff's new and changed test files on the head (they must pass), then "
            "with every other change taken back to the merge-base (they must fail). The "
            "working tree must hold the head's content. Runs no coverage."
        ),
    )
    prove.add_argument("--base", required=True, help="Base ref/SHA (PR target).")
    prove.add_argument("--head", default="HEAD", help="Head ref/SHA (default: HEAD).")
    prove.add_argument("--repo", default=".", help="Path to the git repository (default: .).")
    prove.add_argument(
        "--select",
        required=True,
        metavar="COMMAND",
        help=(
            "Shell command that runs only some test files; {files} stands for them, else "
            "they are appended. E.g. 'uv run pytest -q {files}'."
        ),
    )
    prove.add_argument(
        "--test-glob",
        action="append",
        metavar="GLOB",
        help="What counts as a test file (repeatable; default: common conventions).",
    )
    prove.add_argument(
        "--exclude",
        action="append",
        metavar="GLOB",
        help="Changed files to leave out entirely (repeatable).",
    )
    prove.add_argument(
        "--no-merge-base",
        action="store_true",
        help="Diff base..head directly instead of merge-base(base, head)..head.",
    )
    prove.add_argument(
        "--timeout", type=float, default=1800, help="Seconds for both runs together."
    )
    prove.add_argument("--json-out", help="Write the proof as JSON here.")
    prove.add_argument("--quiet", action="store_true", help="Suppress the human summary.")
    prove.set_defaults(func=cmd_prove)

    version = sub.add_parser("version", help="Print the brimyr version.")
    version.set_defaults(func=cmd_version)

    return parser


def _check_repo(args: argparse.Namespace) -> int | None:
    """Refuse a `--repo` that is not a directory, before anything reads it.

    The traceback this replaces was not the worst of it. `brimyr ci --repo /typo` found
    no marker files — there is no directory to find them in — and reported the
    `no ecosystem detected` skip: **exit 0, gate green, on a path that does not exist.**
    A mistyped input laundered into "this repo has no tests" is precisely the vacuous
    pass the rest of this tool is built to refuse, so it has to be checked up front
    rather than inferred from the silence downstream.

    Only subcommands that take `--repo` have the attribute (`lint` does not), and its
    default of `.` always exists, so a run that does not pass the flag never reaches the
    check. `is_dir` and not `exists`: a `--repo` pointing at a FILE fails identically
    everywhere it is used.
    """
    repo = getattr(args, "repo", None)
    if repo is None or Path(repo).is_dir():
        return None
    return _fail(
        f"--repo {repo!r} is not a directory. Nothing was run and nothing was measured "
        "— this is a setup error, not a repository without tests."
    )


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    repo_error = _check_repo(args)
    if repo_error is not None:
        return repo_error
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
