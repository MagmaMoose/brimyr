# Contributing

<!-- sources: pyproject.toml, broker/Makefile, .github/workflows/ci.yml,
     .github/workflows/coverage.yml -->

How to build, test and lint Brimyr on your own machine. The process side (branches
and reviews) is in the organisation's
[CONTRIBUTING.md](https://github.com/MagmaMoose/.github/blob/main/CONTRIBUTING.md).

## Set up and run the checks

You need Python 3.11 or later and [uv](https://docs.astral.sh/uv/).

```bash
uv sync                       # install deps and dev tools
uv run pytest -q              # run the test suite
uv run ruff check .           # lint
uv run ruff format --check .  # format check (CI runs this)
uv run brimyr local           # gate your branch against the default branch, like CI does
```

If `uv` isn't on PATH, `python -m uv ...` works after `pip install uv`.

Tests mirror the modules one to one under `tests/` (`src/brimyr/gate.py` is tested by
`tests/test_gate.py`). Nothing under `src/brimyr/coverage/` may do I/O: no `subprocess`,
`os`, network or Actions code. [Architecture](architecture.md) explains why.

## The broker is a separate project

`broker/` holds the token broker that signs the PR comment as `Brimyr[bot]`. It has its
own `pyproject.toml`, lockfile and test suite, and nothing under `src/brimyr` imports it:

```bash
make -C broker test
```

Its runbook is in
[`broker/README.md`](https://github.com/MagmaMoose/brimyr/blob/main/broker/README.md).

## Build these docs

```bash
uv run --group docs mkdocs serve   # live preview at http://127.0.0.1:8000
uv run --group docs mkdocs build   # render to ./site (gitignored)
```

The `docs` dependency group (`mkdocs-material`) is non-default, so `uv sync` and CI are
unaffected until you opt in with `--group docs`. `mkdocs.yml` inherits the shared
`mkdocs.base.yml`, which [Caldrith](integrations/caldrith.md) provisions; edit that one in
`MagmaMoose/admin`, not here. The site is built and published by
[Tremvok](integrations/tremvok.md).

## Commits and releases

Write [conventional commits](https://www.conventionalcommits.org/) (`feat: ...`,
`fix: ...`). They decide the next version, and you never bump it by hand: see
[Versions and upgrades](versions.md#how-releases-are-made). Every external action is
pinned by commit SHA with its tag in a comment (`# vX.Y.Z`).

Brimyr's own pull requests are gated by Brimyr: `coverage.yml` runs the action from the
same commit (`uses: ./`) over both test suites, the CLI's and the broker's.
