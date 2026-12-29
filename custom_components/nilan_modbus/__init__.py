"""Nilan CTS400 (ES1077) on Home Assistant's shared Modbus transport."""

import logging
from pathlib import Path

from homeassistant.components.modbus import async_get_unit
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType
from homeassistant.loader import async_get_integration

from .boost import async_remove_boost
from .const import CONF_UNIT_ID, DOMAIN, PLATFORMS, connection_params
from .coordinator import NilanConfigEntry, NilanCoordinator
from .cts400 import CTS400

_LOGGER = logging.getLogger(__name__)
_DASHBOARD = Path(__file__).parent / "www" / "dashboard.js"
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Offer the dashboard, once for any number of units. They work without it."""
    if "frontend" in hass.config.components:
        try:
            await _async_load_dashboard(hass)
        except Exception:
            _LOGGER.exception("Could not load the dashboard; the units are not affected")
    return True


async def _async_load_dashboard(hass: HomeAssistant) -> None:
    """Serve the file and have every page load it."""
    # Imported here, so that a change in Home Assistant can't stop the units.
    from homeassistant.components.frontend import add_extra_js_url
    from homeassistant.components.http import StaticPathConfig

    # Home Assistant would register a missing file without complaint.
    if not await hass.async_add_executor_job(_DASHBOARD.is_file):
        raise FileNotFoundError(f"{_DASHBOARD} is missing")
    url = f"/{DOMAIN}/{_DASHBOARD.name}"
    await hass.http.async_register_static_paths([StaticPathConfig(url, str(_DASHBOARD))])
    # Browsers keep the file for a month, so each version needs its own address.
    version = (await async_get_integration(hass, DOMAIN)).version
    add_extra_js_url(hass, f"{url}?v={version}")


async def async_setup_entry(hass: HomeAssistant, entry: NilanConfigEntry) -> None:
    """Acquire one entry-scoped unit; setup only reads the board."""
    try:
        unit = async_get_unit(
            hass, entry, connection_params(entry.data), entry.data[CONF_UNIT_ID]
        )
    except HomeAssistantError as err:
        raise ConfigEntryNotReady(str(err)) from err

    coordinator = NilanCoordinator(hass, entry, CTS400(unit))
    await coordinator.boost.async_load()
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)


async def async_unload_entry(hass: HomeAssistant, entry: NilanConfigEntry) -> None:
    """Unload entities; HA releases the coordinator and the shared unit hold."""
    await entry.runtime_data.async_prepare_unload()
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: NilanConfigEntry) -> None:
    """Leave nothing of the boost behind."""
    await async_remove_boost(hass, entry.entry_id)
