"""Nested netsh-style CLI built on cmd2, psutil, and OS-specific backends."""

from contextlib import contextmanager
import getpass
import json
import shlex
import sys
import threading
import time
from types import FrameType

# Ensure 'from main import ...' resolves inside PyInstaller binaries where __name__ == '__main__'
sys.modules.setdefault("main", sys.modules[__name__])

import cmd2
import psutil
from cmd2 import Cmd2ArgumentParser, with_argparser
from rich.console import Console
from rich.table import Table

from backends import NetworkCommandError, get_backend
from installer import install_self, uninstall_self
from plugins import create_plugin, get_plugin_dir, list_plugins, load_plugins
from profiles import delete_profile, list_profiles, load_profile, save_profile
from updater import APP_VERSION, check_and_update, cleanup_old_binary

json_parser = Cmd2ArgumentParser()
json_parser.add_argument("--json", action="store_true", help="Output result as formatted JSON")

ip_show_parser = Cmd2ArgumentParser()
ip_show_parser.add_argument("target", nargs="?", default=None, help="Optional 'config' to show gateway, DNS, and DHCP")
ip_show_parser.add_argument("interface", nargs="?", default=None, help="Optional interface name when using 'show config'")
ip_show_parser.add_argument("--json", action="store_true", help="Output result as formatted JSON")

ip_set_parser = Cmd2ArgumentParser()
ip_set_parser.add_argument("interface", help="Interface name")
ip_set_parser.add_argument("ip", help="IPv4 address")
ip_set_parser.add_argument("netmask", help="Subnet mask or CIDR prefix")
ip_set_parser.add_argument("gateway", nargs="?", default=None, help="Optional default gateway")
ip_set_parser.add_argument("--confirm", type=int, default=0, help="Auto-revert after N seconds unless Enter is pressed")
ip_set_parser.add_argument("--dry-run", action="store_true", help="Preview OS commands without executing")

wlan_connect_parser = Cmd2ArgumentParser()
wlan_connect_parser.add_argument("ssid", help="Wi-Fi network name (SSID)")
wlan_connect_parser.add_argument("password", nargs="?", default=None, help="Wi-Fi password (optional for saved/open)")
wlan_connect_parser.add_argument("-p", "--passwd", "--ask", "-a", dest="ask", action="store_true", help="Prompt for password securely without shell history")

dry_run_parser = Cmd2ArgumentParser()
dry_run_parser.add_argument("--dry-run", action="store_true", help="Preview OS commands without executing")
dry_run_parser.add_argument("rest", nargs="*", help="Command arguments")

update_parser = Cmd2ArgumentParser()
update_parser.add_argument("--check", action="store_true", help="Only check if a newer release exists")
update_parser.add_argument("--repo", default=None, help="GitHub repo (owner/name) override")

privacy_dns_parser = Cmd2ArgumentParser()
privacy_dns_parser.add_argument("interface", help="Interface name (e.g., Wi-Fi, eth0)")
privacy_dns_parser.add_argument(
    "preset",
    choices=["cloudflare", "quad9", "google", "adguard", "dhcp"],
    help="Privacy DNS preset or 'dhcp' to reset",
)
privacy_dns_parser.add_argument("--dry-run", action="store_true", help="Preview OS commands without executing")


class BaseContextShell(cmd2.Cmd):
    """Base shell with '..', 'up', abbreviations, JSON output, and full Tab-completion."""

    INTERNAL_SKIP = {
        "alias", "edit", "eof", "help", "history", "ipy", "macro",
        "py", "quit", "run_pyscript", "run_script", "shortcuts", "shell", "up",
    }

    def __init__(self, backend, prompt_path: str):
        super().__init__(allow_cli_args=False)
        self.backend = backend
        self.prompt_path = prompt_path
        self.prompt = f"{prompt_path}> "
        self.default_category = "netcli Commands"
        self.hidden_commands.extend([
            "alias", "macro", "run_pyscript", "run_script",
            "edit", "history", "set", "shell", "shortcuts",
        ])

    def output_data(self, payload, text_lines: list[str], as_json: bool = False) -> None:
        if as_json:
            self.poutput(json.dumps(payload, indent=2))
        else:
            for line in text_lines:
                self.poutput(line)

    def output_table(
        self,
        payload,
        headers: list[str],
        rows: list[list[str]],
        title: str | None = None,
        as_json: bool = False,
    ) -> None:
        if as_json:
            self.poutput(json.dumps(payload, indent=2))
            return
        table = Table(title=title, show_header=True, header_style="bold cyan")
        for h in headers:
            table.add_column(h)
        for row in rows:
            table.add_row(*row)
        Console(file=self.stdout, force_terminal=False).print(table)

    @contextmanager
    def _dry_run_if(self, enabled: bool):
        prev = getattr(self.backend, "dry_run", False)
        if enabled:
            self.backend._dry_run_log = []
            self.backend.dry_run = True
        try:
            yield
        finally:
            if enabled:
                for line in getattr(self.backend, "_dry_run_log", []):
                    self.poutput(line)
                self.backend._dry_run_log = []
            self.backend.dry_run = prev

    def _read_command_line(self, prompt: str) -> str:
        """Exit netcli immediately on Ctrl+C at the prompt (matching netsh)."""
        try:
            return super()._read_command_line(prompt)
        except KeyboardInterrupt:
            self.poutput()
            raise SystemExit(0)

    def sigint_handler(self, signum: int, frame: FrameType | None) -> None:
        """Exit netcli on Ctrl+C at the prompt (like netsh); interrupt running commands otherwise."""
        if self.current_command is None:
            sys.stdout.write("\n")
            sys.stdout.flush()
            raise SystemExit(0)
        super().sigint_handler(signum, frame)

    def fail(self, message: str, code: int = 1) -> None:
        """Print an error message and record a non-zero exit code."""
        self.perror(message)
        self.exit_code = code

    def do_up(self, _) -> bool:
        """Return to the parent context."""
        return True

    def get_subcommands(self) -> list[str]:
        cmds = []
        for cmd in self.get_all_commands():
            if cmd in self.INTERNAL_SKIP or cmd.startswith("_"):
                continue
            # Skip cmd2's built-in 'set' unless this shell explicitly defines its own do_set
            if cmd == "set" and getattr(type(self), "do_set", None) is cmd2.Cmd.do_set:
                continue
            cmds.append(cmd)
        return cmds

    def resolve_abbreviation(self, token: str, silent: bool = False) -> str | None:
        commands = self.get_subcommands() + ["quit", "help", "up"]
        if token in commands:
            return token

        matches = [cmd for cmd in commands if cmd.startswith(token)]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            if not silent:
                self.fail(f"Ambiguous command '{token}': matches {', '.join(matches)}")
            return ""
        return None

    def default(self, statement: cmd2.Statement):
        if statement.command == "..":
            return True

        resolved = self.resolve_abbreviation(statement.command)
        if resolved == "":
            return None
        if resolved:
            rebuilt = f"{resolved} {statement.args}".strip()
            return self.onecmd_plus_hooks(rebuilt)

        return super().default(statement)

    def completedefault(self, text: str, line: str, begidx: int, endidx: int) -> list[str]:
        tokens = line[:endidx].split()
        if not tokens:
            return []

        resolved = self.resolve_abbreviation(tokens[0], silent=True)
        if not resolved:
            return []

        complete_fn = getattr(self, f"complete_{resolved}", None)
        if callable(complete_fn):
            rest = line[len(tokens[0]):]
            new_line = f"{resolved}{rest}"
            shift = len(resolved) - len(tokens[0])
            return complete_fn(text, new_line, begidx + shift, endidx + shift)

        return []

    def delegate_completion(
        self, child_shell: "BaseContextShell", text: str, line: str, begidx: int, endidx: int
    ) -> list[str]:
        parts = line[:endidx].split(maxsplit=1)
        sub_line = parts[1] if len(parts) > 1 else ""
        sub_tokens = sub_line.split()

        if not sub_tokens or (len(sub_tokens) == 1 and not line[:endidx].endswith(" ")):
            return [c for c in child_shell.get_subcommands() if c.startswith(text)]

        next_cmd = child_shell.resolve_abbreviation(sub_tokens[0], silent=True) or sub_tokens[0]
        complete_fn = getattr(child_shell, f"complete_{next_cmd}", None)
        if callable(complete_fn):
            new_begidx = max(0, begidx - (len(line) - len(sub_line)))
            new_endidx = max(0, endidx - (len(line) - len(sub_line)))
            return complete_fn(text, sub_line, new_begidx, new_endidx)

        return []


def register_context(parent_cls: type[BaseContextShell], name: str):
    """Class decorator that attaches a child shell as a sub-context on parent_cls."""

    def decorator(child_cls: type[BaseContextShell]):
        def do_subcontext(self: BaseContextShell, statement: cmd2.Statement):
            sub_shell = child_cls(self.backend, f"{self.prompt_path} {name}")
            if statement.args:
                sub_shell.onecmd_plus_hooks(statement.args)
                if sub_shell.exit_code != 0:
                    self.exit_code = sub_shell.exit_code
            else:
                sub_shell.cmdloop()

        def complete_subcontext(
            self: BaseContextShell, text: str, line: str, begidx: int, endidx: int
        ) -> list[str]:
            sub_shell = child_cls(self.backend, f"{self.prompt_path} {name}")
            return self.delegate_completion(sub_shell, text, line, begidx, endidx)

        do_subcontext.__doc__ = child_cls.__doc__ or f"Enter the '{name}' context."
        setattr(parent_cls, f"do_{name}", do_subcontext)
        setattr(parent_cls, f"complete_{name}", complete_subcontext)
        return child_cls

    return decorator


class RootNetShell(BaseContextShell):
    """Top-level netcli shell."""

    def __init__(self):
        super().__init__(backend=get_backend(), prompt_path="netcli")

    def do_install(self, _) -> None:
        """Install netcli into your user PATH so you can run 'netcli' from anywhere."""
        try:
            target_bin, path_updated = install_self()
            self.poutput(f"Installed netcli to: {target_bin}")
            if path_updated:
                self.poutput("Added to your User PATH. Open a new terminal and run 'netcli'.")
            else:
                self.poutput("You can now run 'netcli' from any terminal.")
        except (OSError, RuntimeError) as exc:
            self.fail(str(exc))

    def do_uninstall(self, _) -> None:
        """Remove netcli from your user install directory and PATH."""
        try:
            removed, path_updated = uninstall_self()
            if removed or path_updated:
                self.poutput("Uninstalled netcli from user PATH.")
            else:
                self.poutput("netcli is not currently installed in user PATH.")
        except OSError as exc:
            self.fail(str(exc))

    @with_argparser(json_parser)
    def do_doctor(self, args) -> None:
        """Check admin privileges, native OS tools, and plugin directory health."""
        report = self.backend.doctor()
        report["plugin_dir"] = str(get_plugin_dir())
        report["plugins_loaded"] = len(list_plugins())
        if args.json:
            self.poutput(json.dumps(report, indent=2))
            return
        rows = [
            ["OS", str(report["os"])],
            ["Admin/Root", "YES" if report["is_admin"] else "NO (read-only mode)"],
            ["Plugin Dir", str(report["plugin_dir"])],
        ]
        for tool, ok in report["tools"].items():
            rows.append([f"Tool: {tool}", "OK" if ok else "MISSING"])
        self.output_table(report, ["Check", "Status"], rows, title="netcli doctor")

    def do_version(self, _) -> None:
        """Show the current netcli version."""
        self.poutput(f"netcli v{APP_VERSION}")

    @with_argparser(update_parser)
    def do_update(self, args) -> None:
        """Check GitHub Releases and auto-update netcli (--check, --repo owner/name)."""
        try:
            self.poutput(check_and_update(repo=args.repo, check_only=args.check))
        except RuntimeError as exc:
            self.fail(str(exc))


@register_context(RootNetShell, "interface")
class InterfaceShell(BaseContextShell):
    """Manage network adapters, IP addresses, DNS, and traffic stats."""

    @with_argparser(json_parser)
    def do_show(self, args) -> None:
        """List physical/virtual network adapters."""
        adapters = []
        rows = []
        for iface, stats in psutil.net_if_stats().items():
            status = "UP" if stats.isup else "DOWN"
            adapters.append({"interface": iface, "status": status, "speed_mbps": stats.speed})
            rows.append([iface, status, f"{stats.speed} Mbps", str(stats.mtu)])
        self.output_table(adapters, ["Interface", "Status", "Speed", "MTU"], rows, as_json=args.json)

    @with_argparser(json_parser)
    def do_stats(self, args) -> None:
        """Show RX/TX bytes, packets, errors, and drops per interface."""
        stats = self.backend.get_interface_stats()
        rows = [
            [
                str(s["interface"]),
                str(s["status"]),
                f"{int(s['bytes_recv']) // 1024} KB",
                f"{int(s['bytes_sent']) // 1024} KB",
                f"{s['errin']}/{s['errout']}",
                f"{s['dropin']}/{s['dropout']}",
            ]
            for s in stats
        ]
        self.output_table(
            stats,
            ["Interface", "Status", "RX", "TX", "Err (in/out)", "Drop (in/out)"],
            rows,
            title="Interface Traffic Stats",
            as_json=args.json,
        )

    def do_watch(self, arg: str) -> None:
        """Live RX/TX Mbps bandwidth monitor (Ctrl+C to stop). Usage: watch [interface]"""
        target = arg.strip().strip('"').strip("'") or None
        prev = psutil.net_io_counters(pernic=True)
        self.poutput("Monitoring interface throughput (press Ctrl+C to stop)...")
        try:
            while True:
                time.sleep(1)
                curr = psutil.net_io_counters(pernic=True)
                lines = []
                for iface, io in curr.items():
                    if target and iface != target:
                        continue
                    old = prev.get(iface)
                    if not old:
                        continue
                    rx_mbps = ((io.bytes_recv - old.bytes_recv) * 8) / 1_000_000
                    tx_mbps = ((io.bytes_sent - old.bytes_sent) * 8) / 1_000_000
                    lines.append(f"{iface:<24} RX: {rx_mbps:6.2f} Mbps | TX: {tx_mbps:6.2f} Mbps")
                if lines:
                    self.poutput("\n".join(lines))
                prev = curr
        except KeyboardInterrupt:
            self.poutput("\nStopped watching.")


@register_context(InterfaceShell, "ip")
class InterfaceIpShell(BaseContextShell):
    """View or configure IPv4 addresses."""

    @with_argparser(ip_show_parser)
    def do_show(self, args) -> None:
        """Show IPv4 addresses, or 'show config [iface]' for gateway/DNS/DHCP details."""
        if args.target and args.target.lower() == "config":
            try:
                raw = self.backend.show_ip_config(args.interface)
                lines = [line for line in raw.splitlines() if line.strip()]
                self.output_data({"config": lines}, [raw], as_json=args.json)
            except NetworkCommandError as exc:
                self.fail(str(exc))
            return

        ip_map = self.backend.get_ip_addresses()
        lines = [f"{iface:<18} {', '.join(ips) if ips else 'No IPv4'}" for iface, ips in ip_map.items()]
        self.output_data(ip_map, lines, as_json=args.json)

    @with_argparser(ip_set_parser)
    def do_set(self, args) -> None:
        """Usage: set <interface> <ip> <netmask> [gateway] [--confirm SEC] [--dry-run]"""
        prev_ips = self.backend.get_ip_addresses().get(args.interface, [])
        try:
            with self._dry_run_if(args.dry_run):
                self.poutput(self.backend.set_static_ip(args.interface, args.ip, args.netmask, args.gateway))
        except NetworkCommandError as exc:
            self.fail(str(exc))
            return

        if args.confirm > 0 and not args.dry_run:
            confirmed = threading.Event()
            def _wait_enter() -> None:
                try:
                    input(f"Press Enter within {args.confirm}s to keep new IP (auto-reverting otherwise)...")
                    confirmed.set()
                except EOFError:
                    pass
            t = threading.Thread(target=_wait_enter, daemon=True)
            t.start()
            if not confirmed.wait(timeout=args.confirm):
                self.poutput("\nConfirmation timed out — reverting interface configuration...")
                try:
                    if prev_ips and "/" in prev_ips[0]:
                        old_ip, old_mask = prev_ips[0].split("/", 1)
                        self.poutput(self.backend.set_static_ip(args.interface, old_ip, old_mask))
                    else:
                        self.poutput(self.backend.enable_dhcp(args.interface))
                except NetworkCommandError as exc:
                    self.fail(f"Auto-revert failed: {exc}")

    def do_dhcp(self, arg: str) -> None:
        """Reset interface IP and DNS to automatic DHCP. Usage: dhcp <interface>"""
        try:
            parts = shlex.split(arg)
        except ValueError as exc:
            self.fail(f"Invalid arguments: {exc}")
            return
        if len(parts) != 1:
            self.fail("Usage: dhcp <interface>")
            return
        try:
            self.poutput(self.backend.enable_dhcp(parts[0]))
        except NetworkCommandError as exc:
            self.fail(str(exc))

    def _complete_adapter(self, text: str, line: str, begidx: int) -> list[str]:
        tokens = line[:begidx].split()
        if len(tokens) == 1:
            adapters = list(psutil.net_if_addrs().keys())
            return [a for a in adapters if a.startswith(text)]
        return []

    def complete_set(self, text: str, line: str, begidx: int, endidx: int) -> list[str]:
        return self._complete_adapter(text, line, begidx)

    def complete_dhcp(self, text: str, line: str, begidx: int, endidx: int) -> list[str]:
        return self._complete_adapter(text, line, begidx)


@register_context(InterfaceShell, "dns")
class InterfaceDnsShell(BaseContextShell):
    """Configure DNS resolvers."""

    def do_set(self, arg: str) -> None:
        """Usage: set <interface> <primary_dns> [secondary_dns...]"""
        try:
            parts = shlex.split(arg)
        except ValueError as exc:
            self.fail(f"Invalid arguments: {exc}")
            return
        if len(parts) < 2:
            self.fail("Usage: set <interface> <primary_dns> [secondary_dns...]")
            return
        try:
            self.poutput(self.backend.set_dns(parts[0], parts[1:]))
        except NetworkCommandError as exc:
            self.fail(str(exc))


@register_context(InterfaceShell, "ipv6")
class InterfaceIpv6Shell(BaseContextShell):
    """View or configure IPv6 addresses."""

    @with_argparser(json_parser)
    def do_show(self, args) -> None:
        """Show assigned IPv6 addresses."""
        ip_map = self.backend.get_ipv6_addresses()
        lines = [f"{iface:<18} {', '.join(ips) if ips else 'No IPv6'}" for iface, ips in ip_map.items()]
        self.output_data(ip_map, lines, as_json=args.json)

    def do_set(self, arg: str) -> None:
        """Usage: set <interface> <ipv6/prefix>"""
        try:
            parts = shlex.split(arg)
        except ValueError as exc:
            self.fail(f"Invalid arguments: {exc}")
            return
        if len(parts) != 2:
            self.fail("Usage: set <interface> <ipv6/prefix>")
            return
        try:
            self.poutput(self.backend.set_static_ipv6(parts[0], parts[1]))
        except NetworkCommandError as exc:
            self.fail(str(exc))

    def do_auto(self, arg: str) -> None:
        """Enable automatic IPv6 configuration (SLAAC/DHCPv6). Usage: auto <interface>"""
        try:
            parts = shlex.split(arg)
        except ValueError as exc:
            self.fail(f"Invalid arguments: {exc}")
            return
        if len(parts) != 1:
            self.fail("Usage: auto <interface>")
            return
        try:
            self.poutput(self.backend.enable_ipv6_auto(parts[0]))
        except NetworkCommandError as exc:
            self.fail(str(exc))


@register_context(RootNetShell, "wlan")
class WlanShell(BaseContextShell):
    """Manage wireless networks and saved profiles."""

    def do_profiles(self, _) -> None:
        """List saved Wi-Fi profiles on this machine."""
        try:
            self.poutput(self.backend.list_wifi_profiles())
        except NetworkCommandError as exc:
            self.fail(str(exc))

    @with_argparser(wlan_connect_parser)
    def do_connect(self, args) -> None:
        """Connect to a new or saved Wi-Fi network. Usage: connect <ssid> [password] [-p|--passwd]"""
        password = args.password
        if args.ask and password is None:
            password = getpass.getpass(f"Wi-Fi password for '{args.ssid}': ")
        try:
            self.poutput(self.backend.connect_wifi(args.ssid, password))
        except NetworkCommandError as exc:
            self.fail(str(exc))

    @with_argparser(json_parser)
    def do_scan(self, args) -> None:
        """Scan for nearby Wi-Fi networks."""
        try:
            raw = self.backend.scan_wifi()
            lines = [line for line in raw.splitlines() if line.strip()]
            self.output_data({"scan": lines}, [raw], as_json=args.json)
        except NetworkCommandError as exc:
            self.fail(str(exc))

    def do_disconnect(self, _) -> None:
        """Disconnect from the current Wi-Fi network."""
        try:
            self.poutput(self.backend.disconnect_wifi())
        except NetworkCommandError as exc:
            self.fail(str(exc))

    def do_delete(self, arg: str) -> None:
        """Forget a saved Wi-Fi profile. Usage: delete [profile] <name>"""
        try:
            parts = shlex.split(arg)
        except ValueError as exc:
            self.fail(f"Invalid arguments: {exc}")
            return
        if len(parts) == 2 and parts[0].lower() == "profile":
            name = parts[1]
        elif len(parts) == 1:
            name = parts[0]
        else:
            self.fail("Usage: delete [profile] <name>")
            return
        try:
            self.poutput(self.backend.delete_wifi_profile(name))
        except NetworkCommandError as exc:
            self.fail(str(exc))


@register_context(RootNetShell, "firewall")
class FirewallShell(BaseContextShell):
    """View or configure host firewall port rules."""

    def _parse_port_proto(self, arg: str) -> tuple[int, str] | None:
        parts = arg.split()
        if len(parts) not in (1, 2) or not parts[0].isdigit():
            return None
        port = int(parts[0])
        proto = parts[1].lower() if len(parts) == 2 else "tcp"
        if not (1 <= port <= 65535) or proto not in ("tcp", "udp"):
            return None
        return port, proto

    @with_argparser(json_parser)
    def do_show(self, args) -> None:
        """Display active firewall rules."""
        try:
            raw_rules = self.backend.show_firewall_rules()
            rule_lines = [line for line in raw_rules.splitlines() if line.strip()]
            self.output_data({"rules": rule_lines}, [raw_rules], as_json=args.json)
        except NetworkCommandError as exc:
            self.fail(str(exc))

    def do_allow(self, arg: str) -> None:
        """Usage: allow <port> [tcp|udp]"""
        parsed = self._parse_port_proto(arg)
        if not parsed:
            self.fail("Usage: allow <1-65535> [tcp|udp]")
            return
        try:
            self.poutput(self.backend.allow_port(*parsed))
        except NetworkCommandError as exc:
            self.fail(str(exc))

    def do_block(self, arg: str) -> None:
        """Usage: block <port> [tcp|udp]"""
        parsed = self._parse_port_proto(arg)
        if not parsed:
            self.fail("Usage: block <1-65535> [tcp|udp]")
            return
        try:
            self.poutput(self.backend.block_port(*parsed))
        except NetworkCommandError as exc:
            self.fail(str(exc))

    def do_delete(self, arg: str) -> None:
        """Delete a netcli-managed firewall port rule. Usage: delete <port> [tcp|udp]"""
        parsed = self._parse_port_proto(arg)
        if not parsed:
            self.fail("Usage: delete <1-65535> [tcp|udp]")
            return
        try:
            self.poutput(self.backend.delete_port_rule(*parsed))
        except NetworkCommandError as exc:
            self.fail(str(exc))


@register_context(RootNetShell, "plugin")
class PluginShell(BaseContextShell):
    """Manage external CLI plugins (~/.netcli/plugins/)."""

    @with_argparser(json_parser)
    def do_list(self, args) -> None:
        """List discovered plugins and their load status."""
        items = list_plugins()
        if not items and not args.json:
            self.poutput(f"No plugins found in {get_plugin_dir()}")
            return
        payload = [{"name": name, "loaded": loaded, "path": str(path)} for name, path, loaded in items]
        lines = [f"{name:<18} [{'LOADED' if loaded else 'UNLOADED'}]  {path}" for name, path, loaded in items]
        self.output_data(payload, lines, as_json=args.json)

    def do_reload(self, _) -> None:
        """Reload all plugins from disk without restarting netcli."""
        loaded = load_plugins()
        if loaded:
            self.poutput(f"Reloaded {len(loaded)} plugin(s): {', '.join(loaded)}")
        else:
            self.poutput("No plugins found to reload.")

    def do_create(self, arg: str) -> None:
        """Scaffold a new plugin file. Usage: create <name>"""
        name = arg.strip()
        if not name:
            self.fail("Usage: create <plugin_name>")
            return
        try:
            created_path = create_plugin(name)
            load_plugins()
            self.poutput(f"Created and loaded plugin: {created_path}")
        except (ValueError, FileExistsError) as exc:
            self.fail(str(exc))


@register_context(RootNetShell, "route")
class RouteShell(BaseContextShell):
    """View or configure static IPv4 routing tables."""

    @with_argparser(json_parser)
    def do_show(self, args) -> None:
        """Display IPv4 routing table."""
        try:
            raw = self.backend.show_routes()
            lines = [line for line in raw.splitlines() if line.strip()]
            self.output_data({"routes": lines}, [raw], as_json=args.json)
        except NetworkCommandError as exc:
            self.fail(str(exc))

    def do_add(self, arg: str) -> None:
        """Usage: add <dest/prefix> <gateway> [interface]"""
        try:
            parts = shlex.split(arg)
        except ValueError as exc:
            self.fail(f"Invalid arguments: {exc}")
            return
        if len(parts) not in (2, 3):
            self.fail("Usage: add <dest/prefix> <gateway> [interface]")
            return
        iface = parts[2] if len(parts) == 3 else None
        try:
            self.poutput(self.backend.add_route(parts[0], parts[1], iface))
        except NetworkCommandError as exc:
            self.fail(str(exc))

    def do_delete(self, arg: str) -> None:
        """Usage: delete <dest/prefix>"""
        parts = arg.split()
        if len(parts) != 1:
            self.fail("Usage: delete <dest/prefix>")
            return
        try:
            self.poutput(self.backend.delete_route(parts[0]))
        except NetworkCommandError as exc:
            self.fail(str(exc))


@register_context(RootNetShell, "portproxy")
class PortProxyShell(BaseContextShell):
    """Manage TCP IPv4-to-IPv4 port forwarding rules."""

    @with_argparser(json_parser)
    def do_show(self, args) -> None:
        """Show active portproxy rules."""
        try:
            raw = self.backend.show_portproxy()
            lines = [line for line in raw.splitlines() if line.strip()]
            self.output_data({"portproxy": lines}, [raw], as_json=args.json)
        except NetworkCommandError as exc:
            self.fail(str(exc))

    def do_add(self, arg: str) -> None:
        """Usage: add <listen_addr> <listen_port> <connect_addr> <connect_port>"""
        parts = arg.split()
        if len(parts) != 4:
            self.fail("Usage: add <listen_addr> <listen_port> <connect_addr> <connect_port>")
            return
        try:
            self.poutput(self.backend.add_portproxy(parts[0], int(parts[1]), parts[2], int(parts[3])))
        except (ValueError, NetworkCommandError) as exc:
            self.fail(str(exc))

    def do_delete(self, arg: str) -> None:
        """Usage: delete <listen_addr> <listen_port>"""
        parts = arg.split()
        if len(parts) != 2:
            self.fail("Usage: delete <listen_addr> <listen_port>")
            return
        try:
            self.poutput(self.backend.delete_portproxy(parts[0], int(parts[1])))
        except (ValueError, NetworkCommandError) as exc:
            self.fail(str(exc))


@register_context(RootNetShell, "winhttp")
class WinHttpShell(BaseContextShell):
    """View, set, or reset system HTTP proxy settings."""

    @with_argparser(json_parser)
    def do_show(self, args) -> None:
        """Show current system proxy configuration."""
        try:
            raw = self.backend.show_proxy()
            lines = [line for line in raw.splitlines() if line.strip()]
            self.output_data({"proxy": lines}, [raw], as_json=args.json)
        except NetworkCommandError as exc:
            self.fail(str(exc))

    def do_set(self, arg: str) -> None:
        """Usage: set <host:port> [bypass_list]"""
        try:
            parts = shlex.split(arg)
        except ValueError as exc:
            self.fail(f"Invalid arguments: {exc}")
            return
        if len(parts) not in (1, 2):
            self.fail("Usage: set <host:port> [bypass_list]")
            return
        bypass = parts[1] if len(parts) == 2 else None
        try:
            self.poutput(self.backend.set_proxy(parts[0], bypass))
        except NetworkCommandError as exc:
            self.fail(str(exc))

    def do_reset(self, _) -> None:
        """Reset system proxy to direct access."""
        try:
            self.poutput(self.backend.reset_proxy())
        except NetworkCommandError as exc:
            self.fail(str(exc))


@register_context(RootNetShell, "reset")
class ResetShell(BaseContextShell):
    """Reset OS network stacks (IP stack and Winsock/DNS cache)."""

    def do_ip(self, _) -> None:
        """Reset the TCP/IP stack (netsh int ip reset)."""
        try:
            self.poutput(self.backend.reset_ip_stack())
        except NetworkCommandError as exc:
            self.fail(str(exc))

    def do_winsock(self, _) -> None:
        """Reset Winsock catalog / flush DNS cache (netsh winsock reset)."""
        try:
            self.poutput(self.backend.reset_winsock())
        except NetworkCommandError as exc:
            self.fail(str(exc))


@register_context(RootNetShell, "diag")
class DiagShell(BaseContextShell):
    """Network diagnostics: connectivity check, listening ports, ping, trace, DNS."""

    @with_argparser(json_parser)
    def do_check(self, args) -> None:
        """Run a connectivity health check (link, internet ping, DNS)."""
        report = self.backend.diag_check()
        rows = [
            ["Active Interfaces", ", ".join(report["active_interfaces"]) or "None"],
            ["Link Up", "PASS" if report["link_up"] else "FAIL"],
            ["Internet Ping (1.1.1.1)", "PASS" if report["internet_ping"] else "FAIL"],
            ["DNS Resolution (example.com)", "PASS" if report["dns_resolution"] else "FAIL"],
        ]
        self.output_table(report, ["Check", "Result"], rows, title="Connectivity Diagnostics", as_json=args.json)

    @with_argparser(json_parser)
    def do_ports(self, args) -> None:
        """List listening TCP/UDP ports with owning process name and PID."""
        try:
            ports = self.backend.get_listening_ports()
        except NetworkCommandError as exc:
            self.fail(str(exc))
            return
        rows = [[str(p["proto"]), str(p["address"]), str(p["pid"]), str(p["process"])] for p in ports]
        self.output_table(ports, ["Proto", "Address", "PID", "Process"], rows, title="Listening Ports", as_json=args.json)

    def do_ping(self, arg: str) -> None:
        """Ping a host. Usage: ping <host>"""
        host = arg.strip()
        if not host:
            self.fail("Usage: ping <host>")
            return
        try:
            self.poutput(self.backend.ping_host(host))
        except NetworkCommandError as exc:
            self.fail(str(exc))

    def do_trace(self, arg: str) -> None:
        """Traceroute to a host. Usage: trace <host>"""
        host = arg.strip()
        if not host:
            self.fail("Usage: trace <host>")
            return
        try:
            self.poutput(self.backend.traceroute_host(host))
        except NetworkCommandError as exc:
            self.fail(str(exc))

    def do_lookup(self, arg: str) -> None:
        """DNS lookup. Usage: lookup <domain> [dns_server]"""
        parts = arg.split()
        if len(parts) not in (1, 2):
            self.fail("Usage: lookup <domain> [dns_server]")
            return
        server = parts[1] if len(parts) == 2 else None
        try:
            results = self.backend.dns_lookup(parts[0], server)
            for line in results:
                self.poutput(line)
        except NetworkCommandError as exc:
            self.fail(str(exc))

    @with_argparser(json_parser)
    def do_myip(self, args) -> None:
        """Show your currently visible public IP address."""
        try:
            ip = self.backend.get_public_ip()
            self.output_data({"public_ip": ip}, [f"Public IP: {ip}"], as_json=args.json)
        except NetworkCommandError as exc:
            self.fail(str(exc))


@register_context(RootNetShell, "profile")
class ProfileShell(BaseContextShell):
    """Save, apply, list, and delete network configuration presets."""

    @with_argparser(json_parser)
    def do_list(self, args) -> None:
        """List saved network profiles."""
        items = list_profiles()
        rows = [
            [
                str(p.get("name", "")),
                str(p.get("interface", "")),
                f"{p.get('ip', '')}/{p.get('netmask', '')}",
                str(p.get("gateway") or "-"),
                ", ".join(p.get("dns") or []) or "-",
            ]
            for p in items
        ]
        self.output_table(items, ["Profile", "Interface", "IP/Mask", "Gateway", "DNS"], rows, as_json=args.json)

    def do_save(self, arg: str) -> None:
        """Save a network preset. Usage: save <name> <interface> <ip> <mask> [gateway] [dns...]"""
        try:
            parts = shlex.split(arg)
        except ValueError as exc:
            self.fail(f"Invalid arguments: {exc}")
            return
        if len(parts) < 4:
            self.fail("Usage: save <name> <interface> <ip> <mask> [gateway] [dns...]")
            return
        name, iface, ip, mask = parts[0], parts[1], parts[2], parts[3]
        gw = parts[4] if len(parts) >= 5 else None
        dns = parts[5:] if len(parts) >= 6 else []
        try:
            self.backend.validate_ipv4(ip, "IPv4 address")
            self.backend.validate_netmask(mask)
            if gw:
                self.backend.validate_ipv4(gw, "gateway")
            for d in dns:
                self.backend.validate_ipv4(d, "DNS server")
            path = save_profile(name, iface, ip, mask, gw, dns)
            self.poutput(f"Saved profile '{name}' to {path}")
        except (ValueError, NetworkCommandError) as exc:
            self.fail(str(exc))

    def do_apply(self, arg: str) -> None:
        """Apply a saved profile. Usage: apply <name> [--dry-run]"""
        parts = arg.split()
        dry_run = "--dry-run" in parts
        names = [p for p in parts if p != "--dry-run"]
        if len(names) != 1:
            self.fail("Usage: apply <name> [--dry-run]")
            return
        try:
            p = load_profile(names[0])
            with self._dry_run_if(dry_run):
                self.poutput(self.backend.set_static_ip(p["interface"], p["ip"], p["netmask"], p.get("gateway")))
                if p.get("dns"):
                    self.poutput(self.backend.set_dns(p["interface"], p["dns"]))
        except (FileNotFoundError, ValueError, NetworkCommandError) as exc:
            self.fail(str(exc))

    def do_delete(self, arg: str) -> None:
        """Delete a saved profile. Usage: delete <name>"""
        name = arg.strip()
        if not name:
            self.fail("Usage: delete <name>")
            return
        try:
            path = delete_profile(name)
            self.poutput(f"Deleted profile: {path}")
        except (FileNotFoundError, ValueError) as exc:
            self.fail(str(exc))


PRIVACY_DNS_PRESETS = {
    "cloudflare": ["1.1.1.1", "1.0.0.1"],
    "quad9": ["9.9.9.9", "149.112.112.112"],
    "google": ["8.8.8.8", "8.8.4.4"],
    "adguard": ["94.140.14.14", "94.140.15.15"],
}


@register_context(RootNetShell, "privacy")
class PrivacyShell(BaseContextShell):
    """Safe-browsing privacy presets (privacy DNS and public IP check)."""

    @with_argparser(privacy_dns_parser)
    def do_dns(self, args) -> None:
        """Switch DNS to a privacy preset (cloudflare|quad9|google|adguard|dhcp)."""
        try:
            with self._dry_run_if(args.dry_run):
                if args.preset == "dhcp":
                    self.poutput(self.backend.reset_dns(args.interface))
                else:
                    servers = PRIVACY_DNS_PRESETS[args.preset]
                    self.poutput(self.backend.set_dns(args.interface, servers))
        except NetworkCommandError as exc:
            self.fail(str(exc))

    @with_argparser(json_parser)
    def do_ip(self, args) -> None:
        """Show your currently visible public IP address (verify VPN/proxy masking)."""
        try:
            ip = self.backend.get_public_ip()
            self.output_data({"public_ip": ip}, [f"Public IP: {ip}"], as_json=args.json)
        except NetworkCommandError as exc:
            self.fail(str(exc))


TOP_LEVEL_HELP = """netcli - Cross-platform netsh-style network CLI

Usage:
  netcli                         Start interactive shell (netcli>)
  netcli <command> [args...]     Run a one-line command and exit
  netcli -h | --help             Show this help message

Contexts & Commands:
  interface show|stats|watch                 List adapters, traffic stats, or live Mbps
  interface ip show [config [iface]] [--json] Show IPv4 addresses or gateway/DNS/DHCP
  interface ip set <iface> <ip> <mask> [gw]  Set static IPv4 (--confirm N, --dry-run)
  interface ip dhcp <iface>                  Reset IPv4 & DNS to DHCP
  interface ipv6 show|set|auto               Manage IPv6 addresses
  interface dns set <iface> <dns...>         Set DNS servers
  wlan profiles|scan|disconnect|delete       Manage Wi-Fi profiles and connections
  wlan connect <ssid> [password] [--passwd]  Connect to Wi-Fi (inline or masked prompt)
  firewall show|allow|block|delete           Manage inbound port rules
  route show|add|delete                      Manage static IPv4 routes
  portproxy show|add|delete                  Manage TCP port forwarding
  winhttp show|set|reset                     Manage system HTTP proxy
  reset ip|winsock                           Reset TCP/IP stack or Winsock/DNS cache
  diag check|ports|myip|ping|trace|lookup    Connectivity diagnostics & public IP
  privacy dns <iface> <preset|dhcp> | ip     Privacy DNS (or 'dhcp' reset) & public IP
  profile list|save|apply|delete             Save and switch network config presets
  doctor [--json]                            Check privileges and native OS tools
  plugin list|create|reload                  Manage ~/.netcli/plugins/
  install | uninstall                        Add or remove netcli from User PATH
  update [--check] [--repo owner/repo]       Auto-update netcli from GitHub Releases
  version                                    Show current netcli version
  help [command]                             Show detailed help for a command

Tips:
  - Abbreviate any unambiguous command (e.g. 'netcli int ip sh --json').
  - Inside interactive mode, type '..' or 'up' to return to the parent context.
"""


def run_cli(argv: list[str] | None = None) -> int:
    cleanup_old_binary()
    args = sys.argv[1:] if argv is None else argv
    if args in (["-h"], ["--help"]):
        print(TOP_LEVEL_HELP)
        return 0
    if args in (["-v"], ["--version"]):
        print(f"netcli v{APP_VERSION}")
        return 0
    load_plugins()
    app = RootNetShell()
    if args:
        command = " ".join(shlex.quote(arg) for arg in args)
        app.onecmd_plus_hooks(command)
        return app.exit_code
    return app.cmdloop()


if __name__ == "__main__":
    sys.exit(run_cli())
