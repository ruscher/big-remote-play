"""
Application configuration management
"""

from collections.abc import Callable
import json
import logging
import threading

from big_remote_play import paths
from big_remote_play.utils.secure_io import read_json_object, secure_write_text

_log = logging.getLogger("big-remoteplay")


class Config:
    """Configuration manager"""

    _write_lock = threading.RLock()
    # Called when settings stop reaching the disk, once until they do again.
    # Shared by every instance; may run on a worker thread.
    on_save_failed: Callable[[], object] | None = None
    _save_failing = False

    def __init__(self):
        self.config_dir = paths.CONFIG_DIR
        self.config_file = self.config_dir / "config.json"

        self.config_dir.mkdir(parents=True, exist_ok=True)

        self.config = self.load()

    def load(self):
        """The saved configuration, or the defaults when there is none."""
        try:
            saved = read_json_object(self.config_file)
        except OSError as e:
            _log.error(f"Error loading configuration: {e}")
            saved = None
        return self.default_config() if saved is None else saved

    def save(self):
        """Saves the configuration atomically; False when nothing was written"""
        try:
            secure_write_text(str(self.config_file), json.dumps(self.config, indent=2))
        except (OSError, TypeError, ValueError) as e:
            _log.error(f"Error saving configuration: {e}")
            return False
        return True

    def get(self, key, default=None):
        """Gets configuration value"""
        return self.config.get(key, default)

    def set(self, key, value) -> bool:
        """Sets a configuration value; False when it lasts only until the app closes"""
        # MainWindow, HostView and GuestView own separate Config instances.
        # Merge this key into the newest file so one page cannot undo another.
        with self._write_lock:
            try:
                saved = read_json_object(self.config_file)
            except OSError as e:
                # Saving now would replace every setting in a file nobody read.
                _log.error(f"Error loading configuration: {e}")
                self.config[key] = value
                stored = False
            else:
                self.config = self.default_config() if saved is None else saved
                self.config[key] = value
                stored = self.save()
            failed_now = not stored and not Config._save_failing
            Config._save_failing = not stored
        if failed_now and Config.on_save_failed is not None:
            Config.on_save_failed()
        return stored

    def default_config(self):
        """Returns default configuration"""
        return {
            "theme": "auto",
            "network_advanced_mode": False,
            "network": {
                "upnp": False,
                "ipv6": False,
                "discovery": True,
                "sunshine_port": 47989,
                "streaming_port": 48010,
            },
            "host": {
                "max_players": 2,
                "quality": "high",
                "audio": True,
                "input_sharing": True,
            },
            "guest": {
                "quality": "auto",
                "audio": True,
                "hw_decode": True,
                "fullscreen": False,
            },
            "advanced": {
                "verbose_logging": False,
                "auto_start_sunshine": False,
            },
        }

    def reset_defaults(self):
        """Replace the complete app configuration with canonical defaults."""
        with self._write_lock:
            previous = self.config
            self.config = self.default_config()
            if self.save():
                return True
            self.config = previous
            return False
