# Ponvara

<!-- sources: .github/workflows/security.yml, action.yml -->

[Ponvara](https://docs.magmamoose.com/ponvara/) is the Magma Moose finding bus: it pulls
security findings from Dependency-Track and GitHub code scanning into DefectDojo, and can
file a GitHub issue for each new finding, labelled `ponvara`, for whoever fixes it. Brimyr
and Ponvara never call each other. They're linked in two indirect ways:

1. Brimyr gates Ponvara's pull requests as its `brimyr` check.
2. Security findings in Brimyr's own repository can come back to it as Ponvara issues,
   through Chargate and DefectDojo.

The counterpart page is
[Ponvara: Brimyr integration](https://docs.magmamoose.com/ponvara/integrations/brimyr/).

## Brimyr gates Ponvara

Ponvara's repository runs Brimyr from the
[Caldrith-provisioned template](index.md#what-every-consumer-gets). Ponvara is a Python
project with a `pyproject.toml` and `uv.lock` at the root, so Brimyr
[provisions](../provisioning.md) its dependencies with `uv run` and gates `pytest --cov`
on the changed lines.

## Brimyr's quality findings don't reach Ponvara

Ponvara handles security findings. Brimyr's quality half runs Chargate with
`upload_github_sarif: 'false'` and no DefectDojo inputs, so the lint findings it reports
never reach GitHub code scanning or DefectDojo, and Ponvara never sees them. A quality
finding lives in Brimyr's job summary and PR comment, nowhere else.

## Findings in Brimyr's own repository

The path from Brimyr's repository to a Ponvara issue has three hops:

```mermaid
flowchart LR
    sec["brimyr repository<br/>security.yml"] -->|"Chargate import,<br/>product: brimyr, engagement: ci"| dojo[(DefectDojo)]
    dojo -->|"open findings of product brimyr"| ponvara[Ponvara push-issues]
    ponvara -->|"issue labelled ponvara<br/>with ponvara:sla marker"| repo[MagmaMoose/brimyr issues]
```

1. Brimyr's `security.yml` runs [Chargate](chargate.md), which imports its findings into
   DefectDojo under the product `brimyr` (Chargate's default, the repository name).
2. Ponvara's `push-issues` reads each product's open findings. It files issues only for a
   product it can map to a repository: either through its product map
   (`brimyr = MagmaMoose/brimyr`), or when the product name is already `owner/repo`.
   `brimyr` on its own isn't, so the map entry is what decides it.
3. Each issue is titled `fix(security): <finding title>`, carries the `ponvara` label, and
   ends with hidden markers: `<!-- ponvara:finding=... -->`,
   `<!-- ponvara:dojo-finding=... -->` and, when DefectDojo has an SLA date,
   `<!-- ponvara:sla=YYYY-MM-DD -->`.

Whether the deployed Ponvara maps `brimyr` is deployment configuration, not code in either
repository, so check the Ponvara deployment before you rely on it.

## When one side is missing or fails

- Ponvara down: Brimyr is unaffected. Findings wait in DefectDojo.
- Brimyr's check red on a Ponvara pull request: that's Ponvara's coverage, and Ponvara's
  maintainers fix it like any other failing check.
