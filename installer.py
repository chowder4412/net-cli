"""Self-installation helpers so users can add netcli to PATH in one command."""

import os
import shutil
import sys
from pathlib import Path


def get_install_dir() -> Path:
    """Return the per-user installation directory for netcli."""
    if os.name == "nt":
        local_app_data = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return local_app_data / "Programs" / "netcli"
    return Path.home() / ".local" / "bin"


def get_installed_binary_path(install_dir: Path | None = None) -> Path:
    """Return the target binary path inside the install directory."""
    target_dir = install_dir or get_install_dir()
    binary_name = "netcli.exe" if os.name == "nt" else "netcli"
    return target_dir / binary_name


def _add_to_windows_user_path(target_dir: Path) -> bool:
    """Append target_dir to HKCU\\Environment\\Path if not already present."""
    import ctypes
    import winreg

    target_str = str(target_dir)
    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_WRITE
    ) as key:
        try:
            current_path, reg_type = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            current_path, reg_type = "", winreg.REG_EXPAND_SZ

        entries = [p.strip() for p in current_path.split(";") if p.strip()]
        if any(os.path.normcase(p) == os.path.normcase(target_str) for p in entries):
            return False

        new_path = ";".join([*entries, target_str]) if entries else target_str
        winreg.SetValueEx(key, "Path", 0, reg_type, new_path)

    # Notify Explorer / new shells that environment variables changed
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 5000, None)
    return True


def _remove_from_windows_user_path(target_dir: Path) -> bool:
    """Remove target_dir from HKCU\\Environment\\Path if present."""
    import ctypes
    import winreg

    target_str = str(target_dir)
    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_WRITE
    ) as key:
        try:
            current_path, reg_type = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            return False

        entries = [p.strip() for p in current_path.split(";") if p.strip()]
        filtered = [p for p in entries if os.path.normcase(p) != os.path.normcase(target_str)]
        if len(filtered) == len(entries):
            return False

        winreg.SetValueEx(key, "Path", 0, reg_type, ";".join(filtered))

    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 5000, None)
    return True


def install_self(source_binary: Path | None = None, install_dir: Path | None = None) -> tuple[Path, bool]:
    """Install the compiled netcli binary into the user's PATH directory.

    Returns (installed_path, path_updated).
    """
    if source_binary is None:
        if not getattr(sys, "frozen", False):
            raise RuntimeError(
                "Self-install is only supported from the compiled netcli executable (not python main.py)."
            )
        source_binary = Path(sys.executable)

    target_dir = install_dir or get_install_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    target_bin = get_installed_binary_path(target_dir)

    if source_binary.resolve() != target_bin.resolve():
        shutil.copy2(source_binary, target_bin)

    if os.name != "nt":
        target_bin.chmod(0o755)
        return target_bin, False

    path_updated = _add_to_windows_user_path(target_dir)
    return target_bin, path_updated


def uninstall_self(install_dir: Path | None = None) -> tuple[bool, bool]:
    """Remove the installed netcli binary and PATH entry.

    Returns (binary_removed, path_updated).
    """
    target_dir = install_dir or get_install_dir()
    target_bin = get_installed_binary_path(target_dir)

    binary_removed = False
    if target_bin.exists():
        target_bin.unlink()
        binary_removed = True

    path_updated = False
    if os.name == "nt":
        path_updated = _remove_from_windows_user_path(target_dir)

    return binary_removed, path_updated
