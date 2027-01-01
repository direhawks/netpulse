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
    frame,
    issue_registry,
)


@patch("socket.if_nameindex", lambda: [(1, "eth0")])
async def main():
    with tempfile.TemporaryDirectory() as tmp:
        os.symlink(os.path.abspath("custom_components"), tmp + "/custom_components")
        hass = HomeAssistant(tmp)
        frame.async_setup(hass)
        hass.config.skip_pip = True
        loader.async_setup(hass)
        hass.config_entries = config_entries.ConfigEntries(hass, {})
        await hass.config_entries.async_initialize()
        device_registry.async_setup(hass)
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
        hass.states.async_set("binary_sensor.primary_wan", "on")
        guard = {"guard": "binary_sensor.primary_wan", "required_state": "on"}
        step = await flow.async_configure(
            step["flow_id"], {"interface": interface, "name": "Fiber", "network": {"asn": 123}, "schedule": guard}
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
                "schedule": {"hours": "6", **guard},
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
        # The existing nightly schedule must still trigger the selected method.
        async def fake_router_measure(*args):
            hass.states.async_set(asus.BUTTON, dt_util.utcnow().isoformat())
            for key, val in (("download", "941"), ("upload", "936.7"), ("ping", "3.8")):
                hass.states.async_set(asus.METRICS[key], val)
            stamp = dt_util.utcnow()
            hass.states.async_set(asus.LAST_TEST, stamp.isoformat())
            return {"download": 941, "upload": 936.7, "ping": 3.8,
                    "method": "asus", "router_test_time": stamp.isoformat()}

        with (patch.object(asus, "SETTLE", 0),
              patch.object(asus, "measure", AsyncMock(side_effect=fake_router_measure)) as measure,
              patch.object(e.runtime_data.store, "async_save",
                           wraps=e.runtime_data.store.async_save) as save):
            await e.runtime_data.schedule(dt_util.now())
            await hass.async_block_till_done()
            await asyncio.gather(*list(e.runtime_data.asus_tasks))
            measure.assert_awaited_once()
            assert save.await_count == 1, "scheduled and observed result must be saved once"
        assert hass.states.get("sensor.fiber_download").state == "941"
        assert hass.states.get("sensor.fiber_speed").attributes["ping"] == 3.8
        assert hass.states.get("sensor.fiber_speed").attributes["method"] == "asus"

        # A direct HA ASUS button press updates existing dashboard entities
        # without calling NetPulse's test runner or pressing the button again.
        with patch.object(asus, "SETTLE", 0), patch.object(asus, "measure", AsyncMock()) as measure:
            hass.states.async_set(asus.BUTTON, dt_util.utcnow().isoformat())
            hass.states.async_set(asus.METRICS["download"], "940.603")
            hass.states.async_set(asus.METRICS["upload"], "928.266")
            hass.states.async_set(asus.METRICS["ping"], "3")
            stamp = dt_util.utcnow()
            hass.states.async_set(asus.LAST_TEST, stamp.isoformat())
            await hass.async_block_till_done()
            await asyncio.gather(*list(e.runtime_data.asus_tasks))
            measure.assert_not_awaited()
        assert hass.states.get("sensor.fiber_download").state == "940.603"
        assert hass.states.get("sensor.fiber_speed").attributes["upload"] == 928.266
        assert e.runtime_data.data["when"] == stamp.isoformat()
        edit = await options.async_init(e.entry_id)
        await options.async_configure(edit["flow_id"], {
            "name": "Fiber", "interface": interface,
            "measurement": {"backend": "librespeed", "server": e.options["server"]},
        })
        await hass.async_block_till_done()
        assert e.options["backend"] == "librespeed"
        assert e.runtime_data.data["result"]["download"] == 940.603
        assert set(hass.states.async_entity_ids()) == entity_ids
        # Select the local Starlink API from an existing backup entry without
        # requiring an active ASUS WAN, ASN verification, or new entities.
        from custom_components.netpulse import starlink
        completed = starlink.Response().get_speedtest_status.status
        completed.id = 42
        completed.up.throughputs_mbps.extend([10, 20, 30])
        completed.down.throughputs_mbps.extend([60, 90, 120])
        previous_ids = set(hass.states.async_entity_ids())
        with (patch.object(starlink, "status", AsyncMock(return_value=completed)),
              patch.object(starlink, "latency", return_value=33)):
            edit = await options.async_init(star.entry_id)
            await options.async_configure(edit["flow_id"], {
                "name": "Backup", "interface": interface,
                "measurement": {"backend": "starlink"},
            })
            await hass.async_block_till_done()
            assert star.options["backend"] == "starlink"
            assert star.runtime_data.starlink_seen == 42
            completed.id = 43
            await star.runtime_data.poll_starlink(None)
            assert star.runtime_data.data["result"]["router_test_id"] == 43
            assert hass.states.get("sensor.backup_download").state == "90.0"
            assert hass.states.get("sensor.backup_speed").attributes["ping"] == 33
            assert set(hass.states.async_entity_ids()) == previous_ids
        from custom_components.netpulse import iperf
        # Preserve the existing VPN/Internet settings and entity identifiers.
        previous_ids = set(hass.states.async_entity_ids())
        previous = dict(vpn.options)
        with patch.object(iperf, "validate", AsyncMock()) as validate:
            edit = await options.async_init(vpn.entry_id)
            await options.async_configure(edit["flow_id"], {
                "name": "VPN", "interface": interface,
                "measurement": {"backend": "iperf3"},
                "private_test": {"iperf_host": "10.0.0.1"},
            })
            await hass.async_block_till_done()
            validate.assert_awaited_once()
        assert vpn.options == {**previous, "backend":"iperf3", "iperf_host":"10.0.0.1"}
        with patch.object(iperf, "measure", AsyncMock(return_value={
            "download":320,"upload":262,"ping":20,"method":"iperf3",
            "download_streams":4,"upload_streams":4,"route_interface":"eth0"})):
            await vpn.runtime_data.schedule(dt_util.now())
        assert hass.states.get("sensor.vpn_download").state == "320"
        assert hass.states.get("sensor.vpn_speed").attributes["upload"] == 262
        assert set(hass.states.async_entity_ids()) == previous_ids
        await hass.config_entries.async_remove(vpn.entry_id)
        await hass.config_entries.async_remove(star.entry_id)
        await hass.config_entries.async_remove(e.entry_id)
        await hass.async_stop()


asyncio.run(main())
