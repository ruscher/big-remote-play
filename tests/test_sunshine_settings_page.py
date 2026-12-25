"""Advanced server settings: what the page shows, saves and does, with real widgets and no Sunshine."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace

import gi
import pytest

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gtk  # noqa: E402

from big_remote_play import paths  # noqa: E402
from big_remote_play.ui.sunshine_preferences import SunshineSettings  # noqa: E402

pytestmark = pytest.mark.skipif(Gdk.Display.get_default() is None, reason="needs a display (gui-run, xvfb-run)")


@pytest.fixture
def conf(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setattr(paths, "SUNSHINE_CONFIG_DIR", tmp_path / "sunshine")
    (tmp_path / "sunshine").mkdir()
    return tmp_path / "sunshine" / "sunshine.conf"


def widgets(root: Gtk.Widget, kind: type) -> Iterator[Gtk.Widget]:
    if isinstance(root, kind):
        yield root
    child = root.get_first_child()
    while child is not None:
        yield from widgets(child, kind)
        child = child.get_next_sibling()


def test_config_files_are_the_ones_sunshine_uses(conf, monkeypatch):
    opened = []
    monkeypatch.setattr("big_remote_play.utils.uri.open_uri", lambda widget, uri: opened.append((widget, uri)))
    conf.write_text("file_apps = games/mine.json\n")
    apps = conf.parent / "games" / "mine.json"
    key = conf.parent / "credentials" / "cakey.pem"
    for file in (apps, key):
        file.parent.mkdir()
        file.touch()
    group = Adw.PreferencesGroup()
    SunshineSettings().setup_config_files_tab(group)
    rows = {row.get_subtitle(): row for row in widgets(group, Adw.ActionRow)}
    assert {str(apps), str(key), str(conf)} <= rows.keys()
    assert not any(row.has_css_class("error") for row in rows.values())

    buttons = {path: next(widgets(row, Gtk.Button)) for path, row in rows.items()}
    buttons[str(apps)].emit("clicked")
    assert opened == [(buttons[str(apps)], apps.as_uri())]
    missing = next(button for path, button in buttons.items() if str(conf.parent / "sunshine.log") in path)
    assert not missing.get_sensitive()


@pytest.fixture
def page(conf):
    """The sheet in a window, as the person opens it, and a way to find a row and the messages."""
    Gtk.Settings.get_default().set_property("gtk-enable-animations", False)
    conf.write_text("external_ip = 203.0.113.7\nkeyboard = disabled\n")
    window = Adw.Window(content=Gtk.Box())
    window.present()
    dialog = SunshineSettings().build_dialog()
    dialog.present(window)
    yield SimpleNamespace(
        row=lambda title: next(row for row in widgets(dialog, Adw.PreferencesRow) if row.get_title() == title),
        messages=lambda: [toast.get_title() for toast in toasts],
        dialog=dialog,
    )
    dialog.force_close()
    window.destroy()


toasts: list[Adw.Toast] = []


@pytest.fixture(autouse=True)
def _recorded_toasts(monkeypatch):
    toasts.clear()
    monkeypatch.setattr(Adw.ToastOverlay, "add_toast", lambda _overlay, toast: toasts.append(toast))


def test_a_typed_address_is_saved_once_when_applied(page, conf):
    row = page.row("External IP")
    for text in ("2", "20", "203.0.113.9"):
        row.set_text(text)
    assert "203.0.113.7" in conf.read_text()
    row.emit("apply")
    assert "external_ip = 203.0.113.9" in conf.read_text()
    assert "203.0.113.7" in conf.with_name("sunshine.conf.previous").read_text()
    row.set_text("")
    row.emit("apply")
    assert "external_ip" not in conf.read_text()
    assert page.messages() == []


@pytest.mark.parametrize(
    "title, text, saved",
    [
        ("External IP", "not an address", False),
        ("Bind Address", "192.168.1.5:80", False),
        ("Bind Address", "::", True),
        ("Trusted Web UI Origins", "http://play.example", False),
        ("Trusted Web UI Origins", "https://play.example/admin", False),
        ("Trusted Web UI Origins", "https://a b", False),
        ("Trusted Web UI Origins", "https://play.example, https://[2001:db8::1]:47990", True),
    ],
)
def test_text_sunshine_cannot_use_is_not_saved(page, conf, title, text, saved):
    before = conf.read_text()
    row = page.row(title)
    row.set_text(text)
    row.emit("apply")
    assert (text in conf.read_text()) == saved
    assert row.has_css_class("error") == bool(page.messages()) == (not saved)
    if not saved:
        assert conf.read_text() == before and row.get_text() == text


def test_a_setting_that_cannot_be_saved_goes_back_and_says_so(page, conf):
    conf.write_bytes(b"keyboard = disabled\n\xff\n")
    switch, number, choice, text = (page.row(title) for title in ("Enable Keyboard Input", "Packet Size", "LAN Encryption", "External IP"))
    switch.set_active(True)
    number.set_value(1200)
    choice.set_selected(2)
    text.set_text("203.0.113.9")
    text.emit("apply")
    assert (switch.get_active(), number.get_value(), choice.get_selected(), text.get_text()) == (False, 0, 0, "203.0.113.7")
    assert len(page.messages()) == 4
    assert conf.read_bytes() == b"keyboard = disabled\n\xff\n"
