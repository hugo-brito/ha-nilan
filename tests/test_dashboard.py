"""The dashboard file is served once, and no problem with it stops the units."""

import asyncio
import json
import logging
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import aiohttp
from homeassistant import bootstrap, loader
from homeassistant.components import frontend
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from test_homeassistant import DOMAIN, SOURCE, Wire, configure

VERSION = "9.8.7"  # Not the real one, so that the address must come from the manifest.
PATH = f"/{DOMAIN}/dashboard.js"


async def exercise(profile: Path, case: str) -> None:
    logging.basicConfig()
    wire = Wire()
    await wire.start()
    hass = HomeAssistant(str(profile))
    hass.config.skip_pip = True
    loader.async_setup(hass)
    try:
        assert await bootstrap.async_from_config_dict({"homeassistant": {}}, hass) is hass
        await hass.async_start()
        await hass.async_block_till_done()
        if case == "no frontend":
            hass.config.components.remove("frontend")
        elif case == "no function":
            del frontend.add_extra_js_url

        entries = []
        for unit in (30, 31):
            result = await configure(hass, unit)
            assert result["type"] is FlowResultType.CREATE_ENTRY, result
            entries.append(result["result"])
        await hass.async_block_till_done()
        assert await hass.config_entries.async_reload(entries[0].entry_id)
        await hass.async_block_till_done()
        assert all(e.state is ConfigEntryState.LOADED for e in entries), entries

        urls = [u for u in hass.data[frontend.DATA_EXTRA_MODULE_URL].urls if DOMAIN in u]
        assert urls == ([f"{PATH}?v={VERSION}"] if case == "served" else []), urls
        if case == "served":
            address = f"http://127.0.0.1:{hass.http.server_port}{urls[0]}"
            async with aiohttp.ClientSession() as session, session.get(address) as response:
                assert response.status == 200, response
                assert response.content_type == "text/javascript", response.content_type
                assert "max-age" in response.headers["Cache-Control"], response.headers
                assert await response.read() == (SOURCE / "www" / "dashboard.js").read_bytes()
    finally:
        try:
            await hass.async_stop()
        finally:
            await wire.stop()


class DashboardFile(unittest.TestCase):
    def run_case(self, case: str) -> str:
        """Set up two units in a new process and return the log."""
        with tempfile.TemporaryDirectory(prefix="cts400-dashboard-") as directory:
            component = Path(directory) / "custom_components" / DOMAIN
            shutil.copytree(SOURCE, component, ignore=shutil.ignore_patterns("__pycache__"))
            manifest = component / "manifest.json"
            manifest.write_text(json.dumps({**json.loads(manifest.read_text()), "version": VERSION}))
            if case == "no file":
                (component / "www" / "dashboard.js").unlink()
            result = subprocess.run(
                [sys.executable, "-B", __file__, directory, case],
                check=False, capture_output=True, text=True, timeout=120,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stderr

    def test_two_units_load_it_once_with_the_version_in_the_address(self):
        self.assertNotIn("Could not load the dashboard", self.run_case("served"))

    def test_missing_file_is_logged_and_the_units_load(self):
        self.assertRegex(self.run_case("no file"), r"(?s)Could not load the dashboard.*dashboard\.js is missing")

    def test_missing_frontend_function_is_logged_and_the_units_load(self):
        self.assertRegex(
            self.run_case("no function"), r"(?s)Could not load the dashboard.*add_extra_js_url"
        )

    def test_units_load_without_the_frontend(self):
        self.assertNotIn("Could not load the dashboard", self.run_case("no frontend"))


if __name__ == "__main__":
    asyncio.run(exercise(Path(sys.argv[1]), sys.argv[2]))