from homeassistant.components.button import ButtonEntity

from .entity import NetEntity


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([RunTest(entry.runtime_data, "run")])


class RunTest(NetEntity, ButtonEntity):
    _attr_icon = "mdi:speedometer"

    async def async_press(self):
        await self.coordinator.run()
