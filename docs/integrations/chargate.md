# Chargate

<!-- sources: action.yml, src/brimyr/quality.py, src/brimyr/cli.py,
     .github/workflows/security.yml,
     .claude/decisions/0001-broker-python-is-copied-not-shared.md,
     .claude/decisions/0002-quality-gate-calls-chargate.md -->

[Chargate](https://docs.magmamoose.com/chargate/) is the Magma Moose security gate: it
runs MegaLinter, classifies each finding as [net-new](../glossary.md#net-new) or
pre-existing against the pull request's diff, and blocks on new security findings. Brimyr
uses Chargate's classifier for its own quality half, so the two meet in three places:

1. Brimyr runs Chargate as a nested step when `quality: 'true'`.
2. Chargate gates Brimyr's own repository for security, and Brimyr gates Chargate's for
   coverage.
3. Brimyr's token broker code is a copy of Chargate's.

The counterpart page is
[Chargate: Brimyr integration](https://docs.magmamoose.com/chargate/integrations/brimyr/).

## Who owns what

Brimyr is quality assurance; Chargate is security assurance. A finding belongs to the
gate whose subject it is, not to the tool that surfaced it. Brimyr's quality half reports
lint findings on code quality; it doesn't upload them to GitHub code scanning or to
DefectDojo, and it never sets the job's exit code through Chargate. Security findings stay
in Chargate's own check.

## The nested step

With `quality: 'true'`, `action.yml` runs Chargate before the Brimyr step, pinned by SHA:

| Chargate input | Value Brimyr passes | Why |
| --- | --- | --- |
| `flavor` | `quality` | Chargate's curated set of quality linters. |
| `standalone_linters` | the `quality_linters` input | Lets you pick the linters. Empty means Chargate's own set. |
| `fail_on` | `none` | Chargate reports, Brimyr decides. Chargate can never set the job's exit code. |
| `mode` | the `mode` input | Both tools then agree on PR versus baseline, even when you force `mode: pr` on a non-PR event. |
| `base_ref`, `head_ref` | the same inputs | Both tools classify against the same diff. |
| `github_token` | the `github_token` input | |
| `checkout`, `setup_python` | `false` | The action has already checked out, and a second Python setup would change the interpreter your tests run with. |
| `pr_comment`, `upload_github_sarif`, `emit_sarif_artifact` | `false` | Brimyr writes the one comment; quality findings don't go to code scanning. |

The step is `continue-on-error: true`, so a Docker or MegaLinter failure can't take the
coverage half down with it. It needs Docker on the runner.

## What crosses back

Brimyr reads three of the step's outputs and its outcome:

| From Chargate | Passed to `brimyr ci` as | Used for |
| --- | --- | --- |
| `counts_path` (default `chargate-reports/counts.json`) | `--quality-counts` | The verdict. The only input to the decision. |
| `filtered_sarif_path` (`chargate-reports/net-new.sarif`) | `--quality-findings` | Display only: the `path:line [rule]` list in the summary. |
| `linters_skipped` | `--quality-scan-note` | A line beside the count saying the scan was smaller than asked. Never blocks. |
| the step's `outcome` | `--quality-scan-broken` when it isn't `success` | A tool error, exit `2`, instead of reading a file that may be a row of zeros. |

The counts document's contract, as Brimyr enforces it in `quality.py`:

- `schema_version` must be present and must be `1`. Anything else is exit `2`, because a
  key Brimyr can't find would otherwise read as zero, and zero reads as a pass.
- `net_new_count` and `total_count` must be integers, and `per_level_net_new` and
  `per_level_total` must be objects of integer counts.
- `per_level_net_new` must sum to `net_new_count`. If it doesn't, the file contradicts
  itself and Brimyr refuses to gate on it.
- `quality_fail_on` compares against the SARIF levels in `per_level_net_new`, not the
  `per_severity_*` bands, because quality linters don't emit `security-severity` and the
  band maps stay empty on a quality run.

## Run it without the action

The same contract works from any CI. Run Chargate yourself, then hand its two files to
Brimyr:

```bash
chargate filter-sarif --sarif megalinter.sarif \
  --base "$BASE_SHA" --head "$HEAD_SHA" \
  --out net-new.sarif --counts-json counts.json --no-gate

brimyr ci --base "$BASE_SHA" --head "$HEAD_SHA" \
  --quality-counts counts.json --quality-findings net-new.sarif \
  --quality-fail-on error
```

`brimyr lint --counts counts.json` gates the quality half on its own, under its own PR
comment. Flags are on the [CLI reference](../cli.md#brimyr-lint).

## When one side is missing or fails

| Situation | What happens |
| --- | --- |
| `quality` is off | Chargate doesn't run. The quality outputs are empty. |
| Docker missing, MegaLinter fails, or Chargate exits non-zero | `quality_gate_result` is `error`, the job exits `2`, and the coverage half still reports. |
| Chargate couldn't start some linters | The count is reported with a note naming them. Nothing blocks for that reason. |
| A Chargate release bumps `schema_version` | Brimyr exits `2` until a Brimyr release that knows the new version. A bump is a coordinated release on both sides. |

## The other direction

- Chargate's own repository runs Brimyr as its `brimyr` check, from the
  [Caldrith-provisioned template](index.md#what-every-consumer-gets).
- Brimyr's repository runs Chargate as its `chargate` check (`security.yml`), which also
  ships Brimyr's findings to DefectDojo and its source SBOM to Dependency-Track. See
  [Ponvara](ponvara.md) for where those findings go next.

## The broker code is shared by copy

Brimyr's token broker (`broker/app/`) is a port of Chargate's, not a dependency on it
([ADR 0001](https://github.com/MagmaMoose/brimyr/blob/main/.claude/decisions/0001-broker-python-is-copied-not-shared.md)).
The two run as separate Lambdas with separate GitHub Apps and separate OIDC audiences, so
compromising one doesn't yield the other's identity. A fix to the OIDC, GitHub or SSM code
has to land in both repositories.
