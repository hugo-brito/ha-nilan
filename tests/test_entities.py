"""HA boundary tests. No network, serial hardware or third-party test fixtures."""

import asyncio
import json
import math
import unittest
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MappingProxyType
from unittest.mock import AsyncMock, call, patch

import probatio
from homeassistant.config_entries import SOURCE_USER, ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.config_validation import custom_serializer
from homeassistant.util import dt as dt_util
from homeassistant.util.file import WriteError
from test_cts400 import MemoryUnit

from custom_components.nilan_modbus import (
    async_remove_entry,
    binary_sensor,
    config_flow,
    cts400,
    fan,
    number,
    sensor,
    switch,
)
from custom_components.nilan_modbus.const import DOMAIN
from custom_components.nilan_modbus.coordinator import NilanCoordinator
from custom_components.nilan_modbus.cts400 import CTS400


def make_entry() -> ConfigEntry:
    return ConfigEntry(
        domain=DOMAIN,
        title="A label that is not an identifier",
        unique_id="tcp://localhost:502#30",
        version=1,
        minor_version=1,
        data={"transport": "tcp", "host": "localhost", "port": 502, "unit_id": 30},
        options={},
        source=SOURCE_USER,
        discovery_keys=MappingProxyType({}),
        subentries_data=(),
    )


class EntityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.hass = HomeAssistant(self.enterContext(TemporaryDirectory()))
        self.entry = make_entry()
        self.snapshot = {
            "running": True,
            "fan_level": 1,
            "fan_level_setpoint": 2,
            "season_threshold": 15.0,
            "filter_interval": 180,
        }
        self.board = AsyncMock(spec=CTS400, write_attempted=False)
        self.board.read.side_effect = self.snapshot.copy
        self.coordinator = NilanCoordinator(self.hass, self.entry, self.board)
        self.entry.runtime_data = self.coordinator
        self.addAsyncCleanup(self.coordinator.async_shutdown)
        await self.coordinator.async_refresh()

        fans = []
        numbers = []
        self.sensors = []
        await fan.async_setup_entry(self.hass, self.entry, fans.extend)
        await number.async_setup_entry(self.hass, self.entry, numbers.extend)
        await sensor.async_setup_entry(self.hass, self.entry, self.sensors.extend)
        self.fan = fans[0]
        self.numbers = {entity.entity_description.key: entity for entity in numbers}

    def test_public_forms_can_be_serialized_for_the_frontend(self) -> None:
        for schema, keys in (
            (config_flow.USER_SCHEMA, ["transport", "confirm_cts400"]),
            (config_flow.TCP_SCHEMA, ["host", "port", "unit_id"]),
            (config_flow.SERIAL_SCHEMA, ["device", "unit_id"]),
        ):
            fields = probatio.to_field_list(schema, custom_serializer=custom_serializer)
            self.assertEqual([field["name"] for field in fields], keys)

    async def test_confirmation_and_fractional_address_do_not_probe(self) -> None:
        flow = config_flow.NilanConfigFlow()
        result = await flow.async_step_user(
            {"transport": "tcp", "confirm_cts400": False}
        )
        self.assertIn("confirm_cts400", result["errors"])
        result = await flow.async_step_tcp(
            {"host": "localhost", "port": 502.0, "unit_id": 30.5}
        )
        self.assertIn("unit_id", result["errors"])

    async def test_requested_and_reported_fan_levels_can_disagree(self) -> None:
        sensors = {entity.entity_description.key: entity for entity in self.sensors}
        reported, requested = sensors["fan_level"], sensors["fan_level_setpoint"]
        self.assertTrue(self.fan.is_on)
        self.assertEqual(self.fan.percentage, 50)
        self.assertEqual(reported.native_value, 1)
        self.assertEqual(requested.native_value, 2)
        self.assertEqual(self.fan.unique_id, "tcp://localhost:502#30_ventilation")
        self.assertEqual(self.fan.speed_count, 4)

        # A command acknowledgement alone must not change any exposed reading.
        await self.fan.async_turn_on(percentage=75)
        self.board.set_fan_level.assert_awaited_once_with(3)
        self.assertEqual(self.fan.percentage, 50)
        self.assertEqual(reported.native_value, 1)
        self.snapshot["running"] = False
        await self.coordinator.async_refresh()
        self.assertFalse(self.fan.is_on)
        self.assertEqual(self.fan.percentage, 0)
        self.assertEqual(requested.native_value, 2)

    async def test_bare_turn_on_and_steps_are_fresh_board_operations(self) -> None:
        await self.fan.async_turn_on()
        self.board.turn_on.assert_awaited_once_with()
        await self.fan.async_increase_speed()
        await self.fan.async_decrease_speed(25)
        with self.assertRaises(ServiceValidationError):
            await self.fan.async_increase_speed(50)
        self.assertEqual(self.board.step_fan.await_args_list, [call(1), call(-1)])
        self.board.set_fan_level.assert_not_awaited()
        await self.fan.async_set_percentage(0)
        self.board.set_fan_level.assert_awaited_once_with(0)

    async def test_numbers_reject_off_grid_values_without_truncating(self) -> None:
        season = self.numbers["season_threshold"]
        filters = self.numbers["filter_interval"]
        for entity, value in (
            (season, 4.5), (season, 5.25), (season, 20.5),
            (filters, 45), (filters, 60.01), (filters, 390),
        ):
            with self.subTest(value=value), self.assertRaises(ServiceValidationError):
                await entity.async_set_native_value(value)
        self.board.set_season_threshold.assert_not_awaited()
        self.board.set_filter_interval.assert_not_awaited()
        for value in (5, 5.5, 20):
            await season.async_set_native_value(value)
        for value in (30, 60, 360):
            await filters.async_set_native_value(value)
        self.assertEqual(
            self.board.set_season_threshold.await_args_list,
            [call(5), call(5.5), call(20)],
        )
        self.assertEqual(
            self.board.set_filter_interval.await_args_list,
            [call(30), call(60), call(360)],
        )
        self.assertEqual(season.native_value, 15.0)
        self.assertEqual(filters.native_value, 180)

    async def test_write_and_readback_failures_remain_unavailable_until_read(self):
        for method, error, translation in (
            (
                self.board.set_fan_level,
                cts400.BoardError("reply lost", write_attempted=True),
                "write_failed",
            ),
            (self.board.read, OSError("test link down"), "readback_failed"),
        ):
            with self.subTest(translation=translation):
                old_effect = method.side_effect
                method.side_effect = error
                with (
                    # Hold back the read that follows, to see the state before it.
                    patch.object(self.coordinator, "async_refresh", AsyncMock()) as refresh,
                    self.assertLogs(self.coordinator.logger, "ERROR"),
                    self.assertRaises(HomeAssistantError) as ctx,
                ):
                    await self.fan.async_set_percentage(75)
                refresh.assert_awaited_once_with()
                self.assertEqual(ctx.exception.translation_key, translation)
                self.assertFalse(self.fan.available)
                self.assertEqual(self.coordinator.data["fan_level_setpoint"], 2)
                method.side_effect = old_effect
                with self.assertRaises(HomeAssistantError) as ctx:
                    await self.fan.async_turn_on()
                self.assertEqual(ctx.exception.translation_key, "unit_unavailable")
                self.board.turn_on.assert_not_awaited()
                await self.coordinator.async_refresh()
                self.assertTrue(self.fan.available)
                self.assertEqual(self.fan.percentage, 50)

    async def test_poll_cannot_split_a_command_from_its_readback(self) -> None:
        started, release = asyncio.Event(), asyncio.Event()
        operations = []

        async def write(level):
            operations.append("writing")
            started.set()
            await release.wait()
            operations.append("written")

        async def read():
            operations.append("read")
            return self.snapshot.copy()

        self.board.set_fan_level.side_effect = write
        self.board.read.side_effect = read
        async with asyncio.timeout(3), asyncio.TaskGroup() as group:
            group.create_task(self.fan.async_set_percentage(50))
            await started.wait()
            group.create_task(self.coordinator.async_refresh())
            await asyncio.sleep(0)
            self.assertEqual(operations, ["writing"])
            release.set()
        self.assertEqual(operations, ["writing", "written", "read", "read"])

    async def test_eleventh_command_fails_now_and_unload_drops_waiters(self) -> None:
        started, release = asyncio.Event(), asyncio.Event()

        async def hold_write(level):
            started.set()
            await release.wait()

        self.board.set_fan_level.side_effect = hold_write

        async def submit():
            try:
                await self.fan.async_set_percentage(25)
            except HomeAssistantError as err:
                return err.translation_key
            return None

        async with asyncio.timeout(3), asyncio.TaskGroup() as group:
            first = group.create_task(submit())
            await started.wait()
            queued = [group.create_task(submit()) for _ in range(9)]
            await asyncio.sleep(0)
            extra = group.create_task(submit())
            await asyncio.sleep(0)
            self.assertTrue(extra.done(), "Admission cannot wait for the board lock")
            self.assertEqual(extra.result(), "command_queue_full")
            self.assertTrue(self.fan.available)
            self.board.set_fan_level.assert_awaited_once_with(1)

            unload = group.create_task(self.coordinator.async_prepare_unload())
            await asyncio.sleep(0)
            self.assertFalse(unload.done())
            release.set()
        self.assertIsNone(first.result())
        self.assertEqual([task.result() for task in queued], ["entry_unloading"] * 9)
        self.board.set_fan_level.assert_awaited_once_with(1)
        with self.assertRaises(HomeAssistantError) as ctx:
            await self.fan.async_turn_on()
        self.assertEqual(ctx.exception.translation_key, "entry_unloading")
        self.board.turn_on.assert_not_awaited()

    async def test_deadline_includes_waiting_behind_a_poll(self) -> None:
        started, release = asyncio.Event(), asyncio.Event()

        async def hold_read():
            started.set()
            await release.wait()
            return self.snapshot.copy()

        self.board.read.side_effect = hold_read
        async with asyncio.timeout(3), asyncio.TaskGroup() as group:
            group.create_task(self.coordinator.async_refresh())
            await started.wait()
            with (
                patch("custom_components.nilan_modbus.coordinator._COMMAND_TIMEOUT", 0.01),
                self.assertRaises(HomeAssistantError) as ctx,
            ):
                await self.fan.async_turn_on()
            self.assertEqual(ctx.exception.translation_key, "command_expired")
            self.assertTrue(self.fan.available)
            self.board.turn_on.assert_not_awaited()
            release.set()

    async def test_readback_shares_command_deadline_and_failure_does_not_retry(self):
        available = []
        self.coordinator.async_add_listener(lambda: available.append(self.fan.available))

        async def hold_read():
            self.board.read.side_effect = self.snapshot.copy
            await asyncio.Event().wait()

        self.board.read.side_effect = hold_read
        with (
            patch("custom_components.nilan_modbus.coordinator._COMMAND_TIMEOUT", 0.01),
            self.assertLogs(self.coordinator.logger, "ERROR"),
            self.assertRaises(HomeAssistantError) as ctx,
        ):
            await self.fan.async_set_percentage(75)
        self.assertEqual(ctx.exception.translation_key, "readback_failed")
        await self.hass.async_block_till_done(wait_background_tasks=True)
        self.assertEqual(available, [False, True])
        self.assertEqual(self.fan.percentage, 50)
        self.board.set_fan_level.assert_awaited_once_with(3)

    async def test_accessories_appear_only_when_reported(self) -> None:
        def find(key):
            return [
                entity for entity in self.sensors if entity.entity_description.key == key
            ]

        self.assertFalse(find("co2"))
        self.assertFalse(find("voc"))
        self.snapshot["co2"] = 600
        await self.coordinator.async_refresh()
        (co2,) = find("co2")
        self.assertTrue(co2.available)
        self.assertEqual(co2.native_value, 600)
        self.assertEqual(co2.native_unit_of_measurement, "ppm")
        del self.snapshot["co2"]
        await self.coordinator.async_refresh()
        self.assertFalse(co2.available)
        self.assertIsNone(co2.native_value)
        self.snapshot["co2"] = 700
        await self.coordinator.async_refresh()
        self.assertEqual(find("co2"), [co2])
        self.assertEqual(co2.native_value, 700)
        self.assertFalse(find("voc"))


class CommandOutcomeTests(unittest.IsolatedAsyncioTestCase):
    """The coordinator on the real board code, with registers in memory."""

    async def asyncSetUp(self) -> None:
        self.hass = HomeAssistant(self.enterContext(TemporaryDirectory()))
        self.entry = make_entry()
        self.unit = MemoryUnit()
        self.coordinator = NilanCoordinator(self.hass, self.entry, CTS400(self.unit))
        self.entry.runtime_data = self.coordinator
        self.addAsyncCleanup(self.coordinator.async_shutdown)
        await self.coordinator.async_refresh()
        self.entities = {}
        for platform in (binary_sensor, fan, number, sensor, switch):
            await platform.async_setup_entry(self.hass, self.entry, self.add)
        self.available = []  # One item per notification.
        self.coordinator.async_add_listener(
            lambda: self.available.append(self.coordinator.last_update_success)
        )

    def add(self, entities) -> None:
        self.entities.update({e.entity_description.key: e for e in entities})

    async def test_missing_readings_never_look_like_off_or_stopped(self) -> None:
        for key, unavailable in (
            ("alarm", {"alarm"}),
            ("filter_change", {"filter_change"}),
            ("running", {"running", "ventilation", "boost"}),
            ("fan_level_setpoint", {"fan_level_setpoint", "boost"}),
            ("season_threshold", {"season_threshold"}),
        ):
            with self.subTest(key=key):
                await self.coordinator.async_refresh()
                del self.coordinator.data[key]
                self.assertEqual(
                    {k for k, e in self.entities.items() if not e.available}, unavailable
                )
                entity = self.entities[key]
                value = entity.is_on if hasattr(entity, "is_on") else entity.native_value
                self.assertIsNone(value)
                control = self.entities["ventilation"]
                self.assertIs(control.is_on, None if key == "running" else True)
                self.assertEqual(
                    control.percentage,
                    None if key in ("running", "fan_level_setpoint") else 50,
                )

    async def test_interrupted_command_is_an_outage_only_after_a_write(self) -> None:
        async def hang(address, value):
            entered.set()
            await asyncio.Event().wait()

        level = self.coordinator.async_set_fan_level
        for method, notified in (
            ("read_holding_registers", []), ("write_register", [False, True]),
        ):
            for cancel in (False, True):
                entered = asyncio.Event()
                self.available.clear()
                with (
                    self.subTest(method=method, cancel=cancel),
                    patch.object(self.unit, method, hang),
                    patch(
                        "custom_components.nilan_modbus.coordinator._COMMAND_TIMEOUT",
                        30 if cancel else 0.05,
                    ),
                ):
                    request = asyncio.create_task(level(3))
                    await asyncio.wait_for(entered.wait(), 1)
                    if cancel:
                        request.cancel()
                        with self.assertRaises(asyncio.CancelledError):
                            await request
                    else:
                        with self.assertRaises(HomeAssistantError) as ctx:
                            await request
                        self.assertEqual(
                            ctx.exception.translation_key,
                            "write_failed" if notified else "command_not_sent",
                        )
                    await self.hass.async_block_till_done(wait_background_tasks=True)
                    self.assertEqual(self.available, notified)

    async def test_filter_reset_leaves_time_to_publish_what_the_board_shows(self) -> None:
        reset = self.coordinator.async_reset_filter
        # The first timer is already full, so only the filter flag shows nothing happened.
        for lag, days, translation in ((math.inf, 90, "reset_not_visible"), (1, 0, None)):
            with (
                self.subTest(lag=lag),
                patch("custom_components.nilan_modbus.coordinator._COMMAND_TIMEOUT", 0.5),
                patch("custom_components.nilan_modbus.coordinator._SNAPSHOT_RESERVE", 0.4),
                # One look before time is up; with a lag of 1 only the snapshot shows it.
                patch.object(cts400, "_RESET_INTERVAL", 5),
            ):
                self.unit.reset_lag = lag
                self.unit.inputs.update({49: 1, 110: days})
                self.unit.calls.clear()
                self.available.clear()
                if translation:
                    with self.assertRaises(HomeAssistantError) as ctx:
                        await reset()
                    self.assertEqual(ctx.exception.translation_key, translation)
                else:
                    await reset()
                self.assertEqual(self.unit.writes, [(51, 1)])
                self.assertEqual(self.available, [True])
                self.assertIs(self.coordinator.data["filter_change"], bool(translation))

    async def test_unload_waits_for_a_reset_and_nothing_is_read_afterwards(self) -> None:
        async def lost(address, value):
            self.unit.calls.append(("W", address, value))
            unload.append(asyncio.create_task(self.coordinator.async_prepare_unload()))
            await asyncio.sleep(0)
            raise OSError("reply lost")

        unload = []
        self.unit.calls.clear()
        with (
            patch.object(self.unit, "write_register", lost),
            self.assertRaises(HomeAssistantError) as ctx,
        ):
            await self.coordinator.async_reset_filter()
        self.assertEqual(ctx.exception.translation_key, "write_failed")
        await unload[0]
        await self.hass.async_block_till_done(wait_background_tasks=True)
        self.assertEqual(self.unit.calls[-1], ("W", 51, 1))
        self.assertFalse(self.coordinator.last_update_success)


class BoostTests(unittest.IsolatedAsyncioTestCase):
    """A boost on the real board code. The unit starts at speed 2."""

    async def asyncSetUp(self) -> None:
        self.hass = HomeAssistant(self.enterContext(TemporaryDirectory()))
        await ir.async_load(self.hass)
        self.entry = make_entry()
        self.unit = MemoryUnit()
        await self.start_home_assistant()

    async def start_home_assistant(self) -> None:
        """Forget everything that is only in memory, as after a restart or a power cut."""
        self.coordinator = NilanCoordinator(self.hass, self.entry, CTS400(self.unit))
        self.entry.runtime_data = self.coordinator
        self.addAsyncCleanup(self.coordinator.async_shutdown)
        await self.coordinator.boost.async_load()
        await self.coordinator.async_refresh()
        entities = []
        for platform in (number, sensor, switch):
            await platform.async_setup_entry(self.hass, self.entry, entities.extend)
        found = {entity.entity_description.key: entity for entity in entities}
        self.switch, self.ends = found["boost"], found["boost_ends"]
        self.duration = found["boost_duration"]
        self.unit.calls.clear()

    def check(self, *, on, back, level, writes) -> None:
        self.assertEqual(
            (
                self.switch.is_on,
                self.switch.extra_state_attributes["return_level"],
                self.unit.holding[69],
                self.unit.writes,
            ),
            (on, back, level, writes),
        )
        self.assertEqual(self.ends.native_value is not None, on)
        self.unit.calls.clear()

    def later(self, hours):
        now = dt_util.utcnow() + timedelta(hours=hours)
        return patch.object(dt_util, "utcnow", lambda: now)

    async def fails(self, action) -> str:
        with self.assertRaises(HomeAssistantError) as ctx:
            await action
        return ctx.exception.translation_key

    async def test_it_goes_back_after_the_chosen_time_also_after_a_restart(self) -> None:
        with patch.object(self.duration, "async_write_ha_state"):
            await self.duration.async_set_native_value(3)
        for restart in (False, True):
            with self.subTest(restart=restart):
                await self.switch.async_turn_on()
                self.check(on=True, back=2, level=4, writes=[(69, 4)])
                await self.switch.async_turn_on()  # A second tap doesn't extend it.
                self.check(on=True, back=2, level=4, writes=[])
                if restart:
                    await self.start_home_assistant()
                with self.later(2.9):
                    await self.coordinator.async_refresh()
                    self.check(on=True, back=2, level=4, writes=[])
                with self.later(3.1):
                    await self.coordinator.async_refresh()
                    self.check(on=False, back=None, level=2, writes=[(69, 2)])

    async def test_the_end_does_not_wait_for_the_next_poll(self) -> None:
        self.coordinator.update_interval = None
        self.coordinator.boost.hours = 0.1 / 3600
        await self.switch.async_turn_on()
        self.unit.calls.clear()
        async with asyncio.timeout(5):
            while not self.unit.writes:
                await asyncio.sleep(0.05)
        await self.hass.async_block_till_done(wait_background_tasks=True)
        self.check(on=False, back=None, level=2, writes=[(69, 2)])

    async def test_ending_early_and_choosing_a_speed(self) -> None:
        await self.switch.async_turn_on()
        self.unit.calls.clear()
        await self.switch.async_turn_off()
        self.check(on=False, back=None, level=2, writes=[(69, 2)])
        await self.switch.async_turn_off()
        self.check(on=False, back=None, level=2, writes=[])

        await self.switch.async_turn_on()
        self.unit.calls.clear()
        await self.coordinator.async_set_fan_level(3)
        self.check(on=False, back=None, level=3, writes=[(69, 3)])

        # On the unit's own panel. Nothing may be written afterwards.
        await self.switch.async_turn_on()
        self.unit.calls.clear()
        self.unit.holding[69] = 1
        await self.coordinator.async_refresh()
        self.check(on=False, back=None, level=1, writes=[])

    async def test_a_stopped_unit_is_left_alone_and_goes_back_when_it_runs(self) -> None:
        for start in ("command", "panel"):
            with self.subTest(start=start):
                self.unit.calls.clear()
                await self.switch.async_turn_on()
                await self.coordinator.async_set_fan_level(0)
                self.check(on=False, back=2, level=4, writes=[(69, 4), (70, 0)])
                with self.later(48):
                    await self.coordinator.async_refresh()
                    self.check(on=False, back=2, level=4, writes=[])
                    self.assertEqual(self.unit.holding[70], 0)
                    if start == "command":
                        await self.coordinator.async_turn_on()
                    else:
                        self.unit.holding[70] = 1
                        await self.coordinator.async_refresh()
                self.assertEqual((self.unit.holding[69], self.unit.holding[70]), (2, 1))
                self.assertIsNone(self.coordinator.boost.return_level)

        # Speed 4 chosen on purpose after the boost must stay.
        await self.switch.async_turn_on()
        await self.coordinator.async_set_fan_level(0)
        await self.coordinator.async_set_fan_level(4)
        await self.coordinator.async_refresh()
        self.assertEqual((self.unit.holding[69], self.unit.holding[70]), (4, 1))

    async def test_it_does_not_start_when_the_unit_is_not_ready(self) -> None:
        for bank, address, value in (
            ("holding", 70, 0), ("holding", 69, 4), ("inputs", 50, 1), ("inputs", 91, 1),
        ):
            registers = getattr(self.unit, bank)
            with (
                self.subTest(address=address),
                patch.dict(registers, {address: value}),
            ):
                # The last poll didn't show it yet.
                self.assertEqual(await self.fails(self.switch.async_turn_on()), "boost_not_ready")
                self.assertEqual(self.unit.writes, [])
                self.assertIsNone(self.coordinator.boost.return_level)

    async def test_a_power_cut_or_lost_reply_while_starting_cannot_leave_speed_4(self) -> None:
        write = self.unit.write_register

        async def lost_after(address, value):
            await write(address, value)
            raise OSError("reply lost")

        for restart in (False, True):
            with self.subTest(restart=restart):
                with (
                    patch.object(self.unit, "write_register", lost_after),
                    patch.object(self.coordinator, "async_refresh", AsyncMock()),
                    self.assertLogs(self.coordinator.logger, "ERROR"),
                ):
                    self.assertEqual(await self.fails(self.switch.async_turn_on()), "write_failed")
                    await self.hass.async_block_till_done(wait_background_tasks=True)
                self.check(on=False, back=2, level=4, writes=[(69, 4)])
                if restart:
                    await self.start_home_assistant()
                else:
                    await self.coordinator.async_refresh()
                self.assertEqual(self.unit.holding[69], 2)
                self.assertIsNone(self.coordinator.boost.return_level)
                self.unit.calls.clear()

    async def test_a_failed_return_is_reported_and_tried_again(self) -> None:
        def reported():
            return [key for domain, key in ir.async_get(self.hass).issues if domain == DOMAIN]

        async def ignored(address, value):
            self.unit.calls.append(("W", address, value))

        await self.switch.async_turn_on()
        self.unit.calls.clear()
        with self.later(7):
            with (
                patch.object(self.unit, "write_register", ignored),
                self.assertLogs("custom_components.nilan_modbus.boost", "WARNING"),
            ):
                await self.coordinator.async_refresh()
            self.assertTrue(self.coordinator.last_update_success, "readings must not go down with it")
            self.check(on=False, back=2, level=4, writes=[(69, 2)])
            self.assertEqual(reported(), [f"boost_not_ended_{self.entry.entry_id}"])
            await self.coordinator.async_refresh()
            self.check(on=False, back=None, level=2, writes=[(69, 2)])
            self.assertEqual(reported(), [])
        # Choosing a speed or removing the unit also clears the message.
        for clear in (
            lambda: self.coordinator.async_set_fan_level(4),
            lambda: async_remove_entry(self.hass, self.entry),
        ):
            await self.coordinator.async_set_fan_level(2)
            await self.switch.async_turn_on()
            with (
                self.later(7),
                patch.object(self.unit, "write_register", ignored),
                self.assertLogs("custom_components.nilan_modbus.boost", "WARNING"),
            ):
                await self.coordinator.async_refresh()
            self.assertEqual(len(reported()), 1)
            with self.later(7):
                await clear()
            self.assertEqual(reported(), [])

    async def test_missing_readings_and_outages_do_not_end_it(self) -> None:
        await self.switch.async_turn_on()
        self.unit.calls.clear()
        for address, odd in ((69, 9), (70, 9)):
            with patch.dict(self.unit.holding, {address: odd}):
                await self.coordinator.async_refresh()
                self.assertFalse(self.switch.available)
        with (
            patch.object(self.unit, "read_input_registers", side_effect=OSError("down")),
            self.assertLogs(self.coordinator.logger, "ERROR"),
        ):
            await self.coordinator.async_refresh()
        self.assertTrue(self.duration.available)
        self.unit.inputs[50] = 1  # An alarm doesn't end it either.
        await self.coordinator.async_refresh()
        self.check(on=True, back=2, level=4, writes=[])

    async def test_removing_the_unit_removes_what_was_saved(self) -> None:
        await self.switch.async_turn_on()
        await async_remove_entry(self.hass, self.entry)
        await self.start_home_assistant()
        self.assertIsNone(self.coordinator.boost.return_level)

    async def test_it_does_not_start_when_the_way_back_cannot_be_saved(self) -> None:
        with (
            patch(
                "homeassistant.helpers.storage.write_utf8_file_atomic",
                side_effect=WriteError("disk full"),
            ),
            self.assertLogs("homeassistant.helpers.storage", "ERROR"),
        ):
            self.assertEqual(await self.fails(self.switch.async_turn_on()), "boost_not_saved")
        self.check(on=False, back=None, level=2, writes=[])
        await self.switch.async_turn_on()
        self.check(on=True, back=2, level=4, writes=[(69, 4)])

    async def test_a_start_that_sent_nothing_leaves_a_later_choice_alone(self) -> None:
        read = self.unit.read_holding_registers

        async def lost(address, count):
            if (address, count) == (70, 1):  # Only the command itself reads it alone.
                raise OSError("link down")
            return await read(address, count)

        with patch.object(self.unit, "read_holding_registers", lost):
            self.assertEqual(await self.fails(self.switch.async_turn_on()), "command_not_sent")
        self.unit.holding[69] = 4  # On the panel.
        await self.coordinator.async_refresh()
        self.check(on=False, back=None, level=4, writes=[])

    async def test_an_interrupted_start_that_sent_nothing_keeps_the_readings(self) -> None:
        await self.coordinator.async_set_fan_level(3)  # An earlier command that did write.
        notified = []
        self.coordinator.async_add_listener(
            lambda: notified.append(self.coordinator.last_update_success)
        )

        async def hang(address, count):
            await asyncio.Event().wait()

        with (
            patch.object(self.unit, "read_input_registers", hang),
            patch("custom_components.nilan_modbus.coordinator._COMMAND_TIMEOUT", 0.05),
        ):
            self.assertEqual(await self.fails(self.switch.async_turn_on()), "command_not_sent")
        await self.hass.async_block_till_done(wait_background_tasks=True)
        self.assertEqual(notified, [])

    async def test_taps_that_overlap(self) -> None:
        await asyncio.gather(self.switch.async_turn_on(), self.switch.async_turn_on())
        self.check(on=True, back=2, level=4, writes=[(69, 4)])
        await self.switch.async_turn_off()
        self.unit.calls.clear()
        await asyncio.gather(self.switch.async_turn_on(), self.switch.async_turn_off())
        self.check(on=False, back=None, level=2, writes=[(69, 4), (69, 2)])

    async def test_a_damaged_file_does_not_stop_the_unit(self) -> None:
        path = Path(self.hass.config.path(".storage", f"{DOMAIN}.{self.entry.entry_id}"))
        good = {"hours": 3, "return_level": 2, "ends": "2126-01-01T00:00:00+00:00"}
        for change in ({"hours": 0}, {"return_level": 4}, {"ends": "soon"}, {"ends": 5}, None):
            with self.subTest(change=change):
                data = None if change is None else {**good, **change}
                path.parent.mkdir(exist_ok=True)
                path.write_text(json.dumps({"version": 1, "minor_version": 1, "key": "", "data": data}))
                if data is None:
                    await self.start_home_assistant()
                else:
                    with self.assertLogs("custom_components.nilan_modbus.boost", "ERROR"):
                        await self.start_home_assistant()
                self.assertTrue(self.coordinator.last_update_success)
                self.check(on=False, back=None, level=2, writes=[])
                self.assertEqual(self.duration.native_value, 6)
