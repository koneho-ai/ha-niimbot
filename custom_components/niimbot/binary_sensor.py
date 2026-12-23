"""Binary sensors for the NIIMBOT integration."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN
from .entity import NiimbotEntity
from .printer import NiimbotPrinter


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    printer: NiimbotPrinter = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [ConnectedSensor(printer), LidSensor(printer), PaperSensor(printer)]
    )


class ConnectedSensor(NiimbotEntity, BinarySensorEntity):
    _attr_translation_key = "connected"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, printer: NiimbotPrinter) -> None:
        super().__init__(printer, "connected")

    @property
    def is_on(self) -> bool:
        return self._printer.state.connected


class LidSensor(NiimbotEntity, BinarySensorEntity):
    _attr_translation_key = "lid_closed"
    _attr_device_class = BinarySensorDeviceClass.DOOR

    def __init__(self, printer: NiimbotPrinter) -> None:
        super().__init__(printer, "lid_closed")

    @property
    def is_on(self) -> bool | None:
        # Door device class: on means open.
        closed = self._printer.state.lid_closed
        return None if closed is None else not closed


class PaperSensor(NiimbotEntity, BinarySensorEntity):
    _attr_translation_key = "paper_inserted"
    _attr_icon = "mdi:file-outline"

    def __init__(self, printer: NiimbotPrinter) -> None:
        super().__init__(printer, "paper_inserted")

    @property
    def is_on(self) -> bool | None:
        return self._printer.state.paper_inserted
