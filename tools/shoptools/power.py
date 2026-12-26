"""Is the laptop on mains power? On battery Windows runs the processor at about half its base frequency, so a
speed measurement would describe the battery mode (Task 8.0f: dashboards 15-20 s instead of 4-5 s)."""

from __future__ import annotations

import ctypes
import sys

UNPLUGGED = (
    "the laptop is on battery: Windows slows the processor down and the figures would be wrong; plug it in"
)


class _PowerStatus(ctypes.Structure):
    # SYSTEM_POWER_STATUS of winbase.h
    _fields_ = [
        ("ACLineStatus", ctypes.c_ubyte),  # 0 battery, 1 mains, 255 unknown
        ("BatteryFlag", ctypes.c_ubyte),
        ("BatteryLifePercent", ctypes.c_ubyte),
        ("SystemStatusFlag", ctypes.c_ubyte),
        ("BatteryLifeTime", ctypes.c_ulong),
        ("BatteryFullLifeTime", ctypes.c_ulong),
    ]


def on_battery() -> bool:
    """False when it cannot be known (another system, a desktop computer)."""
    if sys.platform != "win32":
        return False
    status = _PowerStatus()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
        return False
    return status.ACLineStatus == 0
