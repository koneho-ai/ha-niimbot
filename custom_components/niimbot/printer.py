"""BLE connection and print jobs for one NIIMBOT printer.

Connects on demand (status poll or print job) through Home Assistant's
Bluetooth stack, so an ESPHome Bluetooth proxy can relay it, then
disconnects so the phone app can use the printer again.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
import logging
import time

from bleak_retry_connector import (
    BleakClientWithServiceCache,
    close_stale_connections_by_address,
    establish_connection,
)

from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store

from . import protocol
from .const import CLOUD_URL, DOMAIN
from .render import render_rows

_LOGGER = logging.getLogger(__name__)
RESPONSE_TIMEOUT = 5.0
ROW_GAP = 0.01  # niimbluelib packet interval; prevents dropped rows
BUNDLE_BYTES = 240  # row frames bundled per BLE write (stream protocol)
BUNDLE_GAP = 0.03  # pacing between bundled writes through a proxy


@dataclass
class PrinterState:
    connected: bool = False
    model_name: str = "B1 Pro"
    dpi: int = 300
    printhead_px: int = 567
    battery_percent: int | None = None
    lid_closed: bool | None = None
    paper_inserted: bool | None = None
    rfid: protocol.RfidInfo | None = None
    label_width_mm: float | None = None
    label_height_mm: float | None = None
    label_source: str | None = None
    last_preview_png: bytes | None = None
    last_preview_at: float = 0.0
    last_job: str | None = None


class NiimbotPrinter:
    def __init__(
        self,
        hass: HomeAssistant,
        address: str,
        name: str,
        *,
        cloud_lookup: bool,
        default_width_mm: float,
        default_height_mm: float,
        default_density: int,
    ) -> None:
        self.hass = hass
        self.address = address.upper()
        self.name = name
        self.cloud_lookup = cloud_lookup
        self.default_width_mm = default_width_mm
        self.default_height_mm = default_height_mm
        self.default_density = default_density
        self.state = PrinterState(
            label_width_mm=default_width_mm,
            label_height_mm=default_height_mm,
            label_source="default",
        )
        self._task = "v4"
        self._lock = asyncio.Lock()
        self._listeners: set[Callable[[], None]] = set()
        self._parser = protocol.PacketParser()
        self._waiters: dict[int, asyncio.Future] = {}
        self._store: Store = Store(
            hass, 1, f"{DOMAIN}.{self.address.replace(':', '').lower()}.rolls"
        )
        self._learned: dict[str, dict] = {}

    async def async_start(self) -> None:
        self._learned = await self._store.async_load() or {}

    def add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.add(listener)
        return lambda: self._listeners.discard(listener)

    @callback
    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    # -- connection -------------------------------------------------------

    @callback
    def _on_notify(self, _sender, data: bytearray) -> None:
        for pkt in self._parser.feed(bytes(data)):
            # 0xDB = printer error, 0xD3 = rows-received counter.
            _LOGGER.debug("Printer packet 0x%02X: %s", pkt.cmd, pkt.data.hex())
            waiter = self._waiters.pop(pkt.cmd, None)
            if waiter and not waiter.done():
                waiter.set_result(pkt)

    async def _connect(self):
        ble_device = bluetooth.async_ble_device_from_address(
            self.hass, self.address, connectable=True
        )
        if ble_device is None:
            raise ConnectionError(
                f"Printer {self.address} not seen by any connectable adapter/proxy"
            )
        await close_stale_connections_by_address(self.address)
        client = await establish_connection(
            BleakClientWithServiceCache,
            ble_device,
            self.name,
            ble_device_callback=lambda: bluetooth.async_ble_device_from_address(
                self.hass, self.address, connectable=True
            ),
            timeout=20.0,
        )
        self._parser = protocol.PacketParser()
        _LOGGER.info(
            "Connected to %s, MTU %s", self.address,
            getattr(client, "mtu_size", None),
        )
        await client.start_notify(protocol.CHAR_UUID, self._on_notify)
        await self._write(client, protocol.connect_packet())
        await self._await_response(0xC2, timeout=2.0, required=False)
        self.state.connected = True
        self._notify()
        return client

    async def _write(self, client, payload: bytes) -> None:
        # Chunk to the negotiated ATT MTU: through a Bluetooth proxy the
        # MTU can be far smaller than a bitmap row packet, and an
        # unchunked write-without-response is silently truncated, which
        # printed only a tiny strip of the label.
        mtu = getattr(client, "mtu_size", 0) or 23
        chunk = max(20, mtu - 3)
        for offset in range(0, len(payload), chunk):
            await client.write_gatt_char(
                protocol.CHAR_UUID,
                payload[offset : offset + chunk],
                response=False,
            )
            await asyncio.sleep(ROW_GAP)

    async def _await_response(
        self, cmd: int, timeout: float = RESPONSE_TIMEOUT, required: bool = True
    ) -> protocol.Packet | None:
        future = self.hass.loop.create_future()
        self._waiters[cmd] = future
        try:
            return await asyncio.wait_for(future, timeout)
        except TimeoutError:
            self._waiters.pop(cmd, None)
            if required:
                raise ConnectionError(
                    f"Printer did not answer command response 0x{cmd:02X}"
                ) from None
            return None

    async def _command(
        self, client, payload: bytes, response_cmd: int, required: bool = True
    ) -> protocol.Packet | None:
        # Register the waiter before writing so a fast reply is not missed.
        future = self.hass.loop.create_future()
        self._waiters[response_cmd] = future
        await self._write(client, payload)
        try:
            return await asyncio.wait_for(future, RESPONSE_TIMEOUT)
        except TimeoutError:
            self._waiters.pop(response_cmd, None)
            if required:
                raise ConnectionError(
                    f"Printer did not answer 0x{response_cmd:02X}"
                ) from None
            return None

    async def _identify(self, client) -> None:
        await self._command(
            client, protocol.printer_status_data(), 0xB5, required=False
        )
        info = await self._command(
            client, protocol.printer_info(0x08), 0x48, required=False
        )
        if info and len(info.data) >= 2:
            model_id = int.from_bytes(info.data[:2], "big")
            name, dpi, head, task = protocol.MODELS.get(
                model_id, protocol.DEFAULT_MODEL
            )
            self.state.model_name = name
            self.state.dpi = dpi
            self.state.printhead_px = head
            self._task = task
            _LOGGER.info(
                "Printer %s identified as %s (%s dpi, task %s)",
                self.address, name, dpi, task,
            )

    async def _refresh_status(self, client) -> None:
        heartbeat = await self._command(
            client, protocol.heartbeat(), 0xD9, required=False
        )
        if heartbeat:
            parsed = protocol.parse_heartbeat(heartbeat.cmd, heartbeat.data)
            self.state.battery_percent = parsed.battery_percent
            self.state.lid_closed = parsed.lid_closed
            self.state.paper_inserted = parsed.paper_inserted
        rfid = await self._command(
            client, protocol.rfid_info(), 0x1B, required=False
        )
        if rfid:
            self.state.rfid = protocol.parse_rfid(rfid.data)
            await self._resolve_label_size()

    async def async_poll(self) -> None:
        """Connect briefly to refresh battery/paper/roll state."""
        if self._lock.locked():
            return
        async with self._lock:
            if not bluetooth.async_ble_device_from_address(
                self.hass, self.address, connectable=True
            ):
                return
            client = None
            try:
                client = await self._connect()
                await self._identify(client)
                await self._refresh_status(client)
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Poll of %s failed: %s", self.address, err)
            finally:
                await self._disconnect(client)
                self._notify()

    async def _disconnect(self, client) -> None:
        self.state.connected = False
        if client and client.is_connected:
            try:
                await client.disconnect()
            except Exception:  # noqa: BLE001
                pass

    # -- label size ---------------------------------------------------------

    async def _resolve_label_size(self) -> None:
        """Manual/default < learned cache < opt-in cloud lookup by barcode."""
        rfid = self.state.rfid
        if not rfid or not rfid.barcode:
            return
        learned = self._learned.get(rfid.barcode)
        if learned:
            self._apply_size(learned, "learned")
            return
        if not self.cloud_lookup:
            return
        size = await self._cloud_lookup(rfid.barcode)
        if size:
            self._learned[rfid.barcode] = size
            await self._store.async_save(self._learned)
            self._apply_size(size, "cloud")

    def _apply_size(self, size: dict, source: str) -> None:
        self.state.label_width_mm = size["width_mm"]
        self.state.label_height_mm = size["height_mm"]
        self.state.label_source = source

    async def _cloud_lookup(self, barcode: str) -> dict | None:
        """Anonymised lookup: only the roll barcode leaves this machine.

        No MAC, roll uuid/serial, cookies or account. The endpoint
        requires a user-agent containing AppVersionName; we identify
        ourselves truthfully alongside it.
        """
        session = async_get_clientsession(self.hass)
        try:
            async with session.post(
                CLOUD_URL,
                json={"oneCode": barcode},
                headers={
                    "niimbot-user-agent": "AppVersionName/1.0 ha-niimbot/0.1"
                },
                timeout=10,
            ) as response:
                if response.status != 200:
                    return None
                payload = await response.json(content_type=None)
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Cloud roll lookup failed: %s", err)
            return None
        data = (payload or {}).get("data") or {}
        width, height = data.get("width"), data.get("height")
        if not width or not height or not (5 <= width <= 120 and 5 <= height <= 300):
            return None
        return {
            "width_mm": float(width),
            "height_mm": float(height),
            "rotate": data.get("rotate"),
            "paper_type": data.get("paperType"),
            "name": data.get("name"),
        }

    # -- printing -----------------------------------------------------------

    async def async_print_image(
        self,
        image_bytes: bytes,
        *,
        copies: int = 1,
        density: int | None = None,
        width_mm: float | None = None,
        height_mm: float | None = None,
        rotate: int = 0,
        fit: str = "contain",
        threshold: int = 128,
        dither: bool = False,
        label_type: int = 1,
        preview: bool = False,
        bundle_bytes: int = BUNDLE_BYTES,
        pacing_ms: int = 30,
        counts_mode: str = "auto",
        speed: int = 1,
    ) -> None:
        async with self._lock:
            width_mm = width_mm or self.state.label_width_mm or self.default_width_mm
            height_mm = (
                height_mm or self.state.label_height_mm or self.default_height_mm
            )
            width_px = min(
                round(width_mm * self.state.dpi / 25.4), self.state.printhead_px
            )
            height_px = round(height_mm * self.state.dpi / 25.4)
            rows, preview_png = await self.hass.async_add_executor_job(
                lambda: render_rows(
                    image_bytes, width_px, height_px,
                    rotate=rotate, fit=fit, threshold=threshold, dither=dither,
                )
            )
            self.state.last_preview_png = preview_png
            self.state.last_preview_at = time.time()
            self._notify()
            if preview:
                self.state.last_job = "preview"
                return

            client = None
            try:
                client = await self._connect()
                await self._identify(client)
                await self._command(
                    client, protocol.set_label_type(label_type), 0x33
                )
                await self._command(
                    client,
                    protocol.set_density(density or self.default_density),
                    0x31,
                )
                await self._command(
                    client, protocol.print_start(self._task, copies, speed), 0x02
                )
                if self._task == "b1":
                    await self._command(client, protocol.page_start(), 0x04)
                else:
                    # B21 Pro/B1 Pro workaround: one-way status + settle.
                    await self._write(client, protocol.print_status())
                    await asyncio.sleep(0.03)
                await self._command(
                    client,
                    protocol.set_page_size(
                        self._task, height_px, width_px, copies
                    ),
                    0x14,
                )
                packets = protocol.row_packets(
                    rows, width_px, self.state.printhead_px, counts_mode
                )
                _LOGGER.info(
                    "Sending %d row packets (%d rows, %dx%d)",
                    len(packets), len(rows), width_px, height_px,
                )
                gap = pacing_ms / 1000
                if bundle_bytes <= 0:
                    for payload in packets:
                        await self._write(client, payload)
                        await asyncio.sleep(gap)
                else:
                    bundle = bytearray()
                    for payload in packets:
                        if bundle and len(bundle) + len(payload) > bundle_bytes:
                            await self._write(client, bytes(bundle))
                            await asyncio.sleep(gap)
                            bundle = bytearray()
                        bundle += payload
                    if bundle:
                        await self._write(client, bytes(bundle))
                        await asyncio.sleep(gap)
                await self._command(client, protocol.page_end(), 0xE4)
                await self._wait_printed(client, copies)
                await self._command(client, protocol.print_end(), 0xF4)
                await self._write(client, protocol.heartbeat())
                self.state.last_job = f"printed {copies} label(s)"
                await self._refresh_status(client)
            finally:
                await self._disconnect(client)
                self._notify()

    async def async_send_debug(
        self, payload: bytes, response_cmd: int | None = None,
        timeout: float = 5.0,
    ) -> dict:
        """Connect, send one raw frame, optionally await a response cmd."""
        async with self._lock:
            client = None
            try:
                client = await self._connect()
                if response_cmd is None:
                    await self._write(client, payload)
                    return {"sent": payload.hex()}
                pkt = await self._command(
                    client, payload, response_cmd, required=False
                )
                return {
                    "sent": payload.hex(),
                    "response_cmd": pkt.cmd if pkt else None,
                    "response_data": pkt.data.hex() if pkt else None,
                }
            finally:
                await self._disconnect(client)
                self._notify()

    async def _wait_printed(self, client, copies: int) -> None:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            status = await self._command(
                client, protocol.print_status(), 0xB3, required=False
            )
            if status:
                pages, _percent = protocol.parse_print_status(status.data)
                if pages >= copies:
                    return
            await asyncio.sleep(0.5)
        _LOGGER.warning("Timed out waiting for print completion")
