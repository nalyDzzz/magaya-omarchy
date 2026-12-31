"""Drive the installed GTK sign-in form in a disposable X display with synthetic data."""

from pathlib import Path
import runpy
import sys
import threading
from unittest.mock import patch

archive = str(Path.home() / ".local/share/magaya-explorer/launcher.pyz")
sys.path.insert(0, archive)
import desktop
import discovery
from requests_ntlm import HttpNtlmAuth  # Verify the installed authentication dependency.

launcher = runpy.run_path(archive)
Adw, GLib, Gtk = desktop.gtk_modules()
user = "12345.test@magayacloud.com"
password = "sample"
route = dict(host="demo.magayacloud.com", gateway="gateway.magayacloud.com",
             broker="tsv://MS Terminal Services Plugin.1.Demo")


def resolve(login, secret, ca, parser):
    assert threading.current_thread() is not threading.main_thread()
    assert (login, secret) == (user, password)
    assert Path(ca).is_file() and callable(parser)
    return route


def widgets(widget):
    yield widget
    child = widget.get_first_child()
    while child:
        yield from widgets(child)
        child = child.get_next_sibling()


def sign_in():
    app = Gtk.Application.get_default()
    if not app or not app.get_active_window():
        return True
    children = list(widgets(app.get_active_window()))
    name = next(row for row in children if type(row) is Adw.EntryRow)
    secret = next(row for row in children if isinstance(row, Adw.PasswordEntryRow))
    name.set_text(user)
    secret.set_text(password)
    next(button for button in children if isinstance(button, Gtk.Button) and
         button.get_label() == "Sign in").emit("clicked")
    return False


sys.argv = [archive, "--gui"]
GLib.timeout_add(100, sign_in)
with (patch.object(discovery, "discover", side_effect=resolve) as lookup,
      patch.object(desktop, "start_session") as start,
      patch.object(desktop, "preferences", return_value=("", False, False, False, False))):
    start.return_value.poll.return_value = 0
    assert launcher["main"]() == 0
    lookup.assert_called_once()
    start.assert_called_once()
    command, supplied, _ = start.call_args.args
    assert supplied == password and "/v:demo.magayacloud.com:3389" in command
    assert all(password not in item for item in command)
print("GTK sign-in passed with simulated discovery and FreeRDP.")
