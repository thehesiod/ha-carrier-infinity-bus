"""Decoder tests against frames captured from a live Carrier Infinity system (decoded by Infinitude)."""

import importlib.util
import json
import pathlib
import struct
import sys

import pytest

ROOT = pathlib.Path(__file__).parent
_spec = importlib.util.spec_from_file_location(
    "protocol", ROOT.parent / "custom_components" / "carrier_infinity_bus" / "protocol.py"
)
p = importlib.util.module_from_spec(_spec)
sys.modules["protocol"] = p
_spec.loader.exec_module(p)

CAPTURED = json.loads((ROOT / "captured_frames.json").read_text())

# Our key -> (Infinitude register, Infinitude field, divisor)
EXPECTED = {
    "outdoor_temp": ("odu_temperatures(0302)", "outdoor_temp", 16),
    "coil_temp": ("odu_temperatures(0302)", "coil_temp", 16),
    "suction_temp": ("odu_temperatures(0302)", "suction_temp", 16),
    "discharge_temp": ("odu_temperatures(0302)", "discharge_temp", 16),
    "suction_pressure": ("odu_short_status(0303)", "suction_pressure_psi", 1),
    "line_voltage": ("odu_status(0304)", "line_voltage", 1),
    "compressor_rpm": ("odu_compressor_speed(0604)", "current_rpm", 1),
    "compressor_target_rpm": ("odu_compressor_speed(0604)", "target_rpm", 1),
    "compressor_frequency": ("odu_demand(0608)", "compressor_frequency_hz", 1),
    "superheat": ("odu_floats(061f)", "superheat_actual", 1),
    "subcooling": ("odu_floats(061f)", "subcooling_actual", 1),
    "superheat_target": ("odu_floats(061f)", "superheat_target", 1),
    "subcooling_target": ("odu_floats(061f)", "subcooling_target", 1),
    "commanded_stage": ("odu_commanded_stage(0605)", "commanded_stage", 1),
    "blower_rpm": ("idu_status(0306)", "blower_rpm", 1),
    "airflow": ("idu_config(0316)", "airflow_cfm", 1),
}


def _decode(hexstr):
    frames = p.FrameParser().feed(bytes.fromhex(hexstr))
    assert len(frames) == 1
    return p.decode(frames[0])


def _by_register(name):
    return next(c for c in CAPTURED if name in c["infinitude"])


@pytest.mark.parametrize("key", sorted(EXPECTED))
def test_matches_infinitude(key):
    reg, field, div = EXPECTED[key]
    case = _by_register(reg)
    _, values = _decode(case["hex"])
    assert values[key] == pytest.approx(case["infinitude"][reg][field] / div, abs=0.06)


@pytest.mark.parametrize("reg", ["idu_cycle_counters(0310)", "idu_runtime_hours(0311)"])
def test_counters(reg):
    case = _by_register(reg)
    _, values = _decode(case["hex"])
    expected = {e["name"]: e["value"] for e in case["infinitude"][reg]["entry"] if not e["name"].startswith("unknown")}
    assert expected and all(values[k] == v for k, v in expected.items())


def test_running_flags():
    _, values = _decode(_by_register("odu_compressor_speed(0604)")["hex"])
    assert values["compressor_running"] is (values["compressor_rpm"] > 0)


def test_unhandled_register_ignored():
    assert _decode(_by_register("sam_status(030d)")["hex"]) is None


def test_stream_resync():
    """Frames split across reads and separated by garbage are all recovered."""
    good = [bytes.fromhex(c["hex"]) for c in CAPTURED]
    stream = b"".join(b"\xff\x00\x13" + f for f in good)
    parser = p.FrameParser()
    got = []
    for i in range(0, len(stream), 7):
        got += parser.feed(stream[i : i + 7])
    assert [f.raw for f in got] == good


def test_bad_crc_rejected():
    raw = bytearray.fromhex(CAPTURED[0]["hex"])
    raw[-1] ^= 0xFF
    assert p.FrameParser().feed(bytes(raw)) == []


def _frame(dst, src, cmd, payload):
    body = bytes([dst, 1, src, 1, len(payload), 0, 0, cmd]) + payload
    return body + struct.pack("<H", p.crc16_arc(body))


def test_device_info():
    def pad(s, n):
        return s.encode().ljust(n, b"\0")

    data = (
        pad("VARIABLE SPEED FAN COIL", 24)
        + pad("", 24)
        + pad("SW1", 16)
        + pad("MODEL1", 20)
        + pad("REF", 12)
        + pad("SN1", 24)
    )
    addr, values = _decode(_frame(0x20, 0x42, p.CMD_REPLY, b"\x00\x01\x04" + data).hex())
    assert addr == 0x42
    assert values["device_info"] == {
        "device": "VARIABLE SPEED FAN COIL",
        "software": "SW1",
        "model": "MODEL1",
        "serial": "SN1",
    }


def test_implausible_temperature_dropped():
    vals = struct.pack(">12h", 0, 16 * 50, 0, 16 * 2000, 0, 0, 0, 0, 0, 0, 0, 0)
    _, values = _decode(_frame(0x20, 0x56, p.CMD_REPLY, b"\x00\x03\x02" + vals).hex())
    assert values["outdoor_temp"] == 50.0 and values["coil_temp"] is None


NAN = struct.pack(">f", float("nan"))


def test_invalid_floats_clear_previous_value():
    data = b"\x00" + struct.pack(">f", 10.0) + NAN + struct.pack(">f", 8.0) + struct.pack(">f", 2000.0)
    _, values = _decode(_frame(0x20, 0x56, p.CMD_REPLY, b"\x00\x06\x1f" + data).hex())
    assert values == {"superheat_target": 10.0, "superheat": None, "subcooling_target": 8.0, "subcooling": None}


def test_invalid_discharge_superheat_clears_previous_value():
    _, values = _decode(_frame(0x20, 0x56, p.CMD_REPLY, b"\x00\x06\x13" + bytes(43) + NAN).hex())
    assert values == {"discharge_superheat": None}


@pytest.mark.parametrize(("stage", "expected"), [(2.0, 2), (11.0, None), (-1.0, None)])
def test_commanded_stage_out_of_range_clears(stage, expected):
    # The thermostat writes the commanded stage to the outdoor unit.
    _, values = _decode(_frame(0x56, 0x20, p.CMD_WRITE, b"\x00\x06\x05" + struct.pack(">f", stage)).hex())
    assert values == {"commanded_stage": expected}


def test_reads_are_ignored():
    assert _decode(_frame(0x56, 0x20, p.CMD_READ, b"\x00\x03\x02").hex()) is None


def test_electric_heat_counters():
    """Keys 0x34 / 0x37 match the fan coil's electric heat cycles (517) and hours (204) screens."""
    _, cycles = _decode(_by_register("idu_cycle_counters(0310)")["hex"])
    _, hours = _decode(_by_register("idu_runtime_hours(0311)")["hex"])
    assert cycles["electric_heat_cycles"] == 517 and hours["electric_heat_hours"] == 204
    assert cycles["blower_cycles"] == 23730 and hours["poweron_hours"] == 37643 and hours["blower_hours"] == 7636


def test_discharge_superheat():
    data = bytes(43) + struct.pack(">f", 69.56) + bytes(38)
    _, values = _decode(_frame(0x20, 0x56, p.CMD_REPLY, b"\x00\x06\x13" + data).hex())
    assert values["discharge_superheat"] == pytest.approx(69.56)


def test_pressures_and_saturation_temps():
    """Heating run at 1658 rpm, 2026-12-07: 93 / 422 psig match R-410A saturation at 27.8 / 120.5 F."""
    _, short = _decode("200156010b000006000303013005d101521a5d04d7")
    assert short["suction_pressure"] == 93.1 and short["discharge_pressure"] == 421.8
    _, temps = _decode(
        "200156013b0000060003020111025f0112020001540237014a0794014a31dd01450aa600000000000000000455"
        "02f0000000000000000000000000015b01bd015c0788092a"
    )
    assert temps["suction_saturation_temp"] == 27.8 and temps["condensing_temp"] == 120.5


def test_outdoor_fan_rpm():
    """HP status at 21:44 on 2026-12-13: compressor 1255 rpm, outdoor fan 350 rpm."""
    _, values = _decode(_frame(0x20, 0x56, p.CMD_REPLY, b"\x00\x06\x04" + struct.pack(">HHH", 1255, 1255, 350)).hex())
    assert values["compressor_rpm"] == 1255 and values["outdoor_fan_rpm"] == 350


def test_heating_exv_position():
    data = bytes([0, 0, 21, 0, 0]) + struct.pack(">H", 412)
    _, values = _decode(_frame(0x20, 0x56, p.CMD_REPLY, b"\x00\x06\x08" + data).hex())
    assert values == {"heating_exv_position": 21, "compressor_frequency": 41.2}


@pytest.mark.parametrize(
    ("dc_bus", "current", "pfcm", "ipm", "expected"),
    [
        # Raw readings from the 2026-12-13 heating run against the thermostat's HP status page 4.
        (4802, 1734, 841, 1048, (300.1, 6.8, 52.6, 65.5)),
        (5034, 0, 803, 909, (314.6, 0.0, 50.2, 56.8)),
    ],
)
def test_inverter_readings(dc_bus, current, pfcm, ipm, expected):
    data = bytearray(114)
    struct.pack_into(">HHH", data, 98, dc_bus, 0, current)
    struct.pack_into(">hh", data, 110, pfcm, ipm)
    _, values = _decode(_frame(0x20, 0x56, p.CMD_REPLY, b"\x00\x06\x0a" + bytes(data)).hex())
    got = (values["dc_bus_voltage"], values["line_current"], values["pfcm_temp"], values["ipm_temp"])
    assert got == pytest.approx(expected)


def test_short_inverter_frame_ignored():
    assert _decode(_frame(0x20, 0x56, p.CMD_REPLY, b"\x00\x06\x0a" + bytes(100)).hex()) is None
