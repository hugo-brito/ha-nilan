"""Shared device identity and availability for CTS400 entities."""

from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import NilanCoordinator


class NilanEntity(CoordinatorEntity[NilanCoordinator]):
    """An entity backed only by the last board snapshot."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: NilanCoordinator, description: EntityDescription
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.unit_key}_{description.key}"
        self._attr_translation_key = description.key
        self._attr_device_info = coordinator.device_info


class NilanReadingEntity(NilanEntity):
    """A snapshot field is unavailable if the board no longer supplies it."""

    @property
    def available(self) -> bool:
        return (
            super().available and self.entity_description.key in self.coordinator.data
        )
