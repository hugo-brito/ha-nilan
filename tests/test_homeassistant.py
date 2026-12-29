"""Install the component into a clean HA profile and restart it in a new process."""

import asyncio
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
import tty
import unittest
from pathlib import Path
from unittest.mock import patch

from homeassistant import bootstrap, loader
from homeassistant.components.marketplace.repositories.integration import (
    _check_loadable_manifest,
)
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from modbus_connection import _client as modbus_client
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
        self.words = {}  # (function code, address): what the board holds from the next read.
        self.reset_lag = 0  # I110 reads before a filter reset shows; math.inf is never.
        self.lost = []  # Function codes; the next matching reply is dropped.
        self.wrong_echo = False
        self.silent = False
        self.server = None

    def trace(self, sending: bool, frame: bytes) -> bytes:
        """Spoil a reply after the device has already acted on the request."""
        if not sending:
            return frame
        if self.silent:
            return b""
        if self.lost and frame[7] == self.lost[0]:
            self.lost.pop(0)
            return b""
        if self.wrong_echo and frame[7] == 6:
            self.wrong_echo = False
            return frame[:-1] + bytes([frame[-1] ^ 2])
        return frame

    def device(self, unit: int, extra: int) -> SimDevice:
        previous_preset = None
        reset_in = interval = None

        async def action(code, base, address, count, registers, values):
            nonlocal previous_preset, reset_in, interval
            if values is None:
                if code == 4 and address == 110 and reset_in is not None:
                    if reset_in:
                        reset_in -= 1
                    else:
                        reset_in = None
                        self.words.update({(4, 110): interval, (4, 49): 0})
                for space, register in list(self.words):
                    if space == code and address <= register < address + count:
                        registers[register - base] = self.words.pop((space, register))
            elif address == 51:
                reset_in, interval = self.reset_lag, registers[50 - base]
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
        holdings = [words(45, 130), words(48, extra), words(50, 90, 0),
                    words(53, 1), words(69, 1, 0)]
        bits = [SimData(0, values=False, datatype=DataType.BITS)]
        return SimDevice(unit, (bits, bits, holdings, inputs), action=action)

    async def start(self) -> None:
        self.server = ModbusTcpServer(
            [self.device(30, 0), self.device(31, 2)], address=(HOST, PORT),
            trace_packet=self.trace,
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


def record_unavailable(hass):
    """Collect every entity that becomes unavailable, however briefly."""
    seen = set()

    @callback
    def changed(event):
        new = event.data["new_state"]
        if new is not None and new.state == "unavailable":
            seen.add(new.entity_id)

    hass.bus.async_listen(EVENT_STATE_CHANGED, changed)
    return seen


async def exercise_faults(hass, wire):
    """One unit, real frames, and replies that go missing or come back wrong."""
    result = await configure(hass, 30)
    assert result["type"] is FlowResultType.CREATE_ENTRY, result
    entry = result["result"]
    await hass.async_block_till_done()
    coordinator = entry.runtime_data
    board = sys.modules[f"custom_components.{DOMAIN}.cts400"]
    board._RESET_WINDOW, board._RESET_INTERVAL = 0.5, 0.02
    # From here on, nothing below can recover by waiting for the next poll.
    coordinator.update_interval = None
    await coordinator.async_refresh()

    registry = entities(hass, entry)
    ids = {e.translation_key: e.entity_id for e in registry}
    assert len(registry) == len(ids) == 29, sorted(ids)
    button = er.async_get(hass).async_get(ids["reset_filter"])
    assert (button.unique_id, button.original_name, button.entity_category) == (
        f"tcp://{HOST}:{PORT}#30_reset_filter", "Reset filter timer", "config"
    ), button
    for key in ("fan_level", "fan_level_setpoint", "filter_days_remaining"):
        assert hass.states.get(ids[key]).attributes["state_class"] == "measurement", key

    unavailable = record_unavailable(hass)
    of_the_unit = {v for k, v in ids.items() if k != "boost_duration"}  # Not a setting of the unit.

    def state(key):
        return hass.states.get(ids[key]).state

    async def attempt(domain, service, key, **data):
        """Return the translation key of the error, or None on success."""
        try:
            await hass.services.async_call(
                domain, service, {"entity_id": ids[key], **data}, blocking=True
            )
        except HomeAssistantError as err:
            assert str(err) != err.translation_key, f"untranslated: {err}"
            return err.translation_key
        return None

    def reset():
        return attempt("button", "press", "reset_filter")

    async def show(**words):
        """Set registers such as i110=0, poll, and start a clean record."""
        wire.words.update({(4 if k[0] == "i" else 3, int(k[1:])): v for k, v in words.items()})
        await coordinator.async_refresh()
        assert not wire.words, wire.words
        wire.writes.clear()
        unavailable.clear()

    async def recovered(*writes):
        await hass.async_block_till_done(wait_background_tasks=True)
        assert wire.writes == list(writes), wire.writes
        assert unavailable == of_the_unit, unavailable
        assert not [k for k in ids if state(k) == "unavailable"], "did not recover"

    pulse = (30, 6, 51, (1,))
    # Stopped throughout: a reset must not start the fan. Then an already full timer.
    for days, due, lag in ((0, 1, 0), (0, 1, 4), (90, 0, 0)):
        await show(i110=days, i49=due, i50=due)
        wire.reset_lag = lag
        assert await reset() is None
        assert (state("filter_days_remaining"), state("filter_change")) == ("90", "off")
        assert wire.writes == [pulse] and not unavailable, (wire.writes, unavailable)
        assert state("ventilation") == "off"

    await show(i110=0, i49=1)
    wire.reset_lag = math.inf
    wire.words[4, 27] = 0xFFD3
    assert await reset() == "reset_not_visible"
    assert (state("filter_days_remaining"), state("filter_change")) == ("0", "on")
    assert state("outdoor_temperature") == "-4.5", "readings were not refreshed"
    assert wire.writes == [pulse] and not unavailable, (wire.writes, unavailable)
    wire.reset_lag = 0

    for interval, error in ((0, "no_filter_interval"), (361, "command_not_sent"), (14, None)):
        await show(h50=interval)
        assert await reset() == error, interval
        assert wire.writes == ([] if error else [pulse]) and not unavailable, interval
    assert state("filter_days_remaining") == "14"
    print("Filter reset: one pulse; confirmed at once and late; refused without an interval.")

    for wrong in (True, False):
        await show(h50=90, i110=0, i49=1)
        if wrong:
            wire.wrong_echo = True
        else:
            wire.lost = [6]
        assert await reset() == "write_failed"
        await recovered(pulse)
        assert state("filter_days_remaining") == "90"

    # A poll that queued behind the failing command must not hide the recovery.
    await show()
    wire.lost = [6]
    press = asyncio.create_task(reset())
    await until(lambda: wire.writes, 5)
    await asyncio.gather(press, coordinator.async_refresh())
    assert press.result() == "write_failed"
    await recovered(pulse)
    print("Wrong or lost FC06 reply: one write, unavailable, then read again at once.")

    await show(i110=0, i49=1)
    wire.reset_lag = 5
    press = asyncio.create_task(reset())
    await until(lambda: wire.writes, 5)
    assert await attempt("fan", "set_percentage", "ventilation", percentage=50) is None
    assert press.done() and press.result() is None
    assert wire.writes == [pulse, (30, 6, 69, (2,)), (30, 6, 70, (1,))], wire.writes
    assert not unavailable, unavailable
    wire.reset_lag = 0

    for word, service in (
        ({(3, 70): 2}, ("fan", "set_percentage", "ventilation", {"percentage": 75})),
        ({(3, 50): 361}, ("number", "set_value", "filter_interval", {"value": 60})),
    ):
        await show(h70=1, h50=90)
        wire.words.update(word)
        *target, data = service
        assert await attempt(*target, **data) == "command_not_sent"
        assert not wire.writes and not unavailable, (wire.writes, unavailable)
    await show(h70=1, h50=90)
    wire.lost = [3]  # The command's first read.
    assert await attempt("fan", "turn_off", "ventilation") == "command_not_sent"
    assert not wire.writes and not unavailable, (wire.writes, unavailable)
    print("Refused commands: nothing written, readings kept.")

    await show(h69=2, h70=1, i50=0)
    assert await attempt("switch", "turn_on", "boost") is None
    assert (state("boost"), state("fan_level_setpoint")) == ("on", "4")
    assert await attempt("switch", "turn_off", "boost") is None
    assert (state("boost"), state("fan_level_setpoint")) == ("off", "2")
    assert wire.writes == [(30, 6, 69, (4,)), (30, 6, 69, (2,))] and not unavailable, wire.writes
    await show(h70=0)
    assert await attempt("switch", "turn_on", "boost") == "boost_not_ready"
    assert not wire.writes and not unavailable, (wire.writes, unavailable)
    await show(h70=1)
    print("Boost: speed 4 and back, one write each; refused while stopped.")

    for code in (4, 3):
        wire.lost = [code]
        await coordinator.async_refresh()
        assert not wire.lost and not unavailable, unavailable
    wire.lost = [4, 4]
    await coordinator.async_refresh()
    assert unavailable == of_the_unit, unavailable
    await show()
    print("Polls: one lost reply goes unnoticed; two make every entity unavailable.")

    for register, bad, good, missing in (
        ("i31", 1001, 476, {"humidity"}),
        ("h69", 5, 2, {"fan_level_setpoint", "boost"}),
        ("h70", 2, 1, {"running", "ventilation", "boost"}),
        ("i49", 2, 0, {"filter_change", "alarm", "alarm_status",
                         "alarm_code_1", "alarm_code_2", "alarm_code_3"}),
    ):
        wire.words[4 if register[0] == "i" else 3, int(register[1:])] = bad
        await coordinator.async_refresh()
        assert unavailable == {ids[k] for k in missing}, (register, unavailable)
        if register == "h69":
            control = hass.states.get(ids["ventilation"])
            assert (control.state, control.attributes["percentage"]) == ("on", None), control
        await show(**{register: good})
        assert not [k for k in ids if state(k) == "unavailable"], register
    print("Out-of-range value: only its own entities are unavailable.")

    wire.silent = True
    assert not await hass.config_entries.async_reload(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY, entry.state
    assert (await configure(hass, 31))["errors"] == {"base": "cannot_connect"}
    wire.silent = False
    print("Silent board: no setup and no config entry.")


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
        if phase == "faults":
            # Requests time out after 10 s by default, which would only slow this down.
            with patch.object(modbus_client, "_DEFAULT_TIMEOUT", 0.5):
                await exercise_faults(hass, wire)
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
        unavailable = record_unavailable(hass)
        wire.ignore_next_preset = True
        try:
            await fan("set_percentage", percentage=75)
        except HomeAssistantError:
            pass
        else:
            raise AssertionError("Setting was acknowledged but not retained; HA reported success")
        assert wire.writes == [(30, 6, 69, (3,))], wire.writes
        assert control in unavailable
        await hass.async_block_till_done(wait_background_tasks=True)
        assert hass.states.get(control).state == "off"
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

    def test_faults_on_the_wire(self):
        self.run_profile("faults")

    def test_serial_rtu_setup_and_telemetry(self):
        self.run_profile("serial")


if __name__ == "__main__":
    asyncio.run(exercise(Path(sys.argv[1]), sys.argv[2]))
