"""Binary sensors: compressor / blower running, and the adapter connection."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import InfinityBusConfigEntry
from .const import DOMAIN, signal_new, signal_update
from .entity import UnitEntity
from .hub import InfinityBus

BINARY_SENSORS = {
    d.key: d
    for d in (
        BinarySensorEntityDescription(
            key="compressor_running", translation_key="compressor_running", device_class=BinarySensorDeviceClass.RUNNING
        ),
        BinarySensorEntityDescription(
            key="blower_running", translation_key="blower_running", device_class=BinarySensorDeviceClass.RUNNING
        ),
    )
}


async def async_setup_entry(
    hass: HomeAssistant, entry: InfinityBusConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    bus = entry.runtime_data
    added: set[tuple[int, str]] = set()
    async_add_entities([BusConnected(bus, entry.title)])

    @callback
    def _add(address: int, keys: list[str]) -> None:
        new = []
        for key in keys:
            if key in BINARY_SENSORS and (address, key) not in added:
                added.add((address, key))
                new.append(UnitBinarySensor(bus, address, BINARY_SENSORS[key]))
        if new:
            async_add_entities(new)

    entry.async_on_unload(async_dispatcher_connect(hass, signal_new(entry.entry_id), _add))
    for address, unit in bus.units.items():
        _add(address, list(unit.values))


class UnitBinarySensor(UnitEntity, BinarySensorEntity):
    @property
    def is_on(self) -> bool | None:
        return self.raw_value


class BusConnected(BinarySensorEntity):
    """On while the adapter is delivering valid frames."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "bus_connected"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, bus: InfinityBus, title: str) -> None:
        self.bus = bus
        self._attr_unique_id = f"{bus.entry_id}_connected"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{bus.entry_id}_adapter")},
            name=title,
            manufacturer="RS-485 adapter",
            configuration_url=f"http://{bus.host}",
        )

    @property
    def is_on(self) -> bool:
        return self.bus.connected

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, signal_update(self.bus.entry_id), self._update))

    @callback
    def _update(self) -> None:
        if self._attr_is_on != self.bus.connected:
            self._attr_is_on = self.bus.connected
            self.async_write_ha_state()
