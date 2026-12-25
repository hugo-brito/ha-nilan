"""Rehearse a package upgrade on loopback, using only disposable HA profiles."""

import argparse
import asyncio
import json
import multiprocessing
import shutil
import sys
import tempfile
from pathlib import Path

from homeassistant import bootstrap, config, loader
from homeassistant.components import network
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from packaging.version import Version
from test_homeassistant import DOMAIN, Wire, configure, entity, registry_snapshot, until

SOURCE = "sensor.my_cts400_outdoor"
EVENT = "cts400_smoke_sample"
CONFIG = """homeassistant:
  time_zone: UTC
  latitude: 0
  longitude: 0
  elevation: 0
  unit_system: metric
  country: US
  currency: USD
automation: !include automations.yaml
"""


class SampleWire(Wire):
    """Keep the fixture's map and write monitor; vary just unit 30's live I27."""

    def __init__(self):
        super().__init__()
        self.sampled = set()

    def device(self, unit, extra):
        device = super().device(unit, extra)
        original_action = device.action

        async def sample(code, base, address, count, registers, values):
            if code == 4 and values is None and address <= 27 < address + count:
                self.sampled.add(unit)
                if unit == 30:
                    registers[27 - base] = self.temperature
            return await original_action(code, base, address, count, registers, values)

        device.action = sample
        return device


def identity(hass, units):
    rows = registry_snapshot(hass)  # entry ID, registry ID, entity ID, unique ID, device ID
    records = [e for e in er.async_get(hass).entities.values() if e.platform == DOMAIN]
    keys = {(e.config_entry_id, e.domain, e.translation_key) for e in records}
    assert len(keys) == len(records) == len(rows), "duplicate or unowned Nilan entities"
    registry = dr.async_get(hass)
    devices = {d.id for d in registry.devices if any(k == DOMAIN for k, _ in d.identifiers)}
    assert len(devices) == 2 and devices == {row[4] for row in rows}, "unexpected Nilan devices"
    for entry in units.values():
        owned = dr.async_entries_for_config_entry(registry, entry.entry_id)
        assert len(owned) == 1 and owned[0].config_entry_id == entry.entry_id, "missing/duplicate device"
        assert {r[4] for r in rows if r[0] == entry.entry_id} == {owned[0].id}, "wrong entity device"
    return {"entries": sorted([u, e.entry_id, e.unique_id] for u, e in units.items()), "entities": rows}


async def install_reference(hass, profile, entry):
    current = entity(hass, entry, "sensor", "outdoor_temperature")
    assert current != SOURCE
    renamed = er.async_get(hass).async_update_entity(current, new_entity_id=SOURCE)
    await hass.async_block_till_done()
    rule = {
        "id": "cts400_upgrade_reference", "alias": "CTS400 upgrade reference",
        "triggers": [{"trigger": "state", "entity_id": renamed.entity_id, "from": "-5.0", "to": "-4.5"}],
        "actions": [{"event": EVENT, "event_data": {
            "source": "{{ trigger.entity_id }}", "value": "{{ trigger.to_state.state | float }}",
        }}],
    }
    await hass.async_add_executor_job((profile / "automations.yaml").write_text, json.dumps([rule]))
    await hass.services.async_call("automation", "reload", {}, blocking=True)
    await hass.async_block_till_done()


async def prove_reference(hass, wire, other):
    events = []

    async def record(event):
        events.append(dict(event.data))

    # Subscribe only after boot, live initial reads and automation setup. An
    # explicit HA refresh saves a 60s poll interval; it still reads actual TCP frames.
    unsubscribe = hass.bus.async_listen(EVENT, record)
    try:
        wire.sampled.clear()
        wire.temperature = 0xFFD3  # -4.5 C on unit 30; unit 31 remains at -5.0 C.
        await hass.services.async_call(
            "homeassistant", "update_entity", {"entity_id": [SOURCE, other]}, blocking=True
        )
        await until(lambda: events and wire.sampled == {30, 31}, 20)
        await hass.async_block_till_done()
        assert events == [{"source": SOURCE, "value": -4.5}], f"unexpected automation event: {events}"
        assert hass.states.is_state(SOURCE, "-4.5") and hass.states.is_state(other, "-5.0"), "wrong unit"
    finally:
        unsubscribe()


async def boot(profile, phase, version):
    wire = SampleWire()
    hass = HomeAssistant(str(profile))
    hass.config.skip_pip = True
    loader.async_setup(hass)
    await wire.start()
    try:
        if phase in ("beta", "first-install"):
            # There is no default multicast interface under --network none.
            adapters = await network.async_get_network(hass)
            await adapters.async_reconfig({"configured_adapters": ["lo"]})
        settings = await config.async_hass_config_yaml(hass)
        assert await bootstrap.async_from_config_dict(settings, hass) is hass, "HA bootstrap failed"
        await hass.async_start()
        await hass.async_block_till_done()
        if phase in ("beta", "first-install"):
            assert not hass.config_entries.async_entries(DOMAIN), "profile was not clean"
            for unit in (30, 31):
                result = await configure(hass, unit)
                assert result["type"] is FlowResultType.CREATE_ENTRY, f"unit {unit} config flow failed"
            await hass.async_block_till_done()

        integration = await loader.async_get_integration(hass, DOMAIN)
        loaded = (integration.domain, str(integration.version))
        assert loaded == (DOMAIN, version), f"HA loader returned {loaded}, expected {(DOMAIN, version)}"
        module = sys.modules[f"custom_components.{DOMAIN}"]
        assert Path(module.__file__).resolve() == profile / "custom_components" / DOMAIN / "__init__.py"
        entries = hass.config_entries.async_entries(DOMAIN)
        units = {e.data["unit_id"]: e for e in entries}
        assert len(entries) == 2 and units.keys() == {30, 31}, "missing/duplicate config entries"
        assert all(e.state is ConfigEntryState.LOADED for e in entries), "entry not loaded"
        if phase == "beta":
            await install_reference(hass, profile, units[30])
        target, other = (entity(hass, units[u], "sensor", "outdoor_temperature") for u in (30, 31))
        assert wire.sampled == {30, 31} and all(
            hass.states.is_state(e, "-5.0") for e in (target, other)
        ), "both units must supply live -5.0 C before the test"
        if phase != "first-install":
            assert target == SOURCE, "user's renamed entity not retained"
            await prove_reference(hass, wire, other)
        return identity(hass, units)
    finally:
        try:
            await hass.async_stop()
        finally:
            await wire.stop()
        assert not wire.writes, f"unexpected Modbus writes: {wire.writes}"


def worker(profile, phase, version):
    snapshot = asyncio.run(boot(profile, phase, version))
    evidence = "clean config flows; both sensors -5.0 C"
    if phase != "first-install":
        snapshot["automation"] = (profile / "automations.yaml").read_text()
        frozen = profile.parent / "beta-identity.json"
        if phase == "beta":
            with frozen.open("x") as f:
                json.dump(snapshot, f)
        else:
            # A newer package may add entities. It must never drop or change one.
            baseline = json.loads(frozen.read_text())
            lost = [row for row in baseline.pop("entities") if row not in snapshot["entities"]]
            assert not lost, f"baseline entities changed or disappeared: {lost}"
            assert baseline == {k: v for k, v in snapshot.items() if k != "entities"}, "entry or automation changed"
        evidence = f"{EVENT} source={SOURCE} value=-4.5; identity " + ("frozen" if phase == "beta" else "unchanged")
    print(f"{phase}: {DOMAIN} {version}; 2 entries/devices, {len(snapshot['entities'])} entities; "
          f"{evidence}; zero writes", flush=True)


def package_version(package):
    if package.is_symlink() or any(p.is_symlink() for p in package.rglob("*")):
        raise ValueError(f"{package}: use an extracted package without links")
    manifest = json.loads((package / "manifest.json").read_text())
    if not (isinstance(manifest, dict) and manifest.get("domain") == DOMAIN
            and isinstance(manifest.get("version"), str) and (package / "__init__.py").is_file()):
        raise ValueError(f"{package}: expected a {DOMAIN} component package directory")
    return manifest["version"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline_component_directory", type=Path)
    parser.add_argument("candidate_component_directory", type=Path)
    args = parser.parse_args()
    beta, candidate = args.baseline_component_directory, args.candidate_component_directory
    if Version(HA_VERSION) < Version("2026.12.2") or not __debug__:
        parser.error("requires HA 2026.12.2 or newer with Python assertions enabled")
    try:
        old, new = package_version(beta), package_version(candidate)
        if Version(new) <= Version(old):
            raise ValueError(f"candidate {new} must be newer than baseline {old}")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    with tempfile.TemporaryDirectory(prefix="cts400-upgrade-", dir="/tmp") as scratch:
        persistent, clean = Path(scratch) / "upgrade", Path(scratch) / "first-install"
        for profile in (persistent, clean):
            profile.mkdir()
            (profile / "configuration.yaml").write_text(CONFIG)
            (profile / "automations.yaml").write_text("[]\n")
        for phase, profile, package, version in (
            ("beta", persistent, beta, old), ("upgrade", persistent, candidate, new),
            ("rollback", persistent, beta, old), ("first-install", clean, candidate, new),
        ):
            target = profile / "custom_components" / DOMAIN
            if target.exists():
                shutil.rmtree(target)  # Replace the package, never the persisted HA storage.
            shutil.copytree(package, target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            proc = multiprocessing.get_context("spawn").Process(target=worker, args=(profile, phase, version))
            proc.start()
            try:
                proc.join(120)
            finally:
                if proc.is_alive():
                    proc.kill()
                    proc.join()
            if proc.exitcode != 0:
                raise SystemExit(f"FAIL: {phase} process exited {proc.exitcode}")
    print(f"PASS: HA {HA_VERSION} package upgrade, rollback and first install (loopback only).")


if __name__ == "__main__":
    main()
