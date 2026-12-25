"""Advanced server settings: what the page shows, saves and does, with real widgets and no Sunshine."""

from __future__ import annotations

from collections.abc import Iterator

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
