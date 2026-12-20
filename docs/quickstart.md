# Quickstart

<!-- sources: action.yml, src/brimyr/report.py, src/brimyr/gate.py, src/brimyr/modes.py -->

At the end of this page you'll have a pull request check that runs your tests with coverage
and fails when the lines the pull request changed aren't covered well enough. It takes
about five minutes, plus however long your test suite takes.

## Before you start

- A GitHub repository with a test suite in one of the
  [supported ecosystems](ecosystems.md): Python, JavaScript / TypeScript, .NET, Java (Maven),
  Go, or shell (bats).
- GitHub Actions turned on for the repository.
- Permission to push a branch and open a pull request.

You don't need to install anything locally, and you don't need a coverage report: Brimyr
runs the tests itself.

## Steps

1. Create `.github/workflows/quality.yml` on a new branch:

   ```yaml
   name: Quality
   on: [pull_request]

   permissions:
     contents: read
     pull-requests: write   # lets Brimyr post its comment

   jobs:
     brimyr:
       runs-on: ubuntu-latest
       steps:
         - uses: magmamoose/brimyr@v1
           with:
             pr_comment: 'true'
   ```

   There's no checkout step on purpose. The action checks out the repository itself with
   full history (`fetch-depth: 0`), because it needs the
   [merge base](glossary.md#merge-base) to know which lines you changed.

2. On the same branch, change some code that your tests exercise, and add or change at
   least 20 executable lines in total. Below 20 changed lines Brimyr reports the number but
   doesn't apply the threshold (see [the sample-size floor](patch-coverage.md#the-sample-size-floor)).

3. Push the branch and open a pull request against your default branch.

## What you'll see

The pull request gets a check named `brimyr` (the job name). Open it, and the job summary
starts with:

```markdown
## Brimyr: Quality Assurance

**Mode:** `pr` · **Gate:** `pass` · **Ecosystem:** Python

| Metric | Value |
|--------|-------|
| Patch coverage | **92.3%** |
| Covered / changed executable lines | 24 / 26 |
| Threshold | 80.0% |

✅ Patch coverage 92.3% meets the 80.0% threshold.
```

The same text appears as one comment on the pull request. Later pushes update that comment
in place instead of adding new ones.

If coverage of the changed lines is under 80%, the check fails and the comment names each
file and the changed line numbers no test executed. Write a test for those lines, push, and
the check reruns.

## Check that it worked

- The `brimyr` check shows a green tick (or a red cross with uncovered lines listed).
- **Ecosystem** in the summary names the language you expected. If it says the run was
  skipped because no test suite was detected, Brimyr didn't find your tests: see
  [No test suite detected](troubleshooting.md#no-test-suite-detected-the-run-passed-but-nothing-was-gated).
- The denominator (`changed executable lines`) roughly matches the size of your change. A
  suspiciously small number means some files weren't matched, see
  [The gate passed but the number looks too good](troubleshooting.md#the-gate-passed-but-the-number-looks-too-good).

## If something goes wrong

- The check is red with exit `2`: the tests didn't run, or crashed. That's a broken run,
  not a coverage verdict. The step log says why. Start at
  [Troubleshooting](troubleshooting.md).
- No comment appeared: the job is missing `pull-requests: write`, or the pull request comes
  from a fork, whose token is read-only. The gate still works.
- To remove Brimyr, delete `.github/workflows/quality.yml`. It leaves nothing else behind.

## Next steps

- Change the bar with `threshold`, or leave generated files out with `exclude`:
  [Action reference](action.md).
- Run the same check before you push: [the pre-push hook](setup.md#pre-push-hook).
- Also gate on new linter findings: [Quality findings](quality-findings.md).
