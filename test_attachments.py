"""Offline tests for the attachment channel. No remote services or viewers."""
from pathlib import Path
import io
import socket
import struct
import tempfile
import unittest
import zipfile
from unittest.mock import patch

import attachments


def frame(op, body=b""):
    return struct.pack("<IHH", op, 8 + len(body), 0) + body


def office_file(word=False, macro=False):
    data = io.BytesIO()
    main = "word/document.xml" if word else "xl/workbook.xml"
    kind = "wordprocessingml.document" if word else "spreadsheetml.sheet"
    with zipfile.ZipFile(data, "w") as output:
        output.writestr(main, "<root/>")
        output.writestr("[Content_Types].xml", f'<Types><Override PartName="/{main}" '
                        f'ContentType="application/vnd.openxmlformats-officedocument.{kind}.main+xml"/></Types>')
        if macro:
            output.writestr("xl/vbaProject.bin", b"placeholder")
    return data.getvalue()


class ViewTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict("os.environ", HYPRLAND_INSTANCE_SIGNATURE="")
        env.start()
        self.addCleanup(env.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.receiver = attachments.Receiver(self.folder)
        self.addCleanup(self.receiver.reset)

    def test_stream(self):
        send = self.receiver.process
        with patch("attachments.subprocess.run") as gio:
            gio.return_value.returncode = 0
            for packet in (frame(1, b"../other.pdf\0"), frame(2, b"%PDF-"), frame(2, b"1.7"),
                           frame(3), frame(4, b"../other.pdf\0")):
                self.assertEqual(send(packet), 0)
            cmd = gio.call_args.args[0]
            self.assertEqual(cmd[:2], ["gio", "open"])
            path = Path(cmd[2])
            self.assertEqual(path.parent, self.folder)
            self.assertNotEqual(path.name, "other.pdf")
            self.assertEqual(path.read_bytes(), b"%PDF-1.7")
            path.chmod(0o600)
            self.assertNotEqual(send(frame(4, b"../other.pdf\0")), 0)

    def test_rejections(self):
        send = self.receiver.process
        with patch("attachments.subprocess.run") as gio:
            for packet in (b"abc", frame(4) + b"junk", frame(2, b"orphan"), frame(3),
                           frame(6), frame(7), frame(21), frame(25, b"bad")):
                self.assertNotEqual(send(packet), 0)
            for packet in (frame(1, b"x.pdf"), frame(2, b"invalid"), frame(3)):
                self.assertEqual(send(packet), 0)
            self.assertNotEqual(send(frame(4, b"x.pdf")), 0)
            gio.assert_not_called()

    def test_office_views(self):
        for suffix in (".xlsx", ".docx"):
            with self.subTest(suffix=suffix), patch("attachments.subprocess.run") as gio:
                gio.return_value.returncode = 0
                name = ("../../example file" + suffix.upper()).encode()
                data = office_file(word=suffix == ".docx")
                for packet in (frame(1, name), frame(2, data[:20]), frame(2, data[20:]),
                               frame(3), frame(4, name)):
                    self.assertEqual(self.receiver.process(packet), 0)
                path = Path(gio.call_args.args[0][2])
                self.assertEqual(path.parent, self.folder)
                self.assertEqual(path.suffix, suffix)
                self.assertEqual(path.read_bytes(), data)
                self.assertFalse(path.stat().st_mode & 0o222)
                path.chmod(0o600)

    def test_only_the_matching_office_window_floats(self):
        with patch("attachments.time.sleep"), patch("attachments.subprocess.run") as run:
            run.return_value.stdout = b'''[
                {"title":"budget.xlsx - Calc","class":"libreoffice-calc","address":"0x1234"},
                {"title":"Magaya-random.xlsx - Calc","class":"other","address":"0x5678"},
                {"title":"Magaya-random.xlsx (read-only)","class":"libreoffice-calc","address":"0xabcd"}
            ]'''
            attachments.float_viewer("Magaya-random.xlsx")
            self.assertEqual(run.call_count, 2)
            cmd = run.call_args.args[0]
            self.assertEqual(cmd[:2], ["hyprctl", "eval"])
            self.assertIn("address:0xabcd", cmd[2])
            self.assertNotIn("Magaya", cmd[2])

    def test_invalid_office_files_never_launch(self):
        for name, data in ((b"x.docx", office_file()), (b"x.xlsx", office_file(word=True)),
                           (b"x.xlsm", office_file()), (b"x.xlsx", office_file(macro=True)),
                           (b"x.docx", b"%PDF-"), (b"x.xlsx", b"PK\x03\x04bad"),
                           (b"x.desktop", office_file()), (b"x.xlsx", b"not a workbook")):
            with self.subTest(name=name), patch("attachments.subprocess.run") as gio:
                for packet in (frame(1, name), frame(2, data), frame(3)):
                    self.assertEqual(self.receiver.process(packet), 0)
                self.assertNotEqual(self.receiver.process(frame(4, name)), 0)
                gio.assert_not_called()

    def test_office_download(self):
        body = b'filename="sample.docx" url="https://demo.blob.core.windows.net/word"'
        with patch("attachments.download") as download, patch("attachments.subprocess.run") as gio:
            gio.return_value.returncode = 0
            download.side_effect = lambda url, output: output.write(office_file(word=True))
            self.assertEqual(self.receiver.process(frame(25, body)), 0)
            path = Path(gio.call_args.args[0][2])
            self.assertEqual(path.suffix, ".docx")
            path.chmod(0o600)
            self.assertNotEqual(self.receiver.process(frame(25, body.replace(b".docx", b".docm"))), 0)
            download.assert_called_once()

    def test_export(self):
        exchange = self.folder / "Exchange"
        exchange.mkdir()
        dialog = frame(14, b'mode=save filename="report 1.pdf"\0')
        self.assertNotEqual(self.receiver.process(dialog), 0)
        receiver = attachments.Receiver(self.folder, exchange)
        self.addCleanup(receiver.reset)
        self.assertNotEqual(receiver.process(frame(14, b'mode=open')), 0)
        self.assertEqual(receiver.process(dialog), 0)
        choice = b"C:\\Exchange\\report 1.pdf\0"
        self.assertEqual(receiver.followup, frame(15, choice))
        old = exchange / "report 1.pdf"
        old.write_bytes(b"original")
        for packet in (frame(1, b"test"), frame(2, b"%PDF-test"), frame(3), frame(17, choice)):
            self.assertEqual(receiver.process(packet), 0)
            self.assertFalse(receiver.followup)
        self.assertEqual(old.read_bytes(), b"original")
        self.assertEqual((exchange / "report 1 (1).pdf").read_bytes(), b"%PDF-test")

    def test_download_scope(self):
        with patch("attachments.http.client.HTTPSConnection") as connection:
            for url in ("file:///tmp/demo", "http://demo.blob.core.windows.net/x",
                        "https://demo.blob.core.windows.net@evil.example/x",
                        "https://demo.blob.core.windows.net.example/x",
                        "https://127.0.0.1/x", "https://evil.example/x"):
                with self.assertRaises(ValueError):
                    attachments.download(url, None)
            connection.assert_not_called()

    def test_url(self):
        body = b'filename="test 1.pdf" url="https://demo.blob.core.windows.net/abc/file?k=a=b"\0'
        with patch("attachments.http.client.HTTPSConnection") as client, patch("attachments.show") as show:
            conn = client.return_value
            response = conn.getresponse.return_value
            response.status = 200
            response.length = 5
            response.read1.return_value = b"%PDF-"
            self.assertEqual(self.receiver.process(frame(25, body)), 0)
            conn.request.assert_called_once_with("GET", "/abc/file?k=a=b")
            show.assert_called_once()
            response.status = 302
            self.assertNotEqual(self.receiver.process(frame(25, body)), 0)
            show.assert_called_once()

    @unittest.skipUnless(hasattr(socket, "AF_UNIX") and hasattr(socket, "SOCK_SEQPACKET"),
                         "Linux socket required")
    def test_bridge(self):
        cmd, env = [], {}
        bridge = attachments.Bridge(self.folder, cmd, env)
        self.addCleanup(bridge.close)
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as conn:
            conn.settimeout(2)
            conn.connect(env["MAGAYA_VIEW_SOCKET"])
            conn.sendall(frame(5))
            self.assertEqual(conn.recv(4), bytes(4))
