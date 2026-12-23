"""Preview image entity: shows exactly what the last job rasterized."""

from __future__ import annotations

from datetime import datetime, timezone

from homeassistant.components.image import ImageEntity
from homeassistant.config_entries import ConfigEntry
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
    async_add_entities([LastLabelImage(hass, printer)])


class LastLabelImage(NiimbotEntity, ImageEntity):
    _attr_translation_key = "last_label"
    _attr_content_type = "image/png"

    def __init__(self, hass: HomeAssistant, printer: NiimbotPrinter) -> None:
        NiimbotEntity.__init__(self, printer, "last_label")
        ImageEntity.__init__(self, hass)

    @property
    def image_last_updated(self) -> datetime | None:
        at = self._printer.state.last_preview_at
        return datetime.fromtimestamp(at, timezone.utc) if at else None

    async def async_image(self) -> bytes | None:
        return self._printer.state.last_preview_png
