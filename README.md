# netcli

A cross-platform, interactive network configuration CLI inspired by Windows `netsh`. Built with Python and `cmd2`, `netcli` provides hierarchical context switching, unambiguous command abbreviations, recursive `Tab`-completion, `--json` output, direct Wi-Fi connection with password, diagnostics, privacy DNS presets, and dynamic plugin loading across **Windows**, **Linux**, and **macOS**.

- **Downloads & Product Page:** [supabros.org/products](https://supabros.org/products) · [GitHub Releases](https://github.com/chowder4412/net-cli/releases)

---

## Features

- **Dual Execution Modes:** Run one-line commands directly from your terminal (`netcli int ip show`) or drop into an interactive nested shell (`netcli>` → `netcli interface>` → `netcli interface ip>`). Press `Ctrl+C` at any prompt (or type `quit`) to exit; type `..` or `up` to return to the parent context.
- **`netsh`-Style Abbreviations:** Shorten any unambiguous command prefix (`int ip sh` resolves to `interface ip show`).
- **Direct Wi-Fi Connect (New & Saved Networks):** Connect to a brand-new Wi-Fi network with its password in one command (`netcli wlan connect "MyWiFi" -p` or `"password"`)—no manual XML profile required.
- **Diagnostics & Live Monitoring:** Built-in `diag check`, `diag ports` (listening ports + owning PID/process), `diag myip`, `interface stats`, and `interface watch`.
- **Saved Profiles & Safe Rollback:** Save presets (`profile save`/`apply`) and auto-revert `int ip set` changes with `--confirm <seconds>` or preview with `--dry-run`.
- **Privacy DNS Presets:** One-command `privacy dns` switching (`cloudflare`, `quad9`, `google`, `adguard`, or `dhcp` to reset).
- **Context-Aware `Tab`-Completion:** Press `Tab` at any depth—even on abbreviated commands (`netcli> int ip set <Tab>`)—to auto-complete subcommands and live adapter names.
- **JSON Automation Output:** Pass `--json` to `show`, `stats`, `list`, `doctor`, `diag check`, `diag ports`, and `diag myip`.
- **Extensible Plugin System:** Drop custom Python context modules into `~/.netcli/plugins/` or manage them via `plugin create`, `plugin list`, and `plugin reload`.

---

## Installation

### Windows

#### Option 1 — Windows Installer (Recommended)
1. Download `netcli-windows-x64-setup.exe` from [supabros.org/products](https://supabros.org/products) or [GitHub Releases](https://github.com/chowder4412/net-cli/releases).
2. Double-click `netcli-windows-x64-setup.exe`.
   > **Windows SmartScreen Note:** Because `netcli` is a new open-source release without a commercial code-signing certificate, Windows Defender SmartScreen may show *"Windows protected your PC"* on some systems. Click **"More info"**, then click **"Run anyway"** to proceed. (You can also verify the file hash against `SHA256SUMS-windows.txt` on the Releases page.)
3. Follow the installer wizard. It installs `netcli.exe` to `%LocalAppData%\Programs\netcli\` and **automatically adds `netcli` to your `PATH`**.
4. Open a **new** PowerShell or Command Prompt window and run:
   ```powershell
   netcli --help
   ```

#### Option 2 — Portable `netcli.exe` Self-Install
1. Download `netcli-windows-x64.exe` (or `netcli.exe`) into any folder (for example, `Downloads`).
2. Open PowerShell in that folder and run:
   ```powershell
   .\netcli-windows-x64.exe install
   ```
   *(If SmartScreen prompts, click **"More info"** → **"Run anyway"**.)*
   This copies `netcli.exe` to `%LocalAppData%\Programs\netcli\netcli.exe` and adds it to your User `PATH`.
3. Open a **new** terminal window and run `netcli` from anywhere.

#### Option 3 — WinGet
*(Pending PR approval on `microsoft/winget-pkgs`)*
```powershell
winget install netcli
```

---

### Linux & macOS

#### Option 1 — Homebrew (macOS & Linux)
```bash
brew install chowder4412/tap/netcli
```

#### Option 2 — Pre-Built Binary
1. Download `netcli-linux-x64` (Linux) or `netcli-macos-arm64` (macOS) from [supabros.org/products](https://supabros.org/products) or [GitHub Releases](https://github.com/chowder4412/net-cli/releases).
2. Make it executable and install to your `PATH`:
   ```bash
   chmod +x netcli-*
   sudo install -m 755 netcli-* /usr/local/bin/netcli
   # macOS only, if Gatekeeper blocks the binary:
   xattr -d com.apple.quarantine /usr/local/bin/netcli
   ```
   Or install per-user to `~/.local/bin` without `sudo`:
   ```bash
   chmod +x netcli-*
   ./netcli-* install
   ```

---

### Updating & Uninstalling
```powershell
# Check for or install the latest GitHub Release
netcli update --check
netcli update

# Remove netcli from your User PATH and install directory
netcli uninstall
```

### Run from Source
```bash
pip install -r requirements.txt
python main.py
```

---

## Usage & Command Reference

> **Note:** Commands that modify IP addresses, DNS servers, routes, or firewall rules require elevated privileges (`Administrator` on Windows, `sudo` on Linux/macOS). Read-only commands (`show`, `stats`, `diag`, `doctor`, `wlan scan`) work without admin privileges.

### Interactive Shell
```text
$ netcli
netcli> interface
netcli interface> show
netcli interface> ip
netcli interface ip> show
netcli interface ip> ..
netcli interface> up
netcli> quit
```

### One-Line Commands
```bash
# Adapters, traffic stats, and live Mbps monitor
netcli interface show
netcli interface stats --json
netcli interface watch "Wi-Fi"

# IPv4 addresses, full config (gateway/DNS/DHCP), static IP, and DHCP reset
netcli int ip sh --json
netcli int ip show config "Wi-Fi"
netcli int ip set "Wi-Fi" 192.168.1.50 255.255.255.0 192.168.1.1 --confirm 30
netcli int ip set "Wi-Fi" 192.168.1.50 255.255.255.0 --dry-run
netcli int ip dhcp "Wi-Fi"

# IPv6 addresses
netcli int ipv6 show --json
netcli int ipv6 set "Wi-Fi" fd00::10/64
netcli int ipv6 auto "Wi-Fi"

# DNS & Privacy DNS presets
netcli int dns set "Wi-Fi" 1.1.1.1 8.8.8.8
netcli privacy dns "Wi-Fi" cloudflare
netcli privacy dns "Wi-Fi" quad9
netcli privacy dns "Wi-Fi" dhcp
netcli privacy ip

# Wi-Fi (scan, connect with password or masked prompt, disconnect, forget)
netcli wlan scan
netcli wlan profiles
netcli wlan connect "My Home WiFi" --passwd
netcli wlan connect "My Home WiFi" "SecretPassword123"
netcli wlan connect "SavedOfficeWiFi"
netcli wlan disconnect
netcli wlan delete profile "My Home WiFi"

# Firewall rules
netcli firewall show --json
netcli firewall allow 8080 tcp
netcli firewall block 23 tcp
netcli firewall delete 8080 tcp

# Diagnostics & pre-flight check
netcli doctor
netcli diag check
netcli diag ports
netcli diag myip
netcli diag ping 1.1.1.1
netcli diag trace 1.1.1.1
netcli diag lookup example.com

# Saved network profiles
netcli profile save office "Wi-Fi" 192.168.1.50 255.255.255.0 192.168.1.1 1.1.1.1
netcli profile list
netcli profile apply office --dry-run
netcli profile delete office

# Static routes, port forwarding, system proxy, and stack reset
netcli route show
netcli route add 10.10.0.0/16 192.168.1.1
netcli route delete 10.10.0.0/16
netcli portproxy show
netcli portproxy add 0.0.0.0 8080 127.0.0.1 3000
netcli portproxy delete 0.0.0.0 8080
netcli winhttp show
netcli winhttp set 127.0.0.1:8888
netcli winhttp reset
netcli reset ip
netcli reset winsock

# Plugins (~/.netcli/plugins/)
netcli plugin create vpntools
netcli plugin list
netcli plugin reload
```

---

## Running Tests & Building Binaries

```bash
python -m pytest -v
pyinstaller --onefile --name netcli --collect-data cmd2 --additional-hooks-dir=hooks --clean main.py
```

## License

ISC License — see [LICENSE](LICENSE).
