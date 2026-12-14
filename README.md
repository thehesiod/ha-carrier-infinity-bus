# Carrier Infinity ABCD Bus for Home Assistant

Equipment data from a Carrier Infinity / Bryant Evolution system, read **passively** from the
thermostat's RS-485 "ABCD" bus through a network serial adapter. No cloud, no thermostat proxy,
and nothing is ever written to the bus.

The cloud integrations show what the thermostat shows (zones, setpoints, mode). This one adds what
normally only the installer service screens show:

| Outdoor unit (heat pump / AC) | Indoor unit (fan coil / furnace) |
| --- | --- |
| Outdoor air, coil, suction line and discharge temperature | Blower speed (rpm) and running |
| Suction pressure | Airflow (CFM) |
| Superheat and subcooling (plus their targets, disabled by default) | Heat, blower and power-on hours and cycles |
| Compressor speed, frequency, stage, commanded stage, running | |
| Outdoor fan speed, heating EXV position | |
| Line voltage and current; inverter DC bus voltage, PFCM and IPM temperatures | |
| Heating, cooling, defrost and power-on hours and cycles | |

Model, serial number and firmware of each unit are filled in on the device page once the unit
reports them. Units appear automatically as they talk on the bus.

## Hardware

Any RS-485 to TCP adapter in **TCP server** mode at **38400 baud, 8N1**, for example the
Waveshare *RS485 TO POE ETH (B)*. Connect only the bus's **A** and **B** wires to the adapter's
A/B terminals (and power the adapter separately or by PoE); do not connect C or D (24 VAC).
Give the adapter a fixed IP address.

The integration opens its own read-only TCP connection, so it can share the adapter with another
listener such as Infinitude if the adapter accepts several connections.

## Installation

### HACS
1. HACS â†’ â‹® â†’ *Custom repositories* â†’ add `https://github.com/thehesiod/ha-carrier-infinity-bus` as *Integration*.
2. Install **Carrier Infinity ABCD Bus** and restart Home Assistant.

### Manual
Copy `custom_components/carrier_infinity_bus` into your `config/custom_components/` folder and restart.

## Setup

*Settings â†’ Devices & services â†’ Add integration â†’ Carrier Infinity ABCD Bus*, then enter the
adapter's IP address and TCP port (Waveshare default 4196). Setup checks that valid frames arrive.

## Notes

- Temperatures are reported in Â°F as sent on the bus; Home Assistant converts them to your unit
  system. Superheat and subcooling are temperature *differences* and stay in Â°F.
- Values update as the thermostat polls the units (about every 5 seconds). A unit that goes quiet
  for 2 minutes shows as unavailable.
- Register meanings come from [Infinitude](https://github.com/nebulous/infinitude)'s reverse
  engineering. Fields that are not yet understood are ignored.
- *Download diagnostics* on the integration gives the latest decoded values (serial numbers redacted).

## Development

```
pip install pytest ruff
pytest -q
ruff check .
```

The decoder (`protocol.py`) has no Home Assistant dependencies; tests replay frames captured from a
live system and compare against Infinitude's decoding.

## License

MIT. Register layouts are derived from [Infinitude](https://github.com/nebulous/infinitude) (MIT, Copyright (c) 2015 John Lifsey).
