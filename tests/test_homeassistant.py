"""Install the component into a clean HA profile and restart it in a new process."""

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import tty
import unittest
from pathlib import Path

from homeassistant import bootstrap, loader
from homeassistant.components.marketplace.repositories.integration import (
    _check_loadable_manifest,
)
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pymodbus.server import ModbusSerialServer, ModbusTcpServer
from pymodbus.simulator import DataType, SimData, SimDevice

DOMAIN = "nilan_modbus"
HOST, PORT = "127.0.0.1", 15020
SOURCE = Path(__file__).resolve().parents[1] / "custom_components" / DOMAIN


class Wire:
    """Two independent devices, separate input/holding spaces, no real hardware."""

    def __init__(self, temperature: int = 0xFFCE) -> None:
        self.temperature = temperature
        self.writes = []
        self.ignore_next_preset = False
        self.server = None

    def device(self, unit: int, extra: int) -> SimDevice:
        previous_preset = None

        async def action(code, base, address, count, registers, values):
            nonlocal previous_preset
            if values is not None:
                self.writes.append((unit, code, address, tuple(values)))
                if self.ignore_next_preset and address == 69:
                    self.ignore_next_preset = False
                    previous_preset = registers[address - base]
            elif code == 3 and address <= 69 < address + count and previous_preset is not None:
                # The wire acknowledged the FC06, but the device did not retain it.
                registers[69 - base] = previous_preset
                previous_preset = None

        def words(address, *values):
            return SimData(address, values=list(values), datatype=DataType.UINT16)

        inputs = [
            words(23, 0, 320, 340, 0, self.temperature, 195, 207, 183, 476),
            words(49, 0, 0, 0, 0, 0), words(63, 1),
            words(72, 1), words(74, 0), words(91, 0), words(110, 67),
        ]
        if extra == 2:
            inputs.append(words(47, 650))
        holdings = [words(45, 130), words(48, extra), words(50, 90),
                    words(53, 1), words(69, 1, 0)]
        bits = [SimData(0, values=False, datatype=DataType.BITS)]
        return SimDevice(unit, (bits, bits, holdings, inputs), action=action)

    async def start(self) -> None:
        self.server = ModbusTcpServer(
            [self.device(30, 0), self.device(31, 2)], address=(HOST, PORT)
        )
        await self.server.serve_forever(background=True)

    async def stop(self) -> None:
        if self.server is not None:
            await self.server.shutdown()
            self.server = None


async def configure(hass, unit, *, check_confirmation=False, device=None):
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert flow["step_id"] == "user", flow
    transport = "tcp" if device is None else "serial"
    if check_confirmation:
        flow = await hass.config_entries.flow.async_configure(
            flow["flow_id"], {"transport": "tcp", "confirm_cts400": False}
        )
        assert flow["errors"] == {"confirm_cts400": "confirmation_required"}, flow
    flow = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"transport": transport, "confirm_cts400": True}
    )
    assert flow["step_id"] == transport, flow
    endpoint = {"host": HOST, "port": PORT} if device is None else {"device": device}
    return await hass.config_entries.flow.async_configure(flow["flow_id"], {**endpoint, "unit_id": unit})


def entities(hass, entry):
    return er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)


def entity(hass, entry, domain, key=None):
    candidates = [e.entity_id for e in entities(hass, entry)
                  if e.domain == domain and (key is None or e.translation_key == key)]
    assert len(candidates) == 1, (domain, key, candidates)
    return candidates[0]


def registry_snapshot(hass):
    return sorted(
        [entry.entry_id, e.id, e.entity_id, e.unique_id, e.device_id]
        for entry in hass.config_entries.async_entries(DOMAIN)
        for e in entities(hass, entry)
    )


async def until(check, timeout):
    async with asyncio.timeout(timeout):
        while not check():
            await asyncio.sleep(0.1)


async def exercise_serial(hass):
    wire = Wire()
    client_master, client_slave = os.openpty()
    server_master, server_slave = os.openpty()
    loop = asyncio.get_running_loop()
    tty.setraw(client_slave)
    tty.setraw(server_slave)

    def relay(source, target):
        os.write(target, os.read(source, 1024))

    loop.add_reader(client_master, relay, client_master, server_master)
    loop.add_reader(server_master, relay, server_master, client_master)
    server = ModbusSerialServer(
        wire.device(30, 0), port=os.ttyname(server_slave),
        baudrate=19200, parity="E", bytesize=8, stopbits=1,
    )
    try:
        await server.serve_forever(background=True)
        result = await configure(hass, 30, device=os.ttyname(client_slave))
        assert result["type"] is FlowResultType.CREATE_ENTRY, result
        entry = result["result"]
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.LOADED
        assert float(hass.states.get(entity(hass, entry, "sensor", "outdoor_temperature")).state) == -5.0
        assert not wire.writes, wire.writes
        assert await hass.config_entries.async_unload(entry.entry_id)
        print("Serial config flow: -5.0 C via RTU on an isolated PTY pair; no writes.")
    finally:
        await server.shutdown()
        loop.remove_reader(client_master)
        loop.remove_reader(server_master)
        for fd in (client_master, client_slave, server_master, server_slave):
            os.close(fd)


async def exercise(profile: Path, phase: str):
    wire = Wire()
    if phase != "serial":
        await wire.start()
    hass = HomeAssistant(str(profile))
    hass.config.skip_pip = True
    loader.async_setup(hass)
    core = {"time_zone": "UTC", "latitude": 0, "longitude": 0, "elevation": 0,
            "unit_system": "metric", "country": "US", "currency": "USD"}
    try:
        assert await bootstrap.async_from_config_dict({"homeassistant": core}, hass) is hass
        await hass.async_start()
        await hass.async_block_till_done()
        if phase == "serial":
            await exercise_serial(hass)
            return
        registry_file = profile / "expected_registry.json"
        if phase == "restart":
            entries = hass.config_entries.async_entries(DOMAIN)
            assert len(entries) == 2 and all(e.state is ConfigEntryState.LOADED for e in entries)
            assert registry_snapshot(hass) == json.loads(registry_file.read_text())
            for entry in entries:
                sensor = entity(hass, entry, "sensor", "outdoor_temperature")
                assert float(hass.states.get(sensor).state) == -5.0
            assert not wire.writes, wire.writes
            print("Fresh HA process: both entries loaded; all device/entity IDs retained; zero writes.")
            return

        first = await configure(hass, 30, check_confirmation=True)
        assert first["type"] is FlowResultType.CREATE_ENTRY, first
        second = await configure(hass, 31)
        assert second["type"] is FlowResultType.CREATE_ENTRY, second
        a, b = first["result"], second["result"]
        await hass.async_block_till_done()
        assert a.state is b.state is ConfigEntryState.LOADED
        duplicate = await configure(hass, 30)
        assert duplicate["type"] is FlowResultType.ABORT and duplicate["reason"] == "already_configured"
        module = sys.modules[f"custom_components.{DOMAIN}"]
        assert Path(module.__file__).resolve().is_relative_to(profile)
        outdoor = entity(hass, a, "sensor", "outdoor_temperature")
        measured = entity(hass, a, "sensor", "fan_level")
        control = entity(hass, a, "fan")
        assert float(hass.states.get(outdoor).state) == -5.0
        assert float(hass.states.get(entity(hass, b, "sensor", "co2")).state) == 650
        assert not any(e.translation_key in ("co2", "voc") for e in entities(hass, a))
        assert not wire.writes, wire.writes
        print("Installed from package: -5.0 C, distinct units, optional CO2, zero setup/poll writes.")

        async def fan(service, **data):
            await hass.services.async_call("fan", service, {"entity_id": control, **data}, blocking=True)

        await fan("set_percentage", percentage=50)
        assert wire.writes == [(30, 6, 69, (2,)), (30, 6, 70, (1,))], wire.writes
        await until(lambda: hass.states.get(control).attributes.get("percentage") == 50, 20)
        assert int(hass.states.get(measured).state) == 1
        assert hass.states.get(entity(hass, b, "fan")).state == "off"
        await fan("turn_off")
        assert wire.writes[-1] == (30, 6, 70, (0,))

        for service_key, value, address, raw in (
            ("season_threshold", 12.5, 45, 125), ("filter_interval", 120, 50, 120)
        ):
            target = entity(hass, a, "number", service_key)
            await hass.services.async_call("number", "set_value", {"entity_id": target, "value": value}, blocking=True)
            assert wire.writes[-1] == (30, 6, address, (raw,)), (service_key, wire.writes)
            await until(lambda key=target, expected=value: float(hass.states.get(key).state) == expected, 20)

        wire.writes.clear()
        wire.ignore_next_preset = True
        try:
            await fan("set_percentage", percentage=75)
        except HomeAssistantError:
            pass
        else:
            raise AssertionError("Setting was acknowledged but not retained; HA reported success")
        assert wire.writes == [(30, 6, 69, (3,))], wire.writes
        assert hass.states.get(control).state == "unavailable"
        print("Verified FC06 on unit 30 only; requested 2 vs reported 1; rejected preset never starts fan.")

        before = registry_snapshot(hass)
        assert await hass.config_entries.async_reload(a.entry_id)
        await hass.async_block_till_done()
        assert registry_snapshot(hass) == before
        assert float(hass.states.get(outdoor).state) == -5.0
        deadline = 2 * a.runtime_data.update_interval.total_seconds()

        await wire.stop()
        await until(lambda: hass.states.get(outdoor).state == "unavailable", deadline)
        wire.temperature = 0xFFD3  # -4.5 C, so a stale restored value cannot pass.
        started = time.monotonic()
        await wire.start()
        await until(lambda: hass.states.get(outdoor).state == "-4.5", deadline)
        print(f"Link loss: unavailable; fresh -4.5 C after {time.monotonic() - started:.1f}s without reload.")

        assert await hass.config_entries.async_unload(a.entry_id)
        assert await hass.config_entries.async_unload(b.entry_id)
        await until(lambda: not wire.server.active_connections, 5)
        assert await hass.config_entries.async_setup(a.entry_id)
        assert await hass.config_entries.async_setup(b.entry_id)
        await hass.async_block_till_done()
        assert registry_snapshot(hass) == before
        registry_file.write_text(json.dumps(before))
    finally:
        try:
            await hass.async_stop()
        finally:
            await wire.stop()


class HomeAssistantInstallation(unittest.TestCase):
    def run_profile(self, *phases):
        with tempfile.TemporaryDirectory(prefix="cts400-test-") as directory:
            profile = Path(directory)
            shutil.copytree(SOURCE, profile / "custom_components" / DOMAIN,
                            ignore=shutil.ignore_patterns("__pycache__"))
            # Use this HA release's actual post-install check, without suggesting
            # that copying a fixture is a public Marketplace download.
            _check_loadable_manifest(profile / "custom_components" / DOMAIN, DOMAIN)
            for phase in phases:
                subprocess.run([sys.executable, "-B", __file__, directory, phase],
                               check=True, timeout=280)

    def test_wire_and_fresh_process_restart(self):
        self.run_profile("install", "restart")

    def test_serial_rtu_setup_and_telemetry(self):
        self.run_profile("serial")


if __name__ == "__main__":
    asyncio.run(exercise(Path(sys.argv[1]), sys.argv[2]))
