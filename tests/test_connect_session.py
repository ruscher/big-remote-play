"""One connection from Connect: which computer, when it plays, and how it ends."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import gi
import pytest

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw  # noqa: E402

from big_remote_play.guest.moonlight_client import StreamEnd  # noqa: E402
from big_remote_play.private_network import diagnostics  # noqa: E402
from big_remote_play.ui.guest_view import GuestView  # noqa: E402
from big_remote_play.utils import moonlight_config, network  # noqa: E402
from big_remote_play.utils.config import Config  # noqa: E402

from test_sunshine_settings_page import wait_for  # noqa: E402
from test_ui_task_flows import drain, ui as _ui_fixture  # noqa: E402

ui = _ui_fixture

ROOM = {"name": "Room", "ip": "192.0.2.10", "port": 47989}
STUDY = {"name": "Study", "ip": "192.0.2.11", "port": 47989}


class Moonlight:
    """A Moonlight whose window opens at once and whose video comes when ``video`` is set."""

    process = None
    audio = None

    def __init__(self):
        self.video, self.opening, self.closing = threading.Event(), threading.Event(), threading.Event()
        self.opening.set()
        self.closing.set()
        self.calls: list[tuple] = []
        self.open = False

    @property
    def connected_host(self):
        return self.calls[-1][1] if self.open else None

    def connect(self, ip, **options):
        self.calls.append(("connect", ip, options["bitrate"]))
        assert self.opening.wait(5)
        self.open = True
        return True

    def wait_for_stream(self, _timeout):
        while self.open and not self.video.wait(0.01):
            pass
        return self.open

    def is_connected(self):
        return self.open

    def disconnect(self):
        self.calls.append(("disconnect", threading.current_thread() is threading.main_thread()))
        assert self.closing.wait(5)
        self.open = False

    def connections(self):
        return [call[1:] for call in self.calls if call[0] == "connect"]


@pytest.fixture
def guest(ui, monkeypatch):
    monkeypatch.setattr(diagnostics, "probe_sunshine", lambda address, port, **_kw: SimpleNamespace(answered=True, listening=True, uniqueid="", tcp="open", codec_modes=-1))
    monkeypatch.setattr(moonlight_config, "paired_host_certificate", lambda address, paths=None, uuid="": "CERT")
    view = ui.guest_view
    view.moonlight = Moonlight()
    view.toasts = []
    monkeypatch.setattr(ui, "show_toast", view.toasts.append)
    monkeypatch.setattr(network.NetworkDiscovery, "discover_hosts", lambda self, callback, **_kw: None)
    monkeypatch.setattr(view, "_check_stream_sound", lambda _attempt: None)
    ui.navigate_to("guest")
    view.update_hosts_list([ROOM, STUDY])
    yield view
    view.moonlight.video.set()
    view.moonlight.opening.set()
    view.moonlight.closing.set()


def play(guest, host=ROOM):
    guest.connect_to_host(dict(host))
    guest.moonlight.video.set()
    wait_for(lambda: guest.is_connected)


def marked(guest):
    return [host["name"] for card, host in guest._host_cards if card.has_css_class("selected")]


# ── what the page says ───────────────────────────────────────────────────


def test_it_plays_only_when_video_arrives(guest):
    guest.connect_to_host(dict(ROOM))
    wait_for(lambda: guest.moonlight.open)
    drain()
    assert not guest.is_connected and not guest.session_box.get_visible()
    assert guest.connect_status.get_label() == "Connecting to Room…"
    guest.moonlight.video.set()
    wait_for(lambda: guest.is_connected)
    assert guest.session_box.get_visible() and guest.connect_status.get_label() == "Playing on Room"


def test_the_computer_named_is_the_one_connected_to(guest):
    guest.host_card(1).emit("clicked")
    guest.moonlight.video.set()
    wait_for(lambda: guest.is_connected)
    guest.on_cancel_connection(None)
    wait_for(lambda: not guest._stopping)
    play(guest, ROOM)  # as by address, by code or from the history
    assert guest.connect_status.get_label() == "Playing on Room" and marked(guest) == ["Room"]


def test_a_connection_by_address_can_be_stopped_with_no_computer_listed(guest):
    guest.update_hosts_list([])
    guest.connect_manual(" [2001:db8::10] ", "")
    wait_for(lambda: guest.moonlight.open)
    drain()
    assert guest.connect_status.get_mapped() and guest.main_connect_btn.get_mapped()
    assert guest.current_host == {"name": "2001:db8::10", "ip": "2001:db8::10", "port": 47989, "provider": "manual"}


def test_a_search_that_ends_while_connecting_stops_looking(guest, monkeypatch):
    answer = []
    monkeypatch.setattr(network.NetworkDiscovery, "discover_hosts", lambda self, callback, **_kw: answer.append(callback))
    guest._discovery_running = False
    guest.discover_hosts()
    guest.connect_to_host(dict(ROOM))
    answer[0]([ROOM, STUDY])
    assert not guest._searching.get_visible() and len(guest.listed_hosts()) == 2


# ── ending and connecting again ──────────────────────────────────────────


def test_a_lost_stream_is_retried_after_moonlight_was_closed(guest):
    guest.bitrate_scale.set_value(12)
    play(guest)
    dialog = guest.show_stream_lost(StreamEnd(-1, 372))
    guest.moonlight.open = False
    guest.monitor_connection()
    assert not guest.is_connected and guest.toasts[-1] == "Moonlight closed"
    dialog.emit("response", "lower")
    dialog.force_close()
    wait_for(lambda: guest.is_connected)
    assert guest.moonlight.connections()[-1] == (ROOM["ip"], 6000)


def test_connecting_again_does_not_wait_on_the_window(guest):
    play(guest)
    guest.moonlight.closing.clear()
    guest.apply_settings_buttons[0].emit("clicked")
    wait_for(lambda: guest.moonlight.calls[-1][0] == "disconnect")
    assert guest.moonlight.calls[-1] == ("disconnect", False)
    guest.moonlight.closing.set()
    wait_for(lambda: len(guest.moonlight.connections()) == 2)
    wait_for(lambda: guest.is_connected)
    assert "Moonlight closed" not in guest.toasts


def test_stopping_ends_the_stream_without_an_alarm(guest):
    play(guest)
    guest.main_connect_btn.emit("clicked")
    wait_for(lambda: not guest._stopping)
    assert not guest.is_connected and not guest.session_box.get_visible() and not guest._connection_timer
    assert guest.toasts == []


# ── answers that come too late ───────────────────────────────────────────


@pytest.mark.parametrize("leave", ["stop", "close"])
def test_moonlight_that_opens_after_stop_is_closed(guest, leave):
    guest.moonlight.opening.clear()
    guest.connect_to_host(dict(ROOM))
    wait_for(guest.moonlight.connections)
    guest.on_cancel_connection(None) if leave == "stop" else guest.cleanup()
    guest.moonlight.video.set()
    guest.moonlight.opening.set()
    guest._connect_thread.join(5)
    drain()
    assert not guest.moonlight.open and not guest.is_connected


def test_a_stream_confirmed_after_stop_is_not_shown(guest):
    guest.connect_to_host(dict(ROOM))
    wait_for(lambda: guest.moonlight.open)
    guest.moonlight.video.set()
    guest._connect_thread.join(5)  # its answer waits in the main loop
    guest.moonlight.closing.clear()
    guest.on_cancel_connection(None)
    drain()
    assert not guest.is_connected
    guest.moonlight.closing.set()
    wait_for(lambda: not guest._stopping)


def test_only_one_connection_at_a_time(guest):
    guest.moonlight.closing.clear()
    guest.connect_to_host(dict(ROOM))
    wait_for(lambda: guest.moonlight.open)
    guest.connect_to_host(dict(STUDY))  # still connecting
    guest.on_cancel_connection(None)
    guest.connect_to_host(dict(STUDY))  # still stopping
    guest.moonlight.closing.set()
    wait_for(lambda: not guest._stopping)
    assert [ip for ip, _rate in guest.moonlight.connections()] == [ROOM["ip"]]


# ── settings ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("settings, automatic", [({"audio": True}, False), ({}, True)])
def test_choices_older_than_automatic_quality_are_kept(ui, settings, automatic):
    ui.guest_view.moonlight_config.set_many({"width": "1280", "height": "720", "fps": "30", "bitrate": "5000"})
    Config().set("guest", settings)
    page = GuestView()
    try:
        page.audio_row.set_active(not page.audio_row.get_active())  # any other setting saved
        assert page._is_automatic() is automatic
        assert (page.moonlight_config.get("bitrate") == "5000") is not automatic
    finally:
        page.cleanup()


@pytest.mark.parametrize("change", [lambda guest: guest.audio_row.set_active(not guest.audio_row.get_active()), lambda guest: guest.reset_to_defaults()])
def test_settings_that_cannot_be_saved_are_told(guest, monkeypatch, change):
    monkeypatch.setattr(guest.moonlight_config, "set_many", lambda _values: False)
    change(guest)
    assert len(guest.toasts) == 1 and "Check file permissions" in guest.toasts[0]


@pytest.mark.parametrize("typed, kept", [("75", "75"), ("²", None), ("9", None), ("481", None), ("", None)])
def test_a_typed_frame_rate_is_one_moonlight_takes(guest, monkeypatch, typed, kept):
    errors = []
    monkeypatch.setattr(guest, "show_error_dialog", lambda title, _message: errors.append(title))
    monkeypatch.setattr(guest, "show_custom_input_dialog", lambda _title, _text, answer, **_options: answer(typed))
    guest.fps_row.set_selected(guest._CUSTOM_FPS_INDEX)
    assert (guest.custom_fps_val or None) == kept and bool(errors) == (kept is None)


def test_the_pairing_window_names_what_share_shows(guest, ui):
    guest.show_pairing_dialog(ROOM["ip"], "1234", hostname="Room")
    dialog = ui.get_visible_dialog()
    assert isinstance(dialog, Adw.AlertDialog)
    for name in ("Pair a new device", "Approve"):
        assert name in dialog.get_body()
    guest.close_pairing_dialog()
