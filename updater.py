"""Auto-updater using GitHub Releases API (no external dependencies)."""

import json
import os
import platform
import shutil
import sys
import urllib.error
import urllib.request
from pathlib import Path

APP_VERSION = "1.0.0"
DEFAULT_GITHUB_REPO = os.environ.get("NETCLI_GITHUB_REPO", "chowder4412/net-cli")


def parse_version(version_str: str) -> tuple[int, ...]:
    """Convert 'v1.2.3' or '1.2.3' into a comparable integer tuple."""
    clean = version_str.strip().lstrip("vV")
    parts = []
    for part in clean.split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def get_platform_asset_name(system: str | None = None) -> str:
    """Return the expected GitHub Release asset name for the current OS."""
    target = system or platform.system()
    mapping = {
        "Windows": "netcli-windows-x64.exe",
        "Linux": "netcli-linux-x64",
        "Darwin": "netcli-macos-arm64",
    }
    asset = mapping.get(target)
    if not asset:
        raise RuntimeError(f"Auto-update is not supported on OS: {target}")
    return asset


def fetch_latest_release(repo: str) -> dict:
    """Fetch latest release metadata from GitHub API."""
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"netcli/{APP_VERSION}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"GitHub API error ({exc.code}) for '{repo}': {exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Network error checking updates: {exc.reason}") from exc


def cleanup_old_binary(target_exe: Path | None = None) -> None:
    """Remove leftover .old binary from a previous Windows self-update."""
    if target_exe is None and getattr(sys, "frozen", False):
        target_exe = Path(sys.executable)
    if target_exe is None:
        return
    old_path = target_exe.with_name(f"{target_exe.name}.old")
    if old_path.exists():
        try:
            old_path.unlink()
        except OSError:
            pass


def check_and_update(
    repo: str | None = None,
    check_only: bool = False,
    target_exe: Path | None = None,
) -> str:
    """Check GitHub Releases for a newer version and optionally install it."""
    target_repo = (repo or os.environ.get("NETCLI_GITHUB_REPO") or DEFAULT_GITHUB_REPO).strip()
    release = fetch_latest_release(target_repo)
    latest_tag = str(release.get("tag_name", "")).strip()
    if not latest_tag:
        raise RuntimeError("Latest release on GitHub has no tag_name.")

    if parse_version(latest_tag) <= parse_version(APP_VERSION):
        return f"netcli is already up to date (v{APP_VERSION})."

    if check_only:
        return f"Update available: {latest_tag} (current: v{APP_VERSION}). Run 'netcli update' to install."

    if target_exe is None:
        if not getattr(sys, "frozen", False):
            raise RuntimeError(
                f"Update {latest_tag} available, but self-update only replaces compiled netcli binaries (not python main.py)."
            )
        target_exe = Path(sys.executable)

    asset_name = get_platform_asset_name()
    download_url = None
    for asset in release.get("assets", []):
        if asset.get("name") == asset_name:
            download_url = asset.get("browser_download_url")
            break
    if not download_url:
        raise RuntimeError(f"Release {latest_tag} does not contain asset '{asset_name}'.")

    new_path = target_exe.with_name(f"{target_exe.name}.new")
    old_path = target_exe.with_name(f"{target_exe.name}.old")

    req = urllib.request.Request(download_url, headers={"User-Agent": f"netcli/{APP_VERSION}"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp, open(new_path, "wb") as out_f:
            shutil.copyfileobj(resp, out_f)
    except urllib.error.URLError as exc:
        new_path.unlink(missing_ok=True)
        raise RuntimeError(f"Failed to download {asset_name}: {exc.reason}") from exc

    if os.name != "nt":
        new_path.chmod(0o755)
        os.replace(new_path, target_exe)
    else:
        if old_path.exists():
            old_path.unlink(missing_ok=True)
        if target_exe.exists():
            target_exe.rename(old_path)
        new_path.replace(target_exe)

    return f"Updated netcli from v{APP_VERSION} to {latest_tag} ({target_exe})."
