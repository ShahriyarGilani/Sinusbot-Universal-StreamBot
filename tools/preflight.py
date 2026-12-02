#!/usr/bin/env python3
"""Read-only readiness check for a fresh Ubuntu 24.04 StreamBot host.

No package installs, network requests, service changes, credential reads or
firewall changes. This is a prerequisite check, not an installer.
"""
import argparse
import ipaddress
import json
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import sys

TARGETS = (
    "/opt/universal-streambot",
    "/var/cache/universal-streambot",
    "/var/lib/universal-streambot-telegram",
    "/opt/sinusbot/scripts/universal-streambot.js",
    "/etc/systemd/system/universal-streambot.service",
    "/etc/systemd/system/universal-streambot.service.d",
    "/etc/systemd/system/usb-egress.service",
    "/etc/systemd/system/usb-telegram.socket",
    "/etc/systemd/system/usb-telegram@.service",
    "/etc/usb-egress.nft",
    "/usr/local/sbin/usb-egress-load",
    "/run/usb-telegram.sock",
)
COMMANDS = ("python3", "ffmpeg", "ffprobe", "nft", "ip", "ss",
            "systemctl", "runuser", "useradd", "userdel")
UNITS = ("universal-streambot.service", "usb-egress.service",
         "usb-telegram.socket", "usb-telegram@.service")

def run(*args):
    try:
        p = subprocess.run(args, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           text=True, timeout=5, check=False)
        return p.returncode, p.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return 127, ""

def os_release(raw):
    values = {}
    for line in raw.splitlines():
        if "=" in line and not line.startswith("#"):
            key, value = line.split("=", 1)
            values[key] = value.strip().strip('"').strip("'")
    return values.get("ID") == "ubuntu" and values.get("VERSION_ID") == "24.04"

def dns_supported(raw):
    servers = []
    for line in raw.splitlines():
        fields = line.split()
        if len(fields) >= 2 and fields[0] == "nameserver":
            try:
                addr = ipaddress.ip_address(fields[1])
            except ValueError:
                return False
            if str(addr) not in ("127.0.0.53", "127.0.0.54") and (
                not addr.is_global or addr.is_multicast or addr.is_reserved
                or getattr(addr, "ipv4_mapped", None) is not None
            ):
                return False
            servers.append(addr)
    return bool(servers)

def path_exists(path):
    p = Path(path)
    return p.exists() or p.is_symlink()

def account_exists(name):
    try:
        pwd.getpwnam(name)
        return True
    except KeyError:
        return False

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="machine-readable results, without host-specific identifiers")
    args = parser.parse_args()
    checks = []
    def add(name, passed):
        checks.append({"check": name, "pass": bool(passed)})
    add("root privileges for future install", os.geteuid() == 0)
    try:
        add("Ubuntu 24.04", os_release(Path("/etc/os-release").read_text()))
    except OSError:
        add("Ubuntu 24.04", False)
    add("Python 3.12 or newer", sys.version_info >= (3, 12))
    add("systemd runtime", Path("/run/systemd/system").is_dir())
    add("cgroup v2", Path("/sys/fs/cgroup/cgroup.controllers").is_file())
    for name in COMMANDS:
        add("command: " + name, shutil.which(name) is not None)
    add("SinusBot scripts directory", Path("/opt/sinusbot/scripts").is_dir())
    add("SinusBot active", run("systemctl", "is-active", "sinusbot.service") == (0, "active"))
    code, identity = run("systemctl", "show", "sinusbot.service", "-p", "User", "--value")
    add("SinusBot dedicated service user", code == 0 and identity == "sinusbot" and account_exists("sinusbot"))
    add("no existing StreamBot paths", not any(path_exists(p) for p in TARGETS))
    add("no existing StreamBot account", not account_exists("usb-engine"))
    for unit in UNITS:
        code, state = run("systemctl", "show", unit, "-p", "LoadState", "--value")
        # A failed query is not evidence that the unit is absent.
        add("unit absent: " + unit, state == "not-found")
    code, tables = run("nft", "-j", "list", "tables")
    try:
        rows = json.loads(tables)["nftables"] if code == 0 else None
        add("no existing StreamBot nft table", isinstance(rows, list) and not any(
            x.get("table", {}).get("family") == "inet" and
            x.get("table", {}).get("name") == "usb_egress" for x in rows))
    except (KeyError, ValueError, TypeError, AttributeError):
        add("no existing StreamBot nft table", False)
    code, listeners = run("ss", "-H", "-ltn", "sport = :18765")
    add("engine TCP port available", code == 0 and not listeners)
    code, routes = run("ip", "-j", "-4", "route", "show", "default")
    try:
        rows = json.loads(routes) if code == 0 else None
        add("single IPv4 default interface", isinstance(rows, list) and len(rows) == 1
            and isinstance(rows[0].get("dev"), str) and bool(rows[0]["dev"]))
    except (ValueError, TypeError, AttributeError):
        add("single IPv4 default interface", False)
    try:
        add("supported DNS configuration", dns_supported(Path("/etc/resolv.conf").read_text()))
    except OSError:
        add("supported DNS configuration", False)
    add("Deno available", shutil.which("deno") is not None)
    code, _ = run(sys.executable, "-m", "venv", "--help")
    add("Python venv module", code == 0)
    ready = all(x["pass"] for x in checks)
    if args.json:
        print(json.dumps({"preflight_passed": ready, "checks": checks}, indent=2))
    else:
        for x in checks:
            print(("PASS" if x["pass"] else "BLOCKED") + ": " + x["check"])
        print("PREFLIGHT PASSED" if ready else "PREFLIGHT BLOCKED; NO CHANGES MADE")
    return 0 if ready else 1

if __name__ == "__main__":
    raise SystemExit(main())
