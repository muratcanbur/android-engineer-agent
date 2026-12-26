"""`aea verify` checks exactly the current changes and never passes without looking."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from aea.cli import main
from aea.config import ConfigError, parse_config
from aea.gates.conventions_gate import run_conventions_gate
from aea.gates.security_gate import run_security_gate
from aea.mcp_server import handle_tool_call
from aea.snapshot import SnapshotError, resolve_base
from aea.verify import verify_changes

# Prints the module graph when asked; otherwise records the call and writes passing reports.
GRADLEW = r"""#!/bin/sh
case "$*" in *aeaGraph*|*init-script*|*" -I "*|"-I "*)
  echo __AEA_GRAPH_START__; cat graph.json; echo; echo __AEA_GRAPH_END__; exit 0;; esac
echo "$ANDROID_SERIAL|$*" >> .git/calls
[ -f .git/fail ] && { echo "> Task :lib:test FAILED"; exit 1; }
for t in "$@"; do case "$t" in
  :*:test*|:*:connected*)
    m=$(echo "$t" | cut -d: -f2); n=$(echo "$t" | cut -d: -f3)
    case "$n" in connected*) d=$m/build/outputs/androidTest-results/connected/debug;;
      *) d=$m/build/test-results/$n;; esac
    mkdir -p "$d"
    echo '<testsuite tests="1" failures="0" errors="0" skipped="0"/>' > "$d/TEST-a.xml";;
  :*:lint*)
    m=$(echo "$t" | cut -d: -f2); v=$(echo "$t" | cut -d: -f3 | sed 's/lint//')
    v=$(echo "$v" | cut -c1 | tr A-Z a-z)$(echo "$v" | cut -c2-)
    mkdir -p "$m/build/reports"; echo '<issues/>' > "$m/build/reports/lint-results-$v.xml";;
esac; done
"""


def variant_tasks(*names: str) -> list[str]:
    patterns = (
        "assemble{}",
        "compile{}JavaWithJavac",
        "compile{}UnitTestJavaWithJavac",
        "test{}UnitTest",
        "lint{}",
    )
    return [p.format(n) for n in names for p in patterns]


GRAPH = [
    {
        "path": ":app",
        "directory": "app",
        "kind": "android_app",
        "build_types": ["debug"],
        "flavors": {"env": ["demo", "prod"]},
        "dependencies": [":lib"],
        "tasks": [*variant_tasks("DemoDebug", "ProdDebug"), "connectedDemoDebugAndroidTest"],
    },
    {"path": ":lib", "directory": "lib", "kind": "jvm_lib", "tasks": ["compileKotlin", "test"]},
    {"path": ":other", "directory": "other", "kind": "jvm_lib", "tasks": ["compileKotlin", "test"]},
]


def git(root: Path, *args: str) -> str:
    identity = ["-c", "user.name=AEA Test", "-c", "user.email=aea@example.com"]
    res = subprocess.run(
        ["git", *identity, *args], cwd=root, check=True, capture_output=True, text=True
    )
    return res.stdout.strip()


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def commit(root: Path, message: str = "change") -> None:
    git(root, "add", "-A")
    git(root, "commit", "-qm", message)


def make_project(root: Path, files: dict[str, str] | None = None) -> None:
    write(root / "settings.gradle.kts", 'include(":app", ":lib", ":other")\n')
    write(root / ".gitignore", "build/\n.gradle/\n")
    write(root / "graph.json", json.dumps(GRAPH))
    write(root / "gradlew", GRADLEW)
    (root / "gradlew").chmod(0o755)
    for module in ("app", "lib", "other"):
        write(root / module / "build.gradle.kts", "")
        write(root / module / "src/main/kotlin/A.kt", "class A\n")
    for path, text in (files or {}).items():
        write(root / path, text)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    make_project(tmp_path)
    git(tmp_path, "init", "-qb", "main")
    commit(tmp_path, "init")
    git(tmp_path, "switch", "-qc", "feature")
    return tmp_path


def calls(root: Path) -> list[str]:
    log = root / ".git" / "calls"
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


def planned(result) -> list[str]:
    return result.gates[-1].evidence["tasks"]


def edit(root: Path, module: str = "lib") -> None:
    write(root / module / "src/main/kotlin/A.kt", "class A(val x: Int)\n")


def test_only_changed_modules_and_their_dependents_run(repo: Path) -> None:
    edit(repo)
    result = verify_changes(repo)
    assert result.status == "passed", result.to_text()
    assert result.base == "main"
    assert result.gates[-1].evidence["affected_modules"] == [":app", ":lib"]
    assert ":lib:test" in planned(result) and ":app:testDemoDebugUnitTest" in planned(result)
    assert not any("other" in task for task in planned(result))
    assert len(calls(repo)) == 1


def test_committed_work_on_the_branch_is_checked(repo: Path) -> None:
    edit(repo, "other")
    commit(repo)
    result = verify_changes(repo)
    assert result.changed_files == ["other/src/main/kotlin/A.kt"]
    assert planned(result) == [":other:compileKotlin", ":other:test"]


def test_failure_and_exit_codes(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--repo", str(repo), "verify"]) == 0
    assert "Result: no changes" in capsys.readouterr().out
    edit(repo)
    (repo / ".git" / "fail").touch()
    assert main(["--repo", str(repo), "verify", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "failed"


def test_docs_do_not_start_gradle(repo: Path) -> None:
    write(repo / "docs" / "notes.md", "hello\n")
    result = verify_changes(repo)
    assert result.status == "passed"
    assert calls(repo) == []


@pytest.mark.parametrize(
    "path", ["app/src/main/assets/terms.txt", "app/src/main/cpp/CMakeLists.txt"]
)
def test_packaged_text_files_are_not_documentation(repo: Path, path: str) -> None:
    write(repo / path, "x\n")
    result = verify_changes(repo, approvals=[path])
    assert result.gates[-1].evidence["affected_modules"] == [":app"]


@pytest.mark.parametrize("path", ["gradle/shared.gradle", "lib/quality.gradle.kts"])
def test_shared_build_scripts_affect_every_module(repo: Path, path: str) -> None:
    write(repo / path, "// shared\n")
    evidence = verify_changes(repo, approvals=[path]).gates[-1].evidence
    assert evidence["scope"] == "full_project"
    assert evidence["affected_modules"] == [":app", ":lib", ":other"]


def test_protected_files_need_a_person(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write(repo / "lib/build.gradle.kts", "// changed\n")
    command = ["--repo", str(repo), "verify"]
    assert main(command) == 2
    assert calls(repo) == []

    approve = [*command, "--approve", "lib/build.gradle.kts"]
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    assert main(approve) == 1
    assert "interactive terminal" in capsys.readouterr().out
    assert calls(repo) == []

    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setenv("AEA_TRUST_MODE", "enforced")
    assert main(approve) == 1
    monkeypatch.delenv("AEA_TRUST_MODE")
    assert main(approve) == 0
    assert len(calls(repo)) == 1


def test_mcp_tool_cannot_approve(repo: Path) -> None:
    write(repo / "lib/build.gradle.kts", "// changed\n")
    assert handle_tool_call("aea_verify", {}, repo)["status"] == "approval_required"
    attempt = {"approve": ["lib/build.gradle.kts"], "approvals": ["lib/build.gradle.kts"]}
    assert handle_tool_call("aea_verify", attempt, repo)["status"] == "approval_required"
    assert calls(repo) == []


def test_base_selection(repo: Path) -> None:
    edit(repo)
    commit(repo)
    assert resolve_base(repo)[:2] == ("main", git(repo, "rev-parse", "main"))
    assert resolve_base(repo, "HEAD")[1] == git(repo, "rev-parse", "HEAD")
    with pytest.raises(SnapshotError, match="Unknown base"):
        resolve_base(repo, "nope")
    with pytest.raises(SnapshotError, match="Unknown base"):
        resolve_base(repo, "--all")

    # Without a default branch, a clean tree says nothing about the committed work.
    git(repo, "branch", "-qD", "main")
    result = verify_changes(repo)
    assert result.status == "incomplete"
    assert "--base" in result.notes[0]


def test_unrelated_history_is_an_error_not_a_pass(repo: Path) -> None:
    git(repo, "switch", "-q", "--orphan", "other-root")
    make_project(repo)
    commit(repo)
    with pytest.raises(SnapshotError, match="shallow"):
        verify_changes(repo)


def with_config(repo: Path, text: str) -> None:
    git(repo, "switch", "-q", "main")
    write(repo / ".aea" / "config.toml", text)
    git(repo, "add", "-f", ".aea/config.toml")
    git(repo, "commit", "-qm", "config")
    git(repo, "switch", "-qC", "feature")


def test_config_selects_variants_and_adds_tasks(repo: Path) -> None:
    with_config(repo, '[verify]\nvariants = ["prodDebug"]\nextra_tasks = ["checkLicenses"]\n')
    edit(repo)
    result = verify_changes(repo)
    assert result.status == "passed", result.to_text()
    assert ":app:testProdDebugUnitTest" in planned(result)
    assert ":lib:test" in planned(result)
    assert planned(result)[-1] == "checkLicenses"
    assert not any("Demo" in task for task in planned(result))


def test_a_change_cannot_alter_its_own_config(repo: Path) -> None:
    with_config(repo, '[verify]\nextra_tasks = ["checkLicenses"]\n')
    write(repo / ".aea" / "config.toml", "")
    edit(repo)
    result = verify_changes(repo)
    assert "checkLicenses" in planned(result)
    assert any("config.toml differs" in note for note in result.notes)
    git(repo, "commit", "-qam", "drop the check")
    assert verify_changes(repo).status == "approval_required"


def test_unknown_variant_is_reported(repo: Path) -> None:
    with_config(repo, '[verify]\nvariants = ["stagingDebug"]\n')
    edit(repo)
    result = verify_changes(repo)
    assert result.status == "incomplete"
    assert "stagingDebug" in result.gates[-1].summary


@pytest.mark.parametrize(
    "text",
    [
        "verify = 1",
        "[other]\nx = 1",
        "[verify]\nskip = true",
        '[verify]\nextra_tasks = "a"',
        '[verify]\nextra_tasks = ["--offline"]',
        '[verify]\nextra_tasks = ["-x"]',
        "[verify]\ntimeout_minutes = true",
        "[verify]\ntimeout_minutes = 0",
        "not toml",
    ],
)
def test_invalid_config_is_rejected(text: str) -> None:
    with pytest.raises(ConfigError):
        parse_config(text)


def test_invalid_config_stops_the_check(repo: Path) -> None:
    with_config(repo, "[verify]\nskip = true\n")
    edit(repo)
    result = verify_changes(repo)
    assert result.status == "failed"
    assert calls(repo) == []


def fake_adb(root: Path, monkeypatch: pytest.MonkeyPatch, *devices: str) -> None:
    lines = "".join(f'echo "{d}\tdevice model:X"\n' for d in devices)
    adb = root / ".git" / "bin" / "adb"
    write(adb, f'#!/bin/sh\n[ "$1" = devices ] || exit 0\necho "List of devices"\n{lines}')
    adb.chmod(0o755)
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)
    monkeypatch.setattr("aea.verification.device.resolve_adb_binary", lambda _p=None: str(adb))


def test_device_tests_run_on_the_selected_device(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write(repo / "app/src/androidTest/kotlin/UiTest.kt", "class UiTest\n")
    fake_adb(repo, monkeypatch, "one", "two")
    result = verify_changes(repo, with_device=True)
    assert result.status == "incomplete"
    assert "ANDROID_SERIAL" in result.gates[-1].summary
    assert calls(repo) == []

    monkeypatch.setenv("ANDROID_SERIAL", "two")
    result = verify_changes(repo, with_device=True)
    assert result.status == "passed", result.to_text()
    assert ":app:connectedDemoDebugAndroidTest" in planned(result)
    assert calls(repo)[0].startswith("two|")
    assert not any("connected" in task for task in planned(verify_changes(repo)))


def test_requested_device_tests_without_a_device_are_incomplete(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write(repo / "app/src/androidTest/kotlin/UiTest.kt", "class UiTest\n")
    fake_adb(repo, monkeypatch)
    assert verify_changes(repo, with_device=True).status == "incomplete"


def test_modules_without_device_tests_need_no_device(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_adb(repo, monkeypatch)
    edit(repo)
    result = verify_changes(repo, with_device=True)
    assert result.status == "passed"
    assert "no device tests" in result.gates[-1].summary


def test_nested_project(tmp_path: Path) -> None:
    make_project(tmp_path / "android")
    write(tmp_path / "server" / "main.py", "")
    git(tmp_path, "init", "-qb", "main")
    commit(tmp_path, "init")
    git(tmp_path, "switch", "-qc", "feature")
    write(tmp_path / "android/graph.json", json.dumps(GRAPH))
    source = "src/main/kotlin/A.kt"
    git(tmp_path, "mv", f"android/other/{source}", f"android/lib/{source.replace('A', 'B')}")
    # The fake wrapper logs into its own folder.
    (tmp_path / "android" / ".git").mkdir()
    result = verify_changes(tmp_path / "android")
    assert result.gates[-1].evidence["affected_modules"] == [":app", ":lib", ":other"]


def test_warnings_for_unencrypted_traffic() -> None:
    manifest = "app/src/main/AndroidManifest.xml"
    network = "app/src/main/res/xml/network.xml"
    result = run_security_gate(
        Path("."),
        added_lines={
            manifest: [(1, '<application android:usesCleartextTraffic="true"/>')],
            network: [(1, '<base-config cleartextTrafficPermitted="true"/>')],
            "build.gradle": [(1, 'maven { url "http://repo.example.com" }')],
            "app/build.gradle.kts": [(1, 'url("http://localhost:8080")')],
            "app/src/main/A.kt": [(1, 'val doc = "http://example.com"')],
        },
    )
    assert result.passed
    assert {(f.file, f.rule) for f in result.findings} == {
        (manifest, "security.cleartext_traffic"),
        (network, "security.cleartext_traffic"),
        ("build.gradle", "security.insecure_url"),
    }


def test_extending_a_baseline_needs_approval() -> None:
    path = "app/lint-baseline.xml"
    header = f"--- a/{path}\n+++ b/{path}\n@@ -1 +1 @@\n"
    added = header + '+  <issue id="NewApi"/>'
    assert run_conventions_gate(Path("."), diff_text=added).findings[0].rule == (
        "conventions.baseline_extended"
    )
    assert run_conventions_gate(Path("."), diff_text=added, approvals=[path]).passed
    removed = header + '-  <issue id="NewApi"/>'
    assert run_conventions_gate(Path("."), diff_text=removed).passed
