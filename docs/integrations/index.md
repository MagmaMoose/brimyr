# Integrations

<!-- sources: action.yml, .github/workflows/release.yml, .github/workflows/docs.yml,
     .github/workflows/security.yml, src/brimyr/github_comment.py -->

Brimyr is one of the Magma Moose tools, each of which owns one job: Brimyr owns coverage
and code quality on a pull request. The suite's hub is
[docs.magmamoose.com](https://docs.magmamoose.com/). This page shows which tools feed
Brimyr, which ones it feeds, and what crosses each boundary. Each sibling has its own page
with the exact contract.

## Where Brimyr sits

```mermaid
flowchart LR
    caldrith[Caldrith]
    brimyr[Brimyr]
    chargate[Chargate]
    diatreme[Diatreme]
    tremvok[Tremvok]
    nievah[Nievah]
    siblings["Every Magma Moose repository:<br/>Chargate, Diatreme, Tremvok, Caldrith,<br/>Nievah, Ponvara, Draventis"]
    dojo[(DefectDojo)]
    ponvara[Ponvara]

    caldrith -->|"provisions quality.yml<br/>(job and check: brimyr)"| siblings
    siblings -->|"uses: magmamoose/brimyr@SHA"| brimyr
    caldrith -->|"provisions release.yml, docs.yml,<br/>security.yml, mkdocs.base.yml"| brimyr
    brimyr -->|"nested step, flavor: quality,<br/>fail_on: none"| chargate
    chargate -->|"counts.json, net-new SARIF,<br/>linters_skipped"| brimyr
    brimyr -->|"brimyr check run,<br/>brimyr:pr-summary comment"| nievah
    nievah -->|"runs brimyr prove and<br/>brimyr coverage in its sandbox"| brimyr
    diatreme -->|"tags vX.Y.Z, moves v1"| brimyr
    tremvok -->|"publishes docs/brimyr/<br/>and capability/brimyr.json"| brimyr
    chargate -->|"security findings of the<br/>brimyr repository"| dojo
    dojo -->|"product map"| ponvara
    ponvara -->|"issues labelled ponvara"| brimyr
```

## Pages

| Sibling | What crosses the boundary | Page |
| --- | --- | --- |
| Chargate | Brimyr runs Chargate as a nested step and gates on its counts document. Chargate also scans Brimyr's own repository. | [Chargate](chargate.md) |
| Caldrith | Caldrith provisions the `quality.yml` workflow that runs Brimyr in every repository, and the release, docs and security workflows in Brimyr's own. | [Caldrith](caldrith.md) |
| Diatreme | Diatreme cuts Brimyr's releases and moves the `v1` tag consumers pin. Brimyr gates Diatreme's pull requests. | [Diatreme](diatreme.md) |
| Tremvok | Tremvok builds and publishes these docs and Brimyr's capability declaration. Brimyr gates Tremvok's pull requests. | [Tremvok](tremvok.md) |
| Nievah | Nievah runs the Brimyr CLI on its changes before it pushes, and reads Brimyr's check and comment on pull requests. | [Nievah](nievah.md) |
| Ponvara | Brimyr gates Ponvara's pull requests. Findings in Brimyr's own repository can reach it as issues through DefectDojo. | [Ponvara](ponvara.md) |
| Draventis | Brimyr gates Draventis's pull requests. Nothing flows the other way. | [Draventis](draventis.md) |

## What every consumer gets

Every repository in the organisation runs Brimyr the same way, from one template that
[Caldrith](caldrith.md) provisions:

```yaml
jobs:
  brimyr:
    runs-on: ubuntu-latest
    steps:
      - uses: magmamoose/brimyr@f688e110f5d88cedfa1458ac6ae1c2197c6e7aca # v1.12.2
        with:
          pr_comment: 'true'
          token_broker_url: https://broker-brimyr.magmamoose.com
```

The job name is the check name, `brimyr`, which is what a ruleset or Nievah looks for.
The workflow runs on `pull_request` only, with `contents: read`, `pull-requests: write` for
the comment and `id-token: write` for the `Brimyr[bot]` byline. `threshold` is left at the
action's default of 80. Brimyr's own repository doesn't take this template: its
`coverage.yml` runs the action from the same commit (`uses: ./`).
