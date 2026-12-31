"""Offline tests. All inputs are synthetic and no RDP client is invoked."""

import json
import io
from pathlib import Path
import shlex
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import magaya
import desktop
import attachments


PROFILE = """remoteapplicationmode:i:1
remoteapplicationprogram:s:||ExpExpl
remoteapplicationcmdline:s:
full address:s:demo.magayacloud.com
gatewayhostname:s:gateway.magayacloud.com
gatewayusagemethod:i:2
server port:i:3389
loadbalanceinfo:s:tsv://MS Terminal Services Plugin.1.Demo
redirectdrives:i:1
drivestoredirect:s:*
redirectclipboard:i:1
redirectprinters:i:1
username:s:NEVER_COPY
password 51:b:NEVER_COPY
signature:s:NEVER_COPY
"""


class LauncherTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "test home"
        self.home.mkdir()
        self.profile = self.home / "demo.rdp"
        self.profile.write_text(PROFILE, encoding="utf-8")
        self.archive = self.home / "test.pyz"
        self.route = magaya.read_profile(self.profile)

    def test_package(self):
        for encoding in ("utf-8", "utf-8-sig", "utf-16"):
            with self.subTest(encoding=encoding):
                self.profile.write_text(PROFILE, encoding=encoding)
                magaya.build(self.profile, self.archive)
                with zipfile.ZipFile(self.archive) as bundle:
                    self.assertEqual(set(bundle.namelist()), {"__main__.py", "route.json", "desktop.py",
                                                              "magaya-explorer.svg", "attachments.py", "discovery.py", "mgview.c", "mgdrop.c", *magaya.CHAIN})
                    route = json.loads(bundle.read("route.json"))
                    self.assertEqual(route, self.route)
                    self.assertEqual(set(route), {"host", "gateway", "broker"})
                    self.assertNotIn(b"NEVER_COPY", self.archive.read_bytes())

    def test_cloud_build_and_update_without_windows(self):
        magaya.build(None, self.archive)
        updated = self.home / "updated.pyz"
        magaya.build(self.archive, updated)
        for path in (self.archive, updated):
            with zipfile.ZipFile(path) as bundle:
                self.assertIsNone(json.loads(bundle.read("route.json")))
                self.assertIn("discovery.py", bundle.namelist())
            with patch("sys.argv", [str(path), "--check"]), patch("builtins.print"):
                self.assertEqual(magaya.main(), 0)

    def test_rebuild_uses_only_validated_routing_data(self):
        previous = self.home / "Windows launcher.pyz"
        for data in (json.dumps(self.route), '{"host":"invalid.example"}', " " * 4096 + json.dumps(self.route)):
            with zipfile.ZipFile(previous, "w") as package:
                package.writestr("route.json", data)
                package.writestr("__main__.py", "NEVER_COPY")
                package.writestr("mgview.c", "NEVER_COPY")
            if data == json.dumps(self.route):
                magaya.build(previous, self.archive)
                self.assertNotIn(b"NEVER_COPY", self.archive.read_bytes())
                with zipfile.ZipFile(self.archive) as package:
                    self.assertEqual(json.loads(package.read("route.json")), self.route)
                original = self.archive.read_bytes()
            else:
                with self.assertRaises(ValueError):
                    magaya.build(previous, self.archive)
                self.assertEqual(self.archive.read_bytes(), original)

    def test_unexpected_profile(self):
        for before, after in [("||ExpExpl", "||Other"), ("magayacloud.com", "magayacloud.com.example"),
                              ("cmdline:s:", "cmdline:s:run"), ("3389", "4444"),
                              ("1.Demo", "1.Demo,/p:unexpected"), ("mode:i:1", "mode:i:0"),
                              ("redirectdrives:i:1", "full address:s:duplicate")]:
            with self.subTest(after=after), self.assertRaises(ValueError):
                self.profile.write_text(PROFILE.replace(before, after), encoding="utf-8")
                magaya.read_profile(self.profile)

    def test_arguments(self):
        cmd = magaya.get_command(self.route, "demo@example.invalid")
        self.assertIn("/v:demo.magayacloud.com:3389", cmd)
        self.assertIn("/gateway:g:gateway.magayacloud.com,usage-method:direct", cmd)
        self.assertIn("/app:program:||ExpExpl,name:Magaya Explorer", cmd)
        self.assertIn("/load-balance-info:tsv://MS Terminal Services Plugin.1.Demo", cmd)
        self.assertIn("/cert:deny", cmd)
        self.assertIn("/sec:nla", cmd)
        self.assertIn("-clipboard", cmd)
        self.assertFalse(any(x.startswith(("/p:", "/drive", "/printer", "+home-drive")) for x in cmd))
        self.assertNotIn("NEVER_COPY", str(cmd))

    def test_explicit_sharing(self):
        with patch.object(Path, "home", return_value=self.home):
            cmd = magaya.get_command(self.route, "demo", True, True, True)
        self.assertIn("/printer", cmd)
        self.assertTrue(any("files-to:off" in item for item in cmd))
        folder = self.home / "Magaya-Exchange"
        self.assertTrue(folder.is_dir())
        self.assertIn("/drive:Exchange," + str(folder), cmd)

    def test_bad_user_or_tampered_route(self):
        for user in ("", "x,/p:other", "test\nuser"):
            with self.assertRaises(ValueError):
                magaya.get_command(self.route, user)
        for changes in ({"gateway": "invalid.example"}, {"extra": "option"}):
            with self.assertRaises(ValueError):
                magaya.get_command({**self.route, **changes}, "demo")

    def test_private_chain(self):
        magaya.build(self.profile, self.archive)
        system_ca = self.home / "system.pem"
        system_ca.write_bytes(b"test-system-trust")
        with patch("ssl.get_default_verify_paths") as paths:
            paths.return_value.cafile = str(system_ca)
            env = magaya.client_environment(self.archive, self.home)
        pem = Path(env["SSL_CERT_FILE"]).read_bytes()
        self.assertTrue(pem.startswith(b"test-system-trust\n"))
        self.assertEqual(pem.count(b"BEGIN CERTIFICATE"), 2)
        self.assertEqual(system_ca.read_bytes(), b"test-system-trust")
        with self.assertRaises(ValueError):
            magaya.checked_certificate(next(iter(magaya.CHAIN)), b"wrong")

    def test_gui_session(self):
        for enabled in (False, True):
            cmd = magaya.get_command(self.route, "demo", clipboard=enabled)
            with patch("desktop.subprocess.Popen") as popen:
                sink = io.BytesIO()
                with patch.object(sink, "close"):
                    popen.return_value.stdin = sink
                    desktop.start_session(cmd, "demo+ password", {"DISPLAY": ":1"})
                    args = sink.getvalue().decode().splitlines()
                self.assertEqual(popen.call_args.args[0], ["xfreerdp3", "/args-from:stdin"])
                self.assertNotIn("demo+ password", str(popen.call_args))
                self.assertEqual(args, cmd[1:] + ["/p:demo+ password"])
                self.assertEqual("-clipboard" in args, not enabled)
                self.assertEqual(any("files-to:off" in item for item in args), enabled)

    def test_gui_rejects_multiline_input(self):
        for bad in ("", "word\n/drive:all", "word\r", "x\0y"):
            with self.assertRaises(ValueError), patch("desktop.subprocess.Popen") as popen:
                desktop.start_session(["xfreerdp3"], bad, {})
            popen.assert_not_called()

    def test_preferences(self):
        path = self.home / "prefs.json"
        self.assertEqual(desktop.preferences(path), ("", True, False, False, True))
        desktop.save_preferences(path, "demo", False)
        self.assertEqual(desktop.preferences(path), ("demo", False, False, False, True))
        desktop.save_preferences(path, "demo", True, True, True, False)
        self.assertEqual(desktop.preferences(path), ("demo", True, True, True, False))
        desktop.save_preferences(path, "", True)
        self.assertEqual(json.loads(path.read_bytes()), {"username": "", "clipboard": True,
                                                         "auto": False, "attachments": False, "view": True})
        path.write_text('{"username":"legacy", "clipboard":true}')
        self.assertEqual(desktop.preferences(path), ("legacy", True, False, False, True))

    def test_keyring(self):
        with patch("desktop.subprocess.run") as run:
            run.return_value.returncode = 0
            desktop.keyring("store", self.route, "sample", "example pass")
            self.assertEqual(run.call_args.kwargs["input"], b"example pass")
            self.assertNotIn("example pass", str(run.call_args.args))
            profile = run.call_args.args[0][-1]
            run.return_value.stdout = b"example pass\n"
            self.assertEqual(desktop.keyring("lookup", self.route, "sample"), "example pass")
            self.assertEqual(run.call_args.args[0][-1], profile)
            desktop.keyring("clear", self.route, "sample")
            self.assertEqual(run.call_args.args[0][-1], profile)
            desktop.keyring("clear", self.route, "other")
            self.assertNotEqual(run.call_args.args[0][-1], profile)
            run.return_value.returncode = 1
            with self.assertRaises(ValueError):
                desktop.keyring("lookup", self.route, "sample")

    def test_document_exports(self):
        doc = self.home / "file.PDF"
        doc.touch()
        self.assertFalse(desktop.document_exports(self.home))
        doc.write_bytes(b"not a PDF")
        self.assertFalse(attachments.valid_document(doc))
        before = desktop.document_exports(self.home)
        doc.write_bytes(b"%PDF-1.4\nexample")
        self.assertTrue(attachments.valid_document(doc))
        self.assertNotEqual(before[doc], desktop.document_exports(self.home)[doc])
        self.assertEqual(set(before), {doc})

    def test_launch_with_stub_client(self):
        magaya.build(self.profile, self.archive)
        with (patch("sys.argv", [str(self.archive)]), patch("sys.platform", "linux"),
              patch.dict("os.environ", DISPLAY=":1"), patch("shutil.which", return_value="stub"),
              patch("builtins.input", return_value="demo"), patch("builtins.print"),
              patch("magaya.client_environment", return_value={"SSL_CERT_FILE": "test.pem"}),
              patch("subprocess.run") as run):
            run.return_value.returncode = 17
            self.assertEqual(magaya.main(), 17)
            run.assert_called_once_with(magaya.get_command(self.route, "demo"), check=False,
                                        env={"SSL_CERT_FILE": "test.pem"})

    def test_offline_check_never_connects(self):
        magaya.build(self.profile, self.archive)
        with (patch("sys.argv", [str(self.archive), "--check"]), patch("builtins.print"),
              patch("builtins.input") as prompt, patch("subprocess.run") as run):
            self.assertEqual(magaya.main(), 0)
            run.assert_not_called()
            prompt.assert_not_called()

    def test_menu_install(self):
        magaya.build(self.profile, self.archive)
        text = magaya.desktop_entry("/home/test user")
        with (patch.object(Path, "home", return_value=self.home),
              patch("shutil.which", return_value="stub"), patch("builtins.print"),
              patch("magaya.desktop_entry", return_value=text)):
            magaya.install(self.archive)
        installed = self.home / ".local/share/magaya-explorer/launcher.pyz"
        menu = self.home / ".local/share/applications/magaya-explorer.desktop"
        self.assertEqual(installed.read_bytes(), self.archive.read_bytes())
        line = next(x for x in menu.read_text().splitlines() if x.startswith("Exec="))
        self.assertIn("Terminal=false", text)
        for mode in ("settings", "attachments"):
            self.assertIn("--" + mode, (menu.parent / f"magaya-{mode}.desktop").read_text())
        self.assertEqual(shlex.split(line[5:]), ["python3", "-I",
                         "/home/test user/.local/share/magaya-explorer/launcher.pyz", "--gui"])
        with self.assertRaises(ValueError):
            magaya.desktop_entry("/home/unsafe%u")


if __name__ == "__main__":
    unittest.main()
