"""Offline tests for the attachment channel. No remote services or viewers."""
from pathlib import Path
import io
import queue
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

    def test_upload_snapshot_and_one_shot_answer(self):
        sent = []
        upload = attachments.Upload(sent.append, lambda *_: None)
        path = self.folder / "Test 1.pdf"
        original = b"%PDF-" + bytes(10240)
        path.write_bytes(original)
        upload.offer(path)
        self.assertEqual(sent, [])
        upload.activate(True)
        upload.offer(path)
        path.write_bytes(b"changed")
        upload.offer(path)
        self.assertEqual(sent, [frame(11, struct.pack("<I", len(original)) + b"Test 1.pdf\0")])
        self.assertEqual(upload.answer(12), 0)
        self.assertEqual(sent[1:], [struct.pack("<BI", 12, 0), frame(1, b"Test 1.pdf\0"),
                                    frame(2, original[:10240]), frame(2, original[10240:]), frame(3)])
        self.assertNotEqual(upload.answer(12), 0)
        self.assertEqual(len(sent), 6)

    def test_cancel_expire_and_close_discard_selection(self):
        sent = []
        upload = attachments.Upload(sent.append, lambda *_: None)
        path = self.folder / "test.pdf"
        path.write_bytes(b"private")
        upload.activate(True)
        upload.offer(path)
        upload.answer(13)
        self.assertNotEqual(upload.answer(12), 0)
        upload.offer(path)
        upload.expire(upload.pending[0])
        self.assertNotEqual(upload.answer(12), 0)
        upload.offer(path)
        upload.activate(False)
        self.assertNotEqual(upload.answer(12), 0)
        self.assertNotIn(b"private", b"".join(sent))

    def test_no_implicit_file_reads(self):
        path = self.folder / "sample.pdf"
        path.touch()
        for candidate in (self.folder, path, Path("sample.pdf")):
            with self.assertRaises(ValueError):
                attachments.snapshot(candidate)
        path.write_bytes(b"12345")
        with patch("attachments.MAX_FILE", 4), self.assertRaises(ValueError):
            attachments.snapshot(path)
        if hasattr(attachments.os, "O_NOFOLLOW"):
            link = self.folder / "linked.pdf"
            link.symlink_to(path)
            with self.assertRaises(ValueError):
                attachments.snapshot(link)

    def test_add_dialog_stream_precedes_completion(self):
        sent = []
        target = attachments.Upload(sent.append, lambda *_: None)
        target.activate(True)
        choice = attachments.FileChoice(target, sent.append)
        path = self.folder / "Sample 1.pdf"
        path.write_bytes(b"%PDF-test")
        self.assertFalse(choice.load())
        choice.choose(path)
        self.assertEqual(sent, [frame(15, b"C:\\Exchange\\Sample 1.pdf\0")])
        path.write_bytes(b"changed")
        self.assertTrue(choice.load())
        self.assertEqual(sent[1:], [
            frame(11, struct.pack("<I", 9) + b"Sample 1.pdf\0"),
            frame(1, b"Sample 1.pdf\0"), frame(2, b"%PDF-test"), frame(3),
            struct.pack("<BI", 16, 0)])
        self.assertFalse(choice.load())

    def test_cancelled_or_stale_dialog(self):
        sent = []
        target = attachments.Upload(sent.append, lambda *_: None)
        target.activate(True)
        path = self.folder / "sample.pdf"
        path.write_bytes(b"private")
        choice = attachments.FileChoice(target, sent.append)
        choice.choose(None)
        choice.choose(path)
        self.assertFalse(choice.load())
        self.assertEqual(sent, [frame(15, b"\0")])
        choice = attachments.FileChoice(target, sent.append)
        choice.choose(path)
        target.activate(False)
        self.assertFalse(choice.load())
        self.assertNotIn(b"private", b"".join(sent))
        choice.close()
        self.assertIsNone(choice.selection)

    @unittest.skipUnless(hasattr(socket, "AF_UNIX") and hasattr(socket, "SOCK_SEQPACKET"),
                         "Linux socket required")
    def test_duplex_channel(self):
        cmd, env, events = [], {}, queue.Queue()
        bridge = attachments.Bridge(self.folder, cmd, env,
                                    notify=lambda *args: events.put(args))
        self.addCleanup(bridge.close)
        self.assertFalse(bridge.shortcut)
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as conn:
            conn.settimeout(2)
            conn.connect(env["MAGAYA_VIEW_SOCKET"])
            conn.sendall(b"MG2")
            conn.sendall(frame(8))
            self.assertEqual(conn.recv(64), struct.pack("<BI", 8, 0))
            upload, event = events.get(timeout=2)
            self.assertEqual(event, "open")
            conn.sendall(frame(12, b"untrusted.pdf\0"))
            self.assertEqual(conn.recv(64), struct.pack("<BI", 12, 50))
            conn.sendall(frame(20))
            self.assertEqual(conn.recv(64), struct.pack("<BI", 20, 50))
            self.assertTrue(events.empty())
            path = self.folder / "chosen.pdf"
            path.write_bytes(b"%PDF-test")
            upload.offer(path)
            self.assertEqual(conn.recv(64), frame(11, struct.pack("<I", 9) + b"chosen.pdf\0"))
            conn.sendall(frame(12, b"untrusted.pdf\0"))
            self.assertEqual(conn.recv(64), struct.pack("<BI", 12, 0))
            self.assertEqual(conn.recv(64), frame(1, b"chosen.pdf\0"))
            self.assertEqual(conn.recv(64), frame(2, b"%PDF-test"))
            self.assertEqual(conn.recv(64), frame(3))
            conn.sendall(frame(9))
            self.assertEqual(conn.recv(64), struct.pack("<BI", 9, 0))
            events.get(timeout=2)  # Sent
            self.assertEqual(events.get(timeout=2), (upload, "close"))
            conn.sendall(frame(8))
            self.assertEqual(conn.recv(64), struct.pack("<BI", 8, 0))
            new_upload, event = events.get(timeout=2)
            self.assertIsNot(upload, new_upload)
            upload.offer(path)
            self.assertIsNone(upload.pending)
            with patch("attachments.copied_files", return_value=["file:///sample.pdf"]) as copied:
                for enabled in (False, True):
                    bridge.shortcut = enabled
                    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as key:
                        key.settimeout(2)
                        key.connect(env["MAGAYA_VIEW_SOCKET"])
                        key.sendall(b"V")
                        self.assertEqual(key.recv(1), b"1" if enabled else b"0")
                    if enabled:
                        self.assertEqual(events.get(timeout=2), (new_upload, ["file:///sample.pdf"]))
                    else:
                        copied.assert_not_called()
                copied.assert_called_once()
