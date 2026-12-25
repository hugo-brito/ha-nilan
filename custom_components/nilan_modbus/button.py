"""Restart the filter countdown after changing the filters."""

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import NilanConfigEntry
from .entity import NilanEntity

PARALLEL_UPDATES = 0  # The coordinator serializes commands.
_RESET_FILTER = ButtonEntityDescription(
    key="reset_filter", entity_category=EntityCategory.CONFIG
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NilanConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the filter reset."""
    async_add_entities([NilanButton(entry.runtime_data, _RESET_FILTER)])


class NilanButton(NilanEntity, ButtonEntity):
    """A verified command, not a raw register write."""

    async def async_press(self) -> None:
        await self.coordinator.async_reset_filter()
