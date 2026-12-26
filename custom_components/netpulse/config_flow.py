"""One editable config entry per network path."""

import ipaddress
import socket

import aiohttp
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector as sel

from . import DOMAIN
from .engine import detect


def form(names, values):
    def req(k, d):
        return vol.Required(k, default=values.get(k, d))

    def opt(k):
        return vol.Optional(
            k, description={"suggested_value": values[k]} if values.get(k) else {}
        )

    return vol.Schema(
        {
            req("name", ""): str,
            req(
                "interface", values.get("interface", names[0] if names else "")
            ): sel.SelectSelector({"options": names, "custom_value": True}),
            req("asn", 0): vol.All(vol.Coerce(int), vol.Range(min=0, max=4294967295)),
            req("enabled", True): bool,
            req("start", "03:00:00"): sel.TimeSelector(),
            req("hours", "24"): sel.SelectSelector(
                {"options": [str(i) for i in [1, 2, 3, 4, 6, 8, 12, 24]]}
            ),
            req("limit", 64): vol.All(vol.Coerce(int), vol.Range(min=4, max=512)),
            req("ping_host", "1.1.1.1"): str,
            opt("guard"): sel.EntitySelector(
                {"domain": ["sensor", "binary_sensor", "input_boolean"]}
            ),
            opt("required_state"): str,
            opt("notify"): sel.EntitySelector({"domain": "script"}),
        }
    )


class Settings:
    async def show(self, step, entry, user_input):
        old = entry.options if entry else {}
        values = old if user_input is None else user_input
        names = [
            name
            for _, name in await self.hass.async_add_executor_job(socket.if_nameindex)
            if name != "lo"
        ]
        errors = {}
        if user_input is not None:
            cfg = {**user_input, "name": user_input["name"].strip()}
            if not cfg["name"] or cfg["interface"] not in names:
                errors["base"] = "invalid"
            try:
                address = ipaddress.IPv4Address(cfg["ping_host"])
                if not address.is_global or address.is_multicast:
                    raise ValueError
            except ValueError:
                errors["ping_host"] = "invalid"
            if bool(cfg.get("guard")) != bool(cfg.get("required_state", "").strip()):
                errors["base"] = "guard"
            if any(
                e.entry_id != getattr(entry, "entry_id", None)
                and e.options["name"].casefold() == cfg["name"].casefold()
                for e in self.hass.config_entries.async_entries(DOMAIN)
            ):
                errors["base"] = "duplicate"
            if not errors:
                if not cfg["asn"]:
                    try:
                        asn, org = await detect(cfg["interface"])
                    except (TimeoutError, OSError, aiohttp.ClientError, ValueError):
                        errors["base"] = "offline"
                    else:
                        self.pending = {**cfg, "asn": asn}
                        self.org = org
                        return await self.async_step_confirm()
                else:
                    return self.finish(cfg)
        return self.async_show_form(
            step_id=step, data_schema=form(names, values), errors=errors
        )

    async def async_step_confirm(self, user_input=None):
        if user_input is not None:
            return self.finish(self.pending)
        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema({}),
            description_placeholders={
                "provider": self.org,
                "asn": str(self.pending["asn"]),
                "interface": self.pending["interface"],
            },
        )


class NetPulseFlow(Settings, config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return Options()

    async def async_step_user(self, user_input=None):
        self.target = None
        return await self.show("user", None, user_input)

    async def async_step_reconfigure(self, user_input=None):
        self.target = self._get_reconfigure_entry()
        return await self.show("reconfigure", self.target, user_input)

    def finish(self, cfg):
        if self.target:
            return self.async_update_reload_and_abort(
                self.target, title=cfg["name"], options=cfg
            )
        return self.async_create_entry(title=cfg["name"], data={}, options=cfg)


class Options(Settings, config_entries.OptionsFlowWithReload):
    async def async_step_init(self, user_input=None):
        return await self.show("init", self.config_entry, user_input)

    def finish(self, cfg):
        if cfg["name"] != self.config_entry.title:
            self.hass.config_entries.async_update_entry(
                self.config_entry, title=cfg["name"]
            )
        return self.async_create_entry(data=cfg)
