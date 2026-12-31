"""Unofficial, single-application FreeRDP launcher for Magaya Explorer."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import zipfile


# GoDaddy's published DER fingerprints, https://certs.godaddy.com/repository/
# Both are intermediate certificates. The trust anchor remains the OS's G2 root.
CHAIN = {
    "gd_tls_root-r1-cross-g2.crt": "7bcb0f2f2d1031a6af8d61baa835d2835a3b8bcc26d94a3b048b1655fb81298c",
    "gd_tls_issuing_dv-r1v1.crt": "7a43bc7747d0633fbd90ff900c9242417c027dbdca05af72da9a70e3518dbe2e",
}


def checked_certificate(name, data):
    if hashlib.sha256(data).hexdigest() != CHAIN[name]:
        raise ValueError("Unexpected GoDaddy certificate. Check the launcher package.")
    return data


def client_environment(archive, directory):
    # Construct a per-process CA file. Never change the user's trust store.
    system_ca = ssl.get_default_verify_paths().cafile
    if not system_ca:
        raise ValueError("Cannot find the system CA bundle. Check ca-certificates.")
    ca = Path(directory) / "chain.pem"
    with ca.open("wb") as out, zipfile.ZipFile(archive) as bundle:
        out.write(Path(system_ca).read_bytes() + b"\n")
        for name in CHAIN:
            der = checked_certificate(name, bundle.read(name))
            out.write(ssl.DER_cert_to_PEM_cert(der).encode("ascii"))
    return dict(os.environ, SSL_CERT_FILE=str(ca))


def validate(route):
    if not isinstance(route, dict) or set(route) != {"host", "gateway", "broker"}:
        raise ValueError("Expected exactly three routing fields.")
    if not all(isinstance(value, str) for value in route.values()):
        raise ValueError("Invalid route data.")
    for key in ("host", "gateway"):
        if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.magayacloud\.com",
                            route[key], re.ASCII | re.IGNORECASE):
            raise ValueError(f"Unexpected {key} domain. Check with Magaya support.")
    if not re.fullmatch(r"tsv://MS Terminal Services Plugin\.1\.[A-Za-z0-9_-]{1,128}",
                        route["broker"]):
        raise ValueError("Unexpected broker format. Check for an updated profile.")
    return route


def read_profile(path):
    return parse_profile(path.read_bytes())


def parse_profile(raw):
    encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    fields = {}
    for line in raw.decode(encoding).splitlines():
        if not line.strip():
            continue
        key, kind, value = line.split(":", 2)
        key = key.strip().lower()
        if key in fields:
            raise ValueError("Duplicate RDP field.")
        fields[key] = (kind, value)

    expected = {
        "remoteapplicationmode": ("i", "1"),
        "remoteapplicationprogram": ("s", "||ExpExpl"),
        "remoteapplicationcmdline": ("s", ""),
        "server port": ("i", "3389"),
    }
    for key, pair in expected.items():
        if fields.get(key) != pair:
            raise ValueError(f"Unexpected or missing {key}. Use the Magaya Explorer profile.")
    if fields.get("gatewayusagemethod") not in (("i", "1"), ("i", "2")):
        raise ValueError("Expected an RD Gateway profile.")
    route = {}
    for name, key in (("host", "full address"), ("gateway", "gatewayhostname"),
                      ("broker", "loadbalanceinfo")):
        kind, value = fields.get(key, ("", ""))
        if kind != "s":
            raise ValueError(f"Missing RDP string field {key}.")
        route[name] = value
    return validate(route)


def build(profile, output):
    if profile is None:
        route = None
    elif profile.suffix.lower() == ".pyz":
        # Rebuild from trusted local source, never run code from the input archive.
        with zipfile.ZipFile(profile) as previous:
            with previous.open("route.json") as stream:
                data = stream.read(4097)
            if len(data) > 4096:
                raise ValueError("Oversized connection profile.")
            route = json.loads(data)
            if route is not None:
                validate(route)
    else:
        route = read_profile(profile)
    # No original file, signscope, account, credentials, or arbitrary RDP directives.
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        archive = Path(tmp) / "launcher.pyz"
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("__main__.py", Path(__file__).read_bytes())
            bundle.writestr("desktop.py", Path(__file__).with_name("desktop.py").read_bytes())
            bundle.writestr("discovery.py", Path(__file__).with_name("discovery.py").read_bytes())
            bundle.writestr("attachments.py", Path(__file__).with_name("attachments.py").read_bytes())
            bundle.writestr("mgview.c", Path(__file__).with_name("mgview.c").read_bytes())
            bundle.writestr("mgdrop.c", Path(__file__).with_name("mgdrop.c").read_bytes())
            bundle.writestr("magaya-explorer.svg", Path(__file__).with_name("magaya-explorer.svg").read_bytes())
            bundle.writestr("route.json", json.dumps(route))
            for name in CHAIN:
                data = Path(__file__).with_name(name).read_bytes()
                bundle.writestr(name, checked_certificate(name, data))
        archive.chmod(0o600)
        archive.replace(output)


def exchange_folder():
    folder = Path.home() / "Magaya-Exchange"
    if folder.is_symlink() or any(c in str(folder) for c in ',\r\n"'):
        raise ValueError("Use a plain local Magaya-Exchange directory.")
    folder.mkdir(mode=0o700, exist_ok=True)
    return folder


def get_command(route, username, clipboard=False, printers=False, exchange=False):
    validate(route)
    if not re.fullmatch(r"[\w.@+\\-]{1,200}", username):
        raise ValueError("Enter the full cloud username, with no spaces.")
    # Force gateway transport even when the Windows profile requests auto-detection.
    command = [
        "xfreerdp3", "/v:" + route["host"] + ":3389",
        "/gateway:g:" + route["gateway"] + ",usage-method:direct",
        "/load-balance-info:" + route["broker"],
        "/app:program:||ExpExpl,name:Magaya Explorer",
        "/u:" + username, "/cert:deny", "/sec:nla", "-grab-keyboard",
        "/clipboard:use-selection:CLIPBOARD,direction-to:all,files-to:off" if clipboard else "-clipboard",
    ]
    if printers:
        command.append("/printer")
    if exchange:
        command.append("/drive:Exchange," + str(exchange_folder()))
    return command


def desktop_entry(home):
    if not re.fullmatch(r"/[\w ./-]+", str(home)):
        raise ValueError("This home path needs a manual desktop entry.")
    return (
        "[Desktop Entry]\nType=Application\nName=Magaya Explorer\n"
        "Icon=magaya-explorer\nCategories=Office;\n"
        "Comment=Connect to Magaya Cloud\n"
        f'Exec=python3 -I "{home}/.local/share/magaya-explorer/launcher.pyz" --gui\n'
        "Terminal=false\n")


def install(archive):
    home = Path.home()
    entry_text = desktop_entry(home)
    target = home / ".local/share/magaya-explorer/launcher.pyz"
    entry = home / ".local/share/applications/magaya-explorer.desktop"
    icon = home / ".local/share/icons/hicolor/scalable/apps/magaya-explorer.svg"
    with zipfile.ZipFile(archive) as bundle:
        artwork = bundle.read("magaya-explorer.svg")
        drop_source = bundle.read("mgdrop.c")
    icon.parent.mkdir(parents=True, exist_ok=True)
    icon.write_bytes(artwork)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    entry.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        if sys.platform.startswith("linux"):
            helper = Path(tmp) / "mgdrop"
            try:
                subprocess.run(["cc", "-O2", "-Wall", "-Wextra", "-x", "c", "-",
                                "-lX11", "-o", str(helper)], input=drop_source, check=True)
                helper.chmod(0o700)
                helper.replace(target.parent / "mgdrop")
            except (OSError, subprocess.CalledProcessError):
                print("Could not build drop support. Install gcc and libx11 and rerun --install.")
        copy = Path(tmp) / "launcher.pyz"
        shutil.copyfile(archive, copy)
        copy.chmod(0o600)
        copy.replace(target)
    entry.write_text(entry_text, encoding="utf-8")
    for mode, title, desc in (
        ("settings", "Magaya Settings", "Manage saved sign-in and sharing"),
        ("attachments", "Magaya Attachments", "Open files saved from Magaya to the Exchange drive"),
    ):
        extra = entry_text.replace("Name=Magaya Explorer", "Name=" + title).replace(
            "Connect to Magaya Cloud", desc).replace("--gui", "--" + mode)
        (entry.parent / f"magaya-{mode}.desktop").write_text(extra, encoding="utf-8")
    print("Installed Magaya Explorer in your application menu. No connection started.")


def main():
    archive = Path(sys.argv[0]).resolve()
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--check", action="store_true", help="validate offline")
    actions.add_argument("--install", action="store_true", help="add an Omarchy menu entry")
    actions.add_argument("--build-cloud", action="store_true",
                         help="discover Explorer at sign-in" if archive.suffix == ".py" else argparse.SUPPRESS)
    actions.add_argument("--build", type=Path, metavar="PROFILE",
                         help="package a trusted Explorer .rdp or reuse a .pyz route" if archive.suffix == ".py" else argparse.SUPPRESS)
    parser.add_argument("--clipboard", action="store_true", help="share clipboard except files")
    parser.add_argument("--printers", action="store_true", help="request printer redirection")
    parser.add_argument("--exchange", action="store_true", help="share ~/Magaya-Exchange read/write")
    actions.add_argument("--gui", action="store_true", help="show the desktop sign-in window")
    actions.add_argument("--settings", action="store_true", help="manage saved login and sharing")
    actions.add_argument("--attachments", action="store_true", help="open the attachment folder")
    args = parser.parse_args()
    if args.build or args.build_cloud:
        if archive.suffix != ".py":
            parser.error("Build using the source script magaya.py.")
        build(args.build, Path("Magaya-Omarchy.pyz"))
        print("Created Magaya-Omarchy.pyz.")
        return 0
    if archive.suffix != ".pyz":
        parser.error("Build with --build-cloud or --build PROFILE first, then run the .pyz file.")
    with zipfile.ZipFile(archive) as bundle:
        route = json.loads(bundle.read("route.json"))
        if route is not None:
            validate(route)
    if args.check:
        if route is None:
            print("Cloud discovery enabled. No login attempted.")
            if sys.platform.startswith("linux"):
                try:
                    import requests_ntlm
                except ImportError:
                    print("Install python-requests-ntlm for cloud sign-in.")
        else:
            get_command(route, "test@example.invalid")
            print("Magaya Explorer profile and command validated offline. No login attempted.")
        if sys.platform.startswith("linux"):
            for name in ("xfreerdp3",):
                print(name, "found" if shutil.which(name) else "missing")
            try:
                from desktop import gtk_modules
                gtk_modules()
                print("Desktop libraries found")
            except (ImportError, ValueError):
                print("Install python-gobject, gtk4 and libadwaita for desktop mode.")
            print("X11 display", "set" if os.getenv("DISPLAY") else "missing")
        return 0
    if args.attachments:
        return subprocess.run(["gio", "open", str(exchange_folder())], check=False).returncode
    if args.gui or args.settings or (route is None and not args.install):
        if args.clipboard or args.exchange or args.printers:
            parser.error("Terminal sharing flags require a fixed profile. Use Magaya Settings for desktop sharing.")
        from desktop import run
        return run(archive, route, get_command, client_environment, args.settings, parse_profile)
    if not sys.platform.startswith("linux") or not shutil.which("xfreerdp3"):
        raise ValueError("Run on Linux with the Arch freerdp package installed.")
    if args.install:
        if args.clipboard or args.exchange or args.printers:
            parser.error("Sharing flags are per session. Omit them during installation.")
        install(archive)
        return 0
    if not os.getenv("DISPLAY"):
        raise ValueError("Start from a graphical session with XWayland enabled.")
    print(f'Magaya Explorer via {route["gateway"]} to {route["host"]}')
    print("Use your full cloud login, often NETWORKID.username@magayacloud.com.")
    user = input("Cloud username: ").strip()
    command = get_command(route, user, args.clipboard, args.printers, args.exchange)
    # FreeRDP owns the password prompt. Never pass a password on the command line.
    with tempfile.TemporaryDirectory() as tmp:
        env = client_environment(archive, tmp)
        status = subprocess.run(command, check=False, env=env).returncode
    if status:
        print(f"FreeRDP exited with status {status}. Check the message above.", file=sys.stderr)
    return status


if __name__ == "__main__":
    try:
        result = main()
    except (ValueError, OSError, KeyError, zipfile.BadZipFile) as exc:
        print(f"Magaya launcher: {exc}", file=sys.stderr)
        result = 1
    except (KeyboardInterrupt, EOFError):
        result = 130
    sys.exit(result)
