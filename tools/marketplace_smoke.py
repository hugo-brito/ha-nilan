"""Verify a real, operator-approved Marketplace install in a new HA 2026.12.2.

PowerShell, from the standalone checkout (no host Python or existing HA profile):

    $img = 'ghcr.io/home-assistant/home-assistant:2026.12.2'
    $script = Join-Path $PWD 'tools' 'marketplace_smoke.py'
    $fixture = Join-Path $PWD 'tests' 'test_homeassistant.py'
    $mounts = @('-v', "${script}:/smoke/check.py:ro", '-v', "${fixture}:/smoke/test_homeassistant.py:ro")
    $argsHA = @('--rm', '--pull=never', '--read-only', '--http-proxy=false', '--cap-drop=ALL',
                '--security-opt=no-new-privileges', '--tmpfs', '/tmp:rw,size=256m')
    podman run @argsHA @mounts --entrypoint python $img -Bu /smoke/check.py preflight
    podman run @argsHA @mounts -p 127.0.0.1:18123:8123 --entrypoint python $img -Bu /smoke/check.py clean
    podman run @argsHA @mounts -p 127.0.0.1:18123:8123 --entrypoint python $img -Bu /smoke/check.py coexist

Preflight reads public releases anonymously; it does NOT install anything. For
each other run a tester uses a new disposable browser profile, onboards a test
admin at http://127.0.0.1:18123 and follows the printed instructions. Accept
the warning and approve HA's GitHub device flow in the UI only if authorized,
using a test account, never the owner's credentials. No grant means no install.
Record the UI's successful install (not a login or consent screen) alongside the
printed package/read evidence. Close the test profile and revoke the grant.
"""

import argparse
import asyncio
import hashlib
import json
import sys
import tempfile
from pathlib import Path

from aiohttp import ClientSession, ClientTimeout
from homeassistant import bootstrap, loader
from homeassistant.components.marketplace.repositories.base import (
    RepositoryArchive,
    RepositoryManifest,
)
from homeassistant.components.marketplace.utils.filters import (
    get_first_directory_in_directory,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT, UnitOfTemperature
from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.setup import async_setup_component
from homeassistant.util.unit_conversion import TemperatureConverter
from test_homeassistant import Wire, configure, entity

BETA = ("hugo-brito/ha-nilan", "0.1.0b1", "nilan_modbus")
ORIGINAL = ("veista/nilan", "1.2.28", "nilan")
COMMITS = {BETA: "8225d7a8db71a8a404ef1b05ee1d82abc38ec1aa",
           ORIGINAL: "d7eb40a98b96eca36b9cffea3b5b72b76d6d20da"}
CORE = {"time_zone": "UTC", "latitude": 0, "longitude": 0, "elevation": 0,
        "unit_system": "metric", "country": "US", "currency": "USD"}
OPERATOR_MINUTES = 60
INSTALL_MINUTES = 15


def digest(content):
    return hashlib.sha256(content).hexdigest()


def inventory(files):
    return digest(json.dumps(files, sort_keys=True, separators=(",", ":")).encode())


async def public_payload(client, target):
    """Fingerprint the exact tag in memory, never extract or run archive code."""
    repo, tag, domain = target
    api = f"https://api.github.com/repos/{repo}"
    url = f"https://github.com/{repo}/releases/tag/{tag}"
    async with client.get(f"{api}/releases/tags/{tag}", allow_redirects=False) as r:
        if r.status != 200:
            raise SystemExit(f"BLOCKED: {url} returned HTTP {r.status} to an anonymous release read.")
        release = await r.json()
    assert release["html_url"] == url and release["tag_name"] == tag, "Unexpected release"
    assert not release["draft"] and release["prerelease"] is (target == BETA), "Unexpected release status"
    async with client.get(f"{api}/commits/{tag}", allow_redirects=False) as r:
        assert r.status == 200, f"Cannot resolve {tag}: HTTP {r.status}"
        sha = (await r.json())["sha"]
    assert sha == COMMITS[target], f"Tag {tag} moved from the qualified commit"
    async with client.get(f"{api}/zipball/{sha}") as r:
        r.raise_for_status()
        archive = RepositoryArchive(await r.read())
    layout = RepositoryManifest.from_dict(json.loads(archive.read("hacs.json")))
    assert not layout.zip_release and not layout.content_in_root, "Unexpected package layout"
    assert get_first_directory_in_directory(archive.tree, "custom_components") == domain
    prefix = f"custom_components/{domain}/"
    manifest = json.loads(archive.read(prefix + "manifest.json"))
    assert (manifest["domain"], manifest["version"]) == (domain, tag)
    files = {path.removeprefix(prefix): digest(archive.read(path))
             for path, member in archive.members.items() if path.startswith(prefix) and not member.is_dir()}
    if target == BETA:
        assert {"__init__.py", "LICENSE", "brand/icon.png"} <= files.keys()
    print(f"PREFLIGHT ONLY: {url} commit={sha} files={len(files)} inventory_sha256={inventory(files)}")
    return files


def snapshot(directory):
    return {p.relative_to(directory).as_posix(): digest(p.read_bytes())
            for p in directory.rglob("*") if p.is_file()}


async def wait_for_install(hass, target):
    """Observe the real installer. Never register, install or accept on its behalf."""
    repo, tag, domain = target
    print(f"Install https://github.com/{repo} @ {tag} in the Marketplace; do NOT configure it.")
    awaiting_connection = target == BETA
    stage = "GitHub connection" if awaiting_connection else "catalog installation"
    print(f"Waiting up to {OPERATOR_MINUTES} minutes for {stage}.")
    budget = asyncio.timeout(OPERATOR_MINUTES * 60)
    try:
        async with budget:
            while True:
                if entries := hass.config_entries.async_loaded_entries("marketplace"):
                    market = entries[0].runtime_data  # connect can reload the entry
                    if awaiting_connection and market.github_connected:
                        awaiting_connection = False
                        budget.reschedule(asyncio.get_running_loop().time() + INSTALL_MINUTES * 60)
                        print(f"GITHUB CONNECTED: install {repo} @ {tag} within the next "
                              f"{INSTALL_MINUTES} minutes. Connection alone is not a pass.")
                    item = market.repositories.get_by_full_name(repo)
                    if item and item.data.installed and not item.installing:
                        assert (item.data.domain, item.data.installed_version) == (domain, tag)
                        if target == BETA:
                            assert item.data.id in market.common.custom_repositories, "Not added from link"
                        return
                await asyncio.sleep(0.5)
    except TimeoutError:
        if not budget.expired():
            raise
        if awaiting_connection:
            reason = "no GitHub connection was observed before the operator window ended"
        elif target == BETA:
            reason = "a GitHub connection was observed, but the native install did not finish in time"
        else:
            reason = "the original catalog installation did not finish in the operator window"
        raise TimeoutError(f"{repo} @ {tag}: {reason}; no install verified") from None


class MeteredWire(Wire):
    """Count reads of I27 at the simulator, independently of HA's entity state."""

    temperature_reads = 0

    def device(self, unit, extra):
        device = super().device(unit, extra)
        handle = device.action

        async def observe(code, base, address, count, registers, values):
            if unit == 30 and code == 4 and values is None and address <= 27 < address + count:
                self.temperature_reads += 1
            await handle(code, base, address, count, registers, values)

        device.action = observe
        return device


async def simulated_read(hass, installed):
    wire = MeteredWire()  # TCP simulator bound exclusively to 127.0.0.1
    await wire.start()
    try:
        flow = await configure(hass, 30)
        assert flow["type"] is FlowResultType.CREATE_ENTRY, "Simulator config flow failed"
        entry = flow["result"]
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.LOADED
        module = sys.modules["custom_components.nilan_modbus"]
        assert Path(module.__file__).resolve() == installed / "__init__.py"
        sensor = entity(hass, entry, "sensor", "outdoor_temperature")
        reading = hass.states.get(sensor)
        assert reading is not None, f"Missing installed sensor: {sensor}"
        unit = reading.attributes[ATTR_UNIT_OF_MEASUREMENT]
        celsius = TemperatureConverter.convert(float(reading.state), unit, UnitOfTemperature.CELSIUS)
        assert celsius == -5.0, f"Expected -5.0 C from I27; HA reported {reading.state} {unit}"
        assert wire.temperature_reads and not wire.writes, "Expected a real I27 read with zero writes"
        assert await hass.config_entries.async_unload(entry.entry_id)
        print(f"Installed nilan_modbus: unit 30, FC04 reads of I27={wire.temperature_reads}, "
              f"HA displayed {reading.state} {unit} (-5.0 C), zero writes.")
    finally:
        await wire.stop()


async def run(mode):
    assert HA_VERSION == "2026.12.2"
    async with ClientSession(timeout=ClientTimeout(total=30)) as client:
        original = await public_payload(client, ORIGINAL) if mode != "clean" else None
        beta = await public_payload(client, BETA)
    if mode == "preflight":
        return

    with tempfile.TemporaryDirectory() as tmp:
        profile = Path(tmp)
        components = profile / "custom_components"
        assert not components.exists()
        hass = HomeAssistant(tmp)
        hass.config.skip_pip = True
        loader.async_setup(hass)
        try:
            assert await bootstrap.async_from_config_dict({"homeassistant": CORE}, hass) is hass
            assert await async_setup_component(hass, "marketplace", {})
            await hass.async_start()
            print("Open http://127.0.0.1:18123 in a fresh test browser profile. Use Settings > Marketplace.")
            if original is not None:
                print("Search the catalog for the original first; it does not need a GitHub connection.")
                await wait_for_install(hass, ORIGINAL)
                assert not (components / BETA[2]).exists(), "Install original first"
                assert snapshot(components / ORIGINAL[2]) == original
                assert not hass.config_entries.async_entries(ORIGINAL[2])
                print(f"BASELINE ONLY: original installed, unconfigured, inventory_sha256={inventory(original)}")
            print("Use Add from link for the beta; enable pre-releases and select 0.1.0b1.")
            await wait_for_install(hass, BETA)
            installed = components / BETA[2]
            assert snapshot(installed) == beta, "Installed payload differs from the public tag"
            domains = {BETA[2]} if original is None else {BETA[2], ORIGINAL[2]}
            assert {p.name for p in components.iterdir() if p.is_dir()} == domains
            assert not hass.config_entries.async_entries(BETA[2]), "Do not configure the beta by hand"
            async with asyncio.timeout(90):
                await simulated_read(hass, installed)
            if original is not None:
                assert not hass.config_entries.async_entries(ORIGINAL[2])
                assert snapshot(components / ORIGINAL[2]) == original, "Original files changed"
                print(f"Original unconfigured; before = after = {inventory(original)} ({len(original)} files).")
            print(f"PASS: HA {HA_VERSION} {mode} Marketplace record, installed bytes ({inventory(beta)}) and read.")
        finally:
            await hass.async_stop()


if __name__ == "__main__":
    if not __debug__ or not sys.dont_write_bytecode:
        raise SystemExit("Use python -B without -O; all checks must be enabled.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("preflight", "clean", "coexist"))
    asyncio.run(run(parser.parse_args().mode))
