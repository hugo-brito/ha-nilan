"""Read-only CTS400 status indications."""

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import NilanConfigEntry
from .entity import NilanReadingEntity

PARALLEL_UPDATES = 0

BINARY_SENSORS = (
    BinarySensorEntityDescription(
        key="bypass_open", device_class=BinarySensorDeviceClass.OPENING
    ),
    BinarySensorEntityDescription(
        key="filter_change", device_class=BinarySensorDeviceClass.PROBLEM
    ),
    BinarySensorEntityDescription(key="winter_mode"),
    *(
        BinarySensorEntityDescription(key=key, device_class=BinarySensorDeviceClass.RUNNING)
        for key in ("after_heating", "deicing", "running")
    ),
    BinarySensorEntityDescription(
        key="alarm",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NilanConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up status indicators without exposing writable switches."""
    async_add_entities(
        NilanBinarySensor(entry.runtime_data, description)
        for description in BINARY_SENSORS
    )


class NilanBinarySensor(NilanReadingEntity, BinarySensorEntity):
    """A flag from the controller, never a writable switch."""

    @property
    def is_on(self) -> bool | None:
        value = self.coordinator.data.get(self.entity_description.key)
        return bool(value) if value is not None else None
