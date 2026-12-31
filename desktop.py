"""GTK sign-in and session management for the Magaya RemoteApp launcher."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import attachments
import discovery


def gtk_modules():
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, GLib, Gtk
    return Adw, GLib, Gtk


def preferences(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("username"), str):
            return (data["username"], data.get("clipboard") is True,
                    data.get("auto") is True, data.get("attachments") is True,
                    data.get("view", True) is True)
    except (ValueError, OSError):
        pass
    return "", True, False, False, True


def save_preferences(path, username, clipboard, auto=False, attachments=False, view=True):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        dest = Path(tmp) / "preferences.json"
        dest.write_text(json.dumps(dict(username=username, clipboard=clipboard, auto=auto,
                                        attachments=attachments, view=view)), encoding="utf-8")
        dest.chmod(0o600)
        dest.replace(path)


def keyring(action, route, username, password=None):
    """Scope to the exact account and either automatic discovery or a fixed route."""
    if not username or action not in ("lookup", "store", "clear"):
        raise ValueError("Choose a Magaya account first.")
    key = hashlib.sha256(json.dumps([route, username], sort_keys=True).encode()).hexdigest()
    args = ["secret-tool", action]
    if action == "store":
        validate_password(password)
        args.append("--label=Magaya Explorer · " + username)
    args.extend(["application", "local.magaya.Explorer", "profile", key])
    try:
        reply = subprocess.run(args, input=password.encode() if action == "store" else b"",
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError("Unlock your desktop keyring or install libsecret.") from exc
    if reply.returncode:
        raise ValueError("Could not access the saved password. Check your keyring or enter the password again.")
    if action == "lookup":
        value = reply.stdout.decode().removesuffix("\n")
        validate_password(value)
        return value


def validate_password(password):
    if not password or any(c in password for c in "\r\n\0"):
        raise ValueError("Enter a single-line cloud password.")


def document_exports(folder):
    """Track completed local exports without opening anything automatically."""
    result = {}
    if folder.is_symlink():
        return result
    try:
        for path in folder.iterdir():
            if path.suffix.lower() not in attachments.LABELS or path.is_symlink() or not path.is_file():
                continue
            stat = path.stat()
            if stat.st_size:
                result[path] = (stat.st_mtime_ns, stat.st_size)
    except OSError:
        pass
    return result


def offer_document(app, Gtk, path):
    kind = attachments.LABELS[path.suffix.lower()]
    prompt = Gtk.Window(application=app, title="Magaya Attachments", resizable=False)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14,
                  margin_top=20, margin_bottom=20, margin_start=24, margin_end=24)
    prompt.set_child(box)
    title = Gtk.Label(label=f"{kind} saved to Magaya-Exchange")
    title.add_css_class("heading")
    box.append(title)
    label = Gtk.Label(label=path.name, max_width_chars=48, wrap=True)
    box.append(label)
    actions = Gtk.Box(spacing=10, homogeneous=True)
    box.append(actions)
    dismiss = Gtk.Button(label="Close")
    dismiss.connect("clicked", lambda *_: prompt.close())
    actions.append(dismiss)
    view = Gtk.Button(label=f"Open {kind}")
    view.add_css_class("suggested-action")
    actions.append(view)

    def open_document(*_):
        try:
            if attachments.valid_document(path):
                subprocess.Popen(["gio", "open", str(path)])
                prompt.close()
                return
        except OSError:
            pass
        title.set_text("Check the file in Magaya Attachments.")

    view.connect("clicked", open_document)
    prompt.present()
    dismiss.grab_focus()


class AttachmentActions:
    """Dispatch file gestures without mapping a permanent launcher window."""
    def __init__(self, Gtk, GLib):
        from gi.repository import Gio
        self.Gtk, self.GLib, self.Gio = Gtk, GLib, Gio
        self.current = self.helper = self.watch = self.dialog = None
        self.pid = None
        self.closed = False

    def notify(self, target, event):
        self.GLib.idle_add(self.update, target, event)

    def close(self):
        self.closed = True
        self.stop()

    def stop(self):
        self.current = None
        if self.dialog:
            self.dialog.cancel()
            self.dialog = None
        if self.watch:
            self.GLib.source_remove(self.watch)
            self.watch = None
        if self.helper:
            self.helper.stdin.close()
            try:
                self.helper.wait(timeout=0.4)
            except subprocess.TimeoutExpired:
                self.helper.kill()
                self.helper.wait()
            self.helper.stdout.close()
            self.helper = None

    def start(self, target):
        self.stop()
        self.current = target
        path = Path.home() / ".local/share/magaya-explorer/mgdrop"
        try:
            self.helper = subprocess.Popen([str(path), str(self.pid)],
                                           stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        except OSError:
            attachments.trace("drop helper unavailable")
            return
        self.buffer = b""
        self.watch = self.GLib.io_add_watch(
            self.helper.stdout.fileno(), self.GLib.PRIORITY_DEFAULT,
            self.GLib.IO_IN | self.GLib.IO_HUP | self.GLib.IO_ERR, self.receive)

    def receive(self, fd, condition):
        data = os.read(fd, 65536)
        if not data:
            self.watch = None
            attachments.trace("drop helper exited", self.helper.poll())
            return False
        self.buffer += data
        while b"\0" in self.buffer:
            block, _, self.buffer = self.buffer.partition(b"\0")
            try:
                uris = [s for s in block.decode().splitlines() if s and not s.startswith("#")]
            except UnicodeError:
                uris = []
            self.review(self.current, uris)
        return True

    def notice(self, text):
        self.Gtk.AlertDialog(message="Magaya attachments", detail=text).show(None)

    def review(self, target, uris):
        if self.dialog or not target.active:
            return
        if len(uris) != 1 or not uris[0].startswith("file:///") or "\0" in uris[0]:
            self.notice("Choose one local file at a time.")
            return
        path = self.Gio.File.new_for_uri(uris[0]).get_path()
        if not path:
            return
        cancel = self.dialog = self.Gio.Cancellable()

        def confirm(dialog, answer):
            if self.dialog is cancel:
                self.dialog = None
            try:
                if (dialog.choose_finish(answer) == 1 and self.current is target
                        and target.active and not cancel.is_cancelled()):
                    threading.Thread(target=target.offer, args=(path,), daemon=True).start()
            except self.GLib.Error:
                pass

        self.Gtk.AlertDialog(message="Attach this file to Magaya?", detail=path,
                             buttons=["Cancel", "Attach"], cancel_button=0,
                             default_button=1).choose(None, cancel, confirm)

    def choose(self, choice):
        if self.dialog or choice.closed:
            choice.choose(None)
            return
        cancel = self.dialog = self.Gio.Cancellable()

        def selected(dialog, result):
            if self.dialog is cancel:
                self.dialog = None
            path = None
            try:
                if self.current is choice.target and not cancel.is_cancelled():
                    path = dialog.open_finish(result).get_path()
            except self.GLib.Error:
                pass
            threading.Thread(target=choice.choose, args=(path,), daemon=True).start()

        self.Gtk.FileDialog(title="Add attachment to Magaya", accept_label="Attach").open(
            None, cancel, selected)

    def update(self, target, event):
        if self.closed:
            return
        if event == "open" and target.active:
            self.start(target)
        elif isinstance(event, attachments.FileChoice):
            if self.current is target and target.active:
                self.choose(event)
            else:
                event.choose(None)
        elif target is self.current:
            if event == "close":
                self.stop()
            elif isinstance(event, list):
                self.review(target, event)
            elif event not in ("Cancelled", "Sent • Check the attachment list"):
                self.notice(event)


def start_session(command, password, env):
    # FreeRDP reads one argument per line on a private pipe. No shell, command
    # line password, environment password, logs, or persistent credential file.
    validate_password(password)
    args = [*command[1:], "/p:" + password]
    payload = ("\n".join(args) + "\n").encode("utf-8")
    if len(payload) > 4096:
        raise ValueError("The sign-in details are too long.")
    child = subprocess.Popen(
        [command[0], "/args-from:stdin"], env=env, stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
    )
    try:
        with child.stdin:
            child.stdin.write(payload)
    except OSError:
        child.terminate()
        child.wait()
        raise
    return child


def run(archive, route, get_command, client_environment, settings, parse_profile):
    try:
        Adw, GLib, Gtk = gtk_modules()
    except (ImportError, ValueError):
        if shutil.which("notify-send"):
            subprocess.run(["notify-send", "Magaya Explorer",
                            "Install python-gobject, gtk4 and libadwaita to sign in."])
        return 1

    prefs = Path.home() / ".config/magaya-explorer" / ("cloud.json" if route is None else "preferences.json")
    app = Adw.Application(application_id="local.magaya.Settings" if settings else "local.magaya.Explorer")

    def activate(app):
        if app.get_active_window():
            if app.get_active_window().get_visible():
                app.get_active_window().present()
            elif shutil.which("notify-send"):
                subprocess.Popen(["notify-send", "Magaya Explorer", "Your session is already running."])
            return

        saved_user, share, saved_auto, files, view = preferences(prefs)
        label = "Magaya Settings" if settings else "Magaya Explorer"
        win = Adw.ApplicationWindow(application=app, title=label, resizable=False)
        win.set_icon_name("magaya-explorer")
        layout = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        win.set_content(layout)
        header = Adw.HeaderBar()
        header.set_title_widget(Gtk.Label(label=""))
        header.add_css_class("flat")
        layout.append(header)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                      margin_top=0, margin_bottom=20, margin_start=24, margin_end=24)
        box.set_size_request(406, -1)
        layout.append(box)
        icon = Path.home() / ".local/share/icons/hicolor/scalable/apps/magaya-explorer.svg"
        logo = Gtk.Image.new_from_file(str(icon)) if icon.exists() else Gtk.Image.new_from_icon_name("network-server-symbolic")
        logo.set_pixel_size(48)
        box.append(logo)
        title = Gtk.Label(label=label)
        title.add_css_class("title-1")
        box.append(title)
        if route is None:
            hint = Gtk.Label(label="Use your full cloud login, e.g. 12345.name@magayacloud.com",
                             max_width_chars=42, wrap=True)
            hint.add_css_class("dim-label")
            box.append(hint)
        group = Adw.PreferencesGroup()
        name = Adw.EntryRow(title="Cloud username", text=saved_user)
        name.set_tooltip_text("Use your full login, e.g. 12345.name@magayacloud.com")
        secret = Adw.PasswordEntryRow(title="Password (saved in keyring)" if saved_auto else "Password")
        group.add(name)
        group.add(secret)
        box.append(group)
        remember = Gtk.CheckButton(label="Remember username", active=bool(saved_user))
        auto = Gtk.CheckButton(label="Remember password", active=saved_auto)
        auto.set_tooltip_text("Sign in automatically using the desktop keyring. Uncheck and save to forget.")
        auto.connect("toggled", lambda row: remember.set_active(True) if row.get_active() else None)
        remember.connect("toggled", lambda row: auto.set_active(False) if not row.get_active() else None)
        choices = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        choices.append(remember)
        choices.append(auto)
        box.append(choices)
        sharing = Adw.PreferencesGroup()
        clipboard = Adw.SwitchRow(title="Share clipboard", active=share,
                                  subtitle="Share text and paste files in Attachments")
        sharing.add(clipboard)
        exchange = Adw.SwitchRow(title="Attachment folder", active=files,
                                    subtitle="Share only ~/Magaya-Exchange read/write")
        sharing.add(exchange)
        viewer = Adw.SwitchRow(title="View and add attachments", active=view,
                               subtitle="Open PDF, XLSX and DOCX or send a local file")
        if attachments.PLUGIN.is_file():
            sharing.add(viewer)
        box.append(sharing)
        message = Gtk.Label(wrap=True, max_width_chars=41, visible=False)
        message.add_css_class("error")
        box.append(message)
        submit = Gtk.Button(label="Save settings" if settings else "Sign in", height_request=42)
        submit.add_css_class("suggested-action")
        submit.add_css_class("pill")
        box.append(submit)

        def error(text):
            message.set_text(text)
            message.set_visible(True)
            win.present()

        def connect(*_, automatic=False):
            if not box.get_sensitive():
                return
            login = name.get_text().strip()
            if not login:
                name.grab_focus()
                return error("Enter your full Magaya Cloud username.")
            if not settings and (not shutil.which("xfreerdp3") or not os.environ.get("DISPLAY")):
                return error("FreeRDP 3 and a running XWayland display are required.")
            password = secret.get_text()
            secret.set_text("")
            try:
                if route is None:
                    discovery.network_id(login)
                elif settings:
                    get_command(route, login)
                from_keyring = not password and use_saved(login)
                if from_keyring:
                    password = keyring("lookup", route, login)
                if not settings or auto.get_active():
                    validate_password(password)
            except (ValueError, OSError) as exc:
                return error(str(exc))

            tmp = tempfile.TemporaryDirectory()
            try:
                env = client_environment(archive, tmp.name) if not settings else None
            except (ValueError, OSError) as exc:
                tmp.cleanup()
                return error(str(exc))

            def ready(resolved, failure=None):
                if win.get_application() is None:
                    tmp.cleanup()
                    return
                box.set_sensitive(True)
                submit.set_label("Save settings" if settings else "Sign in")
                if failure:
                    tmp.cleanup()
                    return error(failure)
                launch(resolved, login, password, from_keyring, automatic, tmp, env)

            if route is not None or settings:
                return ready(route)

            def resolve():
                try:
                    target = discovery.discover(login, password, env["SSL_CERT_FILE"], parse_profile)
                except discovery.DiscoveryError as exc:
                    GLib.idle_add(ready, None, str(exc))
                else:
                    GLib.idle_add(ready, target)

            message.set_visible(False)
            submit.set_label("Finding Explorer…")
            box.set_sensitive(False)
            win.present()
            threading.Thread(target=resolve, daemon=True).start()

        def use_saved(login):
            return auto.get_active() and saved_auto and saved_user == login

        def launch(resolved, login, password, from_keyring, automatic, tmp, env):
            enabled = clipboard.get_active()
            use_keyring = auto.get_active()
            use_files = exchange.get_active()
            use_view = viewer.get_active()
            bridge = None
            actions = None
            try:
                if not settings:
                    cmd = get_command(resolved, login, clipboard=enabled, exchange=use_files)
                if use_keyring and not from_keyring:
                    keyring("store", route, login, password)
                if saved_auto and (not use_keyring or login != saved_user):
                    keyring("clear", route, saved_user)
                if not automatic:
                    save_preferences(prefs, login if remember.get_active() else "", enabled,
                                     use_keyring, use_files, use_view)
                if settings:
                    tmp.cleanup()
                    win.close()
                    return
                if use_view and attachments.PLUGIN.is_file():
                    actions = AttachmentActions(Gtk, GLib)
                    bridge = attachments.Bridge(tmp.name, cmd, env,
                                            Path.home() / "Magaya-Exchange" if use_files else None,
                                            actions.notify, enabled)
                child = start_session(cmd, password, env)
                if actions:
                    actions.pid = child.pid
            except (ValueError, OSError) as exc:
                if bridge:
                    bridge.close()
                if actions:
                    actions.close()
                tmp.cleanup()
                return error(str(exc))
            win.set_visible(False)
            folder = Path.home() / "Magaya-Exchange"
            seen = document_exports(folder) if use_files else {}
            pending = {}

            def finished():
                status = child.poll()
                if status is None:
                    if use_files:
                        current = document_exports(folder)
                        for path, stamp in current.items():
                            if seen.get(path) == stamp and pending.pop(path, None) == stamp:
                                try:
                                    if attachments.valid_document(path):
                                        offer_document(app, Gtk, path)
                                except OSError:
                                    pass
                            elif seen.get(path) != stamp:
                                pending[path] = stamp
                        seen.clear()
                        seen.update(current)
                    return True
                if bridge:
                    bridge.close()
                if actions:
                    actions.close()
                tmp.cleanup()
                if status in (0, 12):  # normal exit or ERRINFO_LOGOFF_BY_USER
                    app.quit()
                else:
                    error(f"FreeRDP closed the session (code {status}). Check the cloud login and network before trying again.")
                    secret.grab_focus()
                return False

            GLib.timeout_add(650, finished)

        name.connect("entry-activated", lambda *_: secret.grab_focus())
        secret.connect("entry-activated", connect)
        submit.connect("clicked", connect)
        if saved_user and saved_auto and not settings:
            connect(automatic=True)
        else:
            win.present()
            (secret if saved_user else name).grab_focus()

    app.connect("activate", activate)
    return app.run(["magaya-explorer"])
