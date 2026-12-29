"""Saved network profile presets (~/.netcli/profiles/<name>.json)."""

import json
import os
import re
from pathlib import Path

DEFAULT_PROFILE_DIR = Path.home() / ".netcli" / "profiles"


def get_profile_dir(profile_dir: Path | None = None) -> Path:
    return Path(os.environ.get("NETCLI_PROFILE_DIR", profile_dir or DEFAULT_PROFILE_DIR))


def _validate_profile_name(name: str) -> str:
    clean = name.strip().lower()
    if not re.fullmatch(r"[a-z0-9_-]+", clean):
        raise ValueError("Profile name must use only letters, numbers, underscores, or hyphens.")
    return clean


def save_profile(
    name: str,
    interface: str,
    ip: str,
    netmask: str,
    gateway: str | None = None,
    dns: list[str] | None = None,
    profile_dir: Path | None = None,
) -> Path:
    clean = _validate_profile_name(name)
    target_dir = get_profile_dir(profile_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    file_path = target_dir / f"{clean}.json"
    payload = {
        "name": clean,
        "interface": interface,
        "ip": ip,
        "netmask": netmask,
        "gateway": gateway,
        "dns": dns or [],
    }
    file_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return file_path


def load_profile(name: str, profile_dir: Path | None = None) -> dict:
    clean = _validate_profile_name(name)
    file_path = get_profile_dir(profile_dir) / f"{clean}.json"
    if not file_path.exists():
        raise FileNotFoundError(f"Profile '{clean}' not found.")
    return json.loads(file_path.read_text(encoding="utf-8"))


def list_profiles(profile_dir: Path | None = None) -> list[dict]:
    target_dir = get_profile_dir(profile_dir)
    if not target_dir.exists():
        return []
    profiles: list[dict] = []
    for file_path in sorted(target_dir.glob("*.json")):
        try:
            profiles.append(json.loads(file_path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            continue
    return profiles


def delete_profile(name: str, profile_dir: Path | None = None) -> Path:
    clean = _validate_profile_name(name)
    file_path = get_profile_dir(profile_dir) / f"{clean}.json"
    if not file_path.exists():
        raise FileNotFoundError(f"Profile '{clean}' not found.")
    file_path.unlink()
    return file_path
