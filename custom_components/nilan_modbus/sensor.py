"""CTS400 readings. Physical fan level and requested level are distinct."""

from datetime import datetime

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    EntityCategory,
    UnitOfRatio,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import NilanConfigEntry
from .entity import NilanEntity, NilanReadingEntity

PARALLEL_UPDATES = 0  # One coordinator polls the whole device.

SENSORS = (
    *(
        SensorEntityDescription(
            key=key,
            device_class=SensorDeviceClass.TEMPERATURE,
            native_unit_of_measurement=UnitOfTemperature.CELSIUS,
            state_class=SensorStateClass.MEASUREMENT,
            suggested_display_precision=1,
        )
        for key in (
            "outdoor_temperature",
            "supply_temperature",
            "extract_temperature",
            "exhaust_temperature",
        )
    ),
    SensorEntityDescription(
        key="humidity",
        device_class=SensorDeviceClass.HUMIDITY,
        native_unit_of_measurement=UnitOfRatio.PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    *(
        SensorEntityDescription(
            key=key,
            native_unit_of_measurement=UnitOfRatio.PERCENTAGE,
            state_class=SensorStateClass.MEASUREMENT,
        )
        for key in ("extract_fan", "supply_fan", "after_heater_percent")
    ),
    *(
        SensorEntityDescription(key=key, state_class=SensorStateClass.MEASUREMENT)
        for key in ("fan_level", "fan_level_setpoint")
    ),
    SensorEntityDescription(
        key="filter_days_remaining",
        native_unit_of_measurement=UnitOfTime.DAYS,
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    *(
        SensorEntityDescription(key=key, entity_category=EntityCategory.DIAGNOSTIC)
        for key in ("alarm_status", "alarm_code_1", "alarm_code_2", "alarm_code_3")
    ),
)

OPTIONAL_SENSORS = (
    SensorEntityDescription(
        key="co2",
        device_class=SensorDeviceClass.CO2,
        native_unit_of_measurement=UnitOfRatio.PARTS_PER_MILLION,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    # Nilan's CTS400 protocol describes both gas inputs in ppm, not ppb.
    SensorEntityDescription(
        key="voc",
        device_class=SensorDeviceClass.VOLATILE_ORGANIC_COMPOUNDS_PARTS,
        native_unit_of_measurement=UnitOfRatio.PARTS_PER_MILLION,
        state_class=SensorStateClass.MEASUREMENT,
    ),
)

_BOOST_ENDS = SensorEntityDescription(
    key="boost_ends", device_class=SensorDeviceClass.TIMESTAMP
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NilanConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the standard readings; only add accessories actually seen on the board."""
    coordinator = entry.runtime_data
    async_add_entities(NilanSensor(coordinator, description) for description in SENSORS)
    async_add_entities([NilanBoostEnds(coordinator, _BOOST_ENDS)])
    added: set[str] = set()

    @callback
    def add_fitted_sensors() -> None:
        if not coordinator.last_update_success:
            return
        new = [
            description
            for description in OPTIONAL_SENSORS
            if description.key in coordinator.data and description.key not in added
        ]
        if new:
            added.update(description.key for description in new)
            async_add_entities(
                NilanSensor(coordinator, description) for description in new
            )

    add_fitted_sensors()
    entry.async_on_unload(coordinator.async_add_listener(add_fitted_sensors))


class NilanSensor(NilanReadingEntity, SensorEntity):
    """A read-only numeric reading."""

    @property
    def native_value(self) -> int | float | None:
        return self.coordinator.data.get(self.entity_description.key)


class NilanBoostEnds(NilanEntity, SensorEntity):
    """When the unit goes back to its earlier speed. Unknown without a boost."""

    @property
    def native_value(self) -> datetime | None:
        boost = self.coordinator.boost
        return boost.ends if boost.active else None
