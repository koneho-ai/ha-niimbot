"""Sensors for the NIIMBOT integration."""

from __future__ import annotations

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, EntityCategory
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
        [
            BatterySensor(printer),
            LabelsRemainingSensor(printer),
            LabelsUsedSensor(printer),
            RollBarcodeSensor(printer),
            LabelSizeSensor(printer),
        ]
    )


class BatterySensor(NiimbotEntity, SensorEntity):
    _attr_translation_key = "battery"
    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_native_unit_of_measurement = PERCENTAGE

    def __init__(self, printer: NiimbotPrinter) -> None:
        super().__init__(printer, "battery")

    @property
    def native_value(self) -> int | None:
        return self._printer.state.battery_percent


class LabelsRemainingSensor(NiimbotEntity, SensorEntity):
    _attr_translation_key = "labels_remaining"
    _attr_icon = "mdi:label-outline"

    def __init__(self, printer: NiimbotPrinter) -> None:
        super().__init__(printer, "labels_remaining")

    @property
    def native_value(self) -> int | None:
        rfid = self._printer.state.rfid
        return rfid.labels_remaining if rfid else None


class LabelsUsedSensor(NiimbotEntity, SensorEntity):
    _attr_translation_key = "labels_used"
    _attr_icon = "mdi:label"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, printer: NiimbotPrinter) -> None:
        super().__init__(printer, "labels_used")

    @property
    def native_value(self) -> int | None:
        rfid = self._printer.state.rfid
        return rfid.used_labels if rfid else None


class RollBarcodeSensor(NiimbotEntity, SensorEntity):
    _attr_translation_key = "roll_barcode"
    _attr_icon = "mdi:barcode"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, printer: NiimbotPrinter) -> None:
        super().__init__(printer, "roll_barcode")

    @property
    def native_value(self) -> str | None:
        rfid = self._printer.state.rfid
        return rfid.barcode if rfid else None


class LabelSizeSensor(NiimbotEntity, SensorEntity):
    _attr_translation_key = "label_size"
    _attr_icon = "mdi:ruler"

    def __init__(self, printer: NiimbotPrinter) -> None:
        super().__init__(printer, "label_size")

    @property
    def native_value(self) -> str | None:
        state = self._printer.state
        if state.label_width_mm is None:
            return None
        return f"{state.label_width_mm:g}×{state.label_height_mm:g} mm"

    @property
    def extra_state_attributes(self) -> dict:
        return {"source": self._printer.state.label_source}
