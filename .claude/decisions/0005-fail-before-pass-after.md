# 0005: Fail before, pass after is brimyr's, and it swaps files in place

**Status:** accepted · **Date:** 2026-12-19 · **Context:** test quality

## The problem

Patch coverage cannot tell a fix's test that would have caught the bug from one that would
not: the fix's lines are covered either way. Nievah, which writes fixes unattended, needed
that proof before it pushes, and a person's fix deserves the same check in CI. The rule
across the Magma Moose tools is that a deterministic check lives in the tool that owns the
subject, and test quality is brimyr's, so it is built here and Nievah calls it.

## The decision

`brimyr prove` runs the diff's new and changed test files on the head, then with every
other change taken back to the merge-base. They must pass, then fail.

**In place, not in a second worktree.** The repository's virtualenv, `node_modules` and
build outputs belong to the checkout directory (an editable install points at it), so a
second worktree either tests the head's code again or needs a fresh install. Each non-test
change is moved to a temp directory, the merge-base blob is written in its place (nothing
for an added file), the tests run, and a `finally` puts everything back. The index is never
touched, which matters to a caller whose head is not committed yet: it passes a commit of
its tree as `--head`, and its working tree stays as it was.

**Exit codes follow the gate.** `1` is a verdict about the pull request (no test changed,
the tests fail on the head, or they pass without the change). Git and ref failures are `2`.
Only tests or nothing changed is a green "nothing to prove".

## Consequences

- It is CLI only for now. An action input that runs it for pull requests labelled as fixes
  comes next.
- Which pull requests are fixes is the caller's call. A feature's tests often pass on the
  base, so running it on every pull request would block good work.
