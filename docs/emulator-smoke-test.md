# Emulator & Device Instrumented Smoke Test (`AEA-03-04`)

This procedure verifies bounded device/emulator discovery and instrumented execution without modifying external device state or publishing artifacts.

## Prerequisites

1. Android SDK `platform-tools` (`adb`) on `PATH` or at `~/Library/Android/sdk/platform-tools/adb`.
2. Either a running Android Virtual Device (AVD) or an authorized physical device (`adb devices -l` shows `device`, not `unauthorized` or `offline`).

## Smoke Procedure

```bash
# 1. Check device discovery (returns not_verified if none/unauthorized)
python3 -c '
from pathlib import Path
from aea.verification.device import discover_devices, select_device
devs = discover_devices()
print("Discovered:", [d.to_dict() for d in devs])
print("Selected:", select_device(devs))
'

# 2. Run bounded instrumented verification with lifecycle/rotation scenarios
python3 -c '
from pathlib import Path
from aea.verification.device import run_instrumented_verification
res = run_instrumented_verification(
    Path("evals/fixtures/sample-app"),
    task=":app:connectedDebugAndroidTest",
    scenarios=["rotation", "process_recreation"],
)
print(res.to_dict())
'
```
