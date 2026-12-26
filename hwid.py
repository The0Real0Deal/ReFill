"""
Deterministic Hardware-ID (HWID) Fingerprinting for ReFill (Windows).

Generates a stable, privacy-preserving SHA-256 device identifier bound to the
physical Windows machine by combining:
  1. Windows Registry MachineGuid (HKLM\\SOFTWARE\\Microsoft\\Cryptography)
  2. Motherboard / System UUID (Win32_ComputerSystemProduct.UUID)
  3. Motherboard Serial Number (Win32_BaseBoard.SerialNumber)
  4. CPU ProcessorId (Win32_Processor.ProcessorId)

Because all components come from OS cryptography registry keys and firmware/CPU
identifiers (not AppData, install paths, or network interfaces), reinstalling
ReFill, moving ReFill.exe, or deleting local AppData files does NOT reset the
device identifier or the server-enforced free quota.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import subprocess
import threading
import uuid

_HWID_NAMESPACE = "ReFill::HWID::v1"
_HWID_LOCK = threading.Lock()
_CACHED_HWID: str | None = None
_CACHED_COMPONENTS: dict[str, str] | None = None

# Known generic/placeholder OEM firmware strings to ignore
_PLACEHOLDER_VALUES = frozenset({
    "",
    "NONE",
    "NULL",
    "N/A",
    "NA",
    "UNKNOWN",
    "DEFAULT STRING",
    "TO BE FILLED BY O.E.M.",
    "TO BE FILLED BY OEM",
    "SYSTEM SERIAL NUMBER",
    "SYSTEM PRODUCT NAME",
    "BASE BOARD SERIAL NUMBER",
    "NOT SPECIFIED",
    "NOT APPLICABLE",
    "INVALID",
    "0",
    "00000000-0000-0000-0000-000000000000",
    "FFFFFFFF-FFFF-FFFF-FFFF-FFFFFFFFFFFF",
    "03000200-0400-0500-0006-000700080009",
})


def _clean_hw_value(raw: object) -> str:
    """Normalizes a hardware identifier string and filters OEM placeholder values."""
    if raw is None:
        return ""
    val = " ".join(str(raw).strip().split()).upper()
    if val in _PLACEHOLDER_VALUES:
        return ""
    # Reject strings made exclusively of zeros, Fs, or dashes
    stripped = val.replace("-", "").replace(" ", "")
    if not stripped or set(stripped) <= {"0"} or set(stripped) <= {"F"}:
        return ""
    return val


def _read_registry_value(root, subkey: str, value_name: str) -> str:
    """Safely reads a 64-bit Windows Registry value."""
    if os.name != "nt":
        return ""
    try:
        import winreg

        access = winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0)
        with winreg.OpenKey(root, subkey, 0, access) as key:
            value, _ = winreg.QueryValueEx(key, value_name)
            return str(value).strip() if value is not None else ""
    except Exception:
        return ""


def get_machine_guid() -> str:
    """Reads Windows MachineGuid from HKLM\\SOFTWARE\\Microsoft\\Cryptography."""
    if os.name == "nt":
        try:
            import winreg

            raw = _read_registry_value(
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Cryptography",
                "MachineGuid",
            )
            cleaned = _clean_hw_value(raw)
            if cleaned:
                return cleaned
        except Exception:
            pass
    return ""


def _run_hidden(cmd: list[str], timeout: float = 4.0) -> str:
    """Executes a subprocess silently without flashing a console window on Windows."""
    kwargs: dict = {
        "capture_output": True,
        "text": True,
        "timeout": timeout,
        "encoding": "utf-8",
        "errors": "ignore",
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0
        kwargs["startupinfo"] = si
    try:
        proc = subprocess.run(cmd, **kwargs)
        if proc.returncode == 0:
            return (proc.stdout or "").strip()
    except Exception:
        pass
    return ""


def _query_hardware_via_powershell() -> dict[str, str]:
    """
    Collects Motherboard UUID, BaseBoard Serial, and CPU ProcessorId in a single
    fast PowerShell CIM invocation (works on Windows 10 & Windows 11 24H2+ where WMIC is removed).
    """
    ps_script = (
        "$ErrorActionPreference='SilentlyContinue';"
        "$cs = Get-CimInstance -ClassName Win32_ComputerSystemProduct | Select-Object -First 1 -ExpandProperty UUID;"
        "$bb = Get-CimInstance -ClassName Win32_BaseBoard | Select-Object -First 1 -ExpandProperty SerialNumber;"
        "$cpu = Get-CimInstance -ClassName Win32_Processor | Select-Object -First 1 -ExpandProperty ProcessorId;"
        "@{system_uuid=$cs; baseboard_serial=$bb; cpu_id=$cpu} | ConvertTo-Json -Compress"
    )
    out = _run_hidden(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            ps_script,
        ],
        timeout=6.0,
    )
    if not out:
        return {}
    try:
        # PowerShell output may occasionally contain leading whitespace or BOM
        s_idx = out.find("{")
        e_idx = out.rfind("}")
        if s_idx == -1 or e_idx <= s_idx:
            return {}
        data = json.loads(out[s_idx : e_idx + 1])
        if not isinstance(data, dict):
            return {}
        return {
            "system_uuid": _clean_hw_value(data.get("system_uuid")),
            "baseboard_serial": _clean_hw_value(data.get("baseboard_serial")),
            "cpu_id": _clean_hw_value(data.get("cpu_id")),
        }
    except Exception:
        return {}


def _parse_wmic_value(output: str) -> str:
    """Extracts the first non-empty key=value right-hand side from WMIC /value output."""
    for line in (output or "").splitlines():
        line = line.strip()
        if "=" in line:
            _, val = line.split("=", 1)
            cleaned = _clean_hw_value(val)
            if cleaned:
                return cleaned
    return ""


def _query_hardware_via_wmic() -> dict[str, str]:
    """Fallback hardware query using WMIC for older Windows systems if PowerShell fails."""
    result: dict[str, str] = {}
    queries = (
        ("system_uuid", ["wmic", "csproduct", "get", "UUID", "/value"]),
        ("baseboard_serial", ["wmic", "baseboard", "get", "SerialNumber", "/value"]),
        ("cpu_id", ["wmic", "cpu", "get", "ProcessorId", "/value"]),
    )
    for field, cmd in queries:
        val = _parse_wmic_value(_run_hidden(cmd, timeout=2.5))
        if val:
            result[field] = val
    return result


def _query_hardware_via_registry_fallback() -> dict[str, str]:
    """Zero-subprocess Windows Registry fallback for BIOS/CPU/HardwareConfig identifiers."""
    if os.name != "nt":
        return {}
    try:
        import winreg

        hw_cfg = _clean_hw_value(
            _read_registry_value(
                winreg.HKEY_LOCAL_MACHINE,
                r"SYSTEM\HardwareConfig",
                "LastConfig",
            )
        )
        board_prod = _clean_hw_value(
            _read_registry_value(
                winreg.HKEY_LOCAL_MACHINE,
                r"HARDWARE\DESCRIPTION\System\BIOS",
                "BaseBoardProduct",
            )
        )
        cpu_ident = _clean_hw_value(
            _read_registry_value(
                winreg.HKEY_LOCAL_MACHINE,
                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
                "Identifier",
            )
        )
        return {
            "system_uuid": hw_cfg,
            "baseboard_serial": board_prod,
            "cpu_id": cpu_ident,
        }
    except Exception:
        return {}


def _collect_hardware_components() -> dict[str, str]:
    """Collects deterministic machine-bound hardware components."""
    if os.name == "nt":
        machine_guid = get_machine_guid()
        hw = _query_hardware_via_powershell()

        # If PowerShell returned nothing at all, try WMIC fallback
        if not any(hw.values()):
            hw = _query_hardware_via_wmic()

        # Fill any still-missing fields from Registry hardware keys
        if not all(hw.get(k) for k in ("system_uuid", "baseboard_serial", "cpu_id")):
            reg_fb = _query_hardware_via_registry_fallback()
            for k in ("system_uuid", "baseboard_serial", "cpu_id"):
                if not hw.get(k) and reg_fb.get(k):
                    hw[k] = reg_fb[k]

        components = {
            "machine_guid": machine_guid,
            "system_uuid": hw.get("system_uuid", ""),
            "baseboard_serial": hw.get("baseboard_serial", ""),
            "cpu_id": hw.get("cpu_id", ""),
        }
        if any(components.values()):
            return components

    # Non-Windows / extreme fallback (deterministic per host)
    fallback_id = ""
    for path in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
        try:
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8") as f:
                    fallback_id = _clean_hw_value(f.read())
                if fallback_id:
                    break
        except Exception:
            pass
    if not fallback_id:
        fallback_id = _clean_hw_value(f"{platform.node()}-{uuid.getnode()}")
    return {
        "machine_guid": fallback_id,
        "system_uuid": "",
        "baseboard_serial": "",
        "cpu_id": _clean_hw_value(platform.processor() or platform.machine()),
    }


def get_hardware_id() -> str:
    """
    Returns the deterministic 64-character lowercase SHA-256 Hardware Machine ID.
    Safe to send in HTTP headers (X-Device-ID) and checkout query parameters (?device_id=).
    """
    global _CACHED_HWID, _CACHED_COMPONENTS
    with _HWID_LOCK:
        if _CACHED_HWID is not None:
            return _CACHED_HWID
        if _CACHED_COMPONENTS is None:
            _CACHED_COMPONENTS = _collect_hardware_components()

        canonical = "|".join([
            _HWID_NAMESPACE,
            f"mg={_CACHED_COMPONENTS.get('machine_guid', '')}",
            f"su={_CACHED_COMPONENTS.get('system_uuid', '')}",
            f"bb={_CACHED_COMPONENTS.get('baseboard_serial', '')}",
            f"cpu={_CACHED_COMPONENTS.get('cpu_id', '')}",
        ])
        _CACHED_HWID = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        return _CACHED_HWID


def warmup_hardware_id_async() -> None:
    """Computes and caches the Hardware ID on a daemon thread so the UI never stalls."""
    if _CACHED_HWID is not None:
        return
    threading.Thread(
        target=get_hardware_id,
        name="ReFillHWIDWarmup",
        daemon=True,
    ).start()

