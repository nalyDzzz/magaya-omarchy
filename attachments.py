"""PDF-only receiver for the Magaya RemoteApp dynamic channels."""

import http.client
import os
from pathlib import Path
import re
import shlex
import shutil
import socket
import socketserver
import struct
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlsplit


PLUGIN = Path("/usr/lib/freerdp3/libmgview-client.so")
MAX_FILE = 64 * 1024 * 1024
MAX_SESSION = 512 * 1024 * 1024


def trace(*items):
    if os.environ.get("MAGAYA_VIEW_DEBUG") == "1":
        try:
            print("PDF channel:", *items, flush=True)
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


def show(path):
    with path.open("rb") as stream:
        if stream.read(5) != b"%PDF-":
            raise ValueError("Invalid PDF")
    path.chmod(0o400)
    result = subprocess.run(["gio", "open", str(path)], timeout=5,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if result.returncode:
        raise ValueError("PDF viewer unavailable")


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

    def create(self):
        # No remote path is ever used to open a local file.
        if sum(file.stat().st_size for file in self.folder.glob("*.pdf")) + MAX_FILE > MAX_SESSION:
            raise ValueError("Session limit reached")
        return tempfile.NamedTemporaryFile(dir=self.folder, prefix="Magaya-", suffix=".pdf",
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
            self.stream = self.create()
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
            if not name.lower().endswith(".pdf"):
                return 50
            with self.create() as output:
                download(url, output)
            show(Path(output.name))
            return 0
        return 50  # ERROR_NOT_SUPPORTED


class Channel(socketserver.BaseRequestHandler):
    def handle(self):
        trace("connected")
        receiver = Receiver(self.server.folder, self.server.exchange)
        try:
            while packet := self.request.recv(65536):
                self.request.sendall(struct.pack("<I", receiver.process(packet)) + receiver.followup)
        except OSError:
            pass
        finally:
            receiver.reset()


class Bridge(socketserver.ThreadingMixIn, socketserver.TCPServer):
    address_family = getattr(socket, "AF_UNIX", None)
    socket_type = getattr(socket, "SOCK_SEQPACKET", None)
    daemon_threads = True

    def server_bind(self):
        self.socket.bind(self.server_address)

    def __init__(self, directory, command, env, exchange=None):
        self.folder = Path(directory)
        self.exchange = exchange
        path = str(self.folder / "view.sock")
        super().__init__(path, Channel)
        command.append("/dvc:mgview")
        env["MAGAYA_VIEW_SOCKET"] = path
        threading.Thread(target=self.serve_forever, args=(0.1,), daemon=True).start()
        trace("ready")

    def close(self):
        self.shutdown()
        self.server_close()
