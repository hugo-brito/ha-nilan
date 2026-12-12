"""Nilan CTS400 (ES1077) on Home Assistant's shared Modbus transport."""

from homeassistant.components.modbus import async_get_unit
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError

from .const import CONF_UNIT_ID, PLATFORMS, connection_params
from .coordinator import NilanConfigEntry, NilanCoordinator
from .cts400 import CTS400


async def async_setup_entry(hass: HomeAssistant, entry: NilanConfigEntry) -> None:
    """Acquire one entry-scoped unit; setup only reads the board."""
    try:
        unit = async_get_unit(
            hass, entry, connection_params(entry.data), entry.data[CONF_UNIT_ID]
        )
    except HomeAssistantError as err:
        raise ConfigEntryNotReady(str(err)) from err

    coordinator = NilanCoordinator(hass, entry, CTS400(unit))
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)


async def async_unload_entry(hass: HomeAssistant, entry: NilanConfigEntry) -> None:
    """Unload entities; HA releases the coordinator and the shared unit hold."""
    await entry.runtime_data.async_prepare_unload()
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)
