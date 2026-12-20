# Tremvok

<!-- sources: .github/workflows/docs.yml, .docs-site/wrangler.toml, mkdocs.base.yml,
     capability.json -->

[Tremvok](https://docs.magmamoose.com/tremvok/) is the Magma Moose deploy tool. Among its
targets is `cloudflare-docs`, which builds a MkDocs site and publishes it behind
`docs.magmamoose.com`. It touches Brimyr in two directions:

1. Tremvok builds, checks and publishes these docs, and publishes Brimyr's
   `capability.json` to the registry that the Magma Moose docs MCP server reads.
2. Brimyr gates Tremvok's own pull requests as its `brimyr` check.

The counterpart page is
[Tremvok: Brimyr integration](https://docs.magmamoose.com/tremvok/integrations/brimyr/).

## Tremvok publishes Brimyr's docs

Brimyr's `docs.yml`, provisioned by [Caldrith](caldrith.md), runs one Tremvok step:

```yaml
- uses: MagmaMoose/tremvok@67ac30cf940e2351c1e52b29f5b53625f7a4a0f0 # v2.20.3
  with:
    target: cloudflare-docs
    checkout: 'false'
    mode: auto
    cloudflare-config: .docs-site/wrangler.toml
    cloudflare-docs-host: docs.magmamoose.com
    cloudflare-docs-index-bucket: magmamoose-docs-index
    cloudflare-docs-require-access: 'False'
    pr-comment: 'false'
    cloudflare-api-token: ${{ secrets.CLOUDFLARE_API_TOKEN }}
    cloudflare-account-id: ${{ secrets.CLOUDFLARE_ACCOUNT_ID }}
```

It runs when a pull request or a push to `main` changes `docs/**`, `mkdocs.yml`,
`mkdocs.base.yml`, `README.md`, `.markdownlint.jsonc`, `.docs-site/**` or the workflow
itself.

| Event | What Tremvok does |
| --- | --- |
| pull request | Builds the site with `mkdocs build --strict`, runs markdownlint over `docs/` and `README.md` with `.markdownlint.jsonc`, runs its repository-shape checks, and validates `capability.json`. It publishes nothing. |
| push to `main` | The same checks, then deploys the site to the `docs-brimyr` Worker and writes the search corpus to `index/brimyr.json` and the capability declaration to `capability/brimyr.json` in the `magmamoose-docs-index` bucket. |

The site Worker (`docs-brimyr`, configured in `.docs-site/wrangler.toml`) has no route of
its own. Readers reach it at `https://docs.magmamoose.com/brimyr/` through Tremvok's docs
router, which holds a service binding named `BRIMYR`.

What Brimyr's side has to get right for the check to stay green:

- `mkdocs.yml` starts with `INHERIT: mkdocs.base.yml` and doesn't declare
  `markdown_extensions:` or `plugins:` of its own.
- Every page passes markdownlint with the provisioned config (lines up to 100
  characters, except tables and code).
- The README stays a short listing, and its licence claim matches `LICENSE`.
- `capability.json`, when present, validates against
  `https://mcp.magmamoose.com/schema/capability.schema.json`. An invalid one fails the run.

## The capability declaration

`capability.json` at the root of this repository says what Brimyr does and where each
capability stops, so an agent asking the docs MCP server "which tool gates patch
coverage?" finds Brimyr and its limits. Tremvok stamps `commit` and `generated` from the
run, and recomputes `private` from the repository's visibility. Brimyr declares
`patch-coverage`, `net-new-quality-gate`, `pr-coverage-comment`, `fail-before-pass-after`,
`coverage-trend-sonarqube`, `html-coverage-report` and `pre-push-coverage-check`.

## Brimyr gates Tremvok

Tremvok's repository runs Brimyr from the
[Caldrith-provisioned template](index.md#what-every-consumer-gets): a `brimyr` check on
every pull request, with the one consolidated comment.

## When one side is missing or fails

- If the Tremvok step fails on a pull request, the Docs check is red and nothing is
  published. Fix the build, lint or capability error it names.
- If it fails on `main`, the previous version of the site and the previous capability
  declaration stay live.
- A change to `capability.json` alone doesn't trigger the Docs workflow, because the file
  isn't in its path filter. It's published on the next docs change.
