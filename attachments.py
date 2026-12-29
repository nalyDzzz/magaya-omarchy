"""Local document viewing, export and uploads for Magaya RemoteApp channels."""

import http.client
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import socket
import socketserver
import struct
import stat
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET
import zipfile
import zlib


PLUGIN = Path("/usr/lib/freerdp3/libmgview-client.so")
MAX_FILE = 64 * 1024 * 1024
MAX_SESSION = 512 * 1024 * 1024
LABELS = {".pdf": "PDF", ".xlsx": "Excel workbook", ".docx": "Word document"}
OFFICE_PARTS = {
    ".xlsx": ("xl/workbook.xml", "spreadsheetml.sheet"),
    ".docx": ("word/document.xml", "wordprocessingml.document"),
}


def trace(*items):
    if os.environ.get("MAGAYA_VIEW_DEBUG") == "1":
        try:
            print("Attachment channel:", *items, flush=True)
        except OSError:
            pass


def export_name(data):
    text = data.partition(b"\0")[0].decode("cp1252")
    if not re.search(r'\bsave\b', text, re.I):
        return None
    # Derive only a display name. The destination is always the local exchange.
    for item in re.findall(r'"([^"]+)"|([^ "]+)', text):
        value = (item[0] or item[1]).split("=", 1)[-1].replace("\\", "/").split("/")[-1]
        if re.fullmatch(r"[\w ()+,.-]{1,150}\.(pdf|xlsx?|docx?|csv|txt|png|jpe?g|zip)", value, re.I):
            return value.lstrip(". ")
    return "Magaya-export.pdf"


def save_copy(source, folder, name):
    if not folder or folder.is_symlink():
        raise ValueError("Exchange is disabled")
    if name.lower().endswith(".pdf"):
        with source.open("rb") as stream:
            if stream.read(5) != b"%PDF-":
                raise ValueError("Invalid PDF")
    # Publish the completed file without ever replacing an existing entry.
    with tempfile.TemporaryDirectory(dir=folder) as stage:
        copy = Path(stage) / "export"
        shutil.copyfile(source, copy)
        copy.chmod(0o600)
        for i in range(100):
            dest = folder / name
            if i:
                dest = dest.with_stem(f"{dest.stem} ({i})")
            try:
                os.link(copy, dest)
                return
            except FileExistsError:
                continue
        raise ValueError("Too many copies")


def fields(payload):
    text = payload.split(b"\0", 1)[0].decode("cp1252")
    args = shlex.split(text, posix=True)
    values = dict(item.split("=", 1) for item in args)
    if len(args) != 2 or set(values) != {"filename", "url"}:
        raise ValueError("Invalid file request")
    return values["filename"], values["url"]


def download(url, output):
    # Never pass a download URL to a browser, shell, log, or process argument.
    parts = urlsplit(url)
    if (parts.scheme != "https" or parts.fragment or not parts.path.startswith("/")
            or not re.fullmatch(r"[a-z0-9]{3,24}\.blob\.core\.windows\.net", parts.netloc)
            or any(ord(c) <= 32 or ord(c) > 126 for c in url)):
        raise ValueError("Unrecognized download location")
    conn = http.client.HTTPSConnection(parts.netloc, timeout=6)
    deadline = time.monotonic() + 12
    try:
        conn.request("GET", parts.path + ("?" + parts.query if parts.query else ""))
        response = conn.getresponse()
        if response.status != 200 or not response.length or response.length > MAX_FILE:
            trace("download refused", response.status)
            raise ValueError("Download failed")
        remaining = response.length
        while remaining:
            chunk = response.read1(min(remaining, 65536))
            if not chunk or time.monotonic() > deadline:
                raise ValueError("Incomplete download")
            output.write(chunk)
            remaining -= len(chunk)
    finally:
        conn.close()


def valid_document(path):
    """Check the selected format before handing a local file to the desktop."""
    suffix = path.suffix.lower()
    try:
        if (suffix not in LABELS or path.parent.is_symlink() or path.is_symlink()
                or not path.is_file() or path.stat().st_size > MAX_FILE):
            return False
        with path.open("rb") as stream:
            header = stream.read(5)
            if suffix == ".pdf":
                return header == b"%PDF-"
            if not header.startswith(b"PK\x03\x04"):
                return False
            # Inspect the package without extracting any remote file paths.
            with zipfile.ZipFile(stream) as package:
                main, kind = OFFICE_PARTS[suffix]
                entries = package.infolist()
                if (len(entries) > 10000 or sum(i.file_size for i in entries) > 512 * 1024**2
                        or len({i.filename for i in entries}) != len(entries)
                        or any(i.flag_bits & 1 or "vba" in i.filename.lower() or
                               "/macrosheets/" in i.filename.lower() for i in entries)
                        or not package.getinfo(main).file_size
                        or package.getinfo("[Content_Types].xml").file_size > 1024**2):
                    return False
                content = package.read("[Content_Types].xml")
                if b"<!DOCTYPE" in content or b"\0" in content:
                    return False
                types = ET.fromstring(content)
                expected = f"application/vnd.openxmlformats-officedocument.{kind}.main+xml"
                found = []
                for element in types:
                    mime = element.get("ContentType", "")
                    if any(token in mime.lower() for token in ("macro", "vba", "activex")):
                        return False
                    if element.get("PartName") == "/" + main:
                        found.append(mime)
                return found == [expected]
    except (OSError, KeyError, ValueError, RuntimeError, ET.ParseError, zipfile.BadZipFile,
            zlib.error, EOFError, LookupError):
        return False


def float_viewer(name):
    """Avoid tiling under the floating RemoteApp dialog on Hyprland 0.57."""
    # Writer and Calc acquire the document title after the window is mapped.
    # Only act on the random local name. Never interpolate titles into Lua.
    try:
        for _ in range(40):
            time.sleep(0.3)
            clients = subprocess.run(["hyprctl", "-j", "clients"], timeout=1,
                                     capture_output=True, check=True)
            for window in json.loads(clients.stdout):
                if (window.get("class") not in ("libreoffice-calc", "libreoffice-writer")
                        or not window.get("title", "").startswith(name + " ")):
                    continue
                address = window.get("address", "")
                if window.get("floating") or not re.fullmatch("0x[0-9a-fA-F]+", address):
                    return
                script = (f'local w="address:{address}"; '
                          'hl.dispatch(hl.dsp.window.float({action="set",window=w})); '
                          'hl.dispatch(hl.dsp.window.center({window=w})); '
                          'hl.dispatch(hl.dsp.window.alter_zorder({window=w,mode="top"}))')
                subprocess.run(["hyprctl", "eval", script], timeout=2, capture_output=True)
                return
    except (OSError, ValueError, subprocess.SubprocessError):
        pass  # Window placement is optional.


def show(path):
    if not valid_document(path):
        raise ValueError("Invalid or unsupported attachment")
    path.chmod(0o400)
    result = subprocess.run(["gio", "open", str(path)], timeout=5,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if result.returncode:
        raise ValueError("Document viewer unavailable")
    if path.suffix in OFFICE_PARTS and os.getenv("HYPRLAND_INSTANCE_SIGNATURE") and shutil.which("hyprctl"):
        threading.Thread(target=float_viewer, args=(path.name,), daemon=True).start()


class Receiver:
    def __init__(self, folder, exchange=None):
        self.folder = folder
        self.exchange = exchange
        self.followup = b""
        self.stream = None
        self.name = None
        self.ready = None

    def reset(self):
        if self.stream:
            self.stream.close()
            self.stream = None
        self.name = self.ready = None

    def create(self, suffix):
        # No remote path is ever used to open a local file.
        if sum(file.stat().st_size for file in self.folder.glob("Magaya-*")) + MAX_FILE > MAX_SESSION:
            raise ValueError("Session limit reached")
        # Unrecognized transfers may be exported but cannot reach a viewer.
        return tempfile.NamedTemporaryFile(dir=self.folder, prefix="Magaya-",
                                           suffix=suffix if suffix in LABELS else ".part",
                                           delete=False)

    def process(self, packet):
        self.followup = b""
        if len(packet) < 8:
            return 30
        op, size = struct.unpack_from("<IH", packet)
        if size != len(packet):
            return 30
        try:
            status = self.handle(op, packet[8:])
        except (ValueError, OSError, http.client.HTTPException, subprocess.TimeoutExpired) as err:
            trace("failure", type(err).__name__)
            self.reset()
            status = 13
        if op != 2 or status:
            trace("operation", op, "status", status)
        return status

    def handle(self, op, data):
        if op in (5, 8, 9, 10, 18, 19):  # handshake and window lifecycle
            return 0
        if op == 1:  # start a streamed file
            self.reset()
            self.name = data.partition(b"\0")[0]
            self.stream = self.create(Path(self.name.decode("cp1252", "replace")).suffix.lower())
            return 0
        if op == 2 and self.stream:
            if self.stream.tell() + len(data) > MAX_FILE:
                raise ValueError("File too large")
            self.stream.write(data)
            return 0
        if op == 3 and self.stream:
            self.stream.close()
            self.ready = Path(self.stream.name)
            self.stream = None
            return 0
        if op == 4 and self.ready and self.name == data.partition(b"\0")[0]:
            show(self.ready)
            self.reset()
            return 0
        if op == 14 and self.exchange:  # Save dialog, never an upload selection
            name = export_name(data)
            if name:
                choice = b"C:\\Exchange\\" + name.encode("cp1252") + b"\0"
                self.followup = struct.pack("<IHH", 15, len(choice) + 8, 0) + choice
                return 0
        if op == 17 and self.ready and self.exchange:
            name = export_name(b'save "' + data.partition(b"\0")[0] + b'"')
            save_copy(self.ready, self.exchange, name)
            self.reset()
            return 0
        if op == 25:  # ViewFile
            name, url = fields(data)
            suffix = Path(name).suffix.lower()
            if suffix not in LABELS:
                return 50
            with self.create(suffix) as output:
                download(url, output)
            show(Path(output.name))
            return 0
        return 50  # ERROR_NOT_SUPPORTED


def message(op, body=b""):
    return struct.pack("<IHH", op, len(body) + 8, 0) + body


def snapshot(path):
    """Read only an explicit local selection. Never resolve a server-supplied path."""
    path = Path(path)
    if (not path.is_absolute() or path.is_symlink() or not path.is_file()
            or path.name.startswith((".", " ")) or path.name.endswith((" ", "."))
            or re.search(r'[\x00-\x1f<>:"/\\|?*]', path.name)
            or re.match(r"^(con|prn|aux|nul|com\d|lpt\d)(\.|$)", path.name, re.I)
            or len(path.name) > 160):
        raise ValueError("Choose a regular file with a Windows-compatible name.")
    try:
        name = path.name.encode("cp1252") + b"\0"
    except UnicodeError:
        raise ValueError("Rename the file using Western European characters.") from None
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags | getattr(os, "O_BINARY", 0)), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_FILE:
            raise ValueError("Choose a nonempty file up to 64 MiB.")
        data = stream.read(info.st_size + 1)
        if len(data) != info.st_size or os.fstat(stream.fileno()).st_mtime_ns != info.st_mtime_ns:
            raise ValueError("The file changed. Try again.")
    return name, data


class Upload:
    """A single, short-lived offer bound to the active attachment channel."""
    def __init__(self, send, notify):
        self.send = send
        self.notify = notify
        self.lock = threading.Lock()
        self.pending = None
        self.active = False

    def activate(self, active):
        with self.lock:
            self.active = active
            self.pending = None
        self.notify(self, "open" if active else "close")

    def offer(self, path):
        with self.lock:
            if not self.active or self.pending:
                return
            token = object()
            self.pending = (token, None)
        try:
            selection = snapshot(path)
            with self.lock:
                if not self.pending or self.pending[0] is not token:
                    return
                self.pending = (token, selection)
                name, data = selection
                self.send(message(11, struct.pack("<I", len(data)) + name))
            timer = threading.Timer(60, self.expire, args=(token,))
            timer.daemon = True
            timer.start()
        except (OSError, ValueError) as exc:
            self.expire(token, str(exc) if isinstance(exc, ValueError) else "Could not send file.")

    def expire(self, token, reason="No response. Check Magaya before retrying."):
        with self.lock:
            if not self.pending or self.pending[0] is not token:
                return
            self.pending = None
        self.notify(self, reason)

    def answer(self, op):
        with self.lock:
            if not self.pending or not self.pending[1]:
                return 50
            _, (name, data) = self.pending
            self.pending = None
        self.send(struct.pack("<BI", op, 0))
        if op == 13:
            self.notify(self, "Cancelled")
            return 0
        send_file(self.send, name, data)
        self.notify(self, "Sent • Check the attachment list")
        return 0


def send_file(send, name, data):
    send(message(1, name))
    for offset in range(0, len(data), 10240):
        send(message(2, data[offset:offset + 10240]))
    send(message(3))


class FileChoice:
    """One Add dialog on a particular DVC, scoped to a single Attachments tab."""
    def __init__(self, target, send):
        self.target = target
        self.send = send
        self.selection = None
        self.closed = False
        self.lock = threading.Lock()

    def choose(self, path):
        selection = None
        if path and self.target.active:
            try:
                selection = snapshot(path)
            except (OSError, ValueError) as exc:
                reason = str(exc) if isinstance(exc, ValueError) else "Cannot read that file."
                self.target.notify(self.target, reason)
        with self.lock:
            if self.closed or self.selection:
                return
            if not self.target.active:
                selection = None
            self.selection = selection
            self.closed = not selection
            # Return a placeholder Windows path, never the Linux source path.
            choice = b"C:\\Exchange\\" + selection[0] if selection else b"\0"
            try:
                self.send(message(15, choice))
            except OSError:
                self.selection = None
                self.closed = True
            if self.selection:
                timer = threading.Timer(60, self.close)
                timer.daemon = True
                timer.start()

    def close(self):
        with self.lock:
            self.closed = True
            self.selection = None

    def load(self):
        with self.lock:
            if self.closed or not self.selection or not self.target.active:
                return False
            name, data = self.selection
            self.selection = None
            self.closed = True
        # LoadFile is synchronous. Its acknowledgement ends the batch.
        self.send(message(11, struct.pack("<I", len(data)) + name))
        send_file(self.send, name, data)
        self.send(struct.pack("<BI", 16, 0))
        return True


# FreeRDP asks for the shortcuts of interest at startup. "key-local" consumes
# the key. A nonzero result from the returned command passes it through.
# Never put a file name or clipboard contents in the command or the response.
PASTE_ACTION = '''#!/usr/bin/python -I
import os
import socket
import sys

def handle():
    if sys.argv[1:] == ["key"]:
        return "ctrl+v"
    if sys.argv[1:] != ["key", "ctrl+v"]:
        return "none"
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as conn:
            conn.settimeout(1)
            conn.connect(os.environ["MAGAYA_VIEW_SOCKET"])
            conn.sendall(b"V")
            if conn.recv(1) == b"1":
                return "key-local"
    except (OSError, KeyError):
        pass
    return "/usr/bin/false"

print(handle())
'''


def copied_files():
    """Only request the file-list MIME type on a local keyboard gesture."""
    try:
        result = subprocess.run(["/usr/bin/wl-paste", "-n", "-t", "text/uri-list"],
                                capture_output=True, timeout=0.65, check=True)
        if len(result.stdout) <= 65536:
            return [s for s in result.stdout.decode().splitlines() if s and not s.startswith("#")]
    except (OSError, UnicodeError, subprocess.SubprocessError):
        pass
    return []


class Channel(socketserver.BaseRequestHandler):
    def handle(self):
        trace("connected")
        receiver = Receiver(self.server.folder, self.server.exchange)
        upload = None
        choice = None
        try:
            packet = self.request.recv(65536)
            # Local shortcut only. DVC data always follows the MG2 greeting.
            if packet == b"V":
                target = self.server.current
                files = copied_files() if self.server.shortcut and target and target.active else []
                if files and self.server.current is target and target.active:
                    self.request.sendall(b"1")
                    self.server.notify(target, files)
                else:
                    self.request.sendall(b"0")
                return
            if packet != b"MG2":  # Original, receive-only add-in
                while packet:
                    self.request.sendall(struct.pack("<I", receiver.process(packet)) + receiver.followup)
                    packet = self.request.recv(65536)
                return
            while packet := self.request.recv(65536):
                if len(packet) == 5:
                    trace("ack", *struct.unpack("<BI", packet))
                    continue
                if len(packet) < 8:
                    continue
                op, size = struct.unpack_from("<IH", packet)
                if size != len(packet) or op > 255:
                    continue
                if op in (12, 13) and upload:
                    trace("answer", op)
                    if upload.answer(op) == 0:
                        continue
                if op == 14:
                    target = self.server.current
                    trace("dialog", "active" if target else "inactive",
                          "save" if re.search(rb"\bsave\b", packet[8:], re.I) else "open")
                    if target and target.active and not re.search(rb"\bsave\b", packet[8:], re.I):
                        if choice:
                            choice.close()
                        choice = FileChoice(target, self.request.sendall)
                        self.request.sendall(struct.pack("<BI", 14, 0))
                        self.server.notify(target, choice)
                        continue
                if op == 16 and choice and choice.load():
                    trace("sent selection")
                    continue
                status = receiver.process(packet)
                self.request.sendall(struct.pack("<BI", op, status))
                if receiver.followup:
                    self.request.sendall(receiver.followup)
                if op == 8:
                    # A file chooser or confirmation from a previous tab must
                    # never submit into a newly activated attachment list.
                    upload = Upload(self.request.sendall, self.server.notify)
                    self.server.select(upload)
                elif op in (9, 10) and upload:
                    self.server.release(upload)
        except OSError:
            pass
        finally:
            if choice:
                choice.close()
            if upload:
                self.server.release(upload)
            trace("closed")
            receiver.reset()


class Bridge(socketserver.ThreadingMixIn, socketserver.TCPServer):
    address_family = getattr(socket, "AF_UNIX", None)
    socket_type = getattr(socket, "SOCK_SEQPACKET", None)
    daemon_threads = True

    def server_bind(self):
        self.socket.bind(self.server_address)

    def __init__(self, directory, command, env, exchange=None, notify=lambda *_: None,
                 clipboard=False):
        self.notify = notify
        self.folder = Path(directory)
        self.exchange = exchange
        self.current = None
        self.selection_lock = threading.Lock()
        self.shortcut = False
        action = self.folder / "paste-action"
        # FreeRDP invokes the script through a shell. Restrict the entire path.
        if (clipboard and env.get("WAYLAND_DISPLAY") and Path("/usr/bin/wl-paste").is_file()
                and re.fullmatch(r"/[a-zA-Z0-9_./-]+", str(action))):
            action.write_text(PASTE_ACTION, encoding="utf-8")
            action.chmod(0o700)
            if os.access(action, os.X_OK):
                command.append("/action-script:" + str(action))
                self.shortcut = True
        path = str(self.folder / "view.sock")
        super().__init__(path, Channel)
        command.append("/dvc:mgview")
        env["MAGAYA_VIEW_SOCKET"] = path
        threading.Thread(target=self.serve_forever, args=(0.1,), daemon=True).start()
        trace("ready")

    def select(self, upload):
        with self.selection_lock:
            if self.current:
                self.current.activate(False)
            self.current = upload
            upload.activate(True)

    def release(self, upload):
        with self.selection_lock:
            if self.current is upload:
                self.current = None
                upload.activate(False)

    def close(self):
        self.shutdown()
        self.server_close()
