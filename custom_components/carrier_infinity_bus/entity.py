"""Base entity for values decoded from one bus unit."""

from __future__ import annotations

from typing import Any

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity, EntityDescription

from .const import DOMAIN, MANUFACTURER, signal_update
from .hub import InfinityBus
from .protocol import CLASS_INDOOR, CLASS_OUTDOOR, device_class

UNIT_NAMES = {CLASS_INDOOR: "Indoor unit", CLASS_OUTDOOR: "Outdoor unit"}


def unit_device_info(bus: InfinityBus, address: int) -> DeviceInfo:
    info = bus.units[address].info if address in bus.units else {}
    return DeviceInfo(
        identifiers={(DOMAIN, f"{bus.entry_id}_{address:02x}")},
        manufacturer=MANUFACTURER,
        name=UNIT_NAMES.get(device_class(address), f"Unit {address:02X}"),
        model=info.get("device") or None,
        model_id=info.get("model") or None,
        serial_number=info.get("serial") or None,
        sw_version=info.get("software") or None,
    )


class UnitEntity(Entity):
    """Reads one value of one unit; state is pushed by the hub."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, bus: InfinityBus, address: int, description: EntityDescription) -> None:
        self.bus = bus
        self.address = address
        self.entity_description = description
        self._attr_unique_id = f"{bus.entry_id}_{address:02x}_{description.key}"
        self._attr_device_info = unit_device_info(bus, address)
        self._last: tuple[bool, Any] | None = None

    @property
    def raw_value(self) -> Any:
        return self.bus.units[self.address].values.get(self.entity_description.key)

    @property
    def available(self) -> bool:
        return self.bus.connected and self.bus.units[self.address].fresh and self.raw_value is not None

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, signal_update(self.bus.entry_id), self._on_update))

    @callback
    def _on_update(self) -> None:
        now = (self.available, self.raw_value)
        if now != self._last:
            self._last = now
            self.async_write_ha_state()
