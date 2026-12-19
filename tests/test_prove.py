"""`brimyr prove` against real git repositories.

What matters is that the tests ran on the base with the rest of the change undone, and that
every file was back in place afterwards: a mock of git could show neither.
"""

from __future__ import annotations

import json
import subprocess  # nosec B404 - these tests drive a real git repository on purpose
from pathlib import Path

import pytest

from brimyr import prove as P
from brimyr.cli import main

pytestmark = pytest.mark.skipif(
    subprocess.run(["git", "--version"], capture_output=True).returncode != 0,  # nosec B603 B607
    reason="git is not available",
)

# Each test file is a shell script: it passes when its grep finds what it looks for.
SELECT = 'for f in {files}; do sh "$f" || exit 1; done'


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(  # nosec B603 B607 - fixed git argv in a temp repository
        ["git", *args], cwd=repo, capture_output=True, text=True, check=True
    ).stdout


def _write(repo: Path, files: dict[str, str | None]) -> None:
    for relative, body in files.items():
        path = repo / relative
        if body is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "config", "commit.gpgsign", "false")
    _write(root, {"app.txt": "broken\n", "legacy.txt": "old\n", "README.md": "hi\n"})
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    _git(root, "checkout", "-q", "-b", "fix")
    return root


def _commit(repo: Path, files: dict[str, str | None]) -> None:
    _write(repo, files)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "head")


def test_a_test_that_fails_without_the_fix_is_proven_and_the_tree_is_put_back(
    repo: Path,
) -> None:
    _commit(
        repo,
        {
            "app.txt": "fixed\n",
            "helper.txt": "new\n",
            "legacy.txt": None,
            "tests/check.sh": "grep -q fixed app.txt\n",
        },
    )

    result = P.prove(base="main", repo=repo, select=SELECT)

    assert result.outcome == "proven", result
    assert result.tests == ("tests/check.sh",)
    assert [run.where for run in result.runs] == ["head", "base"]
    assert result.runs[1].returncode != 0
    assert (repo / "app.txt").read_text() == "fixed\n"
    assert (repo / "helper.txt").read_text() == "new\n"
    assert not (repo / "legacy.txt").exists()
    assert _git(repo, "status", "--porcelain") == "", "the tree is exactly the head again"


def test_a_test_that_passes_without_the_fix_is_not_proven(repo: Path) -> None:
    _commit(repo, {"app.txt": "fixed\n", "tests/check.sh": "true\n"})

    result = P.prove(base="main", repo=repo, select=SELECT)

    assert result.outcome == "not_proven"
    assert "also pass without the change" in result.reason
    assert result.exit_code == 1


def test_no_test_and_a_failing_test_are_not_proven(repo: Path) -> None:
    _commit(repo, {"app.txt": "fixed\n"})
    assert "no test file" in P.prove(base="main", repo=repo, select=SELECT).reason

    _commit(repo, {"tests/check.sh": "grep -q nowhere app.txt\n"})
    failing = P.prove(base="main", repo=repo, select=SELECT)
    assert failing.outcome == "not_proven"
    assert failing.reason == "the new tests fail on the change itself"
    assert [run.where for run in failing.runs] == ["head"]


def test_a_change_of_tests_or_docs_only_has_nothing_to_prove(repo: Path) -> None:
    _commit(repo, {"tests/check.sh": "true\n"})
    result = P.prove(base="main", repo=repo, select=SELECT)
    assert result.outcome == "nothing_to_prove" and result.exit_code == 0

    excluded = P.prove(base="main", repo=repo, select=SELECT, exclude=("*.md",))
    assert excluded.outcome == "nothing_to_prove"


def test_the_cli_writes_json_and_exits_on_the_verdict(repo: Path, tmp_path: Path) -> None:
    _commit(repo, {"app.txt": "fixed\n", "tests/check.sh": "grep -q fixed app.txt\n"})
    out = tmp_path / "proof.json"

    code = main(
        [
            "prove",
            "--base",
            "main",
            "--repo",
            str(repo),
            "--select",
            SELECT,
            "--json-out",
            str(out),
            "--quiet",
        ]
    )

    assert code == 0
    payload = json.loads(out.read_text())
    assert payload["outcome"] == "proven" and payload["tests"] == ["tests/check.sh"]


def test_a_bad_base_is_a_setup_error_not_a_verdict(repo: Path) -> None:
    _commit(repo, {"app.txt": "fixed\n"})
    code = main(["prove", "--base", "nope", "--repo", str(repo), "--select", SELECT])
    assert code == 2


def test_test_files_are_recognised_by_convention() -> None:
    globs = P.DEFAULT_TEST_GLOBS
    for path in (
        "tests/test_app.py",
        "test_app.py",
        "pkg/app_test.go",
        "src/a.test.ts",
        "web/__tests__/x.js",
        "src/test/java/AppTest.java",
        "App.Tests/AppTests.cs",
    ):
        assert P.is_test(path, globs), path
    for path in ("src/app.py", "latest.txt", "contest/app.go"):
        assert not P.is_test(path, globs), path


def test_name_status_and_select_are_parsed_exactly() -> None:
    text = "M\0src/a.py\0A\0tests/t.py\0D\0old.py\0"
    assert P.parse_name_status(text) == [
        P.Change("M", "src/a.py"),
        P.Change("A", "tests/t.py"),
        P.Change("D", "old.py"),
    ]
    assert P.select_command("pytest {files}", ["a b.py"]) == "pytest 'a b.py'"
    assert P.select_command("go test", ["x_test.go"]) == "go test x_test.go"


def test_the_summary_shows_the_failing_run() -> None:
    run = P.Run("base", "pytest t.py", 0, 1.0, "1 passed")
    result = P.ProofResult("not_proven", "they also pass", ("t.py",), ("a.py",), (run,))
    text = P.render(result)
    assert text.startswith("❌") and "without the change exited 0" in text and "1 passed" in text


def test_a_base_run_that_never_finished_is_not_proof(repo: Path) -> None:
    _commit(repo, {"app.txt": "fixed\n", "tests/check.sh": "grep -q fixed app.txt || exit 127\n"})
    missing = P.prove(base="main", repo=repo, select="sh {files}")
    assert missing.outcome == "not_proven" and "did not finish (exit 127)" in missing.reason

    _commit(repo, {"tests/check.sh": "grep -q fixed app.txt || sleep 5\n"})
    slow = P.prove(base="main", repo=repo, select="sh {files}", timeout=2)
    assert slow.outcome == "not_proven" and "exit 124" in slow.reason
    assert (repo / "app.txt").read_text() == "fixed\n"


def test_the_swap_turns_sigterm_into_an_exit_and_puts_the_handler_back(repo: Path) -> None:
    import signal

    _commit(repo, {"app.txt": "fixed\n"})
    before = signal.getsignal(signal.SIGTERM)
    with pytest.raises(SystemExit), P.base_tree("main", [P.Change("M", "app.txt")], repo):
        assert (repo / "app.txt").read_text() == "broken\n"
        signal.raise_signal(signal.SIGTERM)
    assert (repo / "app.txt").read_text() == "fixed\n", "the tree is back after the signal"
    assert signal.getsignal(signal.SIGTERM) is before


def test_a_handler_set_outside_python_comes_back_as_the_default(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import signal

    _commit(repo, {"app.txt": "fixed\n"})
    real = signal.signal
    calls: list[object] = []

    def fake(signum: int, handler: object) -> object:
        calls.append(handler)
        if len(calls) == 1:
            real(signum, handler)  # type: ignore[arg-type]
            return None  # the old handler was not set from Python
        return real(signum, handler)  # type: ignore[arg-type]

    before = signal.getsignal(signal.SIGTERM)
    monkeypatch.setattr(P.signal, "signal", fake)
    try:
        with P.base_tree("main", [P.Change("M", "app.txt")], repo):
            pass
        assert calls[-1] is signal.SIG_DFL, "the default goes back, not our handler"
    finally:
        real(signal.SIGTERM, before)


def test_no_handler_off_the_main_thread_and_nothing_to_restore(repo: Path) -> None:
    import signal
    import threading

    _commit(repo, {"app.txt": "fixed\n"})
    before = signal.getsignal(signal.SIGTERM)
    errors: list[BaseException] = []

    def swap() -> None:
        try:
            with P.base_tree("main", [P.Change("M", "app.txt")], repo):
                assert (repo / "app.txt").read_text() == "broken\n"
        except BaseException as error:
            errors.append(error)

    thread = threading.Thread(target=swap)
    thread.start()
    thread.join()
    assert not errors
    assert signal.getsignal(signal.SIGTERM) is before
    assert (repo / "app.txt").read_text() == "fixed\n"
