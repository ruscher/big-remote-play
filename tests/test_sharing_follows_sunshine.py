"""Share: what is shown and done when Sunshine starts or ends without this window, and what stopping leaves alone."""

from __future__ import annotations

import threading
from unittest.mock import Mock

import pytest

pytest.importorskip("gi")

from big_remote_play.host import window_capture  # noqa: E402
from big_remote_play.ui import host_view  # noqa: E402
from big_remote_play.utils.network import NetworkDiscovery  # noqa: E402
from test_performance_monitor import wait  # noqa: E402
from test_ui_task_flows import ui as _ui_fixture  # noqa: E402

ui = _ui_fixture


@pytest.fixture
def server(ui, monkeypatch):
    """The Share page and whether Sunshine runs, as the test decides."""
    host = ui.host_view
    server = Mock(host=host, running=False, told=[], listening=[])
    monkeypatch.setattr(host.sunshine, "is_running", lambda: server.running)

    def stop():
        server.running = False
        return True

    server.stop.side_effect = stop
    monkeypatch.setattr(host.sunshine, "stop", server.stop)
    monkeypatch.setattr(host, "show_error_dialog", lambda heading, body: server.told.append(heading))
    monkeypatch.setattr(NetworkDiscovery, "start_pin_listener", lambda _self, code, *_args: server.listening.append(code) or (lambda: server.listening.remove(code)))
    monkeypatch.setattr(host.perf_monitor, "start_monitoring", lambda: None)
    host.input_priority.sync = Mock()
    yield server
    host.is_hosting = False


def test_a_sunshine_started_elsewhere_is_shown_and_answers_searches(ui, server):
    server.running = True
    server.host.follow_sunshine(True)
    assert wait(lambda: server.host.is_hosting)
    assert server.listening == [server.host.pin_code] and server.host.pin_code
    assert server.host.input_priority.sync.call_args.kwargs["hosting"]


def test_a_sunshine_that_ended_is_told_and_cleaned_up(ui, server):
    server.running = True
    server.host.follow_sunshine(True)
    assert wait(lambda: server.host.is_hosting)
    server.running = False
    server.host.follow_sunshine(False)
    assert wait(lambda: not server.host.is_hosting)
    assert server.listening == [] and len(server.told) == 1
    server.running = True
    server.host.follow_sunshine(True)
    assert wait(lambda: server.host.is_hosting)
    server.host.stop_hosting()
    assert wait(lambda: not server.host.is_hosting) and len(server.told) == 1  # asked for: no alarm


def test_an_old_reading_changes_nothing(ui, server):
    asked = threading.Event()
    server.host.sunshine.is_running = lambda: asked.set() or server.running
    server.host.follow_sunshine(True)
    assert wait(asked.is_set) and not wait(lambda: server.host.is_hosting, 0.2)


def test_a_reading_during_a_start_is_not_followed(ui, server):
    server.running = True
    server.host._set_sharing_transition("starting")
    server.host.follow_sunshine(True)
    assert not wait(lambda: server.host.is_hosting, 0.2)
    server.host._set_sharing_transition(None)


def test_a_silent_sunshine_is_checked(ui, server):
    server.host.is_hosting = True
    for _reading in range(2):
        server.host._show_server_answering(False)
    assert wait(lambda: not server.host.is_hosting) and len(server.told) == 1


def test_the_end_of_a_shared_game_is_told_by_its_own_watch(ui, server, monkeypatch):
    server.host.is_hosting, server.host._capture_watch_id = True, 1
    checked = threading.Event()
    monkeypatch.setattr(window_capture, "helper_running", lambda _state: checked.set())
    server.host.follow_sunshine(False)
    assert wait(checked.is_set) and server.host.sharing_transition is None and server.told == []
    server.host._capture_watch_id = None


def test_a_second_click_while_sharing_changes_state_does_nothing(ui, server, monkeypatch):
    begun = []
    monkeypatch.setattr(server.host, "start_hosting", lambda: begun.append(True))
    server.host._set_sharing_transition("starting")
    server.host.toggle_hosting(server.host.overview_start_button)
    server.host._perform_toggle_hosting()
    assert not wait(lambda: begun, 0.3)
    server.host._set_sharing_transition(None)


@pytest.mark.parametrize("kind", ["steam", "custom"])
def test_stopping_never_ends_the_game(ui, server, monkeypatch, kind):
    commands = []
    run = host_view.subprocess.Popen
    monkeypatch.setattr(host_view.subprocess, "Popen", lambda argv, **kwargs: commands.append(argv) if argv[0] in ("steam", "game") else run(argv, **kwargs))
    ended = Mock()
    monkeypatch.setattr(host_view.os, "killpg", ended)
    server.host._game_launch_info = {"type": kind, "app_id": "570", "name": "Dota 2", "cmd": "game --run"}
    server.host._launch_cancelled.clear()
    server.host.is_hosting = server.running = True
    server.host._launch_game_direct()
    server.host.stop_hosting()
    assert wait(lambda: not server.host.is_hosting)
    ended.assert_not_called()
    if kind == "steam":
        assert commands == [["steam", "steam://open/bigpicture"], ["steam", "steam://close/bigpicture"]]
        assert not any("rungameid" in argument for argv in commands for argument in argv)
    else:
        assert commands == [["game", "--run"]]


def test_a_window_closed_while_sharing_stops_still_stops_it(ui, server, monkeypatch):
    server.host.is_hosting = server.running = True
    started = []
    begin = threading.Thread.start
    monkeypatch.setattr(threading.Thread, "start", lambda thread: started.append(thread) or begin(thread))
    server.host.stop_hosting()
    assert not started[-1].daemon  # Python waits for it before it exits
    assert wait(lambda: not server.host.is_hosting)
