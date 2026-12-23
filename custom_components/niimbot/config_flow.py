"""Config flow: Bluetooth discovery, pick-from-list, or manual MAC."""

from __future__ import annotations

import re
from typing import Any

import voluptuous as vol

from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_ADDRESS,
    CONF_CLOUD_LOOKUP,
    CONF_DENSITY,
    CONF_LABEL_HEIGHT_MM,
    CONF_LABEL_WIDTH_MM,
    CONF_NAME,
    DOMAIN,
)
from .protocol import SERVICE_UUID

MAC_RE = re.compile(r"^([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$")


NAME_PREFIXES = ("B1", "B2", "D1", "NIIMBOT")


def _is_printer(info: BluetoothServiceInfoBleak) -> bool:
    uuids = {str(u).lower() for u in info.service_uuids}
    if SERVICE_UUID in uuids:
        return True
    # Many models do not advertise the service UUID; match the name.
    name = (info.name or "").upper()
    return name.startswith(NAME_PREFIXES)


class NiimbotConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._discovery: BluetoothServiceInfoBleak | None = None

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return NiimbotOptionsFlow(config_entry)

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        await self.async_set_unique_id(discovery_info.address.upper())
        self._abort_if_unique_id_configured()
        self._discovery = discovery_info
        self.context["title_placeholders"] = {
            "name": discovery_info.name or discovery_info.address
        }
        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        assert self._discovery is not None
        if user_input is not None:
            return self._create_entry(
                self._discovery.address, self._discovery.name or "NIIMBOT"
            )
        return self.async_show_form(
            step_id="bluetooth_confirm",
            description_placeholders={
                "name": self._discovery.name or self._discovery.address,
                "address": self._discovery.address,
            },
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        discovered = {
            info.address.upper(): f"{info.name or 'NIIMBOT'} ({info.address})"
            for info in bluetooth.async_discovered_service_info(
                self.hass, connectable=True
            )
            if _is_printer(info)
        }
        if user_input is not None:
            address = (user_input.get(CONF_ADDRESS) or "").strip().upper()
            if address == "MANUAL":
                return await self.async_step_manual()
            if not MAC_RE.match(address):
                errors[CONF_ADDRESS] = "invalid_address"
            else:
                await self.async_set_unique_id(address)
                self._abort_if_unique_id_configured()
                name = discovered.get(address, "NIIMBOT").rsplit(" (", 1)[0]
                return self._create_entry(address, name)
        options = [
            selector.SelectOptionDict(value=addr, label=label)
            for addr, label in discovered.items()
        ]
        options.append(
            selector.SelectOptionDict(
                value="manual", label="Enter MAC address manually…"
            )
        )
        schema = vol.Schema(
            {
                vol.Required(CONF_ADDRESS): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=options, mode=selector.SelectSelectorMode.DROPDOWN
                    )
                )
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            address = (user_input.get(CONF_ADDRESS) or "").strip().upper()
            if not MAC_RE.match(address):
                errors[CONF_ADDRESS] = "invalid_address"
            else:
                await self.async_set_unique_id(address)
                self._abort_if_unique_id_configured()
                return self._create_entry(address, "NIIMBOT")
        schema = vol.Schema({vol.Required(CONF_ADDRESS): str})
        return self.async_show_form(
            step_id="manual", data_schema=schema, errors=errors
        )

    def _create_entry(self, address: str, name: str) -> ConfigFlowResult:
        return self.async_create_entry(
            title=name, data={CONF_ADDRESS: address.upper(), CONF_NAME: name}
        )


class NiimbotOptionsFlow(OptionsFlow):
    def __init__(self, config_entry: ConfigEntry) -> None:
        self._entry = config_entry

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)
        options = self._entry.options
        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_CLOUD_LOOKUP,
                    default=options.get(CONF_CLOUD_LOOKUP, False),
                ): bool,
                vol.Optional(
                    CONF_LABEL_WIDTH_MM,
                    default=options.get(CONF_LABEL_WIDTH_MM, 50.0),
                ): vol.Coerce(float),
                vol.Optional(
                    CONF_LABEL_HEIGHT_MM,
                    default=options.get(CONF_LABEL_HEIGHT_MM, 30.0),
                ): vol.Coerce(float),
                vol.Optional(
                    CONF_DENSITY, default=options.get(CONF_DENSITY, 3)
                ): vol.All(vol.Coerce(int), vol.Range(min=1, max=5)),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
