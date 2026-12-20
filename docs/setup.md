# Set up Brimyr

<!-- sources: action.yml, .pre-commit-hooks.yaml, src/brimyr/modes.py, src/brimyr/local.py -->

Brimyr gates a pull request on two things: **[patch coverage](glossary.md#patch-coverage)**
(always) and **[net-new](glossary.md#net-new) quality findings** (opt-in). It runs your
tests **on the runner**, and by default it installs their dependencies first using whatever
your repo already declares: `uv run`, `poetry run`, `npm ci`. So the minimal wiring is the
action on its own, with no setup step, which is what makes it provisionable fleet-wide.

Install the dependencies yourself if you'd rather (your own steps before the action) and
set `provision: 'false'`, or skip the test run entirely by feeding a pre-made coverage
report via `coverage_file`. What gets provisioned, and when it declines, is on
[Dependency provisioning](provisioning.md).

If you've never run Brimyr before, the [quickstart](quickstart.md) is shorter.

## Composite action

```yaml
# .github/workflows/coverage.yml
name: Coverage
on:
  pull_request:
  push:
    branches: [main]

permissions:
  contents: read
  pull-requests: write   # only needed for the PR comment

jobs:
  coverage:
    runs-on: ubuntu-latest
    steps:
      - uses: magmamoose/brimyr@v1
        with:
          threshold: '80'
          pr_comment: 'true'
```

On pull requests it runs your tests with coverage and gates on patch coverage. On a push
to the default branch it runs a non-gating [baseline](glossary.md#baseline-mode) that
still reports total coverage and feeds SonarQube when that's configured.

No checkout step: the action checks out with `fetch-depth: 0` by default, which is what
patch coverage needs. Add your own `actions/checkout` with `fetch-depth: 0` and set
`checkout: 'false'` **only** if an earlier step in the job needs the workspace, because
the action's own checkout would run too late for it.

Every input and output is in the [Action reference](action.md).

!!! warning "Wire it on `pull_request`, not `pull_request_target`"
    Brimyr runs the PR's *own* test code on the runner. `pull_request_target` runs that
    code with the base repo's write token and secrets in scope, so a malicious fork could
    exfiltrate them: exactly the privilege a gate that runs the PR's tests doesn't need.
    Both events gate if Brimyr sees them, but `pull_request` is the safe default. Only
    reach for `pull_request_target` if you fully control who can open PRs. See
    [Security](security.md).

## Run modes

The `mode` input decides whether a run gates.

| Mode | When | What happens |
| --- | --- | --- |
| `pr` | `pull_request` or `pull_request_target`, when `mode` is `auto` | Runs the tests, gates patch coverage, and gates quality findings when `quality` is on. |
| `baseline` | any other event (push, schedule, `workflow_dispatch`, `merge_group`), when `mode` is `auto` | Runs the tests and reports total coverage. Neither half gates: there's no pull-request diff to measure. |

`mode: auto` (the default) picks from the event. Force one with `mode: pr` or
`mode: baseline`. A forced `pr` on a non-PR event has no pull-request base to diff
against, so set `base_ref` too, or the run exits `2` with
`PR/gate mode needs --base (the PR target ref).`

## Pre-push hook

The same check, before you push, through [pre-commit](https://pre-commit.com/):

```yaml
# .pre-commit-config.yaml
repos:
  - repo: https://github.com/MagmaMoose/brimyr
    rev: v1.13.1
    hooks:
      - id: brimyr
```

```bash
pre-commit install --hook-type pre-push
git push     # runs the tests and the patch-coverage gate against the default branch
```

The hook runs `brimyr local`, which diffs your branch against the default branch. It runs
at **pre-push**, not pre-commit: patch coverage means running the test suite, too heavy for
every commit but fine before a push. pre-commit builds the CLI into its own virtual
environment, so you don't need Docker. Flags are on the [CLI reference](cli.md).

## Ingesting a pre-made report

If your CI already produces a coverage file, point Brimyr at it instead of letting it run
the tests:

```yaml
- uses: magmamoose/brimyr@v1
  with:
    coverage_file: coverage.xml          # or coverage/lcov.info, comma-separated
    checkout: 'false'
```

Format is inferred from the extension: `.info` and `.lcov` are lcov, and `.xml` is read by
its root element, so Cobertura and JaCoCo both work. Append `:lcov`, `:cobertura` or
`:jacoco` to force one. Globs are expanded, and a pattern that matches nothing is an
error.

With `coverage_file` set, Brimyr doesn't run your tests, so it can't tell a crashed suite
from a finished one. Run the suite in an earlier step that fails the job when the tests
fail, as Brimyr's own `coverage.yml` workflow does.

## Optional extras

| You want | Turn on | Page |
| --- | --- | --- |
| One comment on the PR with the verdict | `pr_comment: 'true'` and `pull-requests: write` | [PR comment](pr-comment.md) |
| The comment authored by `Brimyr[bot]` | `token_broker_url` and `id-token: write` | [PR comment](pr-comment.md#authoring-as-brimyrbot) |
| A gate on new linter findings | `quality: 'true'` (needs Docker) | [Quality findings](quality-findings.md) |
| The coverage trend in SonarQube | `sonar_url` and `sonar_token` | [SonarQube](sonarqube.md) |
| A browsable HTML coverage report | `html_report: 'true'` | [HTML report](html-report.md) |

None of these can fail the gate on their own, except `quality` once you set
`quality_fail_on`.
