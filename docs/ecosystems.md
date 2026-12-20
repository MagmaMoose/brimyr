# Supported ecosystems

<!-- sources: src/brimyr/detect.py, src/brimyr/provision.py, src/brimyr/runner.py -->

Brimyr looks at the files in your repository, decides which test toolchain it uses (an
[ecosystem](glossary.md#ecosystem)), and runs that toolchain's tests with coverage on. This
page lists what it detects, the command it runs, and how it handles projects that live in
subdirectories.

## What it detects

| Ecosystem | Markers | Test command | Coverage format |
| --- | --- | --- | --- |
| Python | `pyproject.toml`, `setup.py`, `setup.cfg`, `requirements.txt`, `tox.ini` | `pytest --cov` | Cobertura |
| JavaScript / TypeScript | `package.json` | `jest`; `vitest run` when the repo uses vitest; `c8 npm test` when its `test` script runs `node --test` | lcov |
| .NET | `*.sln`, `*.slnx`, `*.csproj`, `*.fsproj`, `*.vbproj` | `dotnet test --collect` | Cobertura |
| Java / JVM | `pom.xml` | `mvn ... jacoco:prepare-agent test jacoco:report` | JaCoCo |
| Go | `go.mod` plus a `_test.go` file | `go test -coverprofile=coverage.out ./...` | [Go coverage profile](go.md) |
| Shell | a real `*.bats` file | `bats --recursive` over the directories holding them | Cobertura, [only if `kcov` is installed](shell.md) |

A polyglot repo matches more than one, produces one report per language, and Brimyr
merges them into a single number. Override any of it with the `ecosystem`, `test_command`
or `coverage_file` inputs, see the [Action reference](action.md#test-run). Before the tests
run, Brimyr installs their dependencies with the repository's own package manager: see
[Dependency provisioning](provisioning.md).

Gradle builds (`build.gradle`, `build.gradle.kts`) are recognised but not run
automatically, because the built-in Java command is `mvn`. Name the command yourself, as
[Java / JVM](java.md#gradle) shows.

Each ecosystem has its own page for the details that trip people up:
[.NET](dotnet.md), [Java / JVM](java.md), [Go](go.md) and [Shell / bats](shell.md).

## Projects in subdirectories

Some repos keep nothing at the root: a `backend/` with its own `pyproject.toml`, a
`frontend/` with its own `package.json`, an `agent/` beside them. When the root matches no
ecosystem, Brimyr looks up to three directories down for Python, JavaScript / TypeScript
and Go projects, and treats each one it finds as a project of its own:

- its dependencies are installed and its tests run **from its own directory**, exactly as
  a CI job with `working-directory: backend` would run them;
- its report names files relative to that directory, and Brimyr puts the directory back
  (`app/main.py` becomes `backend/app/main.py`), so two projects that both have a
  `src/index.ts` stay two files;
- the summary and every log line name it: `Python in backend/`,
  `JavaScript / TypeScript (vitest) in frontend/`.

The search is a fallback, not a second pass. A repo whose root is detected is run exactly
as before, sub-projects and all. It stops at a project it has found (a workspace whose root
script runs every package is not run twice), and never enters `node_modules`, `vendor`,
hidden directories, fixtures (`fixtures`, `testdata`) or build output (`dist`, `build`,
`target`). Java and .NET are not searched for: their markers prove a build exists, not
that anything tests it, and running `mvn test` in every library module would turn a green
repo red. A forced `ecosystem` always runs at the root.

## When nothing is detected

A repository with no marker the table recognises passes, with the coverage table replaced
by a line saying no test suite was detected. That's not a verdict on the code. If your
repository does have tests, see
[No test suite detected](troubleshooting.md#no-test-suite-detected-the-run-passed-but-nothing-was-gated).
