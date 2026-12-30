"""One editable config entry per network path."""

import socket

import aiohttp
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers import selector as sel
from yarl import URL

from . import DOMAIN, asus, iperf, starlink
from .engine import detect
from .routing import PATH_KEYS, WrongPath, exit_target, ipv4


def backend_url(raw):
    url = URL(raw.strip())
    if (
        url.scheme != "https"
        or not url.host
        or url.user is not None
        or url.query_string
        or url.fragment
        or not url.port
    ):
        raise ValueError("Use an HTTPS backend directory")
    return str(url).rstrip("/")


def form(names, values, router=False):
    def req(k, d):
        return vol.Required(k, default=values.get(k, d))

    def opt(k):
        return vol.Optional(
            k, description={"suggested_value": values[k]} if values.get(k) else {}
        )

    backends = ["librespeed", "cloudflare", "auto", starlink.BACKEND, iperf.BACKEND]
    if router or values.get("backend") == asus.BACKEND:
        backends.append(asus.BACKEND)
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
            req("backend", "cloudflare" if values else "librespeed"): sel.SelectSelector(
                {"translation_key": "backend", "options": backends}
            ),
            opt("server"): str,
            opt("iperf_host"): str,
            req("limit", 64 if values else 0): vol.All(vol.Coerce(int), vol.Range(min=0, max=10000)),
            req("ping_host", "1.1.1.1"): str,
            opt("source_ip"): str,
            opt("gateway"): str,
            opt("expected_ip"): str,
            opt("guard"): sel.EntitySelector(
                {"domain": ["sensor", "binary_sensor", "input_boolean"]}
            ),
            opt("required_state"): str,
            opt("notify"): sel.EntitySelector({"domain": "script"}),
        }
    )


GROUPS = {
    "schedule": ("start", "hours", "guard", "required_state", "notify"),
    "network": ("asn", "ping_host", "source_ip", "gateway", "expected_ip"),
    "measurement": ("backend", "server", "limit"),
    "private_test": ("iperf_host",),
}


def menu(names, values, errors, router=False):
    fields = form(names, values, router).schema
    if not values.get("limit", 64 if values else 0):
        fields = {k: v for k, v in fields.items() if k != "limit"}
    layout = {k: v for k, v in fields.items() if k in ("name", "interface", "enabled")}
    for group, keys in GROUPS.items():
        subset = {k: v for k, v in fields.items() if k in keys}
        expanded = any(k in errors for k in keys) or (
            group == "schedule" and errors.get("base") == "guard"
        )
        layout[vol.Optional(group)] = section(vol.Schema(subset), {"collapsed": not expanded})
    return vol.Schema(layout)


def unpack(names, old, submitted, router=False):
    flat = dict(submitted)
    for group, keys in GROUPS.items():
        if group in flat:
            flat.update(flat.pop(group))
        else:
            flat.update({k: old[k] for k in keys if k in old})
    cfg = form(names, old, router or flat.get("backend") == asus.BACKEND)(flat)
    # Keep retired preferences for rollback, never apply them to the new engine.
    for key in ("profile", "streams", "upload_streams", "adaptive"):
        if key in old:
            cfg[key] = old[key]
    return cfg


class Settings:
    async def show(self, step, entry, user_input):
        old = entry.options if entry else {}
        values = old if user_input is None else user_input
        names = [
            name
            for _, name in await self.hass.async_add_executor_job(socket.if_nameindex)
            if name != "lo"
        ]
        router = asus.discovered(self.hass)
        errors = {}
        if user_input is not None:
            values = unpack(names, old, user_input, router)
            cfg = {**values, "name": values["name"].strip()}
            is_router = cfg["backend"] == asus.BACKEND
            is_starlink = cfg["backend"] == starlink.BACKEND
            is_iperf = cfg["backend"] == iperf.BACKEND
            if is_iperf or is_starlink:
                if not cfg.get("server") and old.get("server"):
                    cfg["server"] = old["server"]
            elif is_router:
                if not cfg.get("server") and old.get("server"):
                    cfg["server"] = old["server"]
                if not router and old.get("backend") != asus.BACKEND:
                    errors["backend"] = "asus_unavailable"
            elif cfg["backend"] == "auto" or (cfg["backend"] == "librespeed" and cfg.get("server", "").strip()):
                try:
                    cfg["server"] = backend_url(cfg.get("server", ""))
                except ValueError:
                    errors["server"] = "invalid_server"
            else:
                cfg.pop("server", None)
            if not (is_router or is_starlink or is_iperf) and 0 < cfg["limit"] < 4:
                errors["limit"] = "invalid_limit"
            if not cfg["name"] or (not is_router and cfg["interface"] not in names):
                errors["base"] = "invalid"
            try:
                cfg["ping_host"] = ipv4(cfg["ping_host"])
            except ValueError:
                errors["ping_host"] = "invalid"
            for key in PATH_KEYS:
                raw = cfg.get(key, "").strip()
                if not raw:
                    cfg.pop(key, None)
                    continue
                try:
                    cfg[key] = exit_target(raw) if key == "expected_ip" else ipv4(raw)
                except ValueError:
                    errors[key] = "invalid"
            if is_router and any(cfg.get(k) for k in PATH_KEYS):
                errors["backend"] = "asus_path"
            if cfg.get("gateway") and not cfg.get("expected_ip"):
                errors["expected_ip"] = "required_ip"
            if bool(cfg.get("guard")) != bool(cfg.get("required_state", "").strip()):
                errors["base"] = "guard"
            if any(
                e.entry_id != getattr(entry, "entry_id", None)
                and e.options["name"].casefold() == cfg["name"].casefold()
                for e in self.hass.config_entries.async_entries(DOMAIN)
            ):
                errors["base"] = "duplicate"
            if is_iperf:
                try:
                    cfg["iperf_host"] = iperf.host(cfg.get("iperf_host", ""))
                except ValueError:
                    errors["iperf_host"] = "iperf_host"
            elif not cfg.get("iperf_host"):
                cfg.pop("iperf_host", None)
            if not errors:
                if is_iperf:
                    try:
                        await iperf.validate(self.hass, cfg)
                    except (WrongPath, iperf.IperfError, TimeoutError):
                        errors["iperf_host"] = "iperf_unavailable"
                    else:
                        return self.finish(cfg)
                    return self.async_show_form(
                        step_id=step, data_schema=menu(names, cfg, errors, router), errors=errors
                    )
                if is_starlink:
                    if any(e.entry_id != getattr(entry, "entry_id", None)
                           and e.options.get("backend") == starlink.BACKEND
                           for e in self.hass.config_entries.async_entries(DOMAIN)):
                        errors["backend"] = "starlink_duplicate"
                    else:
                        try:
                            await starlink.status(cfg)
                        except (WrongPath, starlink.StarlinkError, TimeoutError):
                            errors["backend"] = "starlink_unavailable"
                        else:
                            return self.finish(cfg)
                    return self.async_show_form(
                        step_id=step, data_schema=menu(names, cfg, errors, router), errors=errors
                    )
                if is_router:
                    return self.finish(cfg)
                if not cfg["asn"]:
                    try:
                        asn, org = await detect(cfg["interface"], **{
                            k: cfg[k] for k in PATH_KEYS if k in cfg
                        })
                    except WrongPath:
                        errors["base"] = "wrong_path"
                    except (TimeoutError, OSError, aiohttp.ClientError, ValueError):
                        errors["base"] = "offline"
                    else:
                        self.pending = {**cfg, "asn": asn}
                        self.org = org
                        return await self.async_step_confirm()
                else:
                    return self.finish(cfg)
        return self.async_show_form(
            step_id=step, data_schema=menu(names, values, errors, router), errors=errors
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
