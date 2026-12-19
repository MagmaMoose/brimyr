"""Fail before, pass after: proof that a fix's tests catch the bug it fixes.

A fix that comes with a test is not proven by the test existing. A test that passes on the
base too never caught anything, and patch coverage cannot tell: the fix's lines are covered
either way. ``brimyr prove`` runs the pull request's new and changed test files twice in the
same checkout:

1. on the head, as checked out: they must **pass**;
2. with every other change taken back to the merge-base: they must **fail**.

The second run swaps files in the working tree rather than checking the base out elsewhere,
on purpose. The repository's virtualenv, ``node_modules`` and build outputs are installed for
THIS directory (an editable install points here), so a second worktree would either test the
head's code again or need a fresh install. Each non-test change is moved aside, the merge-base
version is written in its place (nothing, for a file the change added), the tests run, and
everything is put back in a ``finally``. The index is never touched.

The working tree must hold the head's content when it starts. In CI that is the checkout. A
caller with uncommitted work (an agent's sandbox) passes ``--head`` as a commit of its tree.

Exit codes follow the rest of brimyr: ``0`` proven, or nothing to prove (only tests changed,
or no code changed at all); ``1`` not proven (no test changed, the tests fail on the head, or
they pass without the change); ``2`` a setup error (git, a bad ref, a shallow clone).
"""

from __future__ import annotations

import os
import shlex
import shutil
import signal
import subprocess  # nosec B404 - runs git and the repository's own test command on purpose
import tempfile
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import Path
from typing import Final, Literal

from brimyr import git as bgit

#: The placeholder in ``--select`` that the test files replace.
FILES_PLACEHOLDER = "{files}"

#: Test files by convention, across the ecosystems brimyr detects. ``*`` crosses ``/`` (fnmatch),
#: and a leading ``**/`` also matches at the root.
DEFAULT_TEST_GLOBS: tuple[str, ...] = (
    "**/test/**",
    "**/tests/**",
    "**/__tests__/**",
    "**/spec/**",
    "**/test_*.py",
    "**/*_test.py",
    "**/*_test.go",
    "**/*.test.*",
    "**/*.spec.*",
    "**/*Test.java",
    "**/*Tests.java",
    "**/*Test.kt",
    "**/*Tests.cs",
    "**/*Test.cs",
    "**/*.bats",
)

#: Exits that say the tests never ran to a verdict, not that they failed: a timeout (124),
#: a command that could not run (126, 127) or a signal (128 + n). A base run ending this way
#: proves nothing, so it never counts as "fails without the change".
INCONCLUSIVE = frozenset({124, 126, 127, *range(129, 160)})

#: How much of a command's output is kept, from the end.
OUTPUT_TAIL_CHARS = 4000

Outcome = Literal["proven", "nothing_to_prove", "not_proven"]


@dataclass(frozen=True)
class Run:
    """One run of the selected tests."""

    where: Literal["head", "base"]
    command: str
    returncode: int
    seconds: float
    output: str = ""

    @property
    def passed(self) -> bool:
        return self.returncode == 0


@dataclass(frozen=True)
class ProofResult:
    outcome: Outcome
    reason: str
    tests: tuple[str, ...] = ()
    changed: tuple[str, ...] = ()
    runs: tuple[Run, ...] = field(default_factory=tuple)

    @property
    def exit_code(self) -> int:
        return 1 if self.outcome == "not_proven" else 0

    def to_dict(self) -> dict[str, object]:
        return {
            "outcome": self.outcome,
            "reason": self.reason,
            "tests": list(self.tests),
            "changed": list(self.changed),
            "runs": [
                {
                    "where": run.where,
                    "command": run.command,
                    "returncode": run.returncode,
                    "seconds": round(run.seconds, 1),
                }
                for run in self.runs
            ],
        }


@dataclass(frozen=True)
class Change:
    """One path the diff touched: ``A``dded, ``M``odified or ``D``eleted."""

    status: Literal["A", "M", "D"]
    path: str


# --- pure ------------------------------------------------------------------------------------


def is_test(path: str, globs: Sequence[str]) -> bool:
    for pattern in globs:
        if fnmatch(path, pattern):
            return True
        if pattern.startswith("**/") and fnmatch(path, pattern[3:]):
            return True
    return False


def parse_name_status(text: str) -> list[Change]:
    """``git diff --name-status --no-renames -z`` as changes."""
    entries = [entry for entry in text.split("\0")]
    changes: list[Change] = []
    index = 0
    while index + 1 < len(entries):
        code, path = entries[index], entries[index + 1]
        index += 2
        if not code:
            break
        letter = code[0]
        if letter == "D":
            changes.append(Change("D", path))
        elif letter == "A":
            changes.append(Change("A", path))
        else:  # M, T (type change): the path is on both sides
            changes.append(Change("M", path))
    return changes


def select_command(template: str, files: Sequence[str]) -> str:
    """``template`` with ``{files}`` replaced by the quoted test files, or them appended."""
    quoted = " ".join(shlex.quote(path) for path in files)
    if FILES_PLACEHOLDER in template:
        return template.replace(FILES_PLACEHOLDER, quoted)
    return f"{template} {quoted}"


def split(changes: Sequence[Change], globs: Sequence[str]) -> tuple[list[str], list[Change]]:
    """The test files to run (added or modified), and every other change."""
    tests = sorted(c.path for c in changes if c.status != "D" and is_test(c.path, globs))
    rest = [c for c in changes if not is_test(c.path, globs)]
    return tests, rest


# --- the edges -------------------------------------------------------------------------------


def changed(base_rev: str, head: str, repo: str | Path) -> list[Change]:
    text = bgit._git_out(
        [
            "-c",
            "core.quotepath=false",
            "diff",
            "--name-status",
            "--no-renames",
            "-z",
            f"{base_rev}..{head}",
        ],
        repo,
    )
    return parse_name_status(text)


def _blob(rev: str, path: str, repo: str | Path) -> bytes:
    try:
        proc = subprocess.run(  # nosec B603 B607 - fixed git argv, path is a diff entry
            ["git", "cat-file", "blob", f"{rev}:{path}"],
            cwd=str(repo),
            capture_output=True,
            check=False,
        )
    except OSError as exc:
        raise bgit.GitError(f"could not run git cat-file: {exc}") from exc
    if proc.returncode != 0:
        raise bgit.GitError(
            f"git cat-file {rev}:{path} failed: {proc.stderr.decode(errors='replace').strip()}"
        )
    return proc.stdout


@contextmanager
def base_tree(base_rev: str, rest: Sequence[Change], repo: str | Path) -> Iterator[None]:
    """The working tree with ``rest`` taken back to ``base_rev``, put back on exit."""
    root = Path(repo)
    aside = Path(tempfile.mkdtemp(prefix="brimyr-prove-"))
    moved: list[str] = []
    written: list[str] = []
    # A CI cancel or a job timeout sends SIGTERM, which skips `finally` unless it is turned
    # into an exception. Without this, a cancelled run would leave the checkout at the
    # merge-base with the real files in a temp directory.
    previous = _raise_on_sigterm()
    try:
        for change in rest:
            current = root / change.path
            if current.exists() or current.is_symlink():
                target = aside / change.path
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(current), str(target))
                moved.append(change.path)
        for change in rest:
            if change.status == "A":
                continue
            content = _blob(base_rev, change.path, repo)
            destination = root / change.path
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(content)
            written.append(change.path)
        yield
    finally:
        for path in written:
            (root / path).unlink(missing_ok=True)
        for path in moved:
            destination = root / path
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(aside / path), str(destination))
        shutil.rmtree(aside, ignore_errors=True)
        if previous is not _NOT_INSTALLED:
            # None means the old handler was set outside Python: the default is the closest.
            signal.signal(signal.SIGTERM, signal.SIG_DFL if previous is None else previous)


#: What ``_raise_on_sigterm`` returns when it could not install its handler.
_NOT_INSTALLED: Final = object()


def _raise_on_sigterm() -> signal.Handlers | Callable[..., object] | int | object | None:
    """Make SIGTERM raise SystemExit while the tree is swapped; the old handler.

    The old handler is None when it was set outside Python, and ``_NOT_INSTALLED`` when this
    thread may not set one.

    Only the main thread may set a handler; elsewhere the caller owns its signals.
    """

    def _exit(signum: int, _frame: object) -> None:
        raise SystemExit(128 + signum)

    try:
        return signal.signal(signal.SIGTERM, _exit)
    except ValueError:
        return _NOT_INSTALLED


def _tail(text: str) -> str:
    text = text.strip()
    return text if len(text) <= OUTPUT_TAIL_CHARS else "…" + text[-OUTPUT_TAIL_CHARS:]


def _run(command: str, where: Literal["head", "base"], repo: str | Path, timeout: float) -> Run:
    started = time.monotonic()
    try:
        # The repository's own test command, run by `sh -c` with an argv list: the shell is
        # the point (a `--select` template is a shell command), and no shell sits in front of
        # this process's own arguments.
        proc = subprocess.run(  # nosec B603 - fixed /bin/sh argv; the command is the repo's own
            ["/bin/sh", "-c", command],
            cwd=str(repo),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=os.environ.copy(),
        )
    except subprocess.TimeoutExpired:
        return Run(where, command, 124, time.monotonic() - started, "timed out")
    output = _tail("\n".join(part for part in (proc.stdout, proc.stderr) if part.strip()))
    return Run(where, command, proc.returncode, time.monotonic() - started, output)


def prove(
    *,
    base: str,
    head: str = "HEAD",
    repo: str | Path = ".",
    select: str,
    globs: Sequence[str] = DEFAULT_TEST_GLOBS,
    exclude: Sequence[str] = (),
    merge_base: bool = True,
    timeout: float = 1800,
) -> ProofResult:
    """Prove the change's tests: pass on the head, fail with the rest of the change undone.

    Raises :class:`brimyr.git.GitError` (and its shallow-clone subclass) for setup errors.
    """
    base_rev = bgit.merge_base(base, head, repo) if merge_base else base
    changes = [
        c
        for c in changed(base_rev, head, repo)
        if not any(fnmatch(c.path, pattern) for pattern in exclude)
    ]
    tests, rest = split(changes, globs)
    names = tuple(c.path for c in rest)
    if not rest:
        reason = "only tests changed" if tests else "nothing changed"
        return ProofResult("nothing_to_prove", reason, tuple(tests))
    if not tests:
        return ProofResult(
            "not_proven",
            "no test file was added or changed, so nothing shows the change fixes anything",
            changed=names,
        )
    command = select_command(select, tests)
    # Half the budget each: a slow head run must not starve the base run into a timeout,
    # because a run that did not finish shows nothing either way.
    on_head = _run(command, "head", repo, timeout / 2)
    if not on_head.passed:
        return ProofResult(
            "not_proven",
            "the new tests fail on the change itself",
            tuple(tests),
            names,
            (on_head,),
        )
    with base_tree(base_rev, rest, repo):
        on_base = _run(command, "base", repo, timeout / 2)
    runs = (on_head, on_base)
    if on_base.returncode in INCONCLUSIVE or on_base.returncode < 0:
        return ProofResult(
            "not_proven",
            f"the run without the change did not finish (exit {on_base.returncode}), so it "
            "shows nothing",
            tuple(tests),
            names,
            runs,
        )
    if on_base.passed:
        return ProofResult(
            "not_proven",
            "the new tests also pass without the change, so they do not show it fixes anything",
            tuple(tests),
            names,
            runs,
        )
    return ProofResult("proven", "the new tests fail without the change", tuple(tests), names, runs)


def render(result: ProofResult) -> str:
    """The human summary: one verdict line, then the failing run's output when it matters."""
    mark = {"proven": "✅", "nothing_to_prove": "⚪", "not_proven": "❌"}[result.outcome]
    lines = [f"{mark} Fail before, pass after: {result.reason}."]
    if result.tests:
        lines.append("Tests: " + ", ".join(f"`{path}`" for path in result.tests[:10]))
    if result.outcome == "not_proven" and result.runs:
        shown = result.runs[-1]
        where = "without the change" if shown.where == "base" else "on the head"
        lines.append(f"`{shown.command}` {where} exited {shown.returncode}.")
        if shown.output:
            lines.append(f"```text\n{shown.output}\n```")
    return "\n".join(lines)
