# netcli

A cross-platform, interactive network configuration CLI inspired by Windows `netsh`. Built with Python and `cmd2`, `netcli` provides hierarchical context switching, unambiguous command abbreviations, recursive `Tab`-completion, `--json` output, direct Wi-Fi connection with password, and dynamic plugin loading across **Windows**, **Linux**, and **macOS**.

## Features

- **Dual Execution Modes:** Run one-line commands directly from your terminal (`netcli int ip show`) or drop into an interactive nested shell (`netcli>` → `netcli interface>` → `netcli interface ip>`).
- **`netsh`-Style Abbreviations:** Shorten any unambiguous command prefix (`int ip sh` resolves to `interface ip show`).
- **Direct Wi-Fi Connect (New & Saved Networks):** Connect to a brand-new Wi-Fi network with its password in one command (`netcli wlan connect "MyWiFi" "password123"`)—no pre-existing profile required.
- **Context-Aware `Tab`-Completion:** Press `Tab` at any depth—even on abbreviated commands (`netcli> int ip set <Tab>`)—to auto-complete subcommands and live network adapter names.
- **Cross-Platform OS Backends:** Translates unified commands into native OS calls (`netsh` on Windows, `nmcli` / `ufw` on Linux, `networksetup` / `pfctl` on macOS).
- **JSON Automation Output:** Pass `--json` to `interface show`, `interface ip show`, `firewall show`, or `plugin list`.
- **Extensible Plugin System:** Drop custom Python context modules into `~/.netcli/plugins/` or manage them via `plugin create`, `plugin list`, and `plugin reload`.

---

## Installation

### Windows (Option 1 — Recommended Installer)
1. Download `netcli-windows-x64-setup.exe` from the [Releases](../../releases) page.
2. Run the installer. It installs `netcli.exe` to `%LocalAppData%\Programs\netcli\` and **automatically adds `netcli` to your `PATH`**.
3. Open a new terminal and run `netcli`.

### Windows (Option 2 — Portable `netcli.exe` Self-Install)
If you downloaded the standalone `netcli.exe` directly:
1. Open PowerShell or Command Prompt in the folder containing `netcli.exe` (for example, your `Downloads` folder).
2. Run the built-in installer command:
   ```powershell
   .\netcli.exe install
   ```
   This copies `netcli.exe` to `%LocalAppData%\Programs\netcli\netcli.exe` and adds it to your User `PATH`.
3. Open a **new** terminal window and run `netcli` from anywhere.

To remove it later:
```powershell
netcli uninstall
```

To check for or install updates from GitHub Releases:
```powershell
netcli update --check
netcli update
```

### Linux & macOS

#### Option 1 — Homebrew
```bash
brew install chowder4412/tap/netcli
```

#### Option 2 — Pre-Built Binary
Download `netcli-linux-x64` (Linux) or `netcli-macos-arm64` (macOS) from [Releases](../../releases), then run:
```bash
chmod +x netcli-*
sudo install -m 755 netcli-* /usr/local/bin/netcli
# macOS only, if Gatekeeper blocks the binary:
xattr -d com.apple.quarantine /usr/local/bin/netcli
```
Or install to `~/.local/bin` using the built-in command:
```bash
chmod +x netcli-*
./netcli-* install
```

### Run from Source
```bash
pip install -r requirements.txt
python main.py
```

---

## Usage Examples

> **Note:** Commands that modify IP addresses, DNS servers, or firewall rules require elevated privileges (`Administrator` on Windows, `sudo` on Linux/macOS).

```bash
# List interfaces, IPv4 addresses, or full gateway/DNS/DHCP config
netcli interface show
netcli int ip sh --json
netcli int ip show config "Wi-Fi"

# IPv6 addresses
netcli int ipv6 show --json
netcli int ipv6 set "Wi-Fi" fd00::10/64
netcli int ipv6 auto "Wi-Fi"

# Scan nearby Wi-Fi networks, connect, disconnect, or forget a profile
netcli wlan scan
netcli wlan connect "My Home WiFi" "SecretPassword123"
netcli wlan connect "SavedOfficeWiFi"
netcli wlan disconnect
netcli wlan delete profile "My Home WiFi"

# List saved Wi-Fi profiles
netcli wlan profiles

# Set static IPv4 address, netmask, and optional gateway
netcli int ip set "Wi-Fi" 192.168.1.50 255.255.255.0 192.168.1.1

# Configure DNS resolvers
netcli int dns set "Wi-Fi" 1.1.1.1 8.8.8.8

# Reset adapter IP and DNS back to automatic DHCP
netcli int ip dhcp "Wi-Fi"

# Firewall rules
netcli firewall allow 8080 tcp
netcli firewall delete 8080 tcp
netcli firewall show --json

# Diagnostics, public IP check, privacy DNS presets, doctor, and saved profiles
netcli diag check
netcli diag ports
netcli diag myip
netcli diag ping 1.1.1.1
netcli privacy dns "Wi-Fi" cloudflare
netcli privacy dns "Wi-Fi" quad9
netcli privacy dns "Wi-Fi" dhcp
netcli doctor

# Save & switch network presets (and safe --dry-run / --confirm rollback)
netcli profile save office "Wi-Fi" 192.168.1.50 255.255.255.0 192.168.1.1 1.1.1.1
netcli profile apply office --dry-run
netcli int ip set "Wi-Fi" 192.168.1.50 255.255.255.0 --confirm 30

# Connect to Wi-Fi with inline password OR masked prompt (-p / --passwd)
netcli wlan connect "My Home WiFi" --passwd

# Live traffic stats
netcli interface stats
netcli interface watch "Wi-Fi"

# Static routes, port forwarding, system proxy, and stack reset
netcli route show
netcli route add 10.10.0.0/16 192.168.1.1
netcli portproxy add 0.0.0.0 8080 127.0.0.1 3000
netcli winhttp show
netcli winhttp set 127.0.0.1:8888
netcli reset ip
netcli reset winsock

# Plugin management
netcli plugin create vpntools
netcli plugin list
netcli plugin reload
```

---

## Running Tests & Building Binaries

```bash
pytest -v
pyinstaller --onefile --name netcli --collect-data cmd2 --additional-hooks-dir=hooks --clean main.py
```

## License

ISC License — see [LICENSE](LICENSE).
