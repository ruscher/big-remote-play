"""A page or sheet that was closed gives its memory back (each kept one held 0.3 to 3 MiB)."""

from __future__ import annotations

import gc
import weakref

import gi
import pytest

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

import big_remote_play.ui.private_network_view as pnv  # noqa: E402
from big_remote_play.host import health_checks as hc  # noqa: E402
from big_remote_play.host.game_library import GameLibrary  # noqa: E402
from big_remote_play.host.pairing_requests import PairRequest  # noqa: E402
from big_remote_play.host.sunshine_manager import SunshineHost  # noqa: E402
from big_remote_play.private_network.history import SessionHistory  # noqa: E402
from big_remote_play.ui import components, network_common, support_center  # noqa: E402
from big_remote_play.ui.dependency_installer import InstallDialog  # noqa: E402
from big_remote_play.ui.game_library_dialog import GameLibraryDialog  # noqa: E402
from big_remote_play.ui.history_dialog import HistoryDialog  # noqa: E402
from big_remote_play.ui.pairing_prompt import PairingRequestDialog  # noqa: E402
from big_remote_play.ui.preferences import PreferencesWindow  # noqa: E402
from big_remote_play.ui.vpn_accounts_dialog import VPNAccountsDialog  # noqa: E402
from big_remote_play.utils.game_detector import GameDetector  # noqa: E402

from test_connect_your_devices import TS_CONNECTED, TS_OFF, ZT_CONNECTED, Service, open_page, wait  # noqa: E402
from test_network_pages import PROFILES, Accounts  # noqa: E402
from test_sunshine_settings_page import wait_for_freed, widgets  # noqa: E402
from test_ui_task_flows import ui as _ui_fixture  # noqa: E402

ui = _ui_fixture


def test_a_handler_works_while_its_page_exists_and_does_not_keep_it():
    said = []

    class Page(Gtk.Box):
        def __init__(self):
            super().__init__()
            self.button = Gtk.Button()
            self.button.connect("clicked", components.weakly(self.say, "hello", twice=True))
            self.append(self.button)

        def say(self, text, *, twice=False):
            said.append((text, twice))

    window = Gtk.Box()
    window.append(Page())  # only GTK knows it from here on
    gc.collect()
    button, reference = window.get_first_child().button, window.get_first_child().weak_ref()
    button.emit("clicked")
    assert said == [("hello", True)]
    window.remove(window.get_first_child())
    wait_for_freed(reference)
    button.emit("clicked")
    assert len(said) == 1


@pytest.mark.parametrize("provider, status", [("tailscale", TS_CONNECTED), ("zerotier", ZT_CONNECTED), ("headscale", None)])
def test_a_method_page(ui, provider, status):
    page = open_page(ui, Service([status] if status else []), provider)
    page.view_stack.set_visible_child_name("advanced")
    ui.network_navigation.pop()
    ui.provider_page = None
    reference = page.weak_ref()
    del page
    wait_for_freed(reference)


@pytest.mark.parametrize("provider", ["tailscale", "zerotier"])
def test_a_set_up_page(ui, monkeypatch, tmp_path, provider):
    history = tmp_path / "history.json"
    history.write_text('{"history": [{"id": 1, "vpn": "%s", "network_id": "8056c2e21c000001"}]}' % provider)
    monkeypatch.setattr(pnv, "HISTORY_FILE", str(history))
    owner = open_page(ui, Service([TS_OFF]), provider)
    owner.show_setup()
    connect = ui.network_navigation.find_page("setup").get_child()
    connect._present_history()
    wait(lambda: False, 0.2)
    ui.network_navigation.pop()
    ui.network_navigation.pop()
    reference = connect.weak_ref()
    del connect
    wait_for_freed(reference)


CHECK = hc.Check("firewall", hc.WARNING, "Firewall", "Ports are closed", action="fix", action_label="Open the ports")


@pytest.fixture
def support():
    """Support, which stays in the window while its sheets open and close."""
    actions = {action for problem in support_center.problems() for action, _label in problem.actions} | {"fix"}
    center = support_center.SupportCenter(gather=lambda: lambda: None, actions=dict.fromkeys(actions, lambda: None))
    window = Adw.Window(content=center)
    window.present()
    yield center
    center.close()
    window.destroy()


@pytest.mark.parametrize("leave", ["closed", "answered"])
def test_a_support_sheet(support, leave):
    opened = []
    for show in (lambda: support.open_check(CHECK), *(lambda item=problem: support.open_problem(item) for problem in support_center.problems())):
        dialog = show()
        opened.append(dialog.weak_ref())
        wait(dialog.get_mapped)
        answers = [button for button in widgets(dialog, Gtk.Button) if button.get_label()]
        if leave == "answered" and answers:
            answers[-1].emit("clicked")
            assert support._detail_dialog is None
        dialog.force_close()
        del dialog, answers
    wait_for_freed(*opened)


def accounts(ui, tmp_path):
    return VPNAccountsDialog(ui, Accounts(PROFILES), on_add_tailscale=print, on_add_headscale=print, on_join_zerotier=print, show_toast=print)


def history(ui, tmp_path):
    kept = SessionHistory(tmp_path / "sessions.json")
    kept.finish(kept.start(host_name="PC", host_address="192.0.2.1", port=47989, provider="tailscale", resolution="1920x1080", fps=60))
    return HistoryDialog(ui, kept, on_reconnect=print, show_toast=print)


def games(_ui, tmp_path):
    return GameLibraryDialog(GameLibrary(SunshineHost(tmp_path), lambda: None), GameDetector(tmp_path))


def install(_ui, _tmp_path):
    return InstallDialog(["moonlight"], title="Get ready", description="Needed to play", on_ready=print)


def pairing(_ui, _tmp_path):
    return PairingRequestDialog(PairRequest("aaaa1111", "TV", "192.0.2.1", 1e9), on_approve=print, on_reject=print)


@pytest.mark.parametrize("build", [accounts, history, games, install, pairing])
def test_a_sheet(ui, tmp_path, build):
    owner = build(ui, tmp_path)
    sheet = getattr(owner, "dialog", owner)
    owner.present() if owner is not sheet else sheet.present(ui)
    assert wait(sheet.get_mapped)
    wait(lambda: False, 0.2)  # what it lists is on screen
    sheet.force_close()
    opened = [weakref.ref(owner), sheet.weak_ref()]
    del owner, sheet
    wait_for_freed(*opened)


def test_a_question_for_a_name(ui):
    dialog = network_common.ask_name(ui, "Rename", "A name", "PC", print)
    reference = dialog.weak_ref()
    assert wait(dialog.get_mapped)
    dialog.force_close()
    del dialog
    wait_for_freed(reference)


def test_the_backup_window(ui):
    window = PreferencesWindow(transient_for=ui, config=ui.config)
    window.present()
    assert wait(window.get_mapped)
    reference = window.weak_ref()
    window.close()
    del window
    wait_for_freed(reference)
