"""Adaptive VPN account and network management UI."""

from __future__ import annotations

from collections.abc import Callable
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, GLib, Gtk  # type: ignore

from big_remote_play.private_network.redaction import redact
from big_remote_play.utils.i18n import _
from big_remote_play.utils.icons import create_icon_widget
from big_remote_play.utils.vpn_accounts import CommandResult, TailscaleProfile, TailscaleProfiles, VPNAccountManager, ZeroTierNetwork, ZeroTierNetworks
from .components import content_dialog, content_page, name_icon_button, weakly
from .network_common import RowGroup, Worker, ask_name, loading_row, message_row, push_page, unreadable_rows


class VPNAccountsDialog:
    """List the accounts/networks that the installed VPN clients actually know.

    A sheet, or a page of ``navigation`` (Connect your devices).
    """

    def __init__(
        self,
        parent: Gtk.Window,
        manager: VPNAccountManager,
        *,
        on_add_tailscale: Callable[[], None],
        on_add_headscale: Callable[[], None],
        on_join_zerotier: Callable[[], None],
        show_toast: Callable[[str], None],
        navigation: Adw.NavigationView | None = None,
    ) -> None:
        self.parent = parent
        self.navigation = navigation
        self.manager = manager
        self.on_add_tailscale = on_add_tailscale
        self.on_add_headscale = on_add_headscale
        self.on_join_zerotier = on_join_zerotier
        self.show_toast = show_toast
        self._reader = Worker()
        self._closed = False
        self._busy = False

        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)
        self.tailscale_group = RowGroup(
            title=_("Tailscale and Headscale accounts"),
            description=_("Only one of these accounts can be active at a time on this computer."),
        )
        self.zerotier_group = RowGroup(
            title=_("ZeroTier networks"),
            description=_("ZeroTier can keep several networks connected at the same time."),
        )
        self.content.append(self.tailscale_group)
        self.content.append(self.zerotier_group)

        actions = Adw.PreferencesGroup(title=_("Add an account or network"))
        actions.add(self._action_row(_("Add Tailscale account"), _("Sign in with another Tailscale account"), "brp-tailscale-symbolic", weakly(self._add_tailscale)))
        actions.add(self._action_row(_("Add Headscale account"), _("Connect to another Headscale server"), "brp-headscale-symbolic", weakly(self._add_headscale)))
        actions.add(self._action_row(_("Join a ZeroTier network"), _("Enter another 16-character Network ID"), "brp-zerotier-symbolic", weakly(self._join_zerotier)))
        self.content.append(actions)

        description = _("Accounts are kept by the VPN clients. Big Remote Play stores only the optional names shown here.")
        self.dialog: Adw.Dialog | None = None
        self.page: Adw.NavigationPage | None = None
        if navigation is None:
            dialog = content_dialog(_("VPN accounts and networks"), self.content, description=description, width=760, height=620)
            dialog.connect("closed", self._on_closed)
            self.dialog = dialog
        else:
            self.page = content_page(_("VPN accounts and networks"), self.content, description=description, tag="accounts")

    def present(self) -> None:
        if self.navigation is not None and self.page is not None:
            push_page(self.navigation, self.page, on_closed=self._on_closed)
        elif self.dialog is not None:
            self.dialog.present(self.parent)
        self.refresh()

    def _close(self) -> None:
        # As a page, the next step's page replaces it: nothing to close.
        if self.dialog is not None:
            self.dialog.close()

    def _on_closed(self, *_args) -> None:
        self._closed = True
        self._reader.close()

    @staticmethod
    def _action_row(title: str, subtitle: str, icon: str, callback: Callable[[], None]) -> Adw.ActionRow:
        row = Adw.ActionRow(title=title, activatable=True, use_markup=False)
        row.set_subtitle(subtitle)
        row.add_prefix(create_icon_widget(icon, size=18))
        row.add_suffix(create_icon_widget("go-next-symbolic", size=16))
        row.connect("activated", lambda _row: callback())
        return row

    def _add_tailscale(self) -> None:
        self._close()
        self.on_add_tailscale()

    def _add_headscale(self) -> None:
        self._close()
        self.on_add_headscale()

    def _join_zerotier(self) -> None:
        self._close()
        self.on_join_zerotier()

    def refresh(self, *, privileged_zerotier: bool = False) -> None:
        self.tailscale_group.replace([loading_row(_("Loading accounts…"))])
        self.zerotier_group.replace([loading_row(_("Loading networks…"))])
        self._reader.submit(
            lambda: (self.manager.list_tailscale_profiles(), self.manager.list_zerotier_networks(allow_privileged=privileged_zerotier)),
            lambda found: self._show(*found),
            failed=self._show_unreadable,
        )

    def _show_unreadable(self, error: BaseException) -> None:
        self.tailscale_group.replace(unreadable_rows(_("The accounts could not be read."), str(error), weakly(self.refresh)))
        self.zerotier_group.replace(unreadable_rows(_("The networks could not be read."), str(error), weakly(self.refresh)))

    def _show(self, profiles: TailscaleProfiles, networks: ZeroTierNetworks) -> None:
        self.tailscale_group.replace(self._tailscale_rows(profiles))
        self.zerotier_group.replace(self._zerotier_rows(networks))

    def _tailscale_rows(self, profiles: TailscaleProfiles) -> list[Gtk.Widget]:
        if profiles.needs_permission:
            row = Adw.ActionRow(
                title=_("Permission is needed to see your Tailscale accounts"),
                subtitle=_("Allow it once. Your password is requested; afterwards Tailscale works without it."),
                use_markup=False,
            )
            button = Gtk.Button(label=_("Allow"), valign=Gtk.Align.CENTER)
            button.connect("clicked", weakly(self._grant_tailscale))
            row.add_suffix(button)
            row.set_activatable_widget(button)
            return [row]
        if profiles.error and not profiles.profiles:
            return unreadable_rows(_("The accounts could not be read."), profiles.error, weakly(self.refresh))
        if not profiles.profiles:
            return [message_row(_("No account found"), _("No saved Tailscale or Headscale account was found on this computer."))]
        rows: list[Gtk.Widget] = [self._tailscale_row(profile, profiles.switching_supported) for profile in profiles.profiles]
        if not profiles.switching_supported and len(profiles.profiles) == 1:
            rows.append(
                message_row(
                    _("Account switching is unavailable"),
                    _("This Tailscale version can show the active account, but cannot list or switch saved accounts."),
                )
            )
        return rows

    def _zerotier_rows(self, networks: ZeroTierNetworks) -> list[Gtk.Widget]:
        if networks.needs_privilege:
            row = Adw.ActionRow(
                title=_("Permission is required to list ZeroTier networks"),
                subtitle=_("Grant access once to read the networks configured by the ZeroTier service."),
                use_markup=False,
            )
            button = Gtk.Button(label=_("Grant access"), valign=Gtk.Align.CENTER)
            button.connect("clicked", weakly(self.refresh, privileged_zerotier=True))
            row.add_suffix(button)
            row.set_activatable_widget(button)
            return [row]
        if networks.error and not networks.networks:
            return unreadable_rows(_("The networks could not be read."), networks.error, weakly(self.refresh))
        if not networks.networks:
            return [message_row(_("No network found"), _("This computer has not joined a ZeroTier network yet."))]
        return [self._zerotier_row(network) for network in networks.networks]

    def _tailscale_row(self, profile: TailscaleProfile, switching_supported: bool) -> Adw.ActionRow:
        provider = "Headscale" if profile.provider == "headscale" else "Tailscale"
        details = [value for value in (provider, profile.account, profile.tailnet) if value]
        row = Adw.ActionRow(title=profile.display_name, use_markup=False)
        row.set_subtitle(" · ".join(details))
        row.add_prefix(create_icon_widget("brp-headscale-symbolic" if profile.provider == "headscale" else "brp-tailscale-symbolic", size=18))

        if profile.selected:
            badge = Gtk.Label(label=_("Active"), valign=Gtk.Align.CENTER)
            badge.add_css_class("accent")
            badge.add_css_class("caption")
            row.add_suffix(badge)
        elif switching_supported:
            switch = Gtk.Button(label=_("Switch"), valign=Gtk.Align.CENTER)
            switch.update_property([Gtk.AccessibleProperty.LABEL], [_("Switch to {name}").format(name=profile.display_name)])
            switch.connect("clicked", weakly(self._run_profile_switch, profile))
            row.add_suffix(switch)

        rename = Gtk.Button(icon_name="document-edit-symbolic", valign=Gtk.Align.CENTER)
        rename.add_css_class("flat")
        name_icon_button(rename, _("Rename locally"))
        rename.connect("clicked", weakly(self._rename_tailscale, profile))
        row.add_suffix(rename)

        if profile.removable and switching_supported:
            remove = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER)
            remove.add_css_class("flat")
            name_icon_button(remove, _("Remove account from this computer"))
            remove.connect("clicked", weakly(self._confirm_remove_profile, profile))
            row.add_suffix(remove)
        return row

    def _zerotier_row(self, network: ZeroTierNetwork) -> Adw.ActionRow:
        addresses = ", ".join(network.assigned_addresses)
        status = self._zerotier_status_label(network)
        subtitle = " · ".join(value for value in (status, addresses, network.network_id) if value)
        row = Adw.ActionRow(title=network.display_name, use_markup=False)
        row.set_subtitle(subtitle)
        row.add_prefix(create_icon_widget("brp-zerotier-symbolic", size=18))

        rename = Gtk.Button(icon_name="document-edit-symbolic", valign=Gtk.Align.CENTER)
        rename.add_css_class("flat")
        name_icon_button(rename, _("Rename locally"))
        rename.connect("clicked", weakly(self._rename_zerotier, network))
        row.add_suffix(rename)

        leave = Gtk.Button(icon_name="network-offline-symbolic", valign=Gtk.Align.CENTER)
        leave.add_css_class("flat")
        name_icon_button(leave, _("Leave this ZeroTier network"))
        leave.connect("clicked", weakly(self._confirm_leave_network, network))
        row.add_suffix(leave)
        return row

    @staticmethod
    def _zerotier_status_label(network: ZeroTierNetwork) -> str:
        status = network.status.upper()
        labels = {
            "OK": _("Connected"),
            "ACCESS_DENIED": _("Waiting for authorization"),
            "REQUESTING_CONFIGURATION": _("Requesting configuration"),
            "NOT_FOUND": _("Network not found"),
            "PORT_ERROR": _("ZeroTier service error"),
        }
        return labels.get(status, _("Status: {status}").format(status=status or _("Unknown")))

    def _operate(self, work: Callable[[], CommandResult], success: str) -> None:
        """Change one account at a time: the lists are off until the VPN client answers."""
        if self._busy:
            return
        self._set_busy(True)

        def run() -> None:
            try:
                result = work()
            except Exception as error:  # a broken client must not leave the lists off
                result = CommandResult(1, "", str(error))
            GLib.idle_add(self._operation_finished, result.returncode == 0, success, result.stderr or result.stdout)

        threading.Thread(target=run, daemon=True).start()

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        for group in (self.tailscale_group, self.zerotier_group):
            group.set_sensitive(not busy)

    def _grant_tailscale(self) -> None:
        self._operate(self.manager.grant_tailscale_operator, _("Tailscale works without your password now"))

    def _run_profile_switch(self, profile: TailscaleProfile) -> None:
        self.show_toast(_("Switching to {name}…").format(name=profile.display_name))
        self._operate(lambda: self.manager.switch_tailscale_profile(profile.profile_id), _("Account switched"))

    def _confirm_remove_profile(self, profile: TailscaleProfile) -> None:
        dialog = Adw.AlertDialog(
            heading=_("Remove this account from this computer?"),
            body=_("The online account is not deleted. You can add it again by signing in."),
        )
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("remove", _("Remove"))
        dialog.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect("response", lambda _dialog, response: self._remove_profile(profile) if response == "remove" else None)
        dialog.present(self.parent)

    def _remove_profile(self, profile: TailscaleProfile) -> None:
        self._operate(lambda: self.manager.remove_tailscale_profile(profile.profile_id), _("Account removed from this computer"))

    def _confirm_leave_network(self, network: ZeroTierNetwork) -> None:
        dialog = Adw.AlertDialog(
            heading=_("Leave this ZeroTier network?"),
            body=_("This computer will no longer see devices on this network until it joins again."),
        )
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("leave", _("Leave network"))
        dialog.set_response_appearance("leave", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect("response", lambda _dialog, response: self._leave_network(network) if response == "leave" else None)
        dialog.present(self.parent)

    def _leave_network(self, network: ZeroTierNetwork) -> None:
        self._operate(lambda: self.manager.leave_zerotier_network(network.network_id), _("ZeroTier network left"))

    def _operation_finished(self, success: bool, success_message: str, detail: str) -> bool:
        self._set_busy(False)
        self.show_toast(success_message if success else _("Operation failed: {error}").format(error=redact(detail.strip())[:200] or _("Unknown error")))
        if not self._closed:
            self.refresh()
        return False

    def _rename_tailscale(self, profile: TailscaleProfile) -> None:
        self._rename(
            _("Rename account locally"),
            profile.display_name,
            lambda value: self.manager.set_tailscale_metadata(profile.profile_id, friendly_name=value),
        )

    def _rename_zerotier(self, network: ZeroTierNetwork) -> None:
        self._rename(
            _("Rename network locally"),
            network.display_name,
            lambda value: self.manager.set_zerotier_name(network.network_id, value),
        )

    def _rename(self, heading: str, current: str, save: Callable[[str], object]) -> None:
        def store(name: str) -> None:
            try:
                save(name)
            except OSError:
                self.show_toast(_("Could not save the change."))
                return
            self.refresh()

        ask_name(self.parent, heading, _("This changes only the name shown by Big Remote Play."), current, store)
