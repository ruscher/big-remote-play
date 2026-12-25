"""Share: each step of a start and a stop, what a Game Window never shows, and what waits for a yes.

Guards: ordering, privacy, authorization. Each test fails when its step is skipped.
"""

from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

pytest.importorskip("gi")

from gi.repository import Adw, Gtk  # noqa: E402

from big_remote_play.host import stream_display, window_capture  # noqa: E402
from big_remote_play.host.pairing_requests import PairRequest  # noqa: E402
from big_remote_play.host.sunshine_manager import PIN_CHOOSE, PendingPairing, PinResult  # noqa: E402
from big_remote_play.utils.audio import AudioRoutingSession  # noqa: E402
from big_remote_play.utils.network import NetworkDiscovery  # noqa: E402
from test_performance_monitor import wait  # noqa: E402
from test_ui_task_flows import _choose, _game, _refreshed, open_games as _open_games, ui as _ui_fixture, widget_tree  # noqa: E402

ui = _ui_fixture
open_games = _open_games


@pytest.fixture
def steps(ui, monkeypatch):
    """What a start and a stop did, in order; ``steps.after[name]`` runs right after a step."""
    host = ui.host_view
    done: list[str] = []
    steps = SimpleNamespace(host=host, done=done, after={}, answers={}, told=[])

    def step(name, answer=None):
        def run(*_args, **_kwargs):
            done.append(name)
            steps.after.get(name, lambda: None)()
            return steps.answers.get(name, answer)

        return run

    monkeypatch.setattr(host.sunshine, "is_running", lambda: False)
    monkeypatch.setattr(host.sunshine, "ensure_desktop_app", step("library", True))
    monkeypatch.setattr(host.sunshine, "configure", step("configure", True))
    monkeypatch.setattr(host.sunshine, "start", step("start", (True, "")))
    monkeypatch.setattr(host.sunshine, "stop", step("stop", True))
    monkeypatch.setattr(NetworkDiscovery, "start_pin_listener", lambda *_args: step("no more searches"))
    monkeypatch.setattr(AudioRoutingSession, "begin", step("audio"))
    monkeypatch.setattr(AudioRoutingSession, "remember_feeders", lambda _self: None)
    monkeypatch.setattr(AudioRoutingSession, "end", step("audio back"))
    monkeypatch.setattr(window_capture, "stop_helper", step("private screen gone"))
    monkeypatch.setattr(window_capture, "clear_state", step("capture forgotten"))
    monkeypatch.setattr(stream_display.StreamDisplay, "restore", step("screen back"))
    monkeypatch.setattr(host, "_close_router_ports", step("ports closed"))
    monkeypatch.setattr(host, "_sync_moonlight_entries", lambda _entries: None)
    monkeypatch.setattr(host, "_on_hosting_error", lambda message, running=False: steps.told.append(message) and False)
    monkeypatch.setattr(host, "_on_hosting_started", lambda result: False)
    monkeypatch.setattr(host, "_on_hosting_stopped", lambda stopped: False)
    yield steps
    host._closed = False


@pytest.mark.parametrize(("moment", "last"), [("audio", "audio"), ("private screen gone", "capture forgotten")])
def test_a_window_closed_during_a_start_shares_nothing(steps, moment, last):
    steps.after[moment] = lambda: setattr(steps.host, "_closed", True)
    steps.host._run_start_hosting(steps.host._collect_hosting_config())
    assert "start" not in steps.done and "configure" not in steps.done
    assert steps.done[-3:] == [last, "no more searches", "audio back"]


def test_a_window_closed_as_sunshine_starts_stops_it(steps):
    steps.after["start"] = lambda: setattr(steps.host, "_closed", True)
    steps.host._run_start_hosting(steps.host._collect_hosting_config())
    assert steps.done[-3:] == ["stop", "no more searches", "audio back"]


@pytest.mark.parametrize("refused", ["library", "configure"])
def test_sunshine_never_starts_with_settings_that_were_not_written(steps, refused):
    steps.answers[refused] = False
    steps.host._run_start_hosting(steps.host._collect_hosting_config())
    assert "start" not in steps.done
    assert wait(lambda: steps.told)


def test_a_failed_start_ends_the_private_screen(steps):
    steps.answers["start"] = (False, "no encoder")
    steps.after["start"] = lambda: setattr(steps.host, "_capture_process", Mock())
    steps.host._run_start_hosting(steps.host._collect_hosting_config())
    assert "private screen gone" in steps.done[steps.done.index("start") :]


def test_a_stop_gives_everything_back_after_sunshine_ends(steps):
    host = steps.host
    host._run_start_hosting(host._collect_hosting_config())
    steps.done.clear()
    host._closed = True
    host._run_stop_hosting()
    assert steps.done == ["stop", "no more searches", "private screen gone", "capture forgotten", "screen back", "audio back", "ports closed"]


def test_keys_held_by_the_other_device_are_released_before_the_stop(steps, monkeypatch):
    host = steps.host
    monkeypatch.setattr(host.input_priority, "sync", lambda *, hosting, source: steps.done.append(f"input {hosting}"))
    host.stop_hosting()
    assert wait(lambda: "ports closed" in steps.done or "audio back" in steps.done or "screen back" in steps.done)
    assert steps.done.index("input False") < steps.done.index("stop")
    host.sharing_transition = None


def test_a_command_with_an_open_quote_is_refused(ui):
    host = ui.host_view
    host._select_source("custom")
    host.custom_name_entry.set_text("Game")
    host.custom_cmd_entry.set_text('"/games/run.sh')
    with pytest.raises(ValueError):
        host._collect_hosting_config()


# ── What a Game Window never shows ───────────────────────────────────────


def test_a_game_window_never_names_a_real_screen(ui, open_games):
    host = ui.host_view
    host.available_monitors = [("Automatic", "auto"), ("Desk", "DP-1")]
    host.monitor_row.set_model(Gtk.StringList.new(["Automatic", "Desk"]))
    host.monitor_row.set_selected(1)
    assert host._collect_hosting_config()["sunshine_config"]["output_name"] == "DP-1"
    host._select_source("game_window")
    open_games["windows"] = [_game(1, "Alpha")]
    _refreshed(host)
    _choose(host, "Alpha")
    config = host._collect_hosting_config()["sunshine_config"]
    assert config["output_name"] is None and config["adapter_name"] is None and config["capture"] == "kwin"
    assert "DP-1" not in str(config)


def test_a_private_screen_left_without_a_server_is_ended(ui, monkeypatch):
    ended = []
    left = {"state": "running", "pid": 1}
    monkeypatch.setattr(window_capture, "read_state", lambda path=None: left)
    monkeypatch.setattr(window_capture, "stop_helper", ended.append)
    ui.host_view._recover_game_window_capture()
    assert wait(lambda: ended == [left])


def test_a_game_window_never_opens_the_router(ui, monkeypatch):
    host = ui.host_view
    asked = []
    monkeypatch.setattr(host, "_open_router_ports", lambda: asked.append("open"))
    monkeypatch.setattr(host, "_close_router_ports", lambda: asked.append("close"))
    monkeypatch.setattr(host.perf_monitor, "start_monitoring", lambda: None)
    host.upnp_row.set_active(True)
    host.is_hosting = True
    host._game_window_session = {"name": "Alpha"}
    host._sync_router_ports()
    assert not wait(lambda: asked, 0.2)
    host._game_window_session = None
    host._sync_router_ports()
    assert wait(lambda: "open" in asked)
    host.is_hosting = False
    host._sync_router_ports()


def test_an_answer_about_an_ended_game_window_is_not_told(ui, monkeypatch):
    host = ui.host_view
    told = Mock()
    monkeypatch.setattr(host, "show_toast", told)
    host._game_reopened({"reopened_at": 1.0}, "Alpha", False)
    assert not told.called


# ── Passwords and pairing ────────────────────────────────────────────────


@pytest.fixture
def pairing(ui, monkeypatch):
    """The Pair a new device card while sharing, and the PINs Sunshine got."""
    host = ui.host_view
    sent = []
    answers = [PinResult(True, 200, "")]

    def send_pin(pin, name="", auth=None, pairing_id=None):
        sent.append((pin, pairing_id, name))
        return answers.pop(0) if len(answers) > 1 else answers[0]

    monkeypatch.setattr(host.sunshine, "send_pin", send_pin)
    monkeypatch.setattr(host.sunshine, "discard_abandoned_pairings", lambda _auth=None: 0)
    monkeypatch.setattr(host.sunshine, "running_app_id", lambda: 0)
    monkeypatch.setattr(host, "_get_sunshine_creds", lambda: ("admin", "secret"))
    monkeypatch.setattr(host, "_refresh_paired_devices", lambda: None)
    host.is_hosting = True
    yield SimpleNamespace(host=host, sent=sent, answers=answers)
    host.is_hosting = False


def test_only_four_digits_are_sent_while_sharing_and_once(pairing):
    host = pairing.host
    host.pair_entry.set_text("12a4")
    host.pair_with_entered_pin()
    host.is_hosting = False
    host.pair_entry.set_text("1234")
    host.pair_with_entered_pin()
    assert not host._pairing_busy
    host.is_hosting = True
    host.pair_with_entered_pin()
    host.pair_with_entered_pin()
    assert wait(lambda: not host._pairing_busy)
    assert [pin for pin, _id, _name in pairing.sent] == ["1234"]


def test_the_pin_goes_to_the_device_the_person_picked(ui, pairing):
    waiting = (PendingPairing("aaaa1111", "TV", "192.0.2.1"), PendingPairing("bbbb2222", "Phone", "192.0.2.2"))
    pairing.answers[:] = [PinResult(False, PIN_CHOOSE, "", waiting), PinResult(True, 200, "")]
    pairing.host.pair_entry.set_text("1234")
    pairing.host.pair_with_entered_pin()
    assert wait(lambda: ui.get_visible_dialog() is not None)
    buttons = [widget for widget in widget_tree(ui.get_visible_dialog()) if isinstance(widget, Gtk.Button) and widget.get_label() == "Pair"]
    buttons[1].emit("clicked")
    assert wait(lambda: len(pairing.sent) == 2)
    assert pairing.sent[1] == ("1234", "bbbb2222", "Phone")


def test_a_refused_password_keeps_the_chosen_request(ui, pairing, monkeypatch):
    host = pairing.host
    request = PairRequest("aaaa1111", "TV", "192.0.2.1", 1e9)
    host._pair_tracker.requests[request.pairing_id] = request
    pairing.answers[:] = [PinResult(False, 401, ""), PinResult(True, 200, "")]
    sheets = []
    monkeypatch.setattr(host, "open_sunshine_credentials_dialog", lambda then=None, *, cancelled=None, create=None: sheets.append((then, cancelled)))
    host._approve_pair_request(request, "1234")
    assert wait(lambda: sheets)
    then, cancelled = sheets[0]
    assert host._pair_tracker.oldest() is None  # being answered
    cancelled()
    assert host._pair_tracker.oldest() is request  # the device still waits
    then(("admin", "new"))
    assert wait(lambda: len(pairing.sent) == 2)
    assert pairing.sent[1] == ("1234", "aaaa1111", "TV")


def test_a_password_sheet_closed_after_sharing_stopped_brings_nothing_back(pairing, monkeypatch):
    host = pairing.host
    sheets = []
    monkeypatch.setattr(host, "open_sunshine_credentials_dialog", lambda then=None, *, cancelled=None, create=None: sheets.append(cancelled))
    host._send_pin_with_new_password("1234", PairRequest("aaaa1111", "TV", "192.0.2.1", 1e9))
    host.is_hosting = False
    sheets[0]()
    assert host._pair_tracker.oldest() is None


@pytest.mark.parametrize(("status", "kept"), [(200, True), (401, False), (0, False)])
def test_a_first_password_whose_answer_was_lost_is_checked(ui, pairing, monkeypatch, status, kept):
    host = pairing.host
    asked, saved = [], Mock(return_value=True)
    monkeypatch.setattr(host.sunshine, "create_user", lambda *_args: (False, "timed out"))
    monkeypatch.setattr(host.sunshine, "pending_pairings", lambda auth=None: asked.append(auth) or ([], status))
    monkeypatch.setattr(host, "_save_sunshine_creds", saved)
    host.open_sunshine_credentials_dialog(create=True)
    dialog = host._credentials_dialog
    for row in [row for row in widget_tree(dialog) if isinstance(row, Adw.PasswordEntryRow)]:
        row.set_text("one")
    dialog.save_button.emit("clicked")
    assert wait(lambda: asked == [("sunshine", "one")] and (ui.get_visible_dialog() is None if kept else dialog.save_button.get_sensitive()))
    assert saved.called is kept


def test_a_password_sheet_closed_by_the_person_says_so_once(ui, pairing, monkeypatch):
    host = pairing.host
    cancelled = Mock()
    host.open_sunshine_credentials_dialog(cancelled=cancelled)
    host._credentials_dialog.force_close()
    assert wait(lambda: cancelled.called)
    monkeypatch.setattr(host.sunshine, "pending_pairings", lambda _auth=None: ([], 200))
    monkeypatch.setattr(host, "_save_sunshine_creds", lambda *_args, **_kwargs: True)
    then = Mock()
    host.open_sunshine_credentials_dialog(then, cancelled=cancelled)
    [entry] = [row for row in widget_tree(host._credentials_dialog) if isinstance(row, Adw.PasswordEntryRow) and row.get_visible()]
    entry.set_text("secret")
    host._credentials_dialog.save_button.emit("clicked")
    assert wait(lambda: then.called)
    assert cancelled.call_count == 1


def test_a_password_sheet_closed_while_checking_does_not_go_on(ui, pairing, monkeypatch):
    host = pairing.host
    then, release = Mock(), []
    monkeypatch.setattr(host.sunshine, "pending_pairings", lambda _auth=None: wait_for_release(release))
    monkeypatch.setattr(host, "_save_sunshine_creds", lambda *_args, **_kwargs: True)
    host.open_sunshine_credentials_dialog(then)
    [entry] = [row for row in widget_tree(host._credentials_dialog) if isinstance(row, Adw.PasswordEntryRow) and row.get_visible()]
    entry.set_text("secret")
    finished = []
    submit = host._credentials_worker.submit
    monkeypatch.setattr(host._credentials_worker, "submit", lambda work, done, **options: submit(work, lambda result: (done(result), finished.append(1)), **options))
    host._credentials_dialog.save_button.emit("clicked")
    host._credentials_dialog.force_close()
    release.append(True)
    assert wait(lambda: finished)
    assert not then.called


def wait_for_release(release):
    while not release:
        time.sleep(0.01)
    return [], 200


def test_a_first_password_must_be_typed_twice_the_same(ui, pairing, monkeypatch):
    host = pairing.host
    created = Mock(return_value=(True, ""))
    monkeypatch.setattr(host.sunshine, "create_user", created)
    monkeypatch.setattr(host, "_save_sunshine_creds", lambda *_args, **_kwargs: True)
    host.open_sunshine_credentials_dialog(create=True)
    password, again = [row for row in widget_tree(host._credentials_dialog) if isinstance(row, Adw.PasswordEntryRow)]
    save = host._credentials_dialog.save_button
    save.emit("clicked")
    password.set_text("one")
    again.set_text("other")
    save.emit("clicked")
    assert save.get_sensitive()  # nothing is being checked
    again.set_text("one")
    save.emit("clicked")
    assert wait(lambda: created.called)
    created.assert_called_once_with("sunshine", "one")


def test_a_rejected_password_is_not_tried_again(ui, pairing, monkeypatch):
    host = pairing.host
    host.credentials.adopt_saved("admin", "old")
    monkeypatch.setattr(host, "_get_sunshine_creds", host.credentials.get)
    monkeypatch.setattr(host, "_create_sunshine_credentials", lambda: None)
    asked = []
    monkeypatch.setattr(host.sunshine, "pending_pairings", lambda auth=None: asked.append(auth) or (None, 401))
    host._pairing_upkeep()
    host._pairing_upkeep()
    assert asked == [("admin", "old")]


# ── Password change ──────────────────────────────────────────────────────


def password_form(ui):
    dialog = ui.get_visible_dialog()
    rows = {row.get_title(): row for row in widget_tree(dialog) if isinstance(row, (Adw.EntryRow, Adw.SwitchRow))}
    save = next(widget for widget in widget_tree(dialog) if isinstance(widget, Gtk.Button) and widget.get_label() == "Save")
    rows["New Password"].set_text("new")
    rows["Confirm New Password"].set_text("new")
    return dialog, rows, save


def test_the_saved_password_is_used_but_never_shown(ui, monkeypatch):
    host = ui.host_view
    host.credentials.adopt_saved("admin", "secret")
    answers = [(False, "Current credentials are incorrect"), (True, "Changed")]
    used = []
    monkeypatch.setattr(host.sunshine, "set_credentials", lambda user, password, current=None: used.append(current) or answers.pop(0))
    monkeypatch.setattr(host, "_save_sunshine_creds", lambda *_args: True)
    host.open_password_dialog(None)
    dialog, rows, save = password_form(ui)
    assert rows["Current Password"].get_text() == ""
    save.emit("clicked")
    assert wait(save.get_sensitive)
    assert ui.get_visible_dialog() is dialog and rows["New Password"].get_text() == "new"  # refused: nothing to type again
    save.emit("clicked")
    assert wait(lambda: ui.get_visible_dialog() is None)
    assert used == [("admin", "secret")] * 2


def test_a_reset_never_restarts_a_shared_game_window(ui, monkeypatch):
    host = ui.host_view
    reset = Mock(return_value=(True, ""))
    monkeypatch.setattr(host.sunshine, "reset_credentials", reset)
    host._game_window_session = {"name": "Alpha"}
    host.open_password_dialog(None)
    dialog, rows, save = password_form(ui)
    rows["I forgot the current password"].set_active(True)
    save.emit("clicked")
    assert save.get_sensitive() and ui.get_visible_dialog() is dialog
    assert not reset.called
    host._game_window_session = None


# ── What waits for a yes ─────────────────────────────────────────────────


def asks_first(ui, open_question, does) -> None:
    """The question acts on its action only, never when it is cancelled or closed."""
    for answer in ("cancel", None):
        open_question()
        question = ui.get_visible_dialog()
        assert isinstance(question, Adw.AlertDialog)
        assert question.get_close_response() == "cancel"
        if answer:
            question.emit("response", answer)
        question.force_close()
        assert wait(lambda shown=question: ui.get_visible_dialog() is not shown)
        assert not does.called
    open_question()
    ui.get_visible_dialog().emit("response", "confirm")
    assert wait(lambda: does.called)


@pytest.mark.parametrize("question", ["one device", "defaults", "firewall"])
def test_a_question_does_nothing_until_yes(ui, monkeypatch, question):
    host = ui.host_view
    does = Mock(return_value=True)
    owner, method, ask = {
        "one device": (host.sunshine, "unpair_client", lambda: host._on_device_remove(None, "uuid", "TV")),
        "defaults": (host, "reset_to_defaults", lambda: host.on_reset_clicked(None)),
        "firewall": (host, "_configure_firewall", lambda: host.on_configure_firewall_clicked(None)),
    }[question]
    monkeypatch.setattr(owner, method, does)
    asks_first(ui, ask, does)


def test_removing_every_device_waits_for_yes(ui, monkeypatch):
    host = ui.host_view
    does = Mock(return_value=True)
    monkeypatch.setattr(host, "_unpair_all_devices", does)
    host.open_paired_devices_dialog(None)
    [button] = [widget for widget in widget_tree(ui.get_visible_dialog()) if isinstance(widget, Gtk.Button) and widget.get_label() == "Remove All"]
    asks_first(ui, lambda: button.emit("clicked"), does)


def test_another_capture_waits_for_yes(ui, monkeypatch):
    host = ui.host_view
    host._cursor_report = SimpleNamespace(recommended="kwin")
    stop = Mock()
    monkeypatch.setattr(host, "stop_hosting", stop)
    host.is_hosting = True
    host._apply_cursor_fix()
    ui.get_visible_dialog().emit("response", "cancel")
    assert not stop.called and not host.config.get("pointer_capture", "")
    host.is_hosting = False


def test_public_addresses_start_masked(ui):
    host = ui.host_view
    for key, address in (("ipv4_global", "203.0.113.7"), ("ipv6_global", "2001:db8::7")):
        host.update_field(key, address)
        assert address not in host.field_widgets[key]["label"].get_text()
        host.toggle_field_visibility(key)
        assert address in host.field_widgets[key]["label"].get_text()


def test_a_change_made_just_before_closing_is_kept(ui):
    host = ui.host_view
    host.custom_name_entry.set_text("Last change")
    assert host._save_timer_id is not None
    host.cleanup()
    assert host.config.get("host", {})["custom_name"] == "Last change"
