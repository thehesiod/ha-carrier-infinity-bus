"""Sensors for values heard on the ABCD bus."""

from __future__ import annotations

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    REVOLUTIONS_PER_MINUTE,
    EntityCategory,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfFrequency,
    UnitOfPressure,
    UnitOfTemperature,
    UnitOfTime,
    UnitOfVolumeFlowRate,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import InfinityBusConfigEntry
from .const import signal_new
from .entity import UnitEntity

M = SensorStateClass.MEASUREMENT
DIAG = EntityCategory.DIAGNOSTIC


def _temp(key: str, diagnostic: bool = False) -> SensorEntityDescription:
    return SensorEntityDescription(
        key=key,
        translation_key=key,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.FAHRENHEIT,
        state_class=M,
        suggested_display_precision=1,
        entity_category=DIAG if diagnostic else None,
    )


def _delta(key: str, enabled: bool = True) -> SensorEntityDescription:
    # Temperature differences: no device class, so Home Assistant does not convert them as absolute temperatures.
    return SensorEntityDescription(
        key=key,
        translation_key=key,
        native_unit_of_measurement="°F",
        state_class=M,
        suggested_display_precision=1,
        entity_registry_enabled_default=enabled,
    )


def _rpm(key: str, enabled: bool = True) -> SensorEntityDescription:
    return SensorEntityDescription(
        key=key,
        translation_key=key,
        native_unit_of_measurement=REVOLUTIONS_PER_MINUTE,
        state_class=M,
        entity_registry_enabled_default=enabled,
    )


def _hours(key: str) -> SensorEntityDescription:
    # Furnace stage counters (low/med/high heat) are meaningless on a fan coil, so start disabled.
    return SensorEntityDescription(
        entity_registry_enabled_default=not key.startswith(("low_", "med_", "high_")),
        key=key,
        translation_key=key,
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.HOURS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=DIAG,
    )


def _cycles(key: str) -> SensorEntityDescription:
    # Furnace stage counters (low/med/high heat) are meaningless on a fan coil, so start disabled.
    return SensorEntityDescription(
        entity_registry_enabled_default=not key.startswith(("low_", "med_", "high_")),
        key=key,
        translation_key=key,
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=DIAG,
    )


SENSORS: dict[str, SensorEntityDescription] = {
    d.key: d
    for d in (
        _temp("outdoor_temp"),
        _temp("coil_temp"),
        _temp("suction_temp"),
        _temp("discharge_temp"),
        SensorEntityDescription(
            key="suction_pressure",
            translation_key="suction_pressure",
            device_class=SensorDeviceClass.PRESSURE,
            native_unit_of_measurement=UnitOfPressure.PSI,
            state_class=M,
            suggested_display_precision=0,
        ),
        SensorEntityDescription(
            key="discharge_pressure",
            translation_key="discharge_pressure",
            device_class=SensorDeviceClass.PRESSURE,
            native_unit_of_measurement=UnitOfPressure.PSI,
            state_class=M,
            suggested_display_precision=0,
        ),
        _temp("suction_saturation_temp"),
        _temp("condensing_temp"),
        _delta("superheat"),
        _delta("subcooling"),
        _delta("discharge_superheat"),
        _delta("superheat_target", enabled=False),
        _delta("subcooling_target", enabled=False),
        _rpm("compressor_rpm"),
        _rpm("compressor_target_rpm", enabled=False),
        SensorEntityDescription(
            key="compressor_frequency",
            translation_key="compressor_frequency",
            device_class=SensorDeviceClass.FREQUENCY,
            native_unit_of_measurement=UnitOfFrequency.HERTZ,
            state_class=M,
            suggested_display_precision=1,
        ),
        SensorEntityDescription(key="compressor_stage", translation_key="compressor_stage", state_class=M),
        SensorEntityDescription(key="commanded_stage", translation_key="commanded_stage", state_class=M),
        SensorEntityDescription(
            key="line_voltage",
            translation_key="line_voltage",
            device_class=SensorDeviceClass.VOLTAGE,
            native_unit_of_measurement=UnitOfElectricPotential.VOLT,
            state_class=M,
        ),
        _rpm("outdoor_fan_rpm"),
        SensorEntityDescription(
            key="heating_exv_position",
            translation_key="heating_exv_position",
            native_unit_of_measurement=PERCENTAGE,
            state_class=M,
        ),
        SensorEntityDescription(
            key="line_current",
            translation_key="line_current",
            device_class=SensorDeviceClass.CURRENT,
            native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
            state_class=M,
            suggested_display_precision=1,
        ),
        SensorEntityDescription(
            key="dc_bus_voltage",
            translation_key="dc_bus_voltage",
            device_class=SensorDeviceClass.VOLTAGE,
            native_unit_of_measurement=UnitOfElectricPotential.VOLT,
            state_class=M,
            suggested_display_precision=1,
            entity_category=DIAG,
        ),
        _temp("pfcm_temp", diagnostic=True),
        _temp("ipm_temp", diagnostic=True),
        _rpm("blower_rpm"),
        SensorEntityDescription(
            key="airflow",
            translation_key="airflow",
            device_class=SensorDeviceClass.VOLUME_FLOW_RATE,
            native_unit_of_measurement=UnitOfVolumeFlowRate.CUBIC_FEET_PER_MINUTE,
            state_class=M,
        ),
        *(
            _hours(k)
            for k in (
                "heat_hours",
                "cool_hours",
                "defrost_hours",
                "poweron_hours",
                "blower_hours",
                "electric_heat_hours",
                "low_heat_hours",
                "med_heat_hours",
                "high_heat_hours",
            )
        ),
        *(
            _cycles(k)
            for k in (
                "heat_cycles",
                "cool_cycles",
                "defrost_cycles",
                "poweron_cycles",
                "blower_cycles",
                "electric_heat_cycles",
                "low_heat_cycles",
                "med_heat_cycles",
                "high_heat_cycles",
            )
        ),
    )
}


async def async_setup_entry(
    hass: HomeAssistant, entry: InfinityBusConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    bus = entry.runtime_data
    added: set[tuple[int, str]] = set()

    @callback
    def _add(address: int, keys: list[str]) -> None:
        new = []
        for key in keys:
            if key in SENSORS and (address, key) not in added:
                added.add((address, key))
                new.append(InfinityBusSensor(bus, address, SENSORS[key]))
        if new:
            async_add_entities(new)

    entry.async_on_unload(async_dispatcher_connect(hass, signal_new(entry.entry_id), _add))
    for address, unit in bus.units.items():
        _add(address, list(unit.values))


class InfinityBusSensor(UnitEntity, SensorEntity):
    """One decoded numeric value."""

    @property
    def native_value(self):
        return self.raw_value
