"""Exercise the published-install verifier in the unit system chosen by onboarding."""

import asyncio
import tempfile
import unittest
from pathlib import Path

from homeassistant import bootstrap, loader
from homeassistant.const import UnitOfTemperature
from homeassistant.core import HomeAssistant
from test_homeassistant import SOURCE

from tools.marketplace_smoke import CORE, simulated_read


class MarketplaceSmokeTests(unittest.IsolatedAsyncioTestCase):
    async def test_simulator_read_in_fahrenheit_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "custom_components").symlink_to(SOURCE.parent, target_is_directory=True)
            hass = HomeAssistant(tmp)
            hass.config.skip_pip = True
            loader.async_setup(hass)
            try:
                config = {"homeassistant": {**CORE, "unit_system": "us_customary"}}
                self.assertIs(await bootstrap.async_from_config_dict(config, hass), hass)
                await hass.async_start()
                self.assertEqual(hass.config.units.temperature_unit, UnitOfTemperature.FAHRENHEIT)
                await asyncio.wait_for(simulated_read(hass, SOURCE), 90)
            finally:
                await hass.async_stop()
