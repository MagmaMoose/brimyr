# Dependency provisioning

<!-- sources: src/brimyr/provision.py, action.yml -->

Brimyr runs your tests on the runner, so something has to install their dependencies
first. That step is called provisioning, and it's on by default (`provision: 'true'`).
This page lists what Brimyr installs for each repository shape, and how to turn it off.

## What gets installed

Brimyr uses whatever the repo already declares:

| Repo shape | What runs |
| --- | --- |
| `uv.lock`, or a `[project]` / `[tool.uv]` table | `uv run --with pytest-cov <test command>`, plus `--extra` for any `test`, `tests`, `testing` or `dev` extra and `--group` for any `test`, `tests` or `testing` group the project defines |
| a `[project]` table with no `uv.lock`, and a `requirements*.txt` that pins **every** requirement with `==` and names every dependency the project declares | the requirements file is the lock: `uv run --no-project --with pytest-cov --with pip --with-requirements <file> python -m <test command>`, from the project directory, as a `pip install -r` job would run it (`--with-editable .` too for a `src/` layout) |
| `requirements*.txt` and nothing else | the same requirements environment |
| Poetry 1.x (`[tool.poetry]`, no `[project]`) | `poetry install`, then `poetry run <test command>` |
| `package.json` with no `node_modules` | `npm ci` (falling back to `npm install`), then the detected command |
| a vitest suite with no coverage provider declared | `@vitest/coverage-v8` installed with `--no-save` at vitest's own installed version, since `vitest run --coverage` writes nothing without one |
| No `node` on PATH, and a `package.json` (at the root or in a subdirectory) or a `.bats` file | `actions/setup-node` installs Node first: the version in `.nvmrc` or `.node-version`, otherwise the current LTS. A runner that already has Node keeps its own. |
| No `go` on PATH, and a `go.mod` (at the root or in a subdirectory) | `actions/setup-go` installs the version the shallowest `go.mod` asks for. A runner that already has Go keeps its own. |
| Maven, .NET, Go | nothing else: `mvn`, `dotnet test` and `go test` restore their own |
| A bats suite with no `bats` on PATH | `npx --yes bats ...` |
| A bats suite with `kcov` on PATH | the run is wrapped in `kcov`, writing Cobertura under `coverage/kcov/`. kcov is used when present and [never installed](shell.md). |

`pytest-cov` is injected because it is Brimyr's requirement, not yours: a repo can have
a complete pytest setup and still fail `pytest --cov` on an unrecognised argument. It is
added to the run, never to your lockfile. A plugin your pytest configuration names but
nothing declares is injected the same way: `asyncio_mode` without `pytest-asyncio`
otherwise fails every `async def` test. A plugin you do declare keeps your version.

Nothing is installed into the job's own interpreter. Provisioning declines, and says why
on stderr, whenever the repo shows no shape it can act on or the tool that owns it is
missing. The run then proceeds exactly as before.

## Turn it off

Set `provision: 'false'` when the job installs dependencies itself. Setting
`test_command` disables it too: an explicit command is your contract, so its setup is
yours as well.

When provisioning declines or an install fails, the
[troubleshooting](troubleshooting.md#dependency-install-failed) entries say what to look
for. The input itself is in the [Action reference](action.md#test-run).
