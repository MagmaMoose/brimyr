# Versions and upgrades

<!-- sources: pyproject.toml, .github/workflows/release.yml, action.yml,
     .pre-commit-hooks.yaml -->

Brimyr follows [semantic versioning](https://semver.org/). This page covers which ref to
pin, where the release notes are, and the version floors that matter when you upgrade.

## Which ref to pin

| You write | You get |
| --- | --- |
| `magmamoose/brimyr@v1` | The newest stable `v1.x.y`. The release workflow moves the `v1` tag after every stable release; prereleases never move it. |
| `magmamoose/brimyr@v1.13.1` | Exactly that release. |
| `magmamoose/brimyr@<commit-sha> # v1.13.1` | Exactly that commit, which a tag move can't change. Dependabot bumps the SHA and the comment together. |

The [Magma Moose](https://docs.magmamoose.com/) repositories pin by SHA with the tag in a
comment, and so does Brimyr's own `action.yml` for every action it calls. The pre-push hook
takes the same refs in `rev:` (see [the pre-push hook](setup.md#pre-push-hook)).

## How releases are made

You never bump a version by hand. On every push to `main`, the org's release workflow runs
[Diatreme](integrations/diatreme.md) with `versioning-tool: semantic-release-python`, which
reads the conventional-commit messages since the last tag:

| Commit type | Release |
| --- | --- |
| `feat` | minor (`1.13.0` to `1.14.0`) |
| `fix`, `perf` | patch (`1.13.0` to `1.13.1`) |
| anything else | no release |

It writes the new version into `pyproject.toml` and `src/brimyr/__init__.py`, tags
`vX.Y.Z`, publishes a GitHub Release, and then moves `v1`.

## Release notes

Every release's notes are on
[GitHub Releases](https://github.com/MagmaMoose/brimyr/releases). `CHANGELOG.md` in the
repository holds only the pre-1.0 seed entry and isn't updated per release.

## Compatibility

- The CLI needs Python 3.11 or later. The action installs Python 3.12 by default
  (`python_version`).
- The action is a GitHub Actions composite action. It installs uv, Node and Go when the
  runner lacks them (see [Dependency provisioning](provisioning.md)); the `libatomic1`
  step before Node runs on Linux runners only.
- The CLI has no runtime dependencies (`dependencies = []`), so installing it never
  changes your project's environment.

## Version floors

These are the releases where behaviour you might depend on arrived. Pin at or above the
one that matters to you.

| Version | What changed |
| --- | --- |
| v1.13.0 | `brimyr prove` (fail before, pass after) added to the CLI. |
| v1.12.2 | `libatomic1` is installed before Node is provisioned, so Node 26 starts on runner images that lack it. Below this, a JavaScript repo can get a broken run on a green suite. |
| v1.11.0 | A `node --test` suite runs under `c8` instead of being handed to jest, and Node is installed when the runner has none. |
| v1.9.7 | A nested project's tests are no longer read as the root's. |
| v1.9.6 | Brimyr installs the repository's own test dependencies before running its tests. Below this, a repo whose workflow doesn't install them gets `pytest: not found`. |
| v1.9.5 | A repository with no detectable test suite passes instead of exiting `2`. |
| v1.9.1 | The nested Chargate pin carries the `quality` flavor, so `quality: 'true'` works. |

### `quality` needs v1.9.1 or later

v1.9.0 shipped the quality half against a Chargate release that predates the `quality`
flavor. On that pin the nested step fails, the counts file is never written, and Brimyr
exits `2` with `quality_gate_result` set to `error`: the boundary working as designed,
since a gate that can't evaluate must not go green. It's inert rather than dangerous, but
it's a red cross on every pull request. If you pin Brimyr below v1.9.1, leave `quality`
off. See [Quality findings](quality-findings.md).
