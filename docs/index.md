# Brimyr

<!-- sources: README.md, action.yml, src/brimyr/cli.py, src/brimyr/report.py,
     src/brimyr/modes.py -->

Your pull requests merge with new code that no test ever runs, and nobody notices until it
breaks. Brimyr catches that on the pull request itself: it runs your tests with coverage
switched on and fails the check when too few of the lines the pull request changed were
executed by a test. It can also fail the check on new linter findings the pull request
introduced.

## Who it's for

Brimyr is for teams on GitHub Actions who want every pull request to come with tests,
without first fixing the coverage of the code they already have. Old, untested code never
blocks anyone: only the lines a pull request adds or changes are measured. That's called
[patch coverage](glossary.md#patch-coverage).

You don't need a coverage server, a SaaS account or a coverage report of your own. Brimyr
detects the language (Python, JavaScript / TypeScript, .NET, Java, Go, shell), installs
your test dependencies with your own package manager, runs the tests and reads the report
they produce.

What it deliberately doesn't do: it doesn't gate security findings (that's
[Chargate](integrations/chargate.md)), it doesn't gate the coverage of the whole repository,
and it doesn't host anything. It runs on your runner and nowhere else.

## A 60-second example

Add this workflow to a repository with a test suite:

```yaml
# .github/workflows/quality.yml
name: Quality
on: [pull_request]

permissions:
  contents: read
  pull-requests: write   # only needed for pr_comment

jobs:
  brimyr:
    runs-on: ubuntu-latest
    steps:
      - uses: magmamoose/brimyr@v1
        with:
          pr_comment: 'true'
```

Open a pull request. A check named `brimyr` runs your tests, and the job summary and a
comment on the pull request show the result:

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

Below 80% the check goes red and the comment lists the changed lines no test executed, file
by file. A test run that crashes is reported as a broken run (exit `2`), never as 0%
coverage. The [quickstart](quickstart.md) walks through this step by step.

## Where to go next

- [Quickstart](quickstart.md): your first gated pull request, and how to check it worked.
- [Set up Brimyr](setup.md): the action, the pre-push hook, and using a coverage report you
  already have.
- [Supported ecosystems](ecosystems.md): what Brimyr detects and the test command it runs.
- [Quality findings](quality-findings.md): turn on the second gate, for new linter findings.
- [Action reference](action.md) and [CLI reference](cli.md): every input, output and flag.
- [Troubleshooting](troubleshooting.md): what each error means and what to do about it.
- [Integrations](integrations/index.md): how Brimyr works with Chargate, Diatreme, Tremvok,
  Caldrith, Nievah and the rest of the Magma Moose tools.
- [Why Brimyr](why.md): why it gates the diff and runs your tests for you.
