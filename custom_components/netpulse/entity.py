from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import DOMAIN


class NetEntity(CoordinatorEntity):
    _attr_has_entity_name = True

    def __init__(self, runner, key):
        super().__init__(runner)
        uid = runner.config_entry.entry_id
        self._attr_unique_id = f"{uid}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, uid)},
            name=runner.cfg["name"],
            manufacturer="NetPulse",
            model="WAN",
        )
