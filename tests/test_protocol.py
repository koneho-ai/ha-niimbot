"""Protocol tests; run with plain pytest, no Home Assistant needed."""

import importlib.util
from pathlib import Path
import sys

spec = importlib.util.spec_from_file_location(
    "protocol",
    Path(__file__).parent.parent / "custom_components" / "niimbot" / "protocol.py",
)
protocol = importlib.util.module_from_spec(spec)
sys.modules["protocol"] = protocol
spec.loader.exec_module(protocol)


def test_packet_framing():
    # SetDensity 2, from a published B1 trace.
    assert protocol.set_density(2) == bytes.fromhex("555521010222aaaa")
    assert protocol.connect_packet() == bytes.fromhex("035555c10101c1aaaa")


def test_parser_roundtrip_and_garbage():
    parser = protocol.PacketParser()
    stream = b"\x00\xff" + protocol.packet(0x31, b"\x01") + protocol.packet(
        0xB3, bytes([0, 1, 100, 100])
    )
    packets = parser.feed(stream[:5]) + parser.feed(stream[5:])
    assert [p.cmd for p in packets] == [0x31, 0xB3]
    assert protocol.parse_print_status(packets[1].data) == (1, 100)


def test_row_packets_run_length():
    blank = bytes(2)
    dotted = bytes([0b10000000, 0])
    packets = protocol.row_packets([blank, blank, dotted, dotted, dotted], 16)
    assert len(packets) == 2
    parser = protocol.PacketParser()
    parsed = parser.feed(b"".join(packets))
    assert parsed[0].cmd == 0x84 and parsed[0].data == bytes([0, 0, 2])
    assert parsed[1].cmd == 0x85
    assert parsed[1].data[:6] == bytes([0, 2, 0, 1, 0, 3])


def test_parse_rfid_capture():
    # Real B1 Pro capture layout: uuid, barcode, serial, limit, used, type, capacity.
    data = (
        bytes.fromhex("881d15a4e1970000")
        + bytes([8]) + b"11262111"
        + bytes([16]) + b"PC0G229321004571"
        + (276).to_bytes(2, "big", signed=True)
        + (6).to_bytes(2, "big", signed=True)
        + bytes([1])
        + (230).to_bytes(2, "big", signed=True)
    )
    rfid = protocol.parse_rfid(data)
    assert rfid.barcode == "11262111"
    assert rfid.used_labels == 6
    assert rfid.capacity == 230
    assert rfid.labels_remaining == 224


def test_heartbeat_b1_pro():
    data = bytes([0x1F, 0x50, 0x50, 0x48, 0, 0, 1]) + bytes(6)
    parsed = protocol.parse_heartbeat(0xD9, data)
    assert parsed.battery_percent == 80
    assert parsed.lid_closed is True
    assert parsed.paper_inserted is True
    assert parsed.rfid_ok is True
