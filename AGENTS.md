# AGENTS.md — Repository Instructions for AI Coding Agents

## Project Overview
`netcli` is a cross-platform `netsh`-style network CLI (`Windows`, `Linux`, `macOS`) built with `cmd2`, `psutil`, and `rich`.

- `main.py` — Nested `cmd2` shells (`RootNetShell`, `@register_context`), abbreviations, recursive `Tab`-completion, `--json` & `rich` table output, `--help` / `--version` CLI entry.
- `backends.py` — OS adapters (`WindowsBackend`, `LinuxBackend`, `MacOSBackend`) behind `BaseNetworkBackend` (`shell=False`, strict IP/mask/port validation, `--dry-run` support).
- `plugins.py` — Dynamic plugin loader/scaffolder for `~/.netcli/plugins/` (`NETCLI_PLUGIN_DIR`).
- `profiles.py` — Saved network presets in `~/.netcli/profiles/` (`NETCLI_PROFILE_DIR`).
- `installer.py` — Self-install/uninstall into per-user `PATH`.
- `updater.py` — GitHub Releases auto-updater (`APP_VERSION`, `DEFAULT_GITHUB_REPO = "chowder4412/net-cli"`).
- `hooks/hook-main.py` — PyInstaller hook bundling all local modules + Python stdlib for external plugins.
- `installer/netcli.iss` — Inno Setup script for `netcli-windows-x64-setup.exe`.

## Required Workflow After Any Code Change

1. **Run the full test suite:**
   ```bash
   python -m pytest -v
   ```
   All tests in `tests/test_backends.py` mock OS calls (`subprocess.run`) and must pass before building or committing.

2. **If you add a new top-level `.py` module:**
   Add its module name to `hiddenimports` in `hooks/hook-main.py` so PyInstaller bundles it.

3. **Build / bundle the standalone executable locally:**
   ```bash
   pyinstaller --onefile --name netcli --collect-data cmd2 --additional-hooks-dir=hooks --clean main.py
   ```
   Always keep `--collect-data cmd2` and `--additional-hooks-dir=hooks`. Smoke-test the built binary:
   - Windows: `.\dist\netcli.exe --help` and `.\dist\netcli.exe doctor --json`
   - Linux/macOS: `./dist/netcli --help` and `./dist/netcli doctor --json`

4. **Windows Installer (optional, requires Inno Setup `iscc`):**
   ```powershell
   iscc installer\netcli.iss
   ```

5. **Releasing a new version via GitHub Actions (`.github/workflows/build.yml`):**
   - Bump `APP_VERSION` in `updater.py` (e.g., `"1.1.0"`).
   - Bump `AppVersion` in `installer/netcli.iss` to match.
   - Commit, push `main`, then tag and push `v1.1.0` (`git tag v1.1.0 && git push origin v1.1.0`).
   - CI automatically runs `pytest -v`, builds binaries for Windows (portable + Inno Setup installer), Linux, and macOS, and publishes them to GitHub Releases.
