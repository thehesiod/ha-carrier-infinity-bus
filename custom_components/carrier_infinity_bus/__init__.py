"""Carrier Infinity / Bryant Evolution equipment data, read passively from the ABCD bus."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send
from homeassistant.helpers.event import async_track_time_interval

from .const import signal_update
from .entity import unit_device_info
from .hub import InfinityBus

PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR]

type InfinityBusConfigEntry = ConfigEntry[InfinityBus]


async def async_setup_entry(hass: HomeAssistant, entry: InfinityBusConfigEntry) -> bool:
    bus = InfinityBus(hass, entry.entry_id, entry.data[CONF_HOST], entry.data[CONF_PORT])
    entry.runtime_data = bus
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    registry = dr.async_get(hass)
    known_info: dict[int, dict] = {}

    @callback
    def _sync_devices() -> None:
        """Fill in model, serial and firmware once a unit has described itself."""
        for address, unit in bus.units.items():
            if unit.info and known_info.get(address) != unit.info:
                known_info[address] = unit.info
                registry.async_get_or_create(config_entry_id=entry.entry_id, **unit_device_info(bus, address))

    entry.async_on_unload(async_dispatcher_connect(hass, signal_update(entry.entry_id), _sync_devices))

    @callback
    def _tick(_now) -> None:
        """Re-evaluate availability even when the bus goes quiet."""
        async_dispatcher_send(hass, signal_update(entry.entry_id))

    entry.async_on_unload(async_track_time_interval(hass, _tick, timedelta(seconds=30)))
    bus.start()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: InfinityBusConfigEntry) -> bool:
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False

    await entry.runtime_data.stop()
    return True
