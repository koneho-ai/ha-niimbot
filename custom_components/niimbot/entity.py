"""Base entity for the NIIMBOT integration."""

from __future__ import annotations

from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .printer import NiimbotPrinter


class NiimbotEntity(Entity):
    _attr_has_entity_name = True

    def __init__(self, printer: NiimbotPrinter, key: str) -> None:
        self._printer = printer
        self._attr_unique_id = f"{printer.address}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, printer.address)},
            connections={(CONNECTION_BLUETOOTH, printer.address)},
            name=printer.name,
            manufacturer="NIIMBOT",
            model=printer.state.model_name,
        )

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._printer.add_listener(self.async_write_ha_state))
