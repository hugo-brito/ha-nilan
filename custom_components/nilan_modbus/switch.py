"""Boost: the highest speed for some hours, then back to the earlier one."""

from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import NilanConfigEntry
from .entity import NilanEntity

PARALLEL_UPDATES = 0  # The coordinator serializes commands.
_BOOST = SwitchEntityDescription(key="boost")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NilanConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the boost."""
    async_add_entities([NilanBoost(entry.runtime_data, _BOOST)])


class NilanBoost(NilanEntity, SwitchEntity):
    """On while the unit is boosted, off as soon as it should go back."""

    @property
    def available(self) -> bool:
        return (
            super().available
            and "running" in self.coordinator.data
            and "fan_level_setpoint" in self.coordinator.data
        )

    @property
    def is_on(self) -> bool:
        return self.coordinator.boost.active

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The speed to return to, until the unit is back at it."""
        return {"return_level": self.coordinator.boost.return_level}

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_start_boost()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_end_boost()
