"""Exercise the operator waits and the real sensor read in the published-install verifier."""

import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from homeassistant import bootstrap, loader
from homeassistant.const import UnitOfTemperature
from homeassistant.core import HomeAssistant
from test_homeassistant import SOURCE

from tools.marketplace_smoke import (
    BETA,
    CORE,
    ORIGINAL,
    simulated_read,
    wait_for_install,
)


class MarketplaceWaitTests(unittest.TestCase):
    async def assert_expires(self, target, timeline, reason):
        # This clock test never supplies an installed repository or a PASS.
        repos = Mock()
        repos.get_by_full_name.return_value = None
        observed = SimpleNamespace(github_connected=False, repositories=repos)
        entries = Mock(return_value=[SimpleNamespace(runtime_data=observed)])
        hass = SimpleNamespace(config_entries=SimpleNamespace(async_loaded_entries=entries))
        loop = asyncio.get_running_loop()
        start = loop.time()
        with (
            patch.object(loop, "time", return_value=start) as clock,
            patch("tools.marketplace_smoke.print") as messages,
        ):
            waiter = asyncio.create_task(wait_for_install(hass, target))
            try:
                for index, (minute, connected) in enumerate(timeline):
                    observed.github_connected = connected
                    clock.return_value = start + minute * 60
                    for _ in range(4):
                        await asyncio.sleep(0)  # Deliver due timers and resume the observer.
                    if index < len(timeline) - 1:
                        self.assertFalse(waiter.done(), f"stopped early at minute {minute}")
                self.assertTrue(waiter.done(), "wait outlived its deadline")
                with self.assertRaisesRegex(TimeoutError, reason):
                    await waiter
                signals = [c for c in messages.call_args_list if c.args[0].startswith("GITHUB CONNECTED:")]
                self.assertEqual(len(signals), int(target == BETA and any(connected for _, connected in timeline)))
            finally:
                waiter.cancel()
                await asyncio.gather(waiter, return_exceptions=True)

    def test_late_connection_gets_a_full_install_window(self):
        asyncio.run(self.assert_expires(
            BETA, [(0, False), (58, False), (59, True), (61, True), (74.1, True)],
            "connection was observed",
        ))

    def test_missing_grant_and_missing_catalog_install_are_distinct(self):
        for target, reason in ((BETA, "no GitHub connection"), (ORIGINAL, "catalog installation")):
            with self.subTest(target=target):
                asyncio.run(self.assert_expires(target, [(0, False), (59, False), (60.1, False)], reason))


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
