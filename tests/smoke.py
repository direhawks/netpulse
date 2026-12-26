import asyncio
import os
import tempfile
from unittest.mock import AsyncMock, patch

from homeassistant import config_entries, loader, setup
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
        flow = hass.config_entries.flow
        step = await flow.async_init("netpulse", context={"source": "user"})
        interface = "eth0"
        step = await flow.async_configure(
            step["flow_id"], {"interface": interface, "name": "Fiber", "asn": 123}
        )
        await hass.async_block_till_done()
        e = step["result"]
        assert len([s for s in hass.states.async_entity_ids() if "fiber" in s]) == 11
        with patch(
            "custom_components.netpulse.measure",
            AsyncMock(
                return_value={
                    "download": 500,
                    "upload": 90,
                    "ping": 6,
                    "jitter": 2,
                    "loss": 0,
                    "provider": "Demo",
                }
            ),
        ):
            await e.runtime_data.run()
        options = hass.config_entries.options
        st = await options.async_init(e.entry_id)
        st = await options.async_configure(st["flow_id"], {**e.options, "hours": "6"})
        await hass.async_block_till_done()
        assert e.options["hours"] == "6"
        assert e.runtime_data.data["result"]["download"] == 500
        await hass.config_entries.async_remove(e.entry_id)
        await hass.async_stop()


asyncio.run(main())
