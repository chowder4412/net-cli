"""Dynamic plugin loader, listing, and scaffolding for ~/.netcli/plugins/."""

import importlib.util
import os
import re
import sys
from pathlib import Path

DEFAULT_PLUGIN_DIR = Path.home() / ".netcli" / "plugins"

PLUGIN_TEMPLATE = '''from main import BaseContextShell, RootNetShell, register_context


@register_context(RootNetShell, "{name}")
class {class_name}Shell(BaseContextShell):
    """Custom commands for {name}."""

    def do_hello(self, _):
        """Sample command."""
        self.poutput("Hello from the {name} plugin!")
'''


def get_plugin_dir(plugin_dir: Path | None = None) -> Path:
    return Path(os.environ.get("NETCLI_PLUGIN_DIR", plugin_dir or DEFAULT_PLUGIN_DIR))


def load_plugins(plugin_dir: Path | None = None) -> list[str]:
    """Discover, load, or reload all .py plugins in the plugin directory."""
    target_dir = get_plugin_dir(plugin_dir)
    if not target_dir.exists() or not target_dir.is_dir():
        return []

    loaded: list[str] = []
    for file_path in sorted(target_dir.glob("*.py")):
        if file_path.name.startswith("_"):
            continue

        module_name = f"netcli_plugin_{file_path.stem}"
        try:
            sys.modules.pop(module_name, None)
            spec = importlib.util.spec_from_file_location(module_name, file_path)
            if spec and spec.loader:
                module = importlib.util.module_from_spec(spec)
                sys.modules[module_name] = module
                spec.loader.exec_module(module)
                loaded.append(file_path.stem)
        except Exception as exc:
            print(f"[Warning] Failed to load plugin '{file_path.name}': {exc}", file=sys.stderr)

    return loaded


def list_plugins(plugin_dir: Path | None = None) -> list[tuple[str, Path, bool]]:
    """Return (plugin_name, file_path, is_loaded) for all plugins on disk."""
    target_dir = get_plugin_dir(plugin_dir)
    if not target_dir.exists():
        return []

    results: list[tuple[str, Path, bool]] = []
    for file_path in sorted(target_dir.glob("*.py")):
        if file_path.name.startswith("_"):
            continue
        is_loaded = f"netcli_plugin_{file_path.stem}" in sys.modules
        results.append((file_path.stem, file_path, is_loaded))
    return results


def create_plugin(name: str, plugin_dir: Path | None = None) -> Path:
    """Scaffold a starter plugin file in ~/.netcli/plugins/<name>.py."""
    clean_name = name.strip().lower()
    if not re.fullmatch(r"[a-z][a-z0-9_]*", clean_name):
        raise ValueError(
            "Plugin name must start with a letter and use only lowercase letters, numbers, or underscores."
        )

    target_dir = get_plugin_dir(plugin_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    file_path = target_dir / f"{clean_name}.py"

    if file_path.exists():
        raise FileExistsError(f"Plugin already exists: {file_path}")

    class_name = "".join(part.capitalize() for part in clean_name.split("_"))
    file_path.write_text(
        PLUGIN_TEMPLATE.format(name=clean_name, class_name=class_name),
        encoding="utf-8",
    )
    return file_path
