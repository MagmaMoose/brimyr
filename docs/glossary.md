# Glossary

<!-- sources: src/brimyr/coverage/patch.py, src/brimyr/gate.py, src/brimyr/modes.py,
     src/brimyr/quality.py, src/brimyr/detect.py, src/brimyr/prove.py -->

The terms these docs use, in plain words. Terms shared by every Magma Moose tool are also
explained on the [suite docs](https://docs.magmamoose.com/).

## Baseline mode

A run that measures but doesn't gate: tests run, total coverage is reported, and nothing
blocks. It's what a push to the default branch gets, because there's no pull-request diff
to measure. See [Run modes](setup.md#run-modes).

## Broken run

A test run that failed, timed out, or produced no coverage report. Brimyr reports it as a
tool error with exit code `2`, never as 0% coverage.

## Changed executable line

A line the pull request added or modified that a test could execute. Blank lines and
comments don't count, and neither do lines in files the coverage report never mentions.
These lines are the denominator of [patch coverage](#patch-coverage).

## Counts document

The JSON file Chargate writes beside its SARIF output (`chargate-reports/counts.json`),
with how many findings are net-new, pre-existing, suppressed, and so on, per SARIF level.
Brimyr's quality gate reads only this file to decide. See
[Chargate integration](integrations/chargate.md).

## Diff-cover

An open-source tool that computes coverage of a diff. Brimyr matches its semantics on
purpose: same denominator, same treatment of files the report never mentions.

## Ecosystem

A language plus its test toolchain, such as Python with pytest or Java with Maven and
JaCoCo. Brimyr detects ecosystems from marker files like `pyproject.toml` or `pom.xml`. See
[Supported ecosystems](ecosystems.md).

## Fail before, pass after

A check that a fix's new tests actually catch the bug: they must pass with the fix and fail
without it. `brimyr prove` runs it. See [CLI reference](cli.md#brimyr-prove).

## Gate

A check that can fail the pull request. Brimyr has two: patch coverage, and net-new
quality findings. The job exits with the worse of the two.

## Merge base

The last commit the pull request's branch shares with the branch it targets. Brimyr diffs
the head against the merge base, so commits that landed on the target branch after you
branched don't count as your changes. Finding it needs the full git history, which is why
the checkout uses `fetch-depth: 0`.

## MegaLinter

An open-source bundle of linters that runs in Docker. Chargate runs it, and Brimyr's
quality half uses Chargate's curated `quality` set of its linters.

## Net-new

A finding the pull request introduced, as opposed to one that was already in the code
before it (pre-existing). Only net-new findings can block. Chargate decides which is which.

## Patch coverage

The share of a pull request's [changed executable lines](#changed-executable-line) that
the tests executed. Brimyr blocks when it's below the threshold (80% by default).

## Provisioning

Installing your test dependencies before the tests run, with the repository's own package
manager (`uv`, Poetry, `npm`). See [Dependency provisioning](provisioning.md).

## SARIF and SARIF levels

SARIF is the standard JSON format linters use to report findings. Each finding has a
level: `error`, `warning`, `note` or `none`. Brimyr's `quality_fail_on` threshold is
written in these levels.

## Sample-size floor

Below `min_lines` changed executable lines (20 by default), Brimyr reports patch coverage
but doesn't apply the threshold, because one uncovered line in three is 67%. See
[Patch coverage](patch-coverage.md#the-sample-size-floor).

## Token broker

A small service that swaps a GitHub Actions OIDC token for a short-lived GitHub App token,
so the PR comment is signed `Brimyr[bot]` instead of `github-actions[bot]`. Optional. See
[PR comment](pr-comment.md#authoring-as-brimyrbot).

## Total coverage

Coverage across every file the test run loaded, reported next to patch coverage and never
gated. It isn't the repository's coverage: a file no test imports isn't in it.

## Vacuous pass

A pass on a pull request that changed no executable lines, such as a docs-only change.
There was nothing to cover, so there's nothing to fail.
