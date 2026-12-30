import asyncio
import json
import os
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

from homeassistant import config_entries, loader, setup
from homeassistant.components import frontend
from homeassistant.core import HomeAssistant
from homeassistant.helpers import (
    area_registry,
    device_registry,
    entity_registry,
    issue_registry,
)


@patch("socket.if_nameindex", lambda: [(1, "eth0")])
async def main():
    with tempfile.TemporaryDirectory() as tmp:
        os.symlink(os.path.abspath("custom_components"), tmp + "/custom_components")
        hass = HomeAssistant(tmp)
        hass.config.skip_pip = True
        loader.async_setup(hass)
        hass.config_entries = config_entries.ConfigEntries(hass, {})
        await hass.config_entries.async_initialize()
        await asyncio.gather(
            *(
                m.async_load(hass)
                for m in (
                    entity_registry,
                    device_registry,
                    area_registry,
                    issue_registry,
                )
                if hasattr(m, "async_load")
            )
        )
        await setup.async_setup_component(hass, "homeassistant", {})
        hass.config.components.add("frontend")
        hass.http = AsyncMock()
        manager = frontend.UrlManager(lambda *_: None, [])
        hass.data[frontend.DATA_EXTRA_MODULE_URL] = manager
        flow = hass.config_entries.flow
        step = await flow.async_init("netpulse", context={"source": "user"})
        interface = "eth0"
        step = await flow.async_configure(
            step["flow_id"], {"interface": interface, "name": "Fiber", "network": {"asn": 123}}
        )
        await hass.async_block_till_done()
        e = step["result"]
        assert len([s for s in hass.states.async_entity_ids() if "fiber" in s]) == 17
        with patch(
            "custom_components.netpulse.measure",
            AsyncMock(
                return_value={
                    "download": 500,
                    "download_streams": 4,
                    "upload_streams": 4,
                    "upload": 90,
                    "ping": 6,
                    "jitter": 2,
                    "loss": 0,
                    "provider": "Demo",
                    "duration": 4.5,
                    "data_used": 128.8,
                }
            ),
        ):
            await e.runtime_data.run()
        assert e.options["backend"] == "librespeed" and e.options["limit"] == 0
        hass.config_entries.async_update_entry(e, options={
            **e.options, "backend": "cloudflare", "limit": 512, "profile": "precise",
            "streams": "8", "upload_streams": "auto", "adaptive": False,
        })
        await hass.async_block_till_done()
        options = hass.config_entries.options
        st = await options.async_init(e.entry_id)
        st = await options.async_configure(
            st["flow_id"],
            {
                "name": "Fiber", "interface": interface,
                "schedule": {"hours": "6"},
                "measurement": {"backend": "librespeed", "server": "https://example.org/backend/"},
            },
        )
        await hass.async_block_till_done()
        assert e.options["asn"] == 123 and e.options["limit"] == 512 and not e.options["adaptive"]
        assert e.options["upload_streams"] == "auto"
        assert e.options["hours"] == "6"
        assert e.options["server"] == "https://example.org/backend"
        assert e.options["streams"] == "8" and e.options["profile"] == "precise"
        assert hass.states.get("sensor.fiber_test_duration").state == "4.5"
        assert e.runtime_data.data["result"]["download"] == 500
        assert hass.states.get("sensor.fiber_download_streams").state == "4"
        assert hass.states.get("sensor.fiber_upload_streams").attributes["phase"] == "librespeed"
        await hass.services.async_call("button", "press", {"entity_id": "button.fiber_reset_server_selection"}, blocking=True)
        assert e.runtime_data.data["result"]["download"] == 500
        hass.http.async_register_static_paths.assert_awaited_once()
        (route,) = hass.http.async_register_static_paths.await_args.args[0]
        version = json.loads(
            Path("custom_components/netpulse/manifest.json").read_text()
        )["version"]
        assert (
            manager.urls
            == {f"/netpulse/netpulse-card-{version}.js"}
            == {route.url_path}
        )
        assert "netpulse-card" in Path(route.path).read_text()
        assert hass.states.get("sensor.fiber_speed").attributes["netpulse_speed"]
        before = dict(e.options)
        data = dict(e.runtime_data.data)
        ids = set(hass.states.async_entity_ids())
        step = await flow.async_init("netpulse", context={"source": "user"})
        star = await flow.async_configure(
            step["flow_id"], {"interface": interface, "name": "Backup", "network": {"asn": 456}}
        )
        await hass.async_block_till_done()
        star = star["result"]
        star_before = dict(star.options)
        step = await flow.async_init("netpulse", context={"source": "user"})
        step = await flow.async_configure(
            step["flow_id"], {"interface": interface, "name": "VPN", "network": {"asn": 789,
                              "ping_host": "10.0.0.1", "gateway": "192.168.1.1"}}
        )
        assert step["errors"]["expected_ip"] == "required_ip"
        step = await flow.async_configure(
            step["flow_id"], {"interface": interface, "name": "VPN", "network": {"asn": 789,
                              "ping_host": "10.0.0.1", "source_ip": "192.168.1.2",
                              "gateway": "192.168.1.1", "expected_ip": "1.1.1.1"}}
        )
        await hass.async_block_till_done()
        vpn = step["result"]
        assert vpn.options["ping_host"] == "10.0.0.1"
        assert vpn.options["expected_ip"] == "1.1.1.1"
        assert e.options == before and e.runtime_data.data == data
        assert star.options == star_before
        assert ids <= set(hass.states.async_entity_ids())
        assert len([s for s in hass.states.async_entity_ids() if "vpn" in s]) == 17
        previous = dict(vpn.options)
        edit = await options.async_init(vpn.entry_id)
        await options.async_configure(edit["flow_id"], {
            "name": "VPN", "interface": interface, "schedule": {"hours": "6"}
        })
        await hass.async_block_till_done()
        assert dict(vpn.options) == {**previous, "hours": "6"}
        # Test switching an existing dashboard entry to ASUS, then back.
        from custom_components.netpulse import asus
        from homeassistant.util import dt as dt_util
        for entity in asus.ENTITIES:
            hass.states.async_set(entity, "unknown")
        edit = await options.async_init(e.entry_id)
        await options.async_configure(edit["flow_id"], {
            "name": "Fiber", "interface": interface,
            "measurement": {"backend": "asus", "server": e.options["server"]},
        })
        await hass.async_block_till_done()
        assert e.options["backend"] == "asus"
        assert e.runtime_data.data["result"]["download"] == 500
        entity_ids = set(hass.states.async_entity_ids())
        result = {"download": 941, "upload": 936.7, "ping": 3.8,
                  "method": "asus", "router_test_time": dt_util.utcnow().isoformat()}
        with patch.object(asus, "measure", AsyncMock(return_value=result)):
            await e.runtime_data.run()
        assert hass.states.get("sensor.fiber_download").state == "941"
        assert hass.states.get("sensor.fiber_speed").attributes["ping"] == 3.8
        assert hass.states.get("sensor.fiber_speed").attributes["method"] == "asus"
        edit = await options.async_init(e.entry_id)
        await options.async_configure(edit["flow_id"], {
            "name": "Fiber", "interface": interface,
            "measurement": {"backend": "librespeed", "server": e.options["server"]},
        })
        await hass.async_block_till_done()
        assert e.options["backend"] == "librespeed"
        assert e.runtime_data.data["result"]["download"] == 941
        assert set(hass.states.async_entity_ids()) == entity_ids
        await hass.config_entries.async_remove(vpn.entry_id)
        await hass.config_entries.async_remove(star.entry_id)
        await hass.config_entries.async_remove(e.entry_id)
        await hass.async_stop()


asyncio.run(main())
