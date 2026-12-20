# Diatreme

<!-- sources: .github/workflows/release.yml, pyproject.toml -->

[Diatreme](https://docs.magmamoose.com/diatreme/) is the Magma Moose release tool: it
works out the next version from the commits, tags it, publishes the GitHub Release and,
for repositories that build one, promotes the container image. It touches Brimyr in two
directions:

1. Diatreme releases Brimyr, which is where the `v1.13.1` and `v1` refs you pin come from.
2. Brimyr gates Diatreme's own pull requests as its `brimyr` check.

The counterpart page is
[Diatreme: Brimyr integration](https://docs.magmamoose.com/diatreme/integrations/brimyr/).

## Diatreme releases Brimyr

Brimyr's `release.yml` is provisioned by [Caldrith](caldrith.md). It has one job,
`diatreme`, which is also the check name:

| Event | Diatreme step | What happens to Brimyr |
| --- | --- | --- |
| `pull_request` | `mode: ci`, only when the repository has a `Dockerfile` or `docker-bake.hcl` | Brimyr has neither, so the step is skipped and the `diatreme` check passes trivially. |
| push to `main`, or `workflow_dispatch` | `mode: release` with `versioning-tool: semantic-release-python` | python-semantic-release reads the conventional commits, writes the version into `pyproject.toml` and `src/brimyr/__init__.py`, tags `vX.Y.Z` and publishes a GitHub Release. |

The release step's inputs, as `release.yml` passes them:

```yaml
- id: release
  if: github.event_name == 'push' || github.event_name == 'workflow_dispatch'
  uses: magmamoose/diatreme@415b19df7d00e776bf2b08bfe72823df8a1c6f23 # v2.16.0
  with:
    mode: release
    versioning-tool: semantic-release-python
    environment: prod
    environments: '["prod"]'
    prerelease-identifiers: '{}'
    image_name: ${{ steps.detect.outputs.image_name }}   # empty for Brimyr
    image-scan: 'true'
```

Brimyr's side of the contract is in `pyproject.toml` under `[tool.semantic_release]`:
`feat` makes a minor release, `fix` and `perf` a patch, and the version lives in
`pyproject.toml:project.version` and `src/brimyr/__init__.py:__version__`. Pushes that
change only Markdown, `docs/**`, `mkdocs.yml`, `LICENSE` or `.gitignore` don't trigger a
release.

## The floating `v1` tag

After a release, the workflow's next step moves the major tag. It reads three of
Diatreme's outputs:

| Diatreme output | Used for |
| --- | --- |
| `released` | Only move the tag when a release happened (`'true'`). |
| `version` | Skip prereleases: a version containing `-` never moves `v1`. |
| `tag` | The tag to point `v1` at, with its prefix recovered from `tag` minus `version`. |

The step only runs in repositories with an `action.yml`, which Brimyr has. That's why
`uses: magmamoose/brimyr@v1` always means the newest stable release. See
[Versions and upgrades](../versions.md).

## Brimyr gates Diatreme

Diatreme's repository runs Brimyr from the
[Caldrith-provisioned template](index.md#what-every-consumer-gets). Diatreme keeps
Python in a separate project under `broker/`, with its own `pyproject.toml`. Before
v1.9.7, Brimyr read that nested project's tests as the root's, and `pytest` failed while
importing them; the template's version floor exists partly for this.

## When one side is missing or fails

- If the Diatreme step fails, no tag is cut and `v1` doesn't move. Consumers keep the
  previous release.
- If a commit's type isn't `feat`, `fix` or `perf`, nothing is released, by design.
- Brimyr's check result never affects Diatreme's release decision. They're separate jobs
  in separate workflows.
