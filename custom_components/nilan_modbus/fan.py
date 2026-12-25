"""Ventilation control: display the requested level, not a measured fan speed."""

from math import ceil
from typing import Any

from homeassistant.components.fan import FanEntity, FanEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util.percentage import percentage_to_ranged_value

from .const import DOMAIN
from .coordinator import NilanConfigEntry
from .entity import NilanEntity

PARALLEL_UPDATES = 0  # Writes and readback are serialized by the coordinator.
_LEVELS = (1, 4)
_STEP = 25
_VENTILATION = EntityDescription(key="ventilation")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NilanConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the requested-speed control."""
    async_add_entities([NilanFan(entry.runtime_data, _VENTILATION)])


class NilanFan(NilanEntity, FanEntity):
    """The control's percentage is the read-back setpoint while running."""

    _attr_speed_count = 4
    _attr_supported_features = (
        FanEntityFeature.SET_SPEED
        | FanEntityFeature.TURN_ON
        | FanEntityFeature.TURN_OFF
    )

    @property
    def available(self) -> bool:
        return super().available and "running" in self.coordinator.data

    @property
    def is_on(self) -> bool | None:
        running = self.coordinator.data.get("running")
        return bool(running) if running is not None else None

    @property
    def percentage(self) -> int | None:
        if not self.is_on:
            return 0 if self.is_on is False else None
        # H69 describes what was requested, not proof of the physical level.
        # I63 is deliberately exposed as a separate, read-only reported level.
        level = self.coordinator.data.get("fan_level_setpoint")
        return int(level) * _STEP if level is not None else None

    async def async_turn_on(
        self,
        percentage: int | None = None,
        preset_mode: str | None = None,
        **kwargs: Any,
    ) -> None:
        if percentage is None:
            # Resume the fresh board preset, not a potentially stale snapshot.
            await self.coordinator.async_turn_on()
        else:
            await self.async_set_percentage(percentage)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_fan_level(0)

    async def async_set_percentage(self, percentage: int) -> None:
        if not 0 <= percentage <= 100:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="invalid_percentage"
            )
        level = (
            ceil(percentage_to_ranged_value(_LEVELS, percentage)) if percentage else 0
        )
        await self.coordinator.async_set_fan_level(level)

    async def async_increase_speed(self, percentage_step: int | None = None) -> None:
        await self._async_step(1, percentage_step)

    async def async_decrease_speed(self, percentage_step: int | None = None) -> None:
        await self._async_step(-1, percentage_step)

    async def _async_step(self, delta: int, percentage_step: int | None) -> None:
        if percentage_step not in (None, _STEP):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="invalid_fan_step"
            )
        await self.coordinator.async_step_fan(delta)
