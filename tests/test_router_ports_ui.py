"""Share → Overview → Over the internet without a VPN: what the router really did."""

from __future__ import annotations

import pytest

pytest.importorskip("gi")

from big_remote_play.host import router_ports  # noqa: E402
from big_remote_play.host.router_ports import Outcome, RouterState  # noqa: E402
from test_connect_your_devices import texts  # noqa: E402
from test_performance_monitor import wait  # noqa: E402
from test_ui_task_flows import ui as _ui_fixture  # noqa: E402

ui = _ui_fixture
PORTS = ((47984, "TCP"), (47989, "TCP"), (48010, "TCP"), (47998, "UDP"), (47999, "UDP"), (48000, "UDP"))


@pytest.fixture
def host(ui):
    view = ui.host_view
    view.is_hosting = view._router_wanted = True
    view.direct_access_group.set_visible(True)
    yield view
    view.is_hosting = False


def test_open_ports_give_the_address_for_moonlight(host):
    state = RouterState(found=True, url="u", model="ZTE F6645P", external_ip="177.235.186.139", connected=True)
    host._show_router_ports((Outcome(state, PORTS), "177.235.186.139", (), "ruscher.example.org"))
    content = texts(host.direct_access_group)
    assert "Game ports open on the router" in content and "ZTE F6645P" in content
    assert "177.235.186.139" in content and "ruscher.example.org" in content
    assert "administration panel stays closed" in content


def test_a_router_without_upnp_says_how_to_turn_it_on(host):
    host._show_router_ports((Outcome(RouterState(problem="no_router")), "", (), ""))
    content = texts(host.direct_access_group)
    assert "The router did not answer" in content and "Address for Moonlight" not in content


def test_cgnat_never_offers_an_address_that_cannot_work(host):
    state = RouterState(found=True, url="u", model="Router", external_ip="100.70.1.2", connected=True)
    host._show_router_ports((Outcome(state, PORTS), "203.0.113.9", (), ""))
    content = texts(host.direct_access_group)
    assert "Another network sits in front of the router" in content and "Address for Moonlight" not in content


def test_sunshine_own_upnp_stays_off_because_the_app_checks_the_ports(host):
    host.upnp_row.set_active(True)
    assert host._build_sunshine_config().get("upnp") == "disabled" or "upnp" not in host._build_sunshine_config()


class Router:
    """The router as router_ports reports it; ``during`` runs while it is being asked to open."""

    def __init__(self, monkeypatch, *, keeps=(), during=lambda: None):
        self.open: set[tuple[int, str]] = set()
        self.keeps, self.during = set(keeps), during
        self.firewall: list[int] = []
        monkeypatch.setattr(router_ports, "open_ports", self.open_ports)
        monkeypatch.setattr(router_ports, "close_ports", self.close_ports)
        monkeypatch.setattr("big_remote_play.host.firewall_check.check_firewall", lambda base: self.firewall.append(base) or 1 / 0)
        monkeypatch.setattr("big_remote_play.private_network.public_address.cached_public_addresses", lambda: 1 / 0)

    def open_ports(self, ports):
        self.during()
        self.open |= set(ports)
        return Outcome(RouterState(found=True), tuple(ports), (), tuple(ports))

    def close_ports(self, ports):
        left = tuple(port for port in ports if port in self.keeps)
        self.open -= set(ports) - self.keeps
        return Outcome(RouterState(found=True), (), left)


def test_ports_asked_for_while_sharing_stops_do_not_stay_open(host, monkeypatch):
    router = Router(monkeypatch)
    host._router_wanted = False  # sharing stopped before the worker began
    assert host._open_router_ports() is None and not router.open


def test_a_changed_port_closes_the_ones_it_opened(host, monkeypatch):
    router = Router(monkeypatch)
    monkeypatch.setattr(host, "_sunshine_base_port", lambda: 47989)
    host._open_router_ports()
    monkeypatch.setattr(host, "_sunshine_base_port", lambda: 50000)
    host._open_router_ports()
    assert router.open == set(router_ports.wanted_ports(50000))
    assert router.firewall == [47989, 50000]
    host._router_wanted = False
    host._close_router_ports()
    assert not router.open


def test_ports_the_router_kept_are_told_and_tried_again(host, monkeypatch):
    router = Router(monkeypatch, keeps={(47984, "TCP")})
    told = []
    monkeypatch.setattr(host, "show_toast", told.append)
    host._open_router_ports()
    host.upnp_row.set_active(False)
    host._sync_router_ports()
    assert wait(lambda: told) and "TCP 47984" in told[0] and "47989" not in told[0]
    router.keeps.clear()
    assert host._close_router_ports() == () and not router.open


def test_a_router_that_lists_nothing_is_not_called_silent(host):
    state = RouterState(found=True, url="u", problem="refused")
    host._show_router_ports((Outcome(state, (), PORTS, PORTS), "", (), ""))
    assert "did not answer" not in texts(host.direct_access_group)
