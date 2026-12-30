"""Cross-platform OS network backend adapters."""

import abc
import ctypes
import ipaddress
import os
import platform
import shutil
import socket
import subprocess
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape
import psutil


class NetworkCommandError(Exception):
    """Raised when an OS network command fails or lacks permissions."""


class BaseNetworkBackend(abc.ABC):
    """Unified interface for cross-platform network operations."""

    def __init__(self) -> None:
        self.dry_run: bool = False
        self._dry_run_log: list[str] = []

    def is_admin(self) -> bool:
        """Return True if the process is running with elevated privileges."""
        if os.name == "nt":
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        return os.geteuid() == 0

    def require_admin(self) -> None:
        if self.dry_run:
            return
        if not self.is_admin():
            raise NetworkCommandError(
                "Permission denied: run as Administrator (Windows) or with sudo (Linux/macOS)."
            )

    def _run(self, cmd: list[str], input_text: str | None = None) -> str:
        """Run a system command safely without shell=True."""
        if self.dry_run:
            msg = f"[dry-run] Would run: {' '.join(cmd)}"
            self._dry_run_log.append(msg)
            return msg
        kwargs: dict[str, object] = {"capture_output": True, "text": True, "check": True}
        if input_text is not None:
            kwargs["input"] = input_text
        try:
            proc = subprocess.run(cmd, **kwargs)
            return proc.stdout.strip()
        except FileNotFoundError as exc:
            raise NetworkCommandError(f"Required system utility not found: '{cmd[0]}'") from exc
        except subprocess.CalledProcessError as exc:
            err = exc.stderr.strip() or exc.stdout.strip() or str(exc)
            raise NetworkCommandError(err) from exc

    @staticmethod
    def validate_ipv4(ip: str, label: str = "IPv4 address") -> str:
        """Validate and normalize an IPv4 address."""
        try:
            return str(ipaddress.IPv4Address(ip))
        except ValueError as exc:
            raise NetworkCommandError(f"Invalid {label}: '{ip}'") from exc

    @staticmethod
    def validate_netmask(netmask: str) -> str:
        """Validate a dotted IPv4 netmask or CIDR prefix (0-32)."""
        try:
            return str(ipaddress.IPv4Network(f"0.0.0.0/{netmask}", strict=False).netmask)
        except ValueError as exc:
            raise NetworkCommandError(f"Invalid subnet mask: '{netmask}'") from exc

    @staticmethod
    def mask_to_cidr(netmask: str) -> int:
        """Convert dotted netmask (255.255.255.0) or prefix ('24') to CIDR int."""
        try:
            if netmask.isdigit():
                prefix = int(netmask)
                if 0 <= prefix <= 32:
                    return prefix
                raise ValueError("CIDR prefix out of range")
            return ipaddress.IPv4Network(f"0.0.0.0/{netmask}").prefixlen
        except ValueError as exc:
            raise NetworkCommandError(f"Invalid subnet mask: '{netmask}'") from exc

    def get_ip_addresses(self) -> dict[str, list[str]]:
        results: dict[str, list[str]] = {}
        for iface, addrs in psutil.net_if_addrs().items():
            ips = [f"{a.address}/{a.netmask}" for a in addrs if a.family.name == "AF_INET"]
            results[iface] = ips
        return results

    def get_ipv6_addresses(self) -> dict[str, list[str]]:
        results: dict[str, list[str]] = {}
        for iface, addrs in psutil.net_if_addrs().items():
            ips = [a.address for a in addrs if a.family.name == "AF_INET6"]
            results[iface] = ips
        return results

    @staticmethod
    def validate_ipv6_interface(cidr: str) -> tuple[str, int]:
        """Validate an IPv6 address/prefix (e.g. 'fd00::10/64') and return (ip, prefixlen)."""
        try:
            iface = ipaddress.IPv6Interface(cidr)
            return str(iface.ip), iface.network.prefixlen
        except ValueError as exc:
            raise NetworkCommandError(f"Invalid IPv6 address/prefix: '{cidr}'") from exc

    @staticmethod
    def validate_ipv4_network(cidr: str) -> tuple[str, str, int]:
        """Validate an IPv4 CIDR (e.g. '10.0.0.0/24') and return (network, netmask, prefixlen)."""
        try:
            net = ipaddress.IPv4Network(cidr, strict=False)
            return str(net.network_address), str(net.netmask), net.prefixlen
        except ValueError as exc:
            raise NetworkCommandError(f"Invalid IPv4 network/CIDR: '{cidr}'") from exc

    @staticmethod
    def validate_port(port: int | str) -> int:
        try:
            p = int(port)
        except (TypeError, ValueError) as exc:
            raise NetworkCommandError(f"Invalid port: '{port}'") from exc
        if not (1 <= p <= 65535):
            raise NetworkCommandError(f"Port out of range (1-65535): {p}")
        return p

    def get_interface_stats(self) -> list[dict[str, object]]:
        """Return per-interface RX/TX bytes, packets, errors, and drops."""
        counters = psutil.net_io_counters(pernic=True)
        stats = psutil.net_if_stats()
        rows: list[dict[str, object]] = []
        for iface, io in counters.items():
            st = stats.get(iface)
            rows.append({
                "interface": iface,
                "status": "UP" if (st and st.isup) else "DOWN",
                "bytes_sent": io.bytes_sent,
                "bytes_recv": io.bytes_recv,
                "packets_sent": io.packets_sent,
                "packets_recv": io.packets_recv,
                "errin": io.errin,
                "errout": io.errout,
                "dropin": io.dropin,
                "dropout": io.dropout,
            })
        return rows

    def get_listening_ports(self) -> list[dict[str, object]]:
        """Return listening TCP/UDP sockets with owning PID and process name."""
        try:
            conns = psutil.net_connections(kind="inet")
        except psutil.AccessDenied as exc:
            raise NetworkCommandError(
                "Permission denied reading system sockets. Run as Administrator or with sudo."
            ) from exc

        results: list[dict[str, object]] = []
        for conn in conns:
            if conn.status not in ("LISTEN", "NONE"):
                continue
            if conn.type == socket.SOCK_STREAM and conn.status != "LISTEN":
                continue
            proto = "TCP" if conn.type == socket.SOCK_STREAM else "UDP"
            laddr = f"{conn.laddr.ip}:{conn.laddr.port}" if conn.laddr else ""
            proc_name = "system"
            if conn.pid:
                try:
                    proc_name = psutil.Process(conn.pid).name()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    proc_name = "unknown"
            results.append({
                "proto": proto,
                "address": laddr,
                "pid": conn.pid or 0,
                "process": proc_name,
            })
        results.sort(key=lambda r: (str(r["proto"]), str(r["address"])))
        return results

    def ping_host(self, host: str, count: int = 4) -> str:
        flag = "-n" if os.name == "nt" else "-c"
        return self._run(["ping", flag, str(count), host])

    def traceroute_host(self, host: str) -> str:
        cmd = ["tracert", "-d", host] if os.name == "nt" else ["traceroute", "-n", host]
        return self._run(cmd)

    def dns_lookup(self, domain: str, dns_server: str | None = None) -> list[str]:
        if dns_server:
            self.validate_ipv4(dns_server, "DNS server")
            out = self._run(["nslookup", domain, dns_server])
            return [line.strip() for line in out.splitlines() if line.strip()]
        try:
            infos = socket.getaddrinfo(domain, None)
            addrs = sorted({info[4][0] for info in infos})
            return addrs
        except socket.gaierror as exc:
            raise NetworkCommandError(f"DNS lookup failed for '{domain}': {exc}") from exc

    def diag_check(self) -> dict[str, object]:
        """Run a multi-step connectivity health check."""
        up_ifaces = [name for name, st in psutil.net_if_stats().items() if st.isup and "loopback" not in name.lower()]
        dns_ok = False
        dns_ips: list[str] = []
        try:
            dns_ips = self.dns_lookup("example.com")
            dns_ok = len(dns_ips) > 0
        except NetworkCommandError:
            dns_ok = False

        ping_ok = False
        try:
            self.ping_host("1.1.1.1", count=1)
            ping_ok = True
        except NetworkCommandError:
            ping_ok = False

        return {
            "active_interfaces": up_ifaces,
            "link_up": len(up_ifaces) > 0,
            "internet_ping": ping_ok,
            "dns_resolution": dns_ok,
            "dns_sample_ips": dns_ips[:3],
        }

    def get_public_ip(self) -> str:
        """Fetch the currently visible public IP address."""
        req = urllib.request.Request(
            "https://api.ipify.org?format=json",
            headers={"User-Agent": "netcli"},
        )
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                import json as _json
                data = _json.loads(resp.read().decode("utf-8"))
                ip = str(data.get("ip", "")).strip()
                if not ip:
                    raise NetworkCommandError("Public IP service returned an empty address.")
                return ip
        except urllib.error.URLError as exc:
            raise NetworkCommandError(f"Failed to fetch public IP: {exc.reason}") from exc

    def doctor(self) -> dict[str, object]:
        """Check privileges and availability of native OS networking tools."""
        system = platform.system()
        tools_by_os = {
            "Windows": ["netsh", "route", "ping", "tracert", "nslookup"],
            "Linux": ["nmcli", "ip", "ufw", "iptables", "ping", "nslookup"],
            "Darwin": ["networksetup", "pfctl", "route", "ping", "nslookup"],
        }
        expected = tools_by_os.get(system, ["ping"])
        tools = {tool: shutil.which(tool) is not None for tool in expected}
        return {
            "os": system,
            "is_admin": self.is_admin(),
            "tools": tools,
        }

    @abc.abstractmethod
    def set_static_ip(self, interface: str, ip: str, netmask: str, gateway: str | None = None) -> str:
        pass

    @abc.abstractmethod
    def enable_dhcp(self, interface: str) -> str:
        pass

    @abc.abstractmethod
    def set_dns(self, interface: str, dns_servers: list[str]) -> str:
        pass

    @abc.abstractmethod
    def reset_dns(self, interface: str) -> str:
        pass

    @abc.abstractmethod
    def list_wifi_profiles(self) -> str:
        pass

    @abc.abstractmethod
    def connect_wifi(self, ssid: str, password: str | None = None) -> str:
        pass

    @abc.abstractmethod
    def scan_wifi(self) -> str:
        pass

    @abc.abstractmethod
    def disconnect_wifi(self) -> str:
        pass

    @abc.abstractmethod
    def delete_wifi_profile(self, name: str) -> str:
        pass

    @abc.abstractmethod
    def show_ip_config(self, interface: str | None = None) -> str:
        pass

    @abc.abstractmethod
    def set_static_ipv6(self, interface: str, ipv6_cidr: str) -> str:
        pass

    @abc.abstractmethod
    def enable_ipv6_auto(self, interface: str) -> str:
        pass

    @abc.abstractmethod
    def show_routes(self) -> str:
        pass

    @abc.abstractmethod
    def add_route(self, dest_cidr: str, gateway: str, interface: str | None = None) -> str:
        pass

    @abc.abstractmethod
    def delete_route(self, dest_cidr: str) -> str:
        pass

    @abc.abstractmethod
    def show_portproxy(self) -> str:
        pass

    @abc.abstractmethod
    def add_portproxy(self, listen_addr: str, listen_port: int, connect_addr: str, connect_port: int) -> str:
        pass

    @abc.abstractmethod
    def delete_portproxy(self, listen_addr: str, listen_port: int) -> str:
        pass

    @abc.abstractmethod
    def show_proxy(self, interface: str = "Wi-Fi") -> str:
        pass

    @abc.abstractmethod
    def set_proxy(self, proxy_server: str, bypass_list: str | None = None, interface: str = "Wi-Fi") -> str:
        pass

    @abc.abstractmethod
    def reset_proxy(self, interface: str = "Wi-Fi") -> str:
        pass

    @abc.abstractmethod
    def reset_ip_stack(self) -> str:
        pass

    @abc.abstractmethod
    def reset_winsock(self) -> str:
        pass

    @abc.abstractmethod
    def show_firewall_rules(self) -> str:
        pass

    @abc.abstractmethod
    def allow_port(self, port: int, protocol: str = "tcp") -> str:
        pass

    @abc.abstractmethod
    def block_port(self, port: int, protocol: str = "tcp") -> str:
        pass

    @abc.abstractmethod
    def delete_port_rule(self, port: int, protocol: str = "tcp") -> str:
        pass


class WindowsBackend(BaseNetworkBackend):
    """Windows implementation using netsh."""

    def set_static_ip(self, interface: str, ip: str, netmask: str, gateway: str | None = None) -> str:
        self.require_admin()
        ip = self.validate_ipv4(ip, "IPv4 address")
        netmask = self.validate_netmask(netmask)
        if gateway:
            gateway = self.validate_ipv4(gateway, "gateway")
        cmd = ["netsh", "interface", "ipv4", "set", "address", f"name={interface}", "static", ip, netmask]
        if gateway:
            cmd.append(gateway)
        self._run(cmd)
        return f"Configured {interface} -> {ip}/{netmask}"

    def enable_dhcp(self, interface: str) -> str:
        self.require_admin()
        self._run(["netsh", "interface", "ipv4", "set", "address", f"name={interface}", "dhcp"])
        self._run(["netsh", "interface", "ipv4", "set", "dns", f"name={interface}", "dhcp"])
        return f"Enabled DHCP (IP & DNS) on {interface}"

    def set_dns(self, interface: str, dns_servers: list[str]) -> str:
        self.require_admin()
        if not dns_servers:
            raise NetworkCommandError("Provide at least one DNS server IP.")
        dns_servers = [self.validate_ipv4(d, "DNS server") for d in dns_servers]
        self._run(["netsh", "interface", "ipv4", "set", "dns", f"name={interface}", "static", dns_servers[0]])
        for idx, dns in enumerate(dns_servers[1:], start=2):
            self._run(["netsh", "interface", "ipv4", "add", "dns", f"name={interface}", dns, f"index={idx}"])
        return f"Set DNS on {interface} -> {', '.join(dns_servers)}"

    def reset_dns(self, interface: str) -> str:
        self.require_admin()
        self._run(["netsh", "interface", "ipv4", "set", "dns", f"name={interface}", "dhcp"])
        return f"Reset DNS on {interface} to DHCP."

    def list_wifi_profiles(self) -> str:
        return self._run(["netsh", "wlan", "show", "profiles"])

    def connect_wifi(self, ssid: str, password: str | None = None) -> str:
        if password is not None:
            profile_xml = (
                '<?xml version="1.0"?>\n'
                '<WLANProfile xmlns="http://www.microsoft.com/networking/WLAN/profile/v1">\n'
                f"  <name>{xml_escape(ssid)}</name>\n"
                "  <SSIDConfig>\n"
                "    <SSID>\n"
                f"      <name>{xml_escape(ssid)}</name>\n"
                "    </SSID>\n"
                "  </SSIDConfig>\n"
                "  <connectionType>ESS</connectionType>\n"
                "  <connectionMode>auto</connectionMode>\n"
                "  <MSM>\n"
                "    <security>\n"
                "      <authEncryption>\n"
                "        <authentication>WPA2PSK</authentication>\n"
                "        <encryption>AES</encryption>\n"
                "        <useOneX>false</useOneX>\n"
                "      </authEncryption>\n"
                "      <sharedKey>\n"
                "        <keyType>passPhrase</keyType>\n"
                "        <protected>false</protected>\n"
                f"        <keyMaterial>{xml_escape(password)}</keyMaterial>\n"
                "      </sharedKey>\n"
                "    </security>\n"
                "  </MSM>\n"
                "</WLANProfile>\n"
            )
            tmp_path: Path | None = None
            try:
                with tempfile.NamedTemporaryFile(
                    mode="w", suffix=".xml", encoding="utf-8", delete=False
                ) as tmp:
                    tmp.write(profile_xml)
                    tmp_path = Path(tmp.name)
                self._run(["netsh", "wlan", "add", "profile", f"filename={tmp_path}"])
            finally:
                if tmp_path is not None and tmp_path.exists():
                    tmp_path.unlink(missing_ok=True)
            self._run(["netsh", "wlan", "connect", f"name={ssid}", f"ssid={ssid}"])
            return f"Connected to Wi-Fi '{ssid}' (profile created/updated)."

        self._run(["netsh", "wlan", "connect", f"name={ssid}"])
        return f"Connected to Wi-Fi '{ssid}'."

    def scan_wifi(self) -> str:
        return self._run(["netsh", "wlan", "show", "networks", "mode=bssid"])

    def disconnect_wifi(self) -> str:
        self._run(["netsh", "wlan", "disconnect"])
        return "Disconnected from Wi-Fi."

    def delete_wifi_profile(self, name: str) -> str:
        self._run(["netsh", "wlan", "delete", "profile", f"name={name}"])
        return f"Deleted Wi-Fi profile '{name}'."

    def show_ip_config(self, interface: str | None = None) -> str:
        cmd = ["netsh", "interface", "ipv4", "show", "config"]
        if interface:
            cmd.append(f"name={interface}")
        return self._run(cmd)

    def set_static_ipv6(self, interface: str, ipv6_cidr: str) -> str:
        self.require_admin()
        ip, prefix = self.validate_ipv6_interface(ipv6_cidr)
        self._run(["netsh", "interface", "ipv6", "set", "address", f"interface={interface}", f"address={ip}/{prefix}"])
        return f"Configured IPv6 on {interface} -> {ip}/{prefix}"

    def enable_ipv6_auto(self, interface: str) -> str:
        self.require_admin()
        self._run(["netsh", "interface", "ipv6", "set", "interface", interface, "routerdiscovery=enabled"])
        return f"Enabled IPv6 auto-configuration on {interface}"

    def show_routes(self) -> str:
        return self._run(["netsh", "interface", "ipv4", "show", "route"])

    def add_route(self, dest_cidr: str, gateway: str, interface: str | None = None) -> str:
        self.require_admin()
        net, mask, prefix = self.validate_ipv4_network(dest_cidr)
        gw = self.validate_ipv4(gateway, "gateway")
        if interface:
            self._run(["netsh", "interface", "ipv4", "add", "route", f"{net}/{prefix}", interface, gw])
        else:
            self._run(["route", "add", net, "mask", mask, gw])
        return f"Added route {net}/{prefix} via {gw}"

    def delete_route(self, dest_cidr: str) -> str:
        self.require_admin()
        net, mask, prefix = self.validate_ipv4_network(dest_cidr)
        self._run(["route", "delete", net, "mask", mask])
        return f"Deleted route {net}/{prefix}"

    def show_portproxy(self) -> str:
        return self._run(["netsh", "interface", "portproxy", "show", "v4tov4"])

    def add_portproxy(self, listen_addr: str, listen_port: int, connect_addr: str, connect_port: int) -> str:
        self.require_admin()
        laddr = self.validate_ipv4(listen_addr, "listen address")
        caddr = self.validate_ipv4(connect_addr, "connect address")
        lport = self.validate_port(listen_port)
        cport = self.validate_port(connect_port)
        self._run([
            "netsh", "interface", "portproxy", "add", "v4tov4",
            f"listenaddress={laddr}", f"listenport={lport}",
            f"connectaddress={caddr}", f"connectport={cport}",
        ])
        return f"Added portproxy {laddr}:{lport} -> {caddr}:{cport}"

    def delete_portproxy(self, listen_addr: str, listen_port: int) -> str:
        self.require_admin()
        laddr = self.validate_ipv4(listen_addr, "listen address")
        lport = self.validate_port(listen_port)
        self._run([
            "netsh", "interface", "portproxy", "delete", "v4tov4",
            f"listenaddress={laddr}", f"listenport={lport}",
        ])
        return f"Deleted portproxy {laddr}:{lport}"

    def show_proxy(self, interface: str = "Wi-Fi") -> str:
        return self._run(["netsh", "winhttp", "show", "proxy"])

    def set_proxy(self, proxy_server: str, bypass_list: str | None = None, interface: str = "Wi-Fi") -> str:
        self.require_admin()
        cmd = ["netsh", "winhttp", "set", "proxy", f"proxy-server={proxy_server}"]
        if bypass_list:
            cmd.append(f"bypass-list={bypass_list}")
        self._run(cmd)
        return f"Set WinHTTP proxy -> {proxy_server}"

    def reset_proxy(self, interface: str = "Wi-Fi") -> str:
        self.require_admin()
        self._run(["netsh", "winhttp", "reset", "proxy"])
        return "Reset WinHTTP proxy to direct access."

    def reset_ip_stack(self) -> str:
        self.require_admin()
        return self._run(["netsh", "int", "ip", "reset"])

    def reset_winsock(self) -> str:
        self.require_admin()
        return self._run(["netsh", "winsock", "reset"])

    def show_firewall_rules(self) -> str:
        return self._run(["netsh", "advfirewall", "firewall", "show", "rule", "name=all"])

    def allow_port(self, port: int, protocol: str = "tcp") -> str:
        self.require_admin()
        rule_name = f"netcli-allow-{protocol}-{port}"
        self._run([
            "netsh", "advfirewall", "firewall", "add", "rule",
            f"name={rule_name}", "dir=in", "action=allow",
            f"protocol={protocol.upper()}", f"localport={port}",
        ])
        return f"Allowed inbound {protocol.upper()} port {port} ({rule_name})"

    def block_port(self, port: int, protocol: str = "tcp") -> str:
        self.require_admin()
        rule_name = f"netcli-block-{protocol}-{port}"
        self._run([
            "netsh", "advfirewall", "firewall", "add", "rule",
            f"name={rule_name}", "dir=in", "action=block",
            f"protocol={protocol.upper()}", f"localport={port}",
        ])
        return f"Blocked inbound {protocol.upper()} port {port} ({rule_name})"

    def delete_port_rule(self, port: int, protocol: str = "tcp") -> str:
        self.require_admin()
        deleted: list[str] = []
        last_err: NetworkCommandError | None = None
        for action in ("allow", "block"):
            rule_name = f"netcli-{action}-{protocol}-{port}"
            try:
                self._run(["netsh", "advfirewall", "firewall", "delete", "rule", f"name={rule_name}"])
                deleted.append(rule_name)
            except NetworkCommandError as exc:
                last_err = exc
        if not deleted:
            raise last_err or NetworkCommandError(f"No netcli firewall rule found for {protocol.upper()} port {port}.")
        return f"Deleted firewall rule(s): {', '.join(deleted)}"


class LinuxBackend(BaseNetworkBackend):
    """Linux implementation using nmcli and ufw."""

    def _get_connection_name(self, interface: str) -> str:
        out = self._run(["nmcli", "-t", "-f", "NAME,DEVICE", "connection", "show", "--active"])
        for line in out.splitlines():
            name, _, dev = line.partition(":")
            if dev == interface:
                return name
        return interface

    def set_static_ip(self, interface: str, ip: str, netmask: str, gateway: str | None = None) -> str:
        self.require_admin()
        ip = self.validate_ipv4(ip, "IPv4 address")
        cidr = self.mask_to_cidr(netmask)
        if gateway:
            gateway = self.validate_ipv4(gateway, "gateway")
        conn = self._get_connection_name(interface)
        cmd = ["nmcli", "connection", "modify", conn, "ipv4.addresses", f"{ip}/{cidr}", "ipv4.method", "manual"]
        if gateway:
            cmd.extend(["ipv4.gateway", gateway])
        self._run(cmd)
        self._run(["nmcli", "connection", "up", conn])
        return f"Configured {interface} ({conn}) -> {ip}/{cidr}"

    def enable_dhcp(self, interface: str) -> str:
        self.require_admin()
        conn = self._get_connection_name(interface)
        self._run([
            "nmcli", "connection", "modify", conn,
            "ipv4.method", "auto",
            "ipv4.addresses", "",
            "ipv4.gateway", "",
            "ipv4.dns", "",
        ])
        self._run(["nmcli", "connection", "up", conn])
        return f"Enabled DHCP on {interface} ({conn})"

    def set_dns(self, interface: str, dns_servers: list[str]) -> str:
        self.require_admin()
        if not dns_servers:
            raise NetworkCommandError("Provide at least one DNS server IP.")
        dns_servers = [self.validate_ipv4(d, "DNS server") for d in dns_servers]
        conn = self._get_connection_name(interface)
        self._run(["nmcli", "connection", "modify", conn, "ipv4.dns", " ".join(dns_servers)])
        self._run(["nmcli", "connection", "up", conn])
        return f"Set DNS on {interface} -> {', '.join(dns_servers)}"

    def reset_dns(self, interface: str) -> str:
        self.require_admin()
        conn = self._get_connection_name(interface)
        self._run(["nmcli", "connection", "modify", conn, "ipv4.dns", ""])
        self._run(["nmcli", "connection", "up", conn])
        return f"Reset DNS on {interface} ({conn}) to automatic."

    def list_wifi_profiles(self) -> str:
        return self._run(["nmcli", "-f", "NAME,TYPE,DEVICE", "connection", "show"])

    def connect_wifi(self, ssid: str, password: str | None = None) -> str:
        cmd = ["nmcli", "device", "wifi", "connect", ssid]
        if password is not None:
            cmd.extend(["password", password])
        self._run(cmd)
        return f"Connected to Wi-Fi '{ssid}'."

    def scan_wifi(self) -> str:
        return self._run(["nmcli", "device", "wifi", "list"])

    def disconnect_wifi(self) -> str:
        out = self._run(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE", "device"])
        for line in out.splitlines():
            dev, _, rest = line.partition(":")
            dev_type, _, state = rest.partition(":")
            if dev_type == "wifi" and state == "connected":
                self._run(["nmcli", "device", "disconnect", dev])
                return f"Disconnected Wi-Fi device '{dev}'."
        raise NetworkCommandError("No active Wi-Fi connection found.")

    def delete_wifi_profile(self, name: str) -> str:
        self._run(["nmcli", "connection", "delete", name])
        return f"Deleted Wi-Fi profile '{name}'."

    def show_ip_config(self, interface: str | None = None) -> str:
        cmd = ["nmcli", "-f", "GENERAL.DEVICE,IP4.ADDRESS,IP4.GATEWAY,IP4.DNS,IP4.METHOD", "device", "show"]
        if interface:
            cmd.append(interface)
        return self._run(cmd)

    def set_static_ipv6(self, interface: str, ipv6_cidr: str) -> str:
        self.require_admin()
        ip, prefix = self.validate_ipv6_interface(ipv6_cidr)
        conn = self._get_connection_name(interface)
        self._run(["nmcli", "connection", "modify", conn, "ipv6.addresses", f"{ip}/{prefix}", "ipv6.method", "manual"])
        self._run(["nmcli", "connection", "up", conn])
        return f"Configured IPv6 on {interface} ({conn}) -> {ip}/{prefix}"

    def enable_ipv6_auto(self, interface: str) -> str:
        self.require_admin()
        conn = self._get_connection_name(interface)
        self._run(["nmcli", "connection", "modify", conn, "ipv6.method", "auto", "ipv6.addresses", ""])
        self._run(["nmcli", "connection", "up", conn])
        return f"Enabled IPv6 auto-configuration on {interface} ({conn})"

    def show_routes(self) -> str:
        return self._run(["ip", "route", "show"])

    def add_route(self, dest_cidr: str, gateway: str, interface: str | None = None) -> str:
        self.require_admin()
        net, _, prefix = self.validate_ipv4_network(dest_cidr)
        gw = self.validate_ipv4(gateway, "gateway")
        cmd = ["ip", "route", "add", f"{net}/{prefix}", "via", gw]
        if interface:
            cmd.extend(["dev", interface])
        self._run(cmd)
        return f"Added route {net}/{prefix} via {gw}"

    def delete_route(self, dest_cidr: str) -> str:
        self.require_admin()
        net, _, prefix = self.validate_ipv4_network(dest_cidr)
        self._run(["ip", "route", "del", f"{net}/{prefix}"])
        return f"Deleted route {net}/{prefix}"

    def show_portproxy(self) -> str:
        self.require_admin()
        return self._run(["iptables", "-t", "nat", "-L", "PREROUTING", "-n", "-v"])

    def add_portproxy(self, listen_addr: str, listen_port: int, connect_addr: str, connect_port: int) -> str:
        self.require_admin()
        laddr = self.validate_ipv4(listen_addr, "listen address")
        caddr = self.validate_ipv4(connect_addr, "connect address")
        lport = self.validate_port(listen_port)
        cport = self.validate_port(connect_port)
        self._run([
            "iptables", "-t", "nat", "-A", "PREROUTING",
            "-d", laddr, "-p", "tcp", "--dport", str(lport),
            "-j", "DNAT", "--to-destination", f"{caddr}:{cport}",
        ])
        return f"Added portproxy {laddr}:{lport} -> {caddr}:{cport}"

    def delete_portproxy(self, listen_addr: str, listen_port: int) -> str:
        self.require_admin()
        laddr = self.validate_ipv4(listen_addr, "listen address")
        lport = self.validate_port(listen_port)
        self._run([
            "iptables", "-t", "nat", "-D", "PREROUTING",
            "-d", laddr, "-p", "tcp", "--dport", str(lport),
            "-j", "DNAT",
        ])
        return f"Deleted portproxy {laddr}:{lport}"

    def show_proxy(self, interface: str = "Wi-Fi") -> str:
        pairs = [f"{k}={os.environ.get(k, '')}" for k in ("http_proxy", "https_proxy", "no_proxy") if os.environ.get(k)]
        return "\n".join(pairs) if pairs else "No environment proxy configured."

    def set_proxy(self, proxy_server: str, bypass_list: str | None = None, interface: str = "Wi-Fi") -> str:
        host, _, port = proxy_server.partition(":")
        self._run(["gsettings", "set", "org.gnome.system.proxy", "mode", "manual"])
        self._run(["gsettings", "set", "org.gnome.system.proxy.http", "host", host])
        if port:
            self._run(["gsettings", "set", "org.gnome.system.proxy.http", "port", port])
        return f"Set GNOME proxy -> {proxy_server}"

    def reset_proxy(self, interface: str = "Wi-Fi") -> str:
        self._run(["gsettings", "set", "org.gnome.system.proxy", "mode", "none"])
        return "Reset GNOME proxy to none."

    def reset_ip_stack(self) -> str:
        self.require_admin()
        self._run(["nmcli", "networking", "off"])
        self._run(["nmcli", "networking", "on"])
        return "Restarted NetworkManager networking stack."

    def reset_winsock(self) -> str:
        self.require_admin()
        return self._run(["resolvectl", "flush-caches"])

    def show_firewall_rules(self) -> str:
        self.require_admin()
        return self._run(["ufw", "status", "numbered"])

    def allow_port(self, port: int, protocol: str = "tcp") -> str:
        self.require_admin()
        self._run(["ufw", "allow", f"{port}/{protocol.lower()}"])
        return f"Allowed {port}/{protocol.lower()} via ufw"

    def block_port(self, port: int, protocol: str = "tcp") -> str:
        self.require_admin()
        self._run(["ufw", "deny", f"{port}/{protocol.lower()}"])
        return f"Blocked {port}/{protocol.lower()} via ufw"

    def delete_port_rule(self, port: int, protocol: str = "tcp") -> str:
        self.require_admin()
        deleted: list[str] = []
        last_err: NetworkCommandError | None = None
        for action in ("allow", "deny"):
            try:
                self._run(["ufw", "--force", "delete", action, f"{port}/{protocol.lower()}"])
                deleted.append(f"{action} {port}/{protocol.lower()}")
            except NetworkCommandError as exc:
                last_err = exc
        if not deleted:
            raise last_err or NetworkCommandError(f"No ufw rule found for {port}/{protocol.lower()}.")
        return f"Deleted ufw rule(s): {', '.join(deleted)}"


class MacOSBackend(BaseNetworkBackend):
    """macOS implementation using networksetup and pfctl."""

    def _get_wifi_device(self) -> str:
        """Detect the BSD device name (e.g. en0, en1) for Wi-Fi on macOS."""
        try:
            out = self._run(["networksetup", "-listallhardwareports"])
        except NetworkCommandError:
            return "en0"
        lines = out.splitlines()
        for idx, line in enumerate(lines):
            if "Hardware Port: Wi-Fi" in line or "Hardware Port: AirPort" in line:
                for follow in lines[idx + 1 : idx + 3]:
                    if follow.strip().startswith("Device:"):
                        return follow.split(":", 1)[1].strip()
        return "en0"

    def set_static_ip(self, interface: str, ip: str, netmask: str, gateway: str | None = None) -> str:
        self.require_admin()
        ip = self.validate_ipv4(ip, "IPv4 address")
        netmask = self.validate_netmask(netmask)
        if gateway:
            gateway = self.validate_ipv4(gateway, "gateway")
        router = gateway or ""
        self._run(["networksetup", "-setmanual", interface, ip, netmask, router])
        return f"Configured {interface} -> {ip}/{netmask}"

    def enable_dhcp(self, interface: str) -> str:
        self.require_admin()
        self._run(["networksetup", "-setdhcp", interface])
        self._run(["networksetup", "-setdnsservers", interface, "empty"])
        return f"Enabled DHCP (IP & DNS) on {interface}"

    def set_dns(self, interface: str, dns_servers: list[str]) -> str:
        self.require_admin()
        if dns_servers:
            dns_servers = [self.validate_ipv4(d, "DNS server") for d in dns_servers]
        servers = dns_servers if dns_servers else ["empty"]
        self._run(["networksetup", "-setdnsservers", interface, *servers])
        return f"Set DNS on {interface} -> {', '.join(servers)}"

    def reset_dns(self, interface: str) -> str:
        self.require_admin()
        self._run(["networksetup", "-setdnsservers", interface, "empty"])
        return f"Reset DNS on {interface} to automatic."

    def list_wifi_profiles(self) -> str:
        device = self._get_wifi_device()
        return self._run(["networksetup", "-listpreferredwirelessnetworks", device])

    def connect_wifi(self, ssid: str, password: str | None = None) -> str:
        device = self._get_wifi_device()
        cmd = ["networksetup", "-setairportnetwork", device, ssid]
        if password is not None:
            cmd.append(password)
        self._run(cmd)
        return f"Connected to Wi-Fi '{ssid}'."

    def scan_wifi(self) -> str:
        return self._run(["system_profiler", "SPAirPortDataType"])

    def disconnect_wifi(self) -> str:
        device = self._get_wifi_device()
        self._run(["networksetup", "-setairportpower", device, "off"])
        self._run(["networksetup", "-setairportpower", device, "on"])
        return f"Disconnected Wi-Fi device '{device}'."

    def delete_wifi_profile(self, name: str) -> str:
        device = self._get_wifi_device()
        self._run(["networksetup", "-removepreferredwirelessnetwork", device, name])
        return f"Deleted Wi-Fi profile '{name}'."

    def show_ip_config(self, interface: str | None = None) -> str:
        target = interface or "Wi-Fi"
        return self._run(["networksetup", "-getinfo", target])

    def set_static_ipv6(self, interface: str, ipv6_cidr: str) -> str:
        self.require_admin()
        ip, prefix = self.validate_ipv6_interface(ipv6_cidr)
        self._run(["networksetup", "-setv6manual", interface, ip, str(prefix), ""])
        return f"Configured IPv6 on {interface} -> {ip}/{prefix}"

    def enable_ipv6_auto(self, interface: str) -> str:
        self.require_admin()
        self._run(["networksetup", "-setv6automatic", interface])
        return f"Enabled IPv6 auto-configuration on {interface}"

    def show_routes(self) -> str:
        return self._run(["netstat", "-rn", "-f", "inet"])

    def add_route(self, dest_cidr: str, gateway: str, interface: str | None = None) -> str:
        self.require_admin()
        net, _, prefix = self.validate_ipv4_network(dest_cidr)
        gw = self.validate_ipv4(gateway, "gateway")
        self._run(["route", "-n", "add", "-net", f"{net}/{prefix}", gw])
        return f"Added route {net}/{prefix} via {gw}"

    def delete_route(self, dest_cidr: str) -> str:
        self.require_admin()
        net, _, prefix = self.validate_ipv4_network(dest_cidr)
        self._run(["route", "-n", "delete", "-net", f"{net}/{prefix}"])
        return f"Deleted route {net}/{prefix}"

    def show_portproxy(self) -> str:
        self.require_admin()
        return self._run(["pfctl", "-s", "nat"])

    def add_portproxy(self, listen_addr: str, listen_port: int, connect_addr: str, connect_port: int) -> str:
        self.require_admin()
        laddr = self.validate_ipv4(listen_addr, "listen address")
        caddr = self.validate_ipv4(connect_addr, "connect address")
        lport = self.validate_port(listen_port)
        cport = self.validate_port(connect_port)
        rule = f"rdr pass proto tcp from any to {laddr} port {lport} -> {caddr} port {cport}\n"
        self._run(["pfctl", "-a", f"netcli/rdr_{lport}", "-f", "-"], input_text=rule)
        return f"Added portproxy {laddr}:{lport} -> {caddr}:{cport}"

    def delete_portproxy(self, listen_addr: str, listen_port: int) -> str:
        self.require_admin()
        self.validate_ipv4(listen_addr, "listen address")
        lport = self.validate_port(listen_port)
        self._run(["pfctl", "-a", f"netcli/rdr_{lport}", "-F", "all"])
        return f"Deleted portproxy {listen_addr}:{lport}"

    def show_proxy(self, interface: str = "Wi-Fi") -> str:
        return self._run(["networksetup", "-getwebproxy", interface])

    def set_proxy(self, proxy_server: str, bypass_list: str | None = None, interface: str = "Wi-Fi") -> str:
        self.require_admin()
        host, _, port = proxy_server.partition(":")
        self._run(["networksetup", "-setwebproxy", interface, host, port or "8080"])
        return f"Set macOS web proxy on {interface} -> {proxy_server}"

    def reset_proxy(self, interface: str = "Wi-Fi") -> str:
        self.require_admin()
        self._run(["networksetup", "-setwebproxystate", interface, "off"])
        return f"Disabled macOS web proxy on {interface}."

    def reset_ip_stack(self) -> str:
        self.require_admin()
        self._run(["dscacheutil", "-flushcache"])
        self._run(["killall", "-HUP", "mDNSResponder"])
        return "Flushed macOS DNS/network cache."

    def reset_winsock(self) -> str:
        self.require_admin()
        return self._run(["dscacheutil", "-flushcache"])

    def show_firewall_rules(self) -> str:
        self.require_admin()
        return self._run(["pfctl", "-sr"])

    def allow_port(self, port: int, protocol: str = "tcp") -> str:
        self.require_admin()
        rule = f"pass in proto {protocol.lower()} from any to any port {port}\n"
        self._run(["pfctl", "-a", f"netcli/{protocol}_{port}", "-f", "-"], input_text=rule)
        return f"Allowed inbound {protocol.upper()} port {port} via pfctl"

    def block_port(self, port: int, protocol: str = "tcp") -> str:
        self.require_admin()
        rule = f"block in proto {protocol.lower()} from any to any port {port}\n"
        self._run(["pfctl", "-a", f"netcli/{protocol}_{port}", "-f", "-"], input_text=rule)
        return f"Blocked inbound {protocol.upper()} port {port} via pfctl"

    def delete_port_rule(self, port: int, protocol: str = "tcp") -> str:
        self.require_admin()
        anchor = f"netcli/{protocol}_{port}"
        self._run(["pfctl", "-a", anchor, "-F", "all"])
        return f"Deleted pfctl anchor '{anchor}'"


def get_backend() -> BaseNetworkBackend:
    """Factory that returns the right backend for the current OS."""
    system = platform.system()
    if system == "Windows":
        return WindowsBackend()
    if system == "Linux":
        return LinuxBackend()
    if system == "Darwin":
        return MacOSBackend()
    raise RuntimeError(f"Unsupported operating system: {system}")
