"""SecretStore behavior without requiring a live Secret Service."""

import pytest

from big_remote_play.utils.secret_store import InMemorySecretBackend, SecretKey, SecretStore, new_secret_id


def test_store_lookup_and_clear_secret() -> None:
    store = SecretStore(InMemorySecretBackend())
    key = SecretKey("zerotier", "api_token", "default")

    store.store(key, "zt-token", "ZeroTier token")

    assert store.lookup(key) == "zt-token"
    assert store.clear(key) is True
    assert store.lookup(key) == ""


def test_new_secret_id_is_opaque() -> None:
    first = new_secret_id()
    second = new_secret_id()

    assert first != second
    assert len(first) == 32
    assert first.isalnum()


# ── a keyring that does not answer never blocks the caller ─────────────────


def _hanging_backend(release):
    from big_remote_play.utils.secret_store import InMemorySecretBackend

    class Hanging(InMemorySecretBackend):
        def lookup(self, key):
            release.wait(5)
            return None

        def store(self, key, value, label):
            release.wait(5)

    return Hanging()


def test_an_unanswered_keyring_call_times_out_and_later_calls_fail_fast():
    import threading
    import time

    import pytest

    from big_remote_play.utils.secret_store import SecretKey, SecretStore, SecretStoreTimeout, SecretStoreUnavailable, keyring_recently_unresponsive, retry_keyring

    release = threading.Event()
    store = SecretStore(_hanging_backend(release), timeout=0.2)
    key = SecretKey("sunshine", "api_password", "default")
    started = time.monotonic()
    with pytest.raises(SecretStoreTimeout):
        store.lookup(key)
    assert time.monotonic() - started < 1.0
    assert keyring_recently_unresponsive()
    started = time.monotonic()
    with pytest.raises(SecretStoreUnavailable):  # no second wait, no second prompt
        store.store(key, "secret", "label")
    assert time.monotonic() - started < 0.1
    release.set()
    retry_keyring()  # an explicit "try again"
    assert not keyring_recently_unresponsive()


def test_backend_errors_still_reach_the_caller_as_app_errors():
    import pytest

    from big_remote_play.utils.secret_store import InMemorySecretBackend, SecretKey, SecretStore, SecretStoreUnavailable

    class Refuses(InMemorySecretBackend):
        def store(self, key, value, label):
            raise SecretStoreUnavailable("refused")

    with pytest.raises(SecretStoreUnavailable):
        SecretStore(Refuses()).store(SecretKey("a", "b", "c"), "secret", "label")


def test_a_save_finished_after_the_timeout_counts_and_reopens_the_keyring():
    import threading

    import pytest

    from big_remote_play.utils.secret_store import InMemorySecretBackend, SecretKey, SecretStore, SecretStoreTimeout, keyring_recently_unresponsive

    release, late = threading.Event(), threading.Event()

    class Prompting(InMemorySecretBackend):
        def store(self, key, value, label):
            release.wait(5)  # KWallet's "create a wallet" window, finished later
            super().store(key, value, label)

    backend = Prompting()
    key = SecretKey("a", "b", "c")
    with pytest.raises(SecretStoreTimeout):
        SecretStore(backend, timeout=0.2).store(key, "secret", "label", on_late=late.set)
    assert keyring_recently_unresponsive()
    release.set()
    assert late.wait(3)
    assert backend.lookup(key) == "secret"
    assert not keyring_recently_unresponsive()


# libsecret skips a locked item without an error.


class _Libsecret:
    """``clear`` returns False for a locked item and leaves it; a search with UNLOCK may unlock it."""

    class SearchFlags:
        ALL, UNLOCK = 2, 4

    def __init__(self, locked, unlocks):
        self.items, self.locked, self.unlocks = [SecretKey(name, "api_token", "default").attributes for name in ("zerotier", "sunshine")], locked, unlocks
        self.prompts = 0

    def _matching(self, attributes):
        return [item for item in self.items if attributes.items() <= item.items()]

    def password_search_sync(self, _schema, attributes, flags, _cancellable):
        if flags & self.SearchFlags.UNLOCK:
            self.prompts += 1
            self.locked = self.locked and not self.unlocks
        return self._matching(attributes)

    def password_clear_sync(self, _schema, attributes, _cancellable):
        found = [] if self.locked else self._matching(attributes)
        self.items = [item for item in self.items if item not in found]
        return bool(found)


def _libsecret_backend(secret):
    from big_remote_play.utils.secret_store import LibsecretBackend

    backend = LibsecretBackend.__new__(LibsecretBackend)
    backend._secret, backend._schema, backend._error = secret, object(), None
    return backend


@pytest.mark.parametrize("locked", [False, True])
def test_clear_all_unlocks_locked_items(locked):
    secret = _Libsecret(locked, unlocks=True)
    assert SecretStore(_libsecret_backend(secret)).clear_all() is True
    assert secret.items == []


def test_clear_all_reports_locked_keyring():
    from big_remote_play.utils.secret_store import SecretStoreUnavailable

    secret = _Libsecret(locked=True, unlocks=False)
    with pytest.raises(SecretStoreUnavailable):
        SecretStore(_libsecret_backend(secret)).clear_all()
    assert len(secret.items) == 2


def test_clearing_one_key_never_prompts():
    """Pages call it on the GTK thread, where an unlock prompt would freeze the window."""
    from big_remote_play.utils.secret_store import SecretStoreUnavailable

    secret = _Libsecret(locked=True, unlocks=True)
    with pytest.raises(SecretStoreUnavailable):
        SecretStore(_libsecret_backend(secret)).clear(SecretKey("zerotier", "api_token", "default"))
    assert secret.prompts == 0


def test_late_unlock_clears_nothing():
    import threading

    from big_remote_play.utils.secret_store import SecretStoreTimeout

    answered, unlocked = threading.Event(), threading.Event()

    class Prompting(_Libsecret):
        def password_search_sync(self, schema, attributes, flags, cancellable):
            if flags & self.SearchFlags.UNLOCK:
                answered.wait(5)
            found = super().password_search_sync(schema, attributes, flags, cancellable)
            unlocked.set()
            return found

    secret = Prompting(locked=True, unlocks=True)
    with pytest.raises(SecretStoreTimeout):
        SecretStore(_libsecret_backend(secret), timeout=0.2).clear_all()
    answered.set()
    assert unlocked.wait(3)
    for thread in threading.enumerate():
        if thread.name == "brp-keyring":
            thread.join(3)
    assert len(secret.items) == 2


@pytest.mark.parametrize(
    "name,missing",
    [
        ("org.freedesktop.DBus.Error.ServiceUnknown", True),
        ("org.freedesktop.DBus.Error.NameHasNoOwner", True),
        ("org.freedesktop.DBus.Error.Spawn.ChildExited", True),
        ("org.freedesktop.DBus.Error.UnknownObject", True),
        ("org.freedesktop.DBus.Error.UnknownMethod", True),
        ("org.freedesktop.Secret.Error.IsLocked", False),
        ("org.freedesktop.DBus.Error.NoReply", False),
        ("org.freedesktop.DBus.Error.AccessDenied", False),
    ],
)
def test_missing_service_told_from_refusal(name, missing):
    from gi.repository import Gio

    from big_remote_play.utils.secret_store import SecretServiceMissing, SecretStoreUnavailable

    class Fails:
        SearchFlags = _Libsecret.SearchFlags
        COLLECTION_DEFAULT = "default"

        def _fail(self, *_args):
            raise Gio.DBusError.new_for_dbus_error(name, "said so")

        password_lookup_sync = password_store_sync = password_clear_sync = password_search_sync = _fail

    store = SecretStore(_libsecret_backend(Fails()))
    key = SecretKey("a", "b", "c")
    for call in (lambda: store.lookup(key), lambda: store.store(key, "v", "l"), lambda: store.clear(key), store.clear_all):
        with pytest.raises(SecretStoreUnavailable) as raised:
            call()
        assert isinstance(raised.value, SecretServiceMissing) is missing


def test_an_empty_value_removes_the_saved_one():
    backend = InMemorySecretBackend()
    store = SecretStore(backend)
    key = SecretKey("a", "b", "c")
    store.store(key, "value", "label")
    store.store(key, "", "label")
    assert backend.lookup(key) is None
