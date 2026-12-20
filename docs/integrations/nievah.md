# Nievah

<!-- sources: src/brimyr/cli.py, src/brimyr/prove.py, src/brimyr/github_comment.py,
     src/brimyr/report.py -->

Nievah is the Magma Moose agent that reviews pull requests and takes an issue through to
a merged change. It orchestrates and leaves each deterministic job to the tool that owns
it, so coverage and the fail-before, pass-after proof stay with Brimyr. They meet in three
places:

1. Before Nievah pushes a change, its sandbox runs the Brimyr CLI on it.
2. On a pull request, Nievah reads Brimyr's `brimyr` check and its PR comment.
3. Brimyr gates Nievah's own pull requests.

Nievah's documentation is private. The counterpart page is
[Nievah: Brimyr integration](https://docs.magmamoose.com/nievah/integrations/brimyr/).

## Nievah runs the CLI before it pushes

Nievah's worker image installs Brimyr at a pinned release into a virtual environment of
its own, and checks `brimyr version` matches the pin. After the repository's own `verify`
commands pass, the sandbox runs up to two Brimyr commands against a temporary commit of
the change:

| When | Command Nievah runs |
| --- | --- |
| The change is a fix or a security fix, and `.nievah/sandbox.yml` sets `tests.select` | `brimyr prove --base <base> --head <head> --select '<tests.select>' --timeout <seconds> --exclude '.claude/**' --exclude .mcp.json` |
| `.nievah/sandbox.yml` sets `coverage.report` | `brimyr coverage --coverage-file <coverage.report> --base <base> --head <head> --no-provision --threshold <coverage.threshold> --exclude '.claude/**' --exclude .mcp.json` |

The `--timeout` is half the sandbox's budget, at least 60 seconds, and the threshold
defaults to 80 when the repository doesn't set one, the same as Brimyr's own default.

What Brimyr guarantees on its side:

- `brimyr prove` exits `0` when the new tests pass on the head and fail with the rest of
  the change taken back to the merge base, or when only tests changed. It exits `1` when
  no test changed or the proof fails, and `2` when it can't run (git, a bad ref, a shallow
  clone). See [CLI reference](../cli.md#brimyr-prove).
- `brimyr coverage` exits `0` at or above the threshold, `1` below it, and `2` when the
  report is missing or unreadable. With `--no-provision` it installs nothing, because the
  report already exists.
- `{files}` in `--select` is replaced with the new and changed test files, quoted. Without
  it, they're appended.

A non-zero exit is a repair round for Nievah: its agent gets Brimyr's output and tries
again before anything is pushed.

## Nievah reads Brimyr on the pull request

| Nievah reads | Brimyr's side |
| --- | --- |
| Workflow files containing `uses: <owner>/brimyr@<ref>` | Tells Nievah the repository runs Brimyr, so the quality section of its review waits for Brimyr's report. |
| The check run named `brimyr` | The job name in the [provisioned template](index.md#what-every-consumer-gets). Nievah takes the patch-coverage figure from it to compare candidate changes. |
| A bot comment containing `<!-- brimyr:pr-summary -->` or `<!-- brimyr:quality-summary -->` | The markers in `github_comment.py`: `brimyr ci` writes the first, and `brimyr lint` on its own writes the second. When Nievah's post-gate reviews are on, this comment starts a quality review. |

The coverage figure Nievah parses is the summary's `Patch coverage` row, for example
`| Patch coverage | **92.3%** |`, printed with one decimal place. The `patch_coverage`
step output carries two.

When the repository turns on Nievah's change-tests setting, its `brimyr` check joins the
checks Nievah requires before it merges its own pull requests.

## Brimyr gates Nievah

Nievah's repository runs Brimyr from the
[Caldrith-provisioned template](index.md#what-every-consumer-gets), with a Postgres
service container added so its database tests run instead of skipping.

## When one side is missing or fails

- No Brimyr workflow in the repository: Nievah fills the quality section of its review on
  its own.
- `pr_comment` off: there's no marker comment, so the post-gate quality review doesn't
  start from it. The check run still reports.
- Brimyr's check fails or is missing: Nievah treats a red `brimyr` check like any other
  failing check, and an absent coverage figure as unmeasured, not as zero.
