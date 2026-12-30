import json
import subprocess
from unittest.mock import MagicMock, patch
import pytest

from backends import (
    LinuxBackend,
    MacOSBackend,
    NetworkCommandError,
    WindowsBackend,
    get_backend,
)
from main import RootNetShell, run_cli
from installer import install_self, uninstall_self
from plugins import create_plugin, list_plugins, load_plugins
from updater import check_and_update, get_platform_asset_name, parse_version


# --- Backend Factory & Helpers ---
@patch("platform.system", return_value="Windows")
def test_get_backend_windows(_):
    assert isinstance(get_backend(), WindowsBackend)


@patch("platform.system", return_value="Linux")
def test_get_backend_linux(_):
    assert isinstance(get_backend(), LinuxBackend)


@patch("platform.system", return_value="Darwin")
def test_get_backend_macos(_):
    assert isinstance(get_backend(), MacOSBackend)


def test_mask_to_cidr():
    assert LinuxBackend.mask_to_cidr("255.255.255.0") == 24
    assert LinuxBackend.mask_to_cidr("255.255.0.0") == 16
    assert LinuxBackend.mask_to_cidr("24") == 24


# --- Privilege Enforcement ---
@patch.object(WindowsBackend, "is_admin", return_value=False)
def test_require_admin_blocks_unprivileged_user(_):
    backend = WindowsBackend()
    with pytest.raises(NetworkCommandError, match="Permission denied"):
        backend.set_static_ip("Wi-Fi", "192.168.1.50", "255.255.255.0")


# --- Static IP & DNS Tests ---
@patch("subprocess.run")
@patch.object(WindowsBackend, "is_admin", return_value=True)
def test_windows_set_static_ip(_, mock_run):
    mock_run.return_value = MagicMock(stdout="Ok.", stderr="", returncode=0)
    backend = WindowsBackend()
    result = backend.set_static_ip("Ethernet", "10.0.0.15", "255.255.255.0", "10.0.0.1")

    mock_run.assert_called_once_with(
        ["netsh", "interface", "ipv4", "set", "address", "name=Ethernet", "static", "10.0.0.15", "255.255.255.0", "10.0.0.1"],
        capture_output=True, text=True, check=True,
    )
    assert "10.0.0.15/255.255.255.0" in result


@patch("subprocess.run")
@patch.object(WindowsBackend, "is_admin", return_value=True)
def test_windows_set_multiple_dns(_, mock_run):
    mock_run.return_value = MagicMock(stdout="", stderr="", returncode=0)
    backend = WindowsBackend()
    backend.set_dns("Wi-Fi", ["1.1.1.1", "8.8.8.8"])

    assert mock_run.call_count == 2
    assert mock_run.call_args_list[0][0][0] == ["netsh", "interface", "ipv4", "set", "dns", "name=Wi-Fi", "static", "1.1.1.1"]
    assert mock_run.call_args_list[1][0][0] == ["netsh", "interface", "ipv4", "add", "dns", "name=Wi-Fi", "8.8.8.8", "index=2"]


@patch("subprocess.run")
@patch.object(LinuxBackend, "is_admin", return_value=True)
def test_linux_set_static_ip(_, mock_run):
    mock_run.side_effect = [
        MagicMock(stdout="Wired connection 1:eth0\n", stderr="", returncode=0),
        MagicMock(stdout="", stderr="", returncode=0),
        MagicMock(stdout="", stderr="", returncode=0),
    ]
    backend = LinuxBackend()
    result = backend.set_static_ip("eth0", "192.168.1.99", "255.255.255.0", "192.168.1.1")

    assert mock_run.call_args_list[1][0][0] == [
        "nmcli", "connection", "modify", "Wired connection 1",
        "ipv4.addresses", "192.168.1.99/24", "ipv4.method", "manual",
        "ipv4.gateway", "192.168.1.1",
    ]
    assert "192.168.1.99/24" in result


@patch("subprocess.run")
@patch.object(MacOSBackend, "is_admin", return_value=True)
def test_macos_set_dns(_, mock_run):
    mock_run.return_value = MagicMock(stdout="", stderr="", returncode=0)
    backend = MacOSBackend()
    backend.set_dns("Wi-Fi", ["9.9.9.9", "1.1.1.1"])

    mock_run.assert_called_once_with(
        ["networksetup", "-setdnsservers", "Wi-Fi", "9.9.9.9", "1.1.1.1"],
        capture_output=True, text=True, check=True,
    )


# --- DHCP Reset Tests ---
@patch("subprocess.run")
@patch.object(WindowsBackend, "is_admin", return_value=True)
def test_windows_enable_dhcp(_, mock_run):
    mock_run.return_value = MagicMock(stdout="Ok.", stderr="", returncode=0)
    backend = WindowsBackend()
    result = backend.enable_dhcp("Ethernet")

    assert mock_run.call_count == 2
    assert mock_run.call_args_list[0][0][0] == ["netsh", "interface", "ipv4", "set", "address", "name=Ethernet", "dhcp"]
    assert mock_run.call_args_list[1][0][0] == ["netsh", "interface", "ipv4", "set", "dns", "name=Ethernet", "dhcp"]
    assert "Enabled DHCP" in result


@patch("subprocess.run")
@patch.object(LinuxBackend, "is_admin", return_value=True)
def test_linux_enable_dhcp(_, mock_run):
    mock_run.side_effect = [
        MagicMock(stdout="Wired connection 1:eth0\n", stderr="", returncode=0),
        MagicMock(stdout="", stderr="", returncode=0),
        MagicMock(stdout="", stderr="", returncode=0),
    ]
    backend = LinuxBackend()
    result = backend.enable_dhcp("eth0")

    assert mock_run.call_args_list[1][0][0] == [
        "nmcli", "connection", "modify", "Wired connection 1",
        "ipv4.method", "auto", "ipv4.addresses", "", "ipv4.gateway", "", "ipv4.dns", "",
    ]
    assert "eth0" in result


@patch("subprocess.run")
@patch.object(MacOSBackend, "is_admin", return_value=True)
def test_macos_enable_dhcp(_, mock_run):
    mock_run.return_value = MagicMock(stdout="", stderr="", returncode=0)
    backend = MacOSBackend()
    result = backend.enable_dhcp("Wi-Fi")

    assert mock_run.call_count == 2
    assert mock_run.call_args_list[0][0][0] == ["networksetup", "-setdhcp", "Wi-Fi"]
    assert mock_run.call_args_list[1][0][0] == ["networksetup", "-setdnsservers", "Wi-Fi", "empty"]
    assert "Wi-Fi" in result


# --- Firewall Context Tests ---
@patch("subprocess.run")
@patch.object(WindowsBackend, "is_admin", return_value=True)
def test_windows_firewall_allow(_, mock_run):
    mock_run.return_value = MagicMock(stdout="Ok.", stderr="", returncode=0)
    backend = WindowsBackend()
    result = backend.allow_port(443, "tcp")

    mock_run.assert_called_once_with(
        [
            "netsh", "advfirewall", "firewall", "add", "rule",
            "name=netcli-allow-tcp-443", "dir=in", "action=allow",
            "protocol=TCP", "localport=443",
        ],
        capture_output=True, text=True, check=True,
    )
    assert "443" in result


@patch("subprocess.run")
@patch.object(LinuxBackend, "is_admin", return_value=True)
def test_linux_firewall_block(_, mock_run):
    mock_run.return_value = MagicMock(stdout="Rule added", stderr="", returncode=0)
    backend = LinuxBackend()
    result = backend.block_port(23, "tcp")

    mock_run.assert_called_once_with(
        ["ufw", "deny", "23/tcp"], capture_output=True, text=True, check=True,
    )
    assert "23/tcp" in result


@patch("subprocess.run")
@patch.object(MacOSBackend, "is_admin", return_value=True)
def test_macos_firewall_allow(_, mock_run):
    mock_run.return_value = MagicMock(stdout="", stderr="", returncode=0)
    backend = MacOSBackend()
    result = backend.allow_port(8080, "tcp")

    mock_run.assert_called_once_with(
        ["pfctl", "-a", "netcli/tcp_8080", "-f", "-"],
        input="pass in proto tcp from any to any port 8080\n",
        text=True, capture_output=True, check=True,
    )
    assert "8080" in result


# --- Error Wrapping ---
@patch("subprocess.run", side_effect=subprocess.CalledProcessError(1, "netsh", stderr="Element not found."))
@patch.object(WindowsBackend, "is_admin", return_value=True)
def test_subprocess_error_raises_network_command_error(_, __):
    backend = WindowsBackend()
    with pytest.raises(NetworkCommandError, match="Element not found"):
        backend.set_static_ip("InvalidAdapter", "192.168.1.2", "255.255.255.0")


# --- Plugin System & CLI Integration Tests ---
def test_create_and_list_plugins(tmp_path):
    created = create_plugin("vpn_tools", plugin_dir=tmp_path)
    assert created == tmp_path / "vpn_tools.py"
    assert list_plugins(plugin_dir=tmp_path) == [("vpn_tools", created, False)]

    load_plugins(plugin_dir=tmp_path)
    assert list_plugins(plugin_dir=tmp_path) == [("vpn_tools", created, True)]


def test_create_plugin_validation_and_duplicate_guard(tmp_path):
    with pytest.raises(ValueError, match="must start with a letter"):
        create_plugin("123-invalid!", plugin_dir=tmp_path)

    create_plugin("dns_helper", plugin_dir=tmp_path)
    with pytest.raises(FileExistsError, match="already exists"):
        create_plugin("dns_helper", plugin_dir=tmp_path)


@patch("main.get_backend")
def test_plugin_shell_cli_commands(mock_get_backend, tmp_path, monkeypatch, capsys):
    mock_get_backend.return_value = MagicMock()
    monkeypatch.setenv("NETCLI_PLUGIN_DIR", str(tmp_path))

    shell = RootNetShell()
    shell.onecmd_plus_hooks("pl cr net_diag")
    assert "Created and loaded plugin" in capsys.readouterr().out

    shell.onecmd_plus_hooks("net_diag hello")
    assert "Hello from the net_diag plugin!" in capsys.readouterr().out

    shell.onecmd_plus_hooks("pl li")
    out_list = capsys.readouterr().out
    assert "net_diag" in out_list and "[LOADED]" in out_list

    plugin_file = tmp_path / "net_diag.py"
    plugin_file.write_text(
        plugin_file.read_text(encoding="utf-8").replace("Hello from the net_diag plugin!", "Reloaded net_diag v2!"),
        encoding="utf-8",
    )
    shell.onecmd_plus_hooks("pl re")
    assert "Reloaded 1 plugin(s): net_diag" in capsys.readouterr().out

    shell.onecmd_plus_hooks("net_diag hello")
    assert "Reloaded net_diag v2!" in capsys.readouterr().out


@patch("main.get_backend")
def test_json_output_formatting(mock_get_backend, tmp_path, monkeypatch, capsys):
    fake_backend = MagicMock()
    fake_backend.get_ip_addresses.return_value = {"eth0": ["192.168.1.10/255.255.255.0"]}
    mock_get_backend.return_value = fake_backend
    monkeypatch.setenv("NETCLI_PLUGIN_DIR", str(tmp_path))

    shell = RootNetShell()
    shell.onecmd_plus_hooks("int ip sh --json")
    assert json.loads(capsys.readouterr().out) == {"eth0": ["192.168.1.10/255.255.255.0"]}

    shell.onecmd_plus_hooks("plugin list --json")
    assert json.loads(capsys.readouterr().out) == []


def test_install_and_uninstall_self(tmp_path):
    fake_src = tmp_path / "downloads" / "netcli.exe"
    fake_src.parent.mkdir(parents=True)
    fake_src.write_bytes(b"MZ-fake-exe")
    install_dir = tmp_path / "installed"

    with patch("installer._add_to_windows_user_path", return_value=True) as mock_add:
        target_bin, updated = install_self(source_binary=fake_src, install_dir=install_dir)
        assert target_bin.exists()
        assert target_bin.read_bytes() == b"MZ-fake-exe"
        if hasattr(mock_add, "assert_called_once"):
            assert updated in (True, False)

    with patch("installer._remove_from_windows_user_path", return_value=True):
        removed, _ = uninstall_self(install_dir=install_dir)
        assert removed is True
        assert not target_bin.exists()


# --- Direct Wi-Fi Connect Tests ---
@patch("subprocess.run")
def test_windows_connect_wifi_with_password(mock_run):
    mock_run.return_value = MagicMock(stdout="Profile added.", stderr="", returncode=0)
    backend = WindowsBackend()

    result = backend.connect_wifi("OfficeWiFi", "Secret123")

    assert mock_run.call_count == 2
    add_cmd = mock_run.call_args_list[0][0][0]
    assert add_cmd[:4] == ["netsh", "wlan", "add", "profile"]
    assert add_cmd[4].startswith("filename=")
    assert mock_run.call_args_list[1][0][0] == [
        "netsh", "wlan", "connect", "name=OfficeWiFi", "ssid=OfficeWiFi"
    ]
    assert "OfficeWiFi" in result


@patch("subprocess.run")
def test_windows_connect_wifi_saved_profile(mock_run):
    mock_run.return_value = MagicMock(stdout="Connection request completed.", stderr="", returncode=0)
    backend = WindowsBackend()

    result = backend.connect_wifi("SavedWiFi")

    mock_run.assert_called_once_with(
        ["netsh", "wlan", "connect", "name=SavedWiFi"],
        capture_output=True, text=True, check=True,
    )
    assert "SavedWiFi" in result


@patch("subprocess.run")
def test_linux_connect_wifi_with_password(mock_run):
    mock_run.return_value = MagicMock(stdout="Device 'wlan0' successfully activated.", stderr="", returncode=0)
    backend = LinuxBackend()

    backend.connect_wifi("OfficeWiFi", "Secret123")

    mock_run.assert_called_once_with(
        ["nmcli", "device", "wifi", "connect", "OfficeWiFi", "password", "Secret123"],
        capture_output=True, text=True, check=True,
    )


@patch("subprocess.run")
@patch.object(MacOSBackend, "is_admin", return_value=True)
def test_macos_connect_wifi_with_password(_, mock_run):
    mock_run.side_effect = [
        MagicMock(stdout="Hardware Port: Wi-Fi\nDevice: en1\n", stderr="", returncode=0),
        MagicMock(stdout="", stderr="", returncode=0),
    ]
    backend = MacOSBackend()

    backend.connect_wifi("OfficeWiFi", "Secret123")

    assert mock_run.call_args_list[1][0][0] == [
        "networksetup", "-setairportnetwork", "en1", "OfficeWiFi", "Secret123"
    ]


@patch("main.get_backend")
def test_shell_wlan_connect_routing(mock_get_backend, capsys):
    fake_backend = MagicMock()
    fake_backend.connect_wifi.return_value = "Connected to Wi-Fi 'Home WiFi'."
    mock_get_backend.return_value = fake_backend

    shell = RootNetShell()
    shell.onecmd_plus_hooks('wl co "Home WiFi" "my pass"')

    fake_backend.connect_wifi.assert_called_once_with("Home WiFi", "my pass")
    assert "Home WiFi" in capsys.readouterr().out


def test_top_level_help_flags(capsys):
    for flag in ("-h", "--help"):
        assert run_cli([flag]) == 0
        out = capsys.readouterr().out
        assert "netcli - Cross-platform netsh-style network CLI" in out
        assert "wlan connect <ssid> [password]" in out


@patch("main.get_backend")
def test_quoted_interface_names_and_nonzero_exit_code(mock_get_backend):
    fake_backend = MagicMock()
    fake_backend.set_static_ip.return_value = "Configured Local Area Connection -> 10.0.0.2/255.255.255.0"
    fake_backend.set_dns.return_value = "Set DNS on Wi-Fi 2 -> 1.1.1.1"
    mock_get_backend.return_value = fake_backend

    assert run_cli(["int", "ip", "set", "Local Area Connection", "10.0.0.2", "255.255.255.0"]) == 0
    fake_backend.set_static_ip.assert_called_once_with("Local Area Connection", "10.0.0.2", "255.255.255.0", None)

    assert run_cli(["int", "dns", "set", "Wi-Fi 2", "1.1.1.1"]) == 0
    fake_backend.set_dns.assert_called_once_with("Wi-Fi 2", ["1.1.1.1"])

    # Invalid argument count must return non-zero exit code
    assert run_cli(["route", "delete"]) == 1


@patch.object(WindowsBackend, "is_admin", return_value=True)
def test_ipv4_and_netmask_validation(_):
    backend = WindowsBackend()
    with pytest.raises(NetworkCommandError, match="Invalid IPv4 address"):
        backend.set_static_ip("Wi-Fi", "999.1.1.1", "255.255.255.0")
    with pytest.raises(NetworkCommandError, match="Invalid subnet mask"):
        backend.set_static_ip("Wi-Fi", "192.168.1.10", "not-a-mask")
    with pytest.raises(NetworkCommandError, match="Invalid DNS server"):
        backend.set_dns("Wi-Fi", ["bad-dns"])


@patch("subprocess.run", side_effect=subprocess.CalledProcessError(1, "pfctl", stderr="pfctl failed"))
@patch.object(MacOSBackend, "is_admin", return_value=True)
def test_macos_firewall_wraps_errors(_, __):
    backend = MacOSBackend()
    with pytest.raises(NetworkCommandError, match="pfctl failed"):
        backend.allow_port(8080, "tcp")


# --- Wi-Fi Scan, Disconnect & Firewall Delete Tests ---
@patch("subprocess.run")
def test_windows_scan_and_disconnect_wifi(mock_run):
    mock_run.side_effect = [
        MagicMock(stdout="SSID 1 : HomeNet\n", stderr="", returncode=0),
        MagicMock(stdout="Disconnection request was completed successfully.\n", stderr="", returncode=0),
    ]
    backend = WindowsBackend()

    scan_out = backend.scan_wifi()
    assert "HomeNet" in scan_out
    assert mock_run.call_args_list[0][0][0] == ["netsh", "wlan", "show", "networks", "mode=bssid"]

    disc_out = backend.disconnect_wifi()
    assert "Disconnected" in disc_out
    assert mock_run.call_args_list[1][0][0] == ["netsh", "wlan", "disconnect"]


@patch("subprocess.run")
def test_linux_disconnect_wifi(mock_run):
    mock_run.side_effect = [
        MagicMock(stdout="wlan0:wifi:connected\n", stderr="", returncode=0),
        MagicMock(stdout="", stderr="", returncode=0),
    ]
    backend = LinuxBackend()

    out = backend.disconnect_wifi()
    assert "wlan0" in out
    assert mock_run.call_args_list[1][0][0] == ["nmcli", "device", "disconnect", "wlan0"]


@patch("subprocess.run")
@patch.object(WindowsBackend, "is_admin", return_value=True)
def test_windows_firewall_delete_rule(_, mock_run):
    mock_run.side_effect = [
        MagicMock(stdout="Deleted 1 rule(s).", stderr="", returncode=0),
        subprocess.CalledProcessError(1, "netsh", stderr="No rules match"),
    ]
    backend = WindowsBackend()

    out = backend.delete_port_rule(8080, "tcp")
    assert "netcli-allow-tcp-8080" in out


@patch("subprocess.run")
@patch.object(MacOSBackend, "is_admin", return_value=True)
def test_macos_firewall_delete_rule(_, mock_run):
    mock_run.return_value = MagicMock(stdout="", stderr="", returncode=0)
    backend = MacOSBackend()

    out = backend.delete_port_rule(8080, "tcp")
    mock_run.assert_called_once_with(
        ["pfctl", "-a", "netcli/tcp_8080", "-F", "all"],
        capture_output=True, text=True, check=True,
    )
    assert "netcli/tcp_8080" in out


@patch("main.get_backend")
def test_shell_wlan_scan_disconnect_and_firewall_delete(mock_get_backend, capsys):
    fake_backend = MagicMock()
    fake_backend.scan_wifi.return_value = "SSID 1 : CafeWiFi"
    fake_backend.disconnect_wifi.return_value = "Disconnected from Wi-Fi."
    fake_backend.delete_port_rule.return_value = "Deleted firewall rule(s): netcli-allow-tcp-8080"
    mock_get_backend.return_value = fake_backend

    assert run_cli(["wl", "sc", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"scan": ["SSID 1 : CafeWiFi"]}

    assert run_cli(["wl", "di"]) == 0
    assert "Disconnected" in capsys.readouterr().out

    assert run_cli(["fi", "de", "8080", "tcp"]) == 0
    assert "netcli-allow-tcp-8080" in capsys.readouterr().out


# --- v2 Netsh-Parity Features: Wi-Fi Delete, IP Config, IPv6, Route, PortProxy, WinHTTP, Reset ---
@patch("subprocess.run")
def test_wlan_delete_profile_windows_and_cli(mock_run):
    mock_run.return_value = MagicMock(stdout="Profile deleted.", stderr="", returncode=0)
    backend = WindowsBackend()
    out = backend.delete_wifi_profile("HomeNet")

    mock_run.assert_called_once_with(
        ["netsh", "wlan", "delete", "profile", "name=HomeNet"],
        capture_output=True, text=True, check=True,
    )
    assert "HomeNet" in out


@patch("main.get_backend")
def test_shell_wlan_delete_and_ip_show_config(mock_get_backend, capsys):
    fake_backend = MagicMock()
    fake_backend.delete_wifi_profile.return_value = "Deleted Wi-Fi profile 'CafeWiFi'."
    fake_backend.show_ip_config.return_value = "DHCP enabled: Yes\nDefault Gateway: 192.168.1.1"
    mock_get_backend.return_value = fake_backend

    assert run_cli(["wlan", "delete", "profile", "CafeWiFi"]) == 0
    fake_backend.delete_wifi_profile.assert_called_once_with("CafeWiFi")
    assert "CafeWiFi" in capsys.readouterr().out

    assert run_cli(["int", "ip", "show", "config", "Wi-Fi", "--json"]) == 0
    fake_backend.show_ip_config.assert_called_once_with("Wi-Fi")
    data = json.loads(capsys.readouterr().out)
    assert data == {"config": ["DHCP enabled: Yes", "Default Gateway: 192.168.1.1"]}


@patch("subprocess.run")
@patch.object(WindowsBackend, "is_admin", return_value=True)
def test_windows_ipv6_and_validation(_, mock_run):
    mock_run.return_value = MagicMock(stdout="Ok.", stderr="", returncode=0)
    backend = WindowsBackend()

    out = backend.set_static_ipv6("Wi-Fi", "fd00::10/64")
    mock_run.assert_called_once_with(
        ["netsh", "interface", "ipv6", "set", "address", "interface=Wi-Fi", "address=fd00::10/64"],
        capture_output=True, text=True, check=True,
    )
    assert "fd00::10/64" in out

    with pytest.raises(NetworkCommandError, match="Invalid IPv6"):
        backend.set_static_ipv6("Wi-Fi", "not-ipv6")


@patch("subprocess.run")
@patch.object(WindowsBackend, "is_admin", return_value=True)
def test_windows_route_portproxy_winhttp_and_reset(_, mock_run):
    mock_run.return_value = MagicMock(stdout="Ok.", stderr="", returncode=0)
    backend = WindowsBackend()

    backend.add_route("10.10.0.0/16", "192.168.1.1")
    assert mock_run.call_args_list[0][0][0] == [
        "route", "add", "10.10.0.0", "mask", "255.255.0.0", "192.168.1.1"
    ]

    backend.add_portproxy("0.0.0.0", 8080, "127.0.0.1", 3000)
    assert mock_run.call_args_list[1][0][0] == [
        "netsh", "interface", "portproxy", "add", "v4tov4",
        "listenaddress=0.0.0.0", "listenport=8080",
        "connectaddress=127.0.0.1", "connectport=3000",
    ]

    backend.set_proxy("127.0.0.1:8888", "<local>")
    assert mock_run.call_args_list[2][0][0] == [
        "netsh", "winhttp", "set", "proxy", "proxy-server=127.0.0.1:8888", "bypass-list=<local>"
    ]

    backend.reset_ip_stack()
    assert mock_run.call_args_list[3][0][0] == ["netsh", "int", "ip", "reset"]

    backend.reset_winsock()
    assert mock_run.call_args_list[4][0][0] == ["netsh", "winsock", "reset"]


@patch("main.get_backend")
def test_shell_v2_contexts_routing(mock_get_backend, capsys):
    fake_backend = MagicMock()
    fake_backend.get_ipv6_addresses.return_value = {"eth0": ["fe80::1"]}
    fake_backend.show_routes.return_value = "0.0.0.0/0 via 192.168.1.1"
    fake_backend.add_portproxy.return_value = "Added portproxy 0.0.0.0:8080 -> 127.0.0.1:3000"
    fake_backend.reset_proxy.return_value = "Reset WinHTTP proxy to direct access."
    fake_backend.reset_winsock.return_value = "Sucessfully reset the Winsock Catalog."
    mock_get_backend.return_value = fake_backend

    assert run_cli(["int", "ipv6", "sh", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"eth0": ["fe80::1"]}

    assert run_cli(["route", "show", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"routes": ["0.0.0.0/0 via 192.168.1.1"]}

    assert run_cli(["portproxy", "add", "0.0.0.0", "8080", "127.0.0.1", "3000"]) == 0
    assert "8080" in capsys.readouterr().out

    assert run_cli(["winhttp", "reset"]) == 0
    assert "Reset WinHTTP" in capsys.readouterr().out

    assert run_cli(["reset", "winsock"]) == 0
    assert "Winsock" in capsys.readouterr().out


# --- Beyond-Netsh Features: diag, profile, stats, doctor, --ask, --dry-run, Ctrl+C ---
def test_ctrl_c_at_prompt_exits_cleanly():
    shell = RootNetShell()
    shell.current_command = None
    with pytest.raises(SystemExit) as exc:
        shell.sigint_handler(2, None)
    assert exc.value.code == 0

    with patch("cmd2.Cmd._read_command_line", side_effect=KeyboardInterrupt):
        with pytest.raises(SystemExit) as exc2:
            shell._read_command_line("netcli wlan> ")
        assert exc2.value.code == 0


@patch("main.get_backend")
@patch("getpass.getpass", return_value="HiddenPass123")
def test_wlan_connect_ask_prompt_and_inline_both_work(mock_getpass, mock_get_backend, capsys):
    fake_backend = MagicMock()
    fake_backend.connect_wifi.return_value = "Connected."
    mock_get_backend.return_value = fake_backend

    # 1. Inline password still works
    assert run_cli(["wlan", "connect", "CafeWiFi", "InlinePass"]) == 0
    fake_backend.connect_wifi.assert_called_with("CafeWiFi", "InlinePass")

    # 2. --passwd / -p prompts securely via getpass
    assert run_cli(["wlan", "connect", "CafeWiFi", "--passwd"]) == 0
    mock_getpass.assert_called_once()
    fake_backend.connect_wifi.assert_called_with("CafeWiFi", "HiddenPass123")


def test_dry_run_on_windows_ip_set(capsys):
    assert run_cli(["int", "ip", "set", "Wi-Fi", "192.168.1.50", "255.255.255.0", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "[dry-run] Would run:" in out


def test_profile_save_list_apply_delete(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("NETCLI_PROFILE_DIR", str(tmp_path))

    assert run_cli(["profile", "save", "office", "Wi-Fi", "10.0.0.50", "255.255.255.0", "10.0.0.1", "1.1.1.1"]) == 0
    assert "Saved profile 'office'" in capsys.readouterr().out

    assert run_cli(["profile", "list", "--json"]) == 0
    items = json.loads(capsys.readouterr().out)
    assert len(items) == 1 and items[0]["name"] == "office"

    assert run_cli(["profile", "apply", "office", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "[dry-run] Would run:" in out

    assert run_cli(["profile", "delete", "office"]) == 0
    assert "Deleted profile" in capsys.readouterr().out


def test_doctor_stats_and_diag_ports_json(capsys):
    assert run_cli(["doctor", "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert "os" in doc and "tools" in doc

    assert run_cli(["interface", "stats", "--json"]) == 0
    stats = json.loads(capsys.readouterr().out)
    assert isinstance(stats, list) and len(stats) > 0

    with patch("backends.BaseNetworkBackend.get_listening_ports", return_value=[
        {"proto": "TCP", "address": "127.0.0.1:8080", "pid": 1234, "process": "python"}
    ]):
        assert run_cli(["diag", "ports", "--json"]) == 0
        ports = json.loads(capsys.readouterr().out)
        assert isinstance(ports, list) and ports[0]["proto"] == "TCP"


# --- Auto-Updater & Version Tests ---
def test_version_parsing_and_asset_names(capsys):
    assert parse_version("v1.2.3") == (1, 2, 3)
    assert parse_version("1.10.0") > parse_version("1.2.9")
    assert get_platform_asset_name("Windows") == "netcli-windows-x64.exe"
    assert get_platform_asset_name("Linux") == "netcli-linux-x64"
    assert get_platform_asset_name("Darwin") == "netcli-macos-arm64"

    assert run_cli(["--version"]) == 0
    assert "netcli v" in capsys.readouterr().out


@patch("updater.fetch_latest_release")
def test_updater_check_only_and_up_to_date(mock_fetch):
    mock_fetch.return_value = {"tag_name": "v1.0.0", "assets": []}
    assert "already up to date" in check_and_update(repo="owner/netcli", check_only=True)

    mock_fetch.return_value = {"tag_name": "v2.0.0", "assets": []}
    msg = check_and_update(repo="owner/netcli", check_only=True)
    assert "Update available: v2.0.0" in msg


@patch("urllib.request.urlopen")
@patch("updater.get_platform_asset_name", return_value="netcli-windows-x64.exe")
@patch("updater.fetch_latest_release")
def test_updater_downloads_and_replaces_binary(mock_fetch, _, mock_urlopen, tmp_path):
    mock_fetch.return_value = {
        "tag_name": "v2.0.0",
        "assets": [{"name": "netcli-windows-x64.exe", "browser_download_url": "https://example.com/netcli.exe"}],
    }
    resp_mock = MagicMock()
    resp_mock.read.side_effect = [b"NEW-BINARY-BYTES", b""]
    resp_mock.__enter__.return_value = resp_mock
    mock_urlopen.return_value = resp_mock

    exe_path = tmp_path / "netcli.exe"
    exe_path.write_bytes(b"OLD-BINARY")

    result = check_and_update(repo="owner/netcli", target_exe=exe_path)
    assert "Updated netcli from v1.0.0 to v2.0.0" in result
    assert exe_path.read_bytes() == b"NEW-BINARY-BYTES"


def test_tab_completion_clean_subcommands():
    shell = RootNetShell()
    iface_cmds = shell.complete_interface("", "interface ", 10, 10)
    assert "ip" in iface_cmds and "show" in iface_cmds
    assert "alias" not in iface_cmds and "set" not in iface_cmds

    ip_cmds = shell.completedefault("", "int ip ", 7, 7)
    assert "set" in ip_cmds and "show" in ip_cmds and "dhcp" in ip_cmds
    assert "alias" not in ip_cmds and "macro" not in ip_cmds


@patch("urllib.request.urlopen")
def test_diag_myip_and_privacy_presets(mock_urlopen, capsys):
    resp_mock = MagicMock()
    resp_mock.read.return_value = b'{"ip": "203.0.113.42"}'
    resp_mock.__enter__.return_value = resp_mock
    mock_urlopen.return_value = resp_mock

    assert run_cli(["diag", "myip", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"public_ip": "203.0.113.42"}

    assert run_cli(["privacy", "ip", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"public_ip": "203.0.113.42"}

    assert run_cli(["privacy", "dns", "Wi-Fi", "cloudflare", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "1.1.1.1" in out and "1.0.0.1" in out

    assert run_cli(["privacy", "dns", "Wi-Fi", "dhcp", "--dry-run"]) == 0
    out_dhcp = capsys.readouterr().out
    assert "set dns name=Wi-Fi dhcp" in out_dhcp










