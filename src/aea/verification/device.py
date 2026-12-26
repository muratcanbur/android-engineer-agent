"""Bounded, explicit Android device/emulator discovery and instrumented verification."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from aea.verification.evidence import JUnitSummary, parse_junit_reports, redact_secrets

_SUPPORTED_SCENARIOS = {
    "rotation": "aea.scenario.rotation",
    "process_recreation": "aea.scenario.process_recreation",
    "configuration_change": "aea.scenario.configuration_change",
}


@dataclass(frozen=True)
class DeviceTarget:
    """Discovered adb device or emulator target."""

    serial: str
    state: str  # "device" | "unauthorized" | "offline"
    model: str | None = None
    api_level: str | None = None
    is_emulator: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class InstrumentedVerificationResult:
    """Structured result for device/emulator instrumented verification."""

    status: str  # "passed" | "failed" | "not_verified" | "timed_out"
    task: str
    candidate_hash: str
    device: DeviceTarget | None = None
    scenarios: list[str] = field(default_factory=list)
    exit_code: int | None = None
    duration_seconds: float = 0.0
    junit: JUnitSummary | None = None
    diagnostics_tail: str = ""
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["device"] = self.device.to_dict() if self.device else None
        data["junit"] = self.junit.to_dict() if self.junit else None
        return data


def resolve_adb_binary(adb_path: str | None = None) -> str | None:
    """Locate adb on PATH or standard Android SDK locations."""
    if adb_path:
        return adb_path if Path(adb_path).exists() else None
    found = shutil.which("adb")
    if found:
        return found
    sdk_adb = Path.home() / "Library" / "Android" / "sdk" / "platform-tools" / "adb"
    if sdk_adb.exists():
        return str(sdk_adb)
    return None


def _query_api_level(adb: str, serial: str) -> str | None:
    res = subprocess.run(
        [adb, "-s", serial, "shell", "getprop", "ro.build.version.sdk"],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    if res.returncode == 0:
        val = res.stdout.strip()
        return val if val.isdigit() else None
    return None


def discover_devices(adb_path: str | None = None) -> list[DeviceTarget]:
    """Discover connected adb devices and emulators with state and metadata."""
    adb = resolve_adb_binary(adb_path)
    if not adb:
        return []
    try:
        res = subprocess.run(
            [adb, "devices", "-l"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []

    if res.returncode != 0:
        return []

    devices: list[DeviceTarget] = []
    for raw in res.stdout.splitlines()[1:]:
        line = raw.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        serial, state = parts[0], parts[1]
        model_match = re.search(r"model:([^\s]+)", line)
        model = model_match.group(1) if model_match else None
        is_emu = serial.startswith("emulator-")
        api_level = _query_api_level(adb, serial) if state == "device" else None
        devices.append(
            DeviceTarget(
                serial=serial,
                state=state,
                model=model,
                api_level=api_level,
                is_emulator=is_emu,
            )
        )
    return devices


def select_device(
    devices: list[DeviceTarget],
    preferred_serial: str | None = None,
) -> tuple[DeviceTarget | None, str | None]:
    """Explicitly select an online device target or return a not_verified reason."""
    if not devices:
        return None, "No adb device or emulator detected (not verified)."

    if preferred_serial:
        for dev in devices:
            if dev.serial == preferred_serial:
                if dev.state != "device":
                    return (
                        None,
                        f"Requested device '{preferred_serial}' is '{dev.state}' (not verified).",
                    )
                return dev, None
        return None, f"Requested device '{preferred_serial}' not found (not verified)."

    online = [d for d in devices if d.state == "device"]
    if not online:
        states = ", ".join(f"{d.serial}={d.state}" for d in devices)
        return None, f"No authorized online device available ({states}) (not verified)."
    if len(online) > 1:
        serials = ", ".join(d.serial for d in online)
        return (
            None,
            f"Multiple online devices found ({serials}); specify target_serial explicitly.",
        )
    return online[0], None


def run_instrumented_verification(
    project_root: Path,
    task: str = "connectedDebugAndroidTest",
    target_serial: str | None = None,
    scenarios: list[str] | None = None,
    candidate_hash: str = "",
    timeout_seconds: int = 900,
    adb_path: str | None = None,
) -> InstrumentedVerificationResult:
    """Run bounded instrumented tests on an explicitly selected device/emulator."""
    root = project_root.resolve()
    devices = discover_devices(adb_path=adb_path)
    device, reason = select_device(devices, preferred_serial=target_serial)
    requested_scenarios = sorted(set(scenarios or []))

    if device is None:
        return InstrumentedVerificationResult(
            status="not_verified",
            task=task,
            candidate_hash=candidate_hash,
            scenarios=requested_scenarios,
            reason=reason or "Device unavailable (not verified).",
        )

    gradlew = root / "gradlew"
    if not gradlew.exists():
        return InstrumentedVerificationResult(
            status="not_verified",
            task=task,
            candidate_hash=candidate_hash,
            device=device,
            scenarios=requested_scenarios,
            reason="Missing ./gradlew wrapper; cannot run instrumented verification.",
        )

    cmd = [str(gradlew), task, "--no-daemon"]
    for sc in requested_scenarios:
        arg_key = _SUPPORTED_SCENARIOS.get(sc)
        if not arg_key:
            return InstrumentedVerificationResult(
                status="not_verified",
                task=task,
                candidate_hash=candidate_hash,
                device=device,
                scenarios=requested_scenarios,
                reason=f"Unsupported lifecycle/device scenario: '{sc}'.",
            )
        cmd.append(f"-Pandroid.testInstrumentationRunnerArguments.{arg_key}=true")

    env = dict(os.environ)
    env["ANDROID_SERIAL"] = device.serial

    start = time.time()
    min_mtime = start - 0.05
    try:
        res = subprocess.run(
            cmd,
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return InstrumentedVerificationResult(
            status="timed_out",
            task=task,
            candidate_hash=candidate_hash,
            device=device,
            scenarios=requested_scenarios,
            duration_seconds=round(time.time() - start, 3),
            reason=f"Instrumented task {task} timed out after {timeout_seconds}s.",
        )

    duration = round(time.time() - start, 3)
    tail = redact_secrets("\n".join((res.stdout + "\n" + res.stderr).splitlines()[-40:]))
    junit = parse_junit_reports(
        root,
        ["app/build/outputs/androidTest-results/connected", "build/outputs/androidTest-results"],
        min_mtime=min_mtime,
    )

    passed = res.returncode == 0 and junit.status not in ("executed_failed", "malformed", "stale")
    return InstrumentedVerificationResult(
        status="passed" if passed else "failed",
        task=task,
        candidate_hash=candidate_hash,
        device=device,
        scenarios=requested_scenarios,
        exit_code=res.returncode,
        duration_seconds=duration,
        junit=junit,
        diagnostics_tail=tail,
        reason=(
            "Instrumented verification passed." if passed else "Instrumented verification failed."
        ),
    )
