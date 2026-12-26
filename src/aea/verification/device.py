"""Find the adb device or emulator to run instrumented tests on."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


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


def resolve_adb_binary(adb_path: str | None = None) -> str | None:
    """Locate adb on PATH or standard Android SDK locations."""
    if adb_path:
        return adb_path if Path(adb_path).exists() else None
    found = shutil.which("adb")
    if found:
        return found
    home = Path.home()
    sdks = [os.environ.get("ANDROID_HOME"), os.environ.get("ANDROID_SDK_ROOT")]
    for sdk in [*filter(None, sdks), home / "Library/Android/sdk", home / "Android/Sdk"]:
        sdk_adb = Path(sdk) / "platform-tools" / "adb"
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
            f"Multiple online devices found ({serials}); choose one explicitly "
            "with ANDROID_SERIAL.",
        )
    return online[0], None
