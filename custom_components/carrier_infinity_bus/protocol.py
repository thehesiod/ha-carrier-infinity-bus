"""Carrier Infinity / Bryant Evolution ABCD (RS-485) bus: frame parsing and register decoding.

Pure Python with no Home Assistant imports, so it can be unit tested on its own.
This module only reads; nothing here builds or sends frames.

Frame layout (all frames, 10 bytes of overhead):
    dst(1) dst_bus(1) src(1) src_bus(1) len(1) pid(1) ext(1) cmd(1) payload[len] crc16(2, little-endian)
The CRC is CRC-16/ARC over everything before it. A payload starts with three bytes
(0x00, table, register) followed by the register data.

Register layouts follow Infinitude (https://github.com/nebulous/infinitude, MIT),
lib/CarBus/IndoorUnit.pm and OutdoorUnit.pm, which were confirmed against the
thermostat's service screens.
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass
from typing import Any

CMD_REPLY = 0x06
CMD_READ = 0x0B
CMD_WRITE = 0x0C
CMD_EXCEPTION = 0x15
_CMDS = {CMD_REPLY, CMD_READ, CMD_WRITE, CMD_EXCEPTION}

CLASS_THERMOSTAT = 0x2
CLASS_INDOOR = 0x4
CLASS_OUTDOOR = 0x5
DEVICE_CLASSES = {CLASS_INDOOR: "indoor", CLASS_OUTDOOR: "outdoor"}

MAX_BUFFER = 4096


def crc16_arc(data: bytes) -> int:
    """CRC-16/ARC (poly 0xA001 reflected, init 0)."""
    crc = 0
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


@dataclass(frozen=True, slots=True)
class Frame:
    """One CRC-valid bus frame."""

    dst: int
    src: int
    cmd: int
    payload: bytes
    raw: bytes

    @property
    def register(self) -> str | None:
        """Register as 4 hex digits (table + register), e.g. "0302"."""
        if len(self.payload) < 3:
            return None
        return self.payload[1:3].hex()

    @property
    def data(self) -> bytes:
        """Register data after the 3-byte header."""
        return self.payload[3:]


class FrameParser:
    """Turns a byte stream into CRC-valid frames, resynchronising on garbage."""

    def __init__(self) -> None:
        self._buf = bytearray()
        self.bad_bytes = 0

    def feed(self, chunk: bytes) -> list[Frame]:
        buf = self._buf
        buf += chunk
        frames: list[Frame] = []
        while len(buf) >= 10:
            if buf[7] not in _CMDS:
                del buf[0]
                self.bad_bytes += 1
                continue
            total = buf[4] + 10
            if len(buf) < total:
                break
            body = bytes(buf[: total - 2])
            if crc16_arc(body) == int.from_bytes(buf[total - 2 : total], "little"):
                frames.append(Frame(buf[0], buf[2], buf[7], body[8:], bytes(buf[:total])))
                del buf[:total]
            else:
                del buf[0]
                self.bad_bytes += 1
        if len(buf) > MAX_BUFFER:
            self.bad_bytes += len(buf)
            buf.clear()
        return frames


# ---------------------------------------------------------------------------
# Register decoders. Each returns {value_key: value}; keys are the sensor keys.

ODU_COUNTER_KEYS = {
    0x23: "heat_cycles",
    0x25: "heat_hours",
    0x28: "cool_cycles",
    0x2A: "cool_hours",
    0x3C: "defrost_cycles",
    0x3D: "defrost_hours",
    0x2B: "poweron_cycles",
    0x2C: "poweron_hours",
}
IDU_COUNTER_KEYS = {
    0x23: "low_heat_cycles",
    0x25: "low_heat_hours",
    0x24: "high_heat_cycles",
    0x26: "high_heat_hours",
    0x48: "med_heat_cycles",
    0x49: "med_heat_hours",
    0x2B: "poweron_cycles",
    0x2C: "poweron_hours",
    0x2D: "blower_cycles",
    0x2E: "blower_hours",
    # Confirmed against the fan coil "electric heat lifetime hours" and cycle screens (517 cycles, 204 h).
    0x34: "electric_heat_cycles",
    0x37: "electric_heat_hours",
}


def _temp(raw: int) -> float | None:
    """Signed 1/16 °F reading; None when outside any plausible range."""
    t = raw / 16
    return round(t, 1) if -60 <= t <= 300 else None


def _float(b: bytes) -> float | None:
    v = struct.unpack(">f", b)[0]
    return None if math.isnan(v) or math.isinf(v) or abs(v) > 1000 else round(v, 2)


def _counters(data: bytes, names: dict[int, str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for i in range(0, len(data) - 3, 4):
        key = names.get(data[i])
        if key:
            out[key] = int.from_bytes(data[i + 1 : i + 4], "big")
    return out


def _device_info(data: bytes) -> dict[str, Any]:
    def s(a: int, n: int) -> str:
        return data[a : a + n].split(b"\0")[0].decode("ascii", "replace").strip()

    if len(data) < 48 + 16 + 20:
        return {}
    info = {"device": s(0, 24), "software": s(48, 16), "model": s(64, 20)}
    if len(data) >= 96:
        info["serial"] = s(96, 24)
    return {"device_info": info}


def _odu_temperatures(d: bytes) -> dict[str, Any]:
    if len(d) < 24:
        return {}
    v = struct.unpack(">12h", d[:24])
    out = {
        "outdoor_temp": _temp(v[1]),
        "coil_temp": _temp(v[3]),
        "suction_temp": _temp(v[5]),
        "discharge_temp": _temp(v[11]),
    }
    if len(d) >= 56:
        # Saturation temperatures for the two pressures (match R-410A tables against 0303, 2026-12-07 capture).
        out["suction_saturation_temp"] = _temp(struct.unpack(">h", d[50:52])[0])
        out["condensing_temp"] = _temp(struct.unpack(">h", d[54:56])[0])
    # Keep out-of-range readings as None so they replace (clear) the previous value.
    return out


def _odu_short_status(d: bytes) -> dict[str, Any]:
    if len(d) < 4:
        return {}
    out = {"suction_pressure": round(int.from_bytes(d[2:4], "big") / 16, 1)}
    if len(d) >= 8:
        # Discharge (head) pressure, PSIG x16; equals suction pressure when the compressor is off.
        out["discharge_pressure"] = round(int.from_bytes(d[6:8], "big") / 16, 1)
    return out


def _odu_status(d: bytes) -> dict[str, Any]:
    return {"line_voltage": d[7]} if len(d) >= 8 else {}


def _odu_compressor_speed(d: bytes) -> dict[str, Any]:
    if len(d) < 4:
        return {}
    target, current = struct.unpack(">HH", d[:4])
    return {"compressor_target_rpm": target, "compressor_rpm": current, "compressor_running": current > 0}


def _odu_demand(d: bytes) -> dict[str, Any]:
    if len(d) < 7:
        return {}
    return {"compressor_frequency": round(int.from_bytes(d[5:7], "big") / 10, 1)}


def _odu_stage(d: bytes) -> dict[str, Any]:
    return {"compressor_stage": d[0]} if d and d[0] <= 10 else {}


def _odu_floats(d: bytes) -> dict[str, Any]:
    if len(d) < 17:
        return {}
    out = {
        "superheat_target": _float(d[1:5]),
        "superheat": _float(d[5:9]),
        "subcooling_target": _float(d[9:13]),
        "subcooling": _float(d[13:17]),
    }
    # Keep invalid readings as None so they replace (clear) the previous value.
    return out


def _odu_0613(d: bytes) -> dict[str, Any]:
    # Float at offset 43 matches the thermostat's HP status "discharge superheat".
    # An invalid reading is None, which clears the previous value.
    return {"discharge_superheat": _float(d[43:47])} if len(d) >= 47 else {}


def _idu_status(d: bytes) -> dict[str, Any]:
    if len(d) < 3:
        return {}
    rpm = int.from_bytes(d[1:3], "big")
    return {"blower_rpm": rpm, "blower_running": rpm > 0}


def _idu_config(d: bytes) -> dict[str, Any]:
    return {"airflow": int.from_bytes(d[4:6], "big")} if len(d) >= 6 else {}


DEVICE_CLASSES_BY_ADDR = {
    0x0E: CLASS_OUTDOOR,  # legacy communicating AC (38TDB), uses table 3E
}


def device_class(addr: int) -> int:
    """Explicit addresses first, then the high-nibble convention (0x4_ indoor, 0x5_ outdoor)."""
    return DEVICE_CLASSES_BY_ADDR.get(addr, addr >> 4)


def _odu_legacy_temps(d: bytes) -> dict[str, Any]:
    # Table 3E01 on a 38TDB AC: signed 1/16 °F readings. Bytes 0-1 = outdoor air
    # (0x0220 = 34.0 °F, matched the thermostat display), bytes 2-3 = outdoor coil.
    # Same layout Infinitive decodes for 3E01 (acd/infinitive, infinity/api.go).
    if len(d) < 2:
        return {}
    out = {"outdoor_temp": _temp(struct.unpack(">h", d[0:2])[0])}
    if len(d) >= 4:
        out["coil_temp"] = _temp(struct.unpack(">h", d[2:4])[0])
    return out


def _odu_legacy_stage(d: bytes) -> dict[str, Any]:
    # Table 3E02: compressor stage in bits 1+ of byte 0, as Infinitive decodes it.
    # Bit 0 toggles every poll (handshake with the thermostat's 3E02 write).
    return {"compressor_stage": d[0] >> 1} if d and d[0] >> 1 <= 10 else {}


def _ascii(d: bytes) -> str:
    return d.split(b"\0")[0].decode("ascii", "replace").strip(" -")


# Replies from the indoor / outdoor unit, keyed by (device class, register).
REPLY_DECODERS = {
    (CLASS_OUTDOOR, "0104"): _device_info,
    (CLASS_OUTDOOR, "0302"): _odu_temperatures,
    (CLASS_OUTDOOR, "0303"): _odu_short_status,
    (CLASS_OUTDOOR, "0304"): _odu_status,
    (CLASS_OUTDOOR, "0310"): lambda d: _counters(d, ODU_COUNTER_KEYS),
    (CLASS_OUTDOOR, "0311"): lambda d: _counters(d, ODU_COUNTER_KEYS),
    (CLASS_OUTDOOR, "0604"): _odu_compressor_speed,
    (CLASS_OUTDOOR, "0605"): lambda d: _commanded_stage(d),
    (CLASS_OUTDOOR, "0608"): _odu_demand,
    (CLASS_OUTDOOR, "060e"): _odu_stage,
    (CLASS_OUTDOOR, "0613"): _odu_0613,
    (CLASS_OUTDOOR, "061f"): _odu_floats,
    (CLASS_OUTDOOR, "3e01"): _odu_legacy_temps,
    (CLASS_OUTDOOR, "3e02"): _odu_legacy_stage,
    (CLASS_OUTDOOR, "3e08"): lambda d: {"device_info": {"model": _ascii(d)}},
    (CLASS_OUTDOOR, "3e09"): lambda d: {"device_info": {"serial": _ascii(d)}},
    (CLASS_INDOOR, "0104"): _device_info,
    (CLASS_INDOOR, "0306"): _idu_status,
    (CLASS_INDOOR, "0310"): lambda d: _counters(d, IDU_COUNTER_KEYS),
    (CLASS_INDOOR, "0311"): lambda d: _counters(d, IDU_COUNTER_KEYS),
    (CLASS_INDOOR, "0316"): _idu_config,
}


def _commanded_stage(d: bytes) -> dict[str, Any]:
    if len(d) < 4:
        return {}
    # An out-of-range stage is None, which clears the previous value.
    v = _float(d[:4])
    return {"commanded_stage": round(v) if v is not None and 0 <= v <= 10 else None}


# Thermostat writes to a unit (the unit never replies with these), keyed by (target class, register).
WRITE_DECODERS = {
    (CLASS_OUTDOOR, "0605"): _commanded_stage,
}


def decode(frame: Frame) -> tuple[int, dict[str, Any]] | None:
    """Return (unit bus address, values) for frames we understand, else None."""
    reg = frame.register
    if reg is None:
        return None
    if frame.cmd == CMD_REPLY:
        fn = REPLY_DECODERS.get((device_class(frame.src), reg))
        addr = frame.src
    elif frame.cmd == CMD_WRITE and device_class(frame.src) == CLASS_THERMOSTAT:
        fn = WRITE_DECODERS.get((device_class(frame.dst), reg))
        addr = frame.dst
    else:
        return None
    if fn is None:
        return None
    values = fn(frame.data)
    return (addr, values) if values else None
