"""Mock device-path tests for device/emulator instrumented verification (#32)."""

from __future__ import annotations

import subprocess
from pathlib import Path

from aea.verification.device import (
    DeviceTarget,
    discover_devices,
    run_instrumented_verification,
    select_device,
)


def test_select_device_states() -> None:
    assert select_device([])[0] is None
    unauth = [DeviceTarget(serial="emulator-5554", state="unauthorized")]
    dev, reason = select_device(unauth)
    assert dev is None
    assert "not verified" in (reason or "")

    multi = [
        DeviceTarget(serial="emulator-5554", state="device"),
        DeviceTarget(serial="emulator-5556", state="device"),
    ]
    dev_m, reason_m = select_device(multi)
    assert dev_m is None
    assert "explicitly" in (reason_m or "")

    picked, err = select_device(multi, preferred_serial="emulator-5556")
    assert err is None
    assert picked is not None and picked.serial == "emulator-5556"


def test_discover_devices_with_mocked_adb(monkeypatch, tmp_path: Path) -> None:
    fake_adb = tmp_path / "adb"
    fake_adb.write_text("#!/bin/sh\n", encoding="utf-8")

    def fake_run(cmd, **_kwargs):
        if cmd[1] == "devices":
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=(
                    "List of devices attached\n"
                    "emulator-5554\tdevice product:sdk model:Pixel_8\n"
                ),
                stderr="",
            )
        return subprocess.CompletedProcess(cmd, 0, stdout="35\n", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    devs = discover_devices(adb_path=str(fake_adb))
    assert len(devs) == 1
    assert devs[0].serial == "emulator-5554"
    assert devs[0].model == "Pixel_8"
    assert devs[0].api_level == "35"
    assert devs[0].is_emulator is True


def test_run_instrumented_verification_mocked_device_and_scenarios(
    monkeypatch, tmp_path: Path
) -> None:
    gradlew = tmp_path / "gradlew"
    gradlew.write_text(
        """#!/usr/bin/env bash
mkdir -p app/build/outputs/androidTest-results/connected
cat > app/build/outputs/androidTest-results/connected/TEST-Ui.xml <<'EOF'
<testsuite tests="1" failures="0" errors="0" skipped="0"/>
EOF
echo "ANDROID_SERIAL=$ANDROID_SERIAL args=$* token=secret1234567890"
exit 0
""",
        encoding="utf-8",
    )
    gradlew.chmod(0o755)

    monkeypatch.setattr(
        "aea.verification.device.discover_devices",
        lambda **_kw: [
            DeviceTarget(serial="emulator-5554", state="device", api_level="35", is_emulator=True)
        ],
    )
    res = run_instrumented_verification(
        tmp_path,
        task=":app:connectedDebugAndroidTest",
        scenarios=["rotation", "process_recreation"],
        candidate_hash="cand-dev",
    )
    assert res.status == "passed"
    assert res.device is not None and res.device.serial == "emulator-5554"
    assert "secret1234567890" not in res.diagnostics_tail
    assert res.junit is not None and res.junit.status == "executed_passed"
    assert "aea.scenario.rotation=true" in res.diagnostics_tail


def test_run_instrumented_verification_unavailable_returns_not_verified(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("aea.verification.device.discover_devices", lambda **_kw: [])
    res = run_instrumented_verification(tmp_path, candidate_hash="cand-dev")
    assert res.status == "not_verified"
    assert "not verified" in res.reason
