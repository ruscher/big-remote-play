"""A saved file that could not be read, or does not parse, is never overwritten by defaults."""

from __future__ import annotations

import pytest

from big_remote_play import paths
from big_remote_play.private_network.credentials import CredentialKind, CredentialStore
from big_remote_play.private_network.devices import DevicePreferences
from big_remote_play.utils.config import Config
from big_remote_play.utils.secret_store import InMemorySecretBackend, SecretServiceMissing, SecretStore, SecretStoreUnavailable
from big_remote_play.utils.vpn_accounts import VPNAccountManager, _load_metadata, _save_metadata


def _aside(directory, name):
    return sorted(p.name for p in directory.iterdir() if p.name.startswith(name + ".corrupt-"))


def test_a_malformed_config_json_is_kept_aside_before_defaults_are_saved():
    paths.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    original = '{"theme": "gamer",'
    (paths.CONFIG_DIR / "config.json").write_text(original)
    config = Config()
    config.save()
    kept = _aside(paths.CONFIG_DIR, "config.json")
    assert len(kept) == 1
    assert (paths.CONFIG_DIR / kept[0]).read_text() == original


def test_malformed_vpn_metadata_is_kept_aside(tmp_path):
    path = tmp_path / "accounts.json"
    path.write_text("[not an object]")
    metadata = _load_metadata(path)
    _save_metadata(metadata, path)
    assert _aside(tmp_path, "accounts.json")


def test_malformed_private_network_metadata_is_kept_aside(tmp_path):
    path = tmp_path / "credentials.json"
    path.write_text("{oops")

    class _NoSecrets:
        pass

    store = CredentialStore(secret_store=_NoSecrets(), metadata_file=path)
    assert store._load() == {}
    assert _aside(tmp_path, "credentials.json")


def test_an_unreadable_file_is_left_where_it_is(tmp_path):
    path = tmp_path / "accounts.json"
    path.write_text('{"version": 1}')
    path.chmod(0)
    try:
        with pytest.raises(PermissionError):
            _load_metadata(path)
        assert path.exists() and not _aside(tmp_path, "accounts.json")
    finally:
        path.chmod(0o600)


class _NoKeyring(InMemorySecretBackend):
    def store(self, key, value, label):
        raise SecretServiceMissing("no service")

    def lookup(self, key):
        raise SecretServiceMissing("no service")


def _save_credential(path):
    CredentialStore(SecretStore(InMemorySecretBackend()), metadata_file=path).save(CredentialKind.ZEROTIER_API_TOKEN, "FAKE-token-value")


def _save_secret(path):
    CredentialStore(SecretStore(_NoKeyring()), metadata_file=path.with_name("credentials.json"), secrets_file=path).save(CredentialKind.ZEROTIER_API_TOKEN, "FAKE-token-value")


def _save_network(path, monkeypatch):
    from big_remote_play.ui import private_network_view

    monkeypatch.setattr(private_network_view, "HISTORY_FILE", str(path))
    private_network_view._save_history({"vpn": "zerotier", "network_id": "aaaa1111"})


WRITERS = {
    "accounts.json": lambda path, _patch: VPNAccountManager(metadata_file=path).set_zerotier_name("a" * 16, "Game night"),
    "credentials.json": lambda path, _patch: _save_credential(path),
    "secrets.json": lambda path, _patch: _save_secret(path),
    "devices.json": lambda path, _patch: DevicePreferences(path).rename("100.64.0.2", "Living room"),
    "history.json": _save_network,
}


@pytest.mark.parametrize("name", WRITERS)
def test_unreadable_file_refuses_next_save(tmp_path, monkeypatch, name):
    path = tmp_path / name
    path.write_text('{"kept": "by the person"}')
    path.chmod(0)
    with pytest.raises((OSError, SecretStoreUnavailable)):
        WRITERS[name](path, monkeypatch)
    path.chmod(0o600)
    assert path.read_text() == '{"kept": "by the person"}'


@pytest.mark.parametrize("name", WRITERS)
def test_damaged_file_set_aside(tmp_path, monkeypatch, name):
    path = tmp_path / name
    path.write_text('{"kept": "by the person"')
    WRITERS[name](path, monkeypatch)
    [kept] = _aside(tmp_path, name)
    assert (tmp_path / kept).read_text() == '{"kept": "by the person"'
    assert path.exists()


def test_unreadable_config_reported_once(monkeypatch):
    config = Config()
    config.set("theme", "dark")
    config.set("last_page", "host")
    told = []
    monkeypatch.setattr(Config, "on_save_failed", lambda: told.append(True))
    config.config_file.chmod(0)

    started_later = Config()
    assert started_later.set("theme", "light") is False
    assert started_later.set("theme", "gamer") is False
    assert started_later.get("theme") == "gamer"  # until the application closes
    assert told == [True]

    config.config_file.chmod(0o600)
    assert (Config().get("theme"), Config().get("last_page")) == ("dark", "host")
    assert started_later.set("theme", "light") is True


def test_restore_defaults_replaces_unreadable_config():
    config = Config()
    config.set("theme", "dark")
    config.config_file.chmod(0)
    assert config.reset_defaults()
    assert Config().get("theme") == "auto"


def test_unsaved_settings_last_until_saved(monkeypatch):
    from big_remote_play.utils import config as config_module

    def full(*_args):
        raise OSError("disk full")

    config, other_page = Config(), Config()
    config.set("theme", "dark")
    with monkeypatch.context() as disk:
        disk.setattr(config_module, "secure_write_text", full)
        assert config.set("theme", "gamer") is False
        assert config.set("last_page", "host") is False
        assert (config.get("theme"), config.get("last_page")) == ("gamer", "host")
    assert other_page.set("network_advanced_mode", True) is True
    saved = Config()
    assert (saved.get("theme"), saved.get("last_page"), saved.get("network_advanced_mode")) == ("gamer", "host", True)
