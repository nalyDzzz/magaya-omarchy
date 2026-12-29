"""GTK sign-in and session management for the Magaya RemoteApp launcher."""

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import attachments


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
    """Only the app-specific item for this exact account and destination."""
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


def place_panel():
    """Keep the floating drop target clear of the middle of the document list."""
    def query(key):
        return json.loads(subprocess.check_output(["hyprctl", "-j", key], timeout=1))

    try:
        for win in query("clients"):
            if (win.get("pid") != os.getpid() or win.get("title") != "Add to Magaya"
                    or not win.get("floating") or not re.fullmatch(r"0x[0-9a-fA-F]+", win["address"])):
                continue
            for screen in query("monitors"):
                if screen["id"] == win["monitor"]:
                    height = screen["width"] if screen["transform"] % 2 else screen["height"]
                    x = int(screen["x"]) + 24
                    y = int(screen["y"] + height / screen["scale"] - win["size"][1] - 30)
                    move = (f'hl.dispatch(hl.dsp.window.move({{window="address:{win["address"]}",'
                            f'x={x},y={y},relative=false}}))')
                    subprocess.run(["hyprctl", "eval", move], capture_output=True, timeout=1)
                    return
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        pass


def attachment_panel(app, Gtk, GLib, clipboard):
    from gi.repository import Gdk, Gio

    panel = Gtk.Window(application=app, title="Add to Magaya", resizable=False,
                       hide_on_close=True)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                  margin_top=12, margin_bottom=14, margin_start=16, margin_end=16)
    panel.set_child(box)
    label = Gtk.Label(label="Drop a file here", wrap=True, max_width_chars=34)
    label.add_css_class("heading")
    box.append(label)
    buttons = Gtk.Box(spacing=8, homogeneous=True)
    box.append(buttons)
    browse = Gtk.Button(label="Choose file…")
    buttons.append(browse)
    paste = Gtk.Button(label="Paste   Ctrl+V", visible=clipboard)
    paste.add_css_class("suggested-action")
    buttons.append(paste)
    current = None

    def submit(files, channel):
        if channel is None or channel is not current or not buttons.get_sensitive():
            return False
        if len(files) != 1 or not files[0].get_path():
            label.set_text("Choose one local file at a time.")
            return False
        buttons.set_sensitive(False)
        label.set_text("Sending to Magaya…")
        threading.Thread(target=channel.offer, args=(files[0].get_path(),), daemon=True).start()
        return True

    def choose(*_):
        def selected(dialog, result, channel):
            try:
                submit([dialog.open_finish(result)], channel)
            except GLib.Error:
                pass
        Gtk.FileDialog(title="Add to Magaya").open(panel, None, selected, current)

    def review(channel, uris):
        def confirm(dialog, answer):
            try:
                if dialog.choose_finish(answer) == 1:
                    submit([file], channel)
            except GLib.Error:
                pass
        if len(uris) != 1 or not uris[0].startswith("file:///") or "\0" in uris[0]:
            label.set_text("Copy one local file at a time.")
            return
        file = Gio.File.new_for_uri(uris[0])
        if file.get_path():
            Gtk.AlertDialog(message="Attach this file to Magaya?",
                            detail=file.get_path(), buttons=["Cancel", "Attach"],
                            cancel_button=0, default_button=1).choose(panel, None, confirm)

    def pasted(source, result, channel):
        try:
            files = source.read_value_finish(result).get_files()
        except (GLib.Error, AttributeError):
            files = []
        if channel is current:
            if files:
                submit(files, channel)
            else:
                label.set_text("Copy a file in Files first.")

    def read_clipboard(*_):
        if clipboard and current and current.active and buttons.get_sensitive():
            panel.get_clipboard().read_value_async(Gdk.FileList, GLib.PRIORITY_DEFAULT,
                                                    None, pasted, current)

    def key_pressed(_, key, code, state):
        if clipboard and key in (Gdk.KEY_v, Gdk.KEY_V) and state & Gdk.ModifierType.CONTROL_MASK:
            read_clipboard()
            return True
        return False

    browse.connect("clicked", choose)
    paste.connect("clicked", read_clipboard)
    keys = Gtk.EventControllerKey()
    keys.connect("key-pressed", key_pressed)
    panel.add_controller(keys)
    drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
    drop.connect("drop", lambda _, value, x, y: submit(value.get_files(), current))
    panel.add_controller(drop)

    def update(channel, event):
        nonlocal current
        if event == "open" and channel.active:
            current = channel
            buttons.set_sensitive(True)
            label.set_text("Drop a file here")
            panel.present()
            if os.getenv("HYPRLAND_INSTANCE_SIGNATURE"):
                GLib.timeout_add(260, lambda: threading.Thread(target=place_panel, daemon=True).start())
        elif channel is current:
            if event == "close":
                current = None
                panel.set_visible(False)
            elif isinstance(event, list) and clipboard:
                panel.present()
                review(channel, event)
            else:
                buttons.set_sensitive(True)
                label.set_text(event)

    return panel, lambda channel, event: GLib.idle_add(update, channel, event)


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


def run(archive, route, get_command, client_environment, settings=False):
    try:
        Adw, GLib, Gtk = gtk_modules()
    except (ImportError, ValueError):
        if shutil.which("notify-send"):
            subprocess.run(["notify-send", "Magaya Explorer",
                            "Install python-gobject, gtk4 and libadwaita to sign in."])
        return 1

    prefs = Path.home() / ".config/magaya-explorer/preferences.json"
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
                                  subtitle="Share text and enable Paste in Add to Magaya")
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
            login = name.get_text().strip()
            if not login:
                name.grab_focus()
                return error("Enter your full Magaya Cloud username.")
            if not settings and (not shutil.which("xfreerdp3") or not os.environ.get("DISPLAY")):
                return error("FreeRDP 3 and a running XWayland display are required.")
            enabled = clipboard.get_active()
            use_keyring = auto.get_active()
            use_files = exchange.get_active()
            use_view = viewer.get_active()
            bridge = None
            panel = None
            tmp = tempfile.TemporaryDirectory()
            try:
                cmd = get_command(route, login, clipboard=enabled, exchange=use_files)
                password = secret.get_text()
                if not password and use_keyring and saved_auto and saved_user == login:
                    password = keyring("lookup", route, login)
                elif use_keyring:
                    keyring("store", route, login, password)
                if not settings:
                    validate_password(password)
                    env = client_environment(archive, tmp.name)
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
                    panel, notify = attachment_panel(app, Gtk, GLib, enabled)
                    bridge = attachments.Bridge(tmp.name, cmd, env,
                                            Path.home() / "Magaya-Exchange" if use_files else None,
                                            notify, enabled)
                child = start_session(cmd, password, env)
            except (ValueError, OSError) as exc:
                if bridge:
                    bridge.close()
                if panel:
                    panel.destroy()
                tmp.cleanup()
                return error(str(exc))
            finally:
                secret.set_text("")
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
                if panel:
                    panel.destroy()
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
