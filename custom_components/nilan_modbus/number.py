"""The two verified writable CTS400 settings, and how long a boost lasts."""

from math import isclose, isfinite

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
)
from homeassistant.const import EntityCategory, UnitOfTemperature, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .boost import MAX_HOURS, MIN_HOURS
from .const import DOMAIN
from .coordinator import NilanConfigEntry
from .entity import NilanReadingEntity

PARALLEL_UPDATES = 0
NUMBERS = (
    NumberEntityDescription(
        key="season_threshold",
        native_min_value=5,
        native_max_value=20,
        native_step=0.5,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=NumberDeviceClass.TEMPERATURE,
        entity_category=EntityCategory.CONFIG,
    ),
    NumberEntityDescription(
        key="filter_interval",
        native_min_value=30,
        native_max_value=360,
        native_step=30,
        native_unit_of_measurement=UnitOfTime.DAYS,
        device_class=NumberDeviceClass.DURATION,
        entity_category=EntityCategory.CONFIG,
    ),
)
_BOOST_DURATION = NumberEntityDescription(
    key="boost_duration",
    native_min_value=MIN_HOURS,
    native_max_value=MAX_HOURS,
    native_step=1,
    native_unit_of_measurement=UnitOfTime.HOURS,
    device_class=NumberDeviceClass.DURATION,
    entity_category=EntityCategory.CONFIG,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NilanConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up only the supported configuration registers."""
    async_add_entities(
        NilanNumber(entry.runtime_data, description) for description in NUMBERS
    )
    async_add_entities([NilanBoostDuration(entry.runtime_data, _BOOST_DURATION)])


class NilanNumber(NilanReadingEntity, NumberEntity):
    """Show only read-back values; validate service input as well as UI sliders."""

    @property
    def native_value(self) -> float | None:
        return self.coordinator.data.get(self.entity_description.key)

    async def async_set_native_value(self, value: float) -> None:
        minimum = self.native_min_value
        maximum = self.native_max_value
        step = self.native_step
        assert step is not None
        if (
            not isfinite(value)
            or not minimum <= value <= maximum
            or not isclose(
                (value - minimum) / step,
                round((value - minimum) / step),
                rel_tol=0,
                abs_tol=1e-8,
            )
        ):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_setting",
                translation_placeholders={
                    "min": str(minimum),
                    "max": str(maximum),
                    "step": str(step),
                    "unit": str(self.native_unit_of_measurement),
                },
            )
        await self._async_set(minimum + round((value - minimum) / step) * step)

    async def _async_set(self, value: float) -> None:
        if self.entity_description.key == "season_threshold":
            await self.coordinator.async_set_season_threshold(value)
        elif self.entity_description.key == "filter_interval":
            await self.coordinator.async_set_filter_interval(int(value))
        else:
            raise ValueError(f"Unsupported CTS400 setting: {self.entity_description.key}")


class NilanBoostDuration(NilanNumber):
    """A setting of Home Assistant, not of the unit, so it needs no connection."""

    @property
    def available(self) -> bool:
        return True

    @property
    def native_value(self) -> int:
        return self.coordinator.boost.hours

    async def _async_set(self, value: float) -> None:
        await self.coordinator.boost.async_set_hours(int(value))
        self.async_write_ha_state()
