# Caldrith

<!-- sources: .github/workflows/docs.yml, .github/workflows/release.yml,
     .github/workflows/security.yml, mkdocs.base.yml, .markdownlint.jsonc,
     .docs-site/wrangler.toml -->

[Caldrith](https://docs.magmamoose.com/caldrith/) is the GitHub App that keeps every
Magma Moose repository's settings and shared files in step with one configuration in the
`MagmaMoose/admin` repository. It touches Brimyr in two directions:

1. It provisions the `quality.yml` workflow that runs Brimyr in every other repository.
2. It provisions the release, docs and security workflows that Brimyr's own repository
   runs.

Caldrith never calls Brimyr and Brimyr never calls Caldrith. Everything crosses as files
in a git commit. The counterpart page is
[Caldrith: Brimyr integration](https://docs.magmamoose.com/caldrith/integrations/brimyr/).

## How a provisioned file arrives

Caldrith reads a `files:` list in `MagmaMoose/admin`, renders each file for each target
repository, and lands it as a commit by `caldrith[bot]` with the message
`chore: provision required workflows (caldrith)`, either through a pull request or
straight onto the default branch, depending on the file's strategy. A local edit to a
provisioned file is reconciled away on the next run, so change it in `MagmaMoose/admin`.
Caldrith's downgrade guard keeps a repository's newer action pin when the template's pin
is older.

## Brimyr in every other repository

Caldrith sends one `quality.yml` to the other repositories. It's the template shown on
[Integrations](index.md#what-every-consumer-gets): a job named `brimyr` on `pull_request`,
the action pinned by SHA (v1.12.2 at the time of writing), `pr_comment: 'true'`, and
`token_broker_url: https://broker-brimyr.magmamoose.com`.

What this means for Brimyr:

- **Zero configuration is a requirement, not a nicety.** The template sets no
  `ecosystem`, no `test_command` and no setup step, so Brimyr has to detect the suite and
  [install its dependencies](../provisioning.md) on its own in every repository.
- **A repository with no tests must pass.** Since v1.9.5 Brimyr reports `skipped` and
  exits `0` when it detects no suite, so a repository with nothing to test isn't red for
  ever.
- **The job name is the check name.** It must stay `brimyr`: Nievah and any ruleset
  that requires the check look for that name.
- **The template pins a version floor.** The comments in `quality.yml` list why v1.12.2
  is the minimum; [Versions and upgrades](../versions.md#version-floors) has the same list.

A repository whose tests need more than the template gives (Nievah's needs a Postgres
service container) gets a per-repository variant from the same template.

## Files Caldrith provisions into Brimyr's repository

| File | What it does here |
| --- | --- |
| `.github/workflows/release.yml` | Runs [Diatreme](diatreme.md) to version and release Brimyr on every push to `main`, then moves the `v1` tag. |
| `.github/workflows/docs.yml` | Runs [Tremvok](tremvok.md) to build these docs strictly on every pull request and publish them from `main`. |
| `.github/workflows/security.yml` | Runs [Chargate](chargate.md) as the `chargate` check and ships findings to DefectDojo and Dependency-Track. |
| `mkdocs.base.yml` | The shared MkDocs theme, Markdown extensions and `site_url` that `mkdocs.yml` inherits. |
| `.markdownlint.jsonc` | The Markdown style the docs build lints against. |
| `.docs-site/wrangler.toml`, `.docs-site/index.js` | The Cloudflare Worker config the docs deploy uses. |

Because these are provisioned, `release.yml` is tuned in `MagmaMoose/admin`, not in this
repository, and `mkdocs.yml` must not declare its own `markdown_extensions:` or
`plugins:`: MkDocs replaces lists when it merges, so a repository's own list would discard
the shared one.

Brimyr's own `coverage.yml` and `ci.yml` aren't provisioned. Brimyr gates itself with the
action from the same commit (`uses: ./`) rather than with the fleet template.

## Caldrith's own repository

Caldrith's pull requests run the same `brimyr` check. Its `pyproject.toml` lists
`pytest-cov` in the dev group because Brimyr runs `pytest --cov --cov-report=xml`.

## When one side is missing or fails

- If Caldrith stops running, the provisioned files stay as they are. Nothing breaks; the
  pins just stop moving.
- If Brimyr regresses, every repository's `brimyr` check sees it at once on its next pull
  request, which is why the template pins a SHA rather than `@v1`.
