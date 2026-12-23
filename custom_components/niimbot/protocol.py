"""NIIMBOT packet protocol, re-implemented in Python.

Behaviour follows the open-source NiimBlue/niimbluelib project (MIT) and
community protocol documentation, re-implemented here rather than copied.
Black-only printing in v1; the B1 Pro's red channel is a later addition.

Frame: 55 55 <cmd> <len> <data...> <xor(cmd,len,data)> AA AA
The Connect packet alone carries a leading 0x03 byte.
"""

from __future__ import annotations

from dataclasses import dataclass

SERVICE_UUID = "e7810a71-73ae-499d-8c15-faa9aef0c3f2"
CHAR_UUID = "bef8d6c9-9c21-4c9e-b632-bd58c1009f9f"

# Model id -> (name, dpi, printhead px, task variant)
MODELS = {
    4097: ("B1 Pro", 300, 567, "v4"),
    4096: ("B1", 203, 384, "b1"),
    4098: ("B1 SE", 203, 384, "b1"),
    4608: ("M2-H", 300, 567, "b1"),
}
DEFAULT_MODEL = ("B1 Pro", 300, 567, "v4")


def packet(cmd: int, data: bytes = b"\x01") -> bytes:
    checksum = cmd ^ len(data)
    for byte in data:
        checksum ^= byte
    return bytes([0x55, 0x55, cmd, len(data)]) + data + bytes(
        [checksum, 0xAA, 0xAA]
    )


def connect_packet() -> bytes:
    return b"\x03" + packet(0xC1, b"\x01")


def u16(value: int) -> bytes:
    return value.to_bytes(2, "big")


@dataclass
class Packet:
    cmd: int
    data: bytes


class PacketParser:
    """Incremental parser for the notification stream."""

    def __init__(self) -> None:
        self._buffer = bytearray()

    def feed(self, chunk: bytes) -> list[Packet]:
        self._buffer += chunk
        packets: list[Packet] = []
        while True:
            start = self._buffer.find(b"\x55\x55")
            if start < 0:
                self._buffer = self._buffer[-1:]
                break
            if start:
                del self._buffer[:start]
            if len(self._buffer) < 7:
                break
            length = self._buffer[3]
            total = 4 + length + 3
            if len(self._buffer) < total:
                break
            frame = bytes(self._buffer[:total])
            del self._buffer[:total]
            if frame[-2:] != b"\xaa\xaa":
                continue
            cmd, data = frame[2], frame[4 : 4 + length]
            checksum = cmd ^ length
            for byte in data:
                checksum ^= byte
            if checksum == frame[4 + length]:
                packets.append(Packet(cmd, data))
        return packets


# -- command builders ---------------------------------------------------


def set_density(density: int) -> bytes:
    return packet(0x21, bytes([max(1, min(5, density))]))


def set_label_type(label_type: int = 1) -> bytes:
    return packet(0x23, bytes([label_type]))


def print_start(task: str, pages: int, speed: int = 1) -> bytes:
    if task == "v4":
        return packet(0x01, u16(pages) + b"\x00" * 5 + bytes([speed, 0]))
    return packet(0x01, u16(pages) + b"\x00" * 5)


def page_start() -> bytes:
    return packet(0x03, b"\x01")


def set_page_size(task: str, rows: int, cols: int, copies: int = 1) -> bytes:
    if task == "v4":
        return packet(0x13, u16(rows) + u16(cols) + u16(copies) + b"\x00" * 7)
    return packet(0x13, u16(rows) + u16(cols) + u16(copies))


def print_status() -> bytes:
    return packet(0xA3, b"\x01")


def page_end() -> bytes:
    return packet(0xE3, b"\x01")


def print_end() -> bytes:
    return packet(0xF3, b"\x01")


def heartbeat() -> bytes:
    return packet(0xDC, b"\x04")


def rfid_info() -> bytes:
    return packet(0x1A, b"\x01")


def printer_info(sub: int) -> bytes:
    return packet(0x40, bytes([sub]))


def printer_status_data() -> bytes:
    return packet(0xA5, b"\x01")


def _pixel_counts(row: bytes, printhead_px: int, mode: str = "auto") -> tuple[int, list[int]]:
    """niimbluelib countPixelsForBitmapPacket, mode "auto".

    Split mode (row fits in three printhead chunks): three bytes with
    the black-pixel count of each third of the printhead. Otherwise
    total mode: [0, total_lo, total_hi].
    """
    chunk = printhead_px // 8 // 3
    split = len(row) <= chunk * 3
    if mode == "total":
        split = False
    elif mode == "split":
        split = True
    total = 0
    parts = [0, 0, 0]
    for byte_n, value in enumerate(row):
        count = bin(value).count("1")
        total += count
        if split:
            idx = byte_n // chunk if chunk else 3
            if idx <= 2:
                parts[idx] = (parts[idx] + count) & 0xFF
    if split:
        return total, parts
    return total, [0, total & 0xFF, (total >> 8) & 0xFF]


def row_packets(
    rows: list[bytes], width_px: int, printhead_px: int = 567,
    counts_mode: str = "auto",
) -> list[bytes]:
    """Encode rows exactly as niimbluelib writeImageDataSingleColor.

    Blank runs: PrintEmptyRow (0x84). Rows with <=6 black pixels:
    PrintBitmapRowIndexed (0x83) with u16 pixel indexes. Other rows:
    PrintBitmapRow (0x85). Header: pos u16, three count bytes, repeat.
    """
    packets: list[bytes] = []
    index = 0
    while index < len(rows):
        row = rows[index]
        run = 1
        while (
            index + run < len(rows)
            and rows[index + run] == row
            and run < 200
        ):
            run += 1
        if not any(row):
            packets.append(packet(0x84, u16(index) + bytes([run])))
        else:
            total, parts = _pixel_counts(row, printhead_px, counts_mode)
            header = u16(index) + bytes(parts) + bytes([run])
            if total <= 6:
                indexes = b"".join(
                    u16(byte_pos * 8 + bit_pos)
                    for byte_pos, value in enumerate(row)
                    for bit_pos in range(8)
                    if value & (1 << (7 - bit_pos))
                )
                packets.append(packet(0x83, header + indexes))
            else:
                packets.append(packet(0x85, header + row))
        index += run
    return packets


# -- response parsers -----------------------------------------------------


@dataclass
class RfidInfo:
    barcode: str | None = None
    serial: str | None = None
    print_limit: int | None = None
    used_labels: int | None = None
    label_type: int | None = None
    capacity: int | None = None

    @property
    def labels_remaining(self) -> int | None:
        if self.capacity is None or self.used_labels is None:
            return None
        return max(0, self.capacity - self.used_labels)


def parse_rfid(data: bytes) -> RfidInfo | None:
    """Parse 0x1B payload: uuid[8], barcode, serial, limits, type, capacity.

    The uuid/serial identify the individual roll and are never sent
    anywhere; only the barcode (roll type) is used, for size lookup.
    """
    if len(data) <= 1:
        return None
    try:
        pos = 8
        barcode_len = data[pos]
        pos += 1
        barcode = data[pos : pos + barcode_len].decode()
        pos += barcode_len
        serial_len = data[pos]
        pos += 1
        serial = data[pos : pos + serial_len].decode()
        pos += serial_len
        print_limit = int.from_bytes(data[pos : pos + 2], "big", signed=True)
        used = int.from_bytes(data[pos + 2 : pos + 4], "big", signed=True)
        label_type = data[pos + 4]
        pos += 5
        capacity = None
        if len(data) - pos >= 2:
            capacity = int.from_bytes(data[pos : pos + 2], "big", signed=True)
    except (IndexError, UnicodeDecodeError):
        return None
    return RfidInfo(barcode, serial, print_limit, used, label_type, capacity)


@dataclass
class Heartbeat:
    battery_percent: int | None = None
    lid_closed: bool | None = None
    paper_inserted: bool | None = None
    rfid_ok: bool | None = None


def parse_heartbeat(cmd: int, data: bytes) -> Heartbeat:
    """Parse Advanced2 (0xD9) heartbeat; offsets validated on B1 Pro."""
    result = Heartbeat()
    if cmd == 0xD9 and len(data) >= 7:
        charge = data[2]
        # Newer models report percent; older report 0..4 in 25% steps.
        result.battery_percent = charge if charge > 4 else charge * 25
        result.lid_closed = data[4] == 0
        result.paper_inserted = data[5] == 0
        result.rfid_ok = data[6] != 0
    return result


def parse_print_status(data: bytes) -> tuple[int, int]:
    """Return (pages_printed, percent) from a 0xB3 payload."""
    if len(data) < 4:
        return 0, 0
    return int.from_bytes(data[0:2], "big"), data[2]
