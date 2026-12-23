"""NIIMBOT printer integration."""

from __future__ import annotations

from datetime import timedelta
import logging
from pathlib import Path

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.event import async_track_time_interval

from .const import (
    CONF_ADDRESS,
    CONF_CLOUD_LOOKUP,
    CONF_DENSITY,
    CONF_LABEL_HEIGHT_MM,
    CONF_LABEL_WIDTH_MM,
    CONF_NAME,
    DOMAIN,
)
from .printer import NiimbotPrinter

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.BINARY_SENSOR, Platform.IMAGE, Platform.SENSOR]
POLL_INTERVAL = timedelta(minutes=10)

PRINT_SCHEMA = vol.Schema(
    {
        vol.Required("image"): cv.string,
        vol.Optional("device_id"): cv.string,
        vol.Optional("copies", default=1): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=100)
        ),
        vol.Optional("density"): vol.All(vol.Coerce(int), vol.Range(min=1, max=5)),
        vol.Optional("label_width_mm"): vol.Coerce(float),
        vol.Optional("label_height_mm"): vol.Coerce(float),
        vol.Optional("rotate", default=0): vol.In([0, 90, 180, 270]),
        vol.Optional("fit", default="contain"): vol.In(
            ["contain", "cover", "stretch"]
        ),
        vol.Optional("threshold", default=128): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=254)
        ),
        vol.Optional("dither", default=False): cv.boolean,
        vol.Optional("label_type", default=1): vol.Coerce(int),
        vol.Optional("preview", default=False): cv.boolean,
        # Debug/tuning knobs so delivery can be adjusted per call
        # without reinstalling the integration.
        vol.Optional("bundle_bytes", default=240): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=512)
        ),
        vol.Optional("pacing_ms", default=30): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=1000)
        ),
        vol.Optional("counts_mode", default="auto"): vol.In(
            ["auto", "split", "total"]
        ),
        vol.Optional("speed", default=1): vol.In([0, 1]),
    }
)

DEBUG_SCHEMA = vol.Schema(
    {
        vol.Optional("device_id"): cv.string,
        vol.Required("hex"): cv.string,
        vol.Optional("response_cmd"): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=255)
        ),
    }
)


async def _async_load_image(hass: HomeAssistant, source: str) -> bytes:
    """Load from a media-source id, http(s) URL, or local path."""
    if source.startswith("media-source://"):
        from homeassistant.components.media_source import async_resolve_media

        resolved = await async_resolve_media(hass, source, None)
        source = resolved.url
    if source.startswith(("http://", "https://")):
        if source.startswith("/"):
            source = f"http://localhost:{hass.http.server_port}{source}"
        session = async_get_clientsession(hass)
        async with session.get(source, timeout=30) as response:
            if response.status != 200:
                raise HomeAssistantError(
                    f"Fetching image failed with HTTP {response.status}"
                )
            return await response.read()
    path = Path(source)
    if not path.is_absolute():
        path = Path(hass.config.path(source))
    if not hass.config.is_allowed_path(str(path)):
        raise HomeAssistantError(f"Path {path} is not in allowlist_external_dirs")
    return await hass.async_add_executor_job(path.read_bytes)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    options = entry.options
    printer = NiimbotPrinter(
        hass,
        entry.data[CONF_ADDRESS],
        entry.data.get(CONF_NAME, "NIIMBOT"),
        cloud_lookup=options.get(CONF_CLOUD_LOOKUP, False),
        default_width_mm=options.get(CONF_LABEL_WIDTH_MM, 50.0),
        default_height_mm=options.get(CONF_LABEL_HEIGHT_MM, 30.0),
        default_density=options.get(CONF_DENSITY, 3),
    )
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = printer
    await printer.async_start()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    @callback
    def _schedule_poll(_now) -> None:
        hass.async_create_task(printer.async_poll())

    entry.async_on_unload(
        async_track_time_interval(hass, _schedule_poll, POLL_INTERVAL)
    )
    hass.async_create_task(printer.async_poll())
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    _register_service(hass)
    return True


async def _async_reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


def _resolve_printer(
    hass: HomeAssistant,
    printers: dict[str, NiimbotPrinter],
    device_id: str | None,
) -> NiimbotPrinter:
    """Pick the target printer; device_id optional with a single printer."""
    if device_id is None:
        if len(printers) == 1:
            return next(iter(printers.values()))
        raise HomeAssistantError(
            "Multiple NIIMBOT printers configured; specify device_id"
        )
    device = dr.async_get(hass).async_get(device_id)
    if device is not None:
        addresses = {
            ident[1] for ident in device.identifiers if ident[0] == DOMAIN
        }
        for printer in printers.values():
            if printer.address in addresses:
                return printer
    raise HomeAssistantError(f"No NIIMBOT printer for device_id {device_id}")


def _register_service(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, "print_image"):
        return

    async def _print_image(call: ServiceCall) -> None:
        printers: dict[str, NiimbotPrinter] = hass.data.get(DOMAIN, {})
        if not printers:
            raise HomeAssistantError("No NIIMBOT printer configured")
        printer = _resolve_printer(hass, printers, call.data.get("device_id"))
        image_bytes = await _async_load_image(hass, call.data["image"])
        await printer.async_print_image(
            image_bytes,
            copies=call.data["copies"],
            density=call.data.get("density"),
            width_mm=call.data.get("label_width_mm"),
            height_mm=call.data.get("label_height_mm"),
            rotate=call.data["rotate"],
            fit=call.data["fit"],
            threshold=call.data["threshold"],
            dither=call.data["dither"],
            label_type=call.data["label_type"],
            preview=call.data["preview"],
            bundle_bytes=call.data["bundle_bytes"],
            pacing_ms=call.data["pacing_ms"],
            counts_mode=call.data["counts_mode"],
            speed=call.data["speed"],
        )

    hass.services.async_register(
        DOMAIN, "print_image", _print_image, schema=PRINT_SCHEMA
    )

    async def _send_packet(call: ServiceCall) -> ServiceResponse:
        printers: dict[str, NiimbotPrinter] = hass.data.get(DOMAIN, {})
        if not printers:
            raise HomeAssistantError("No NIIMBOT printer configured")
        printer = _resolve_printer(hass, printers, call.data.get("device_id"))
        try:
            payload = bytes.fromhex(call.data["hex"].replace(" ", ""))
        except ValueError as err:
            raise HomeAssistantError(f"Invalid hex: {err}") from err
        return await printer.async_send_debug(
            payload, call.data.get("response_cmd")
        )

    hass.services.async_register(
        DOMAIN,
        "send_packet",
        _send_packet,
        schema=DEBUG_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id)
        if not hass.data[DOMAIN]:
            hass.services.async_remove(DOMAIN, "print_image")
            hass.services.async_remove(DOMAIN, "send_packet")
    return unload_ok
