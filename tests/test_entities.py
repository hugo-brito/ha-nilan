"""HA boundary tests. No network, serial hardware or third-party test fixtures."""

import asyncio
import math
import unittest
from tempfile import TemporaryDirectory
from types import MappingProxyType
from unittest.mock import AsyncMock, call, patch

import probatio
from homeassistant.config_entries import SOURCE_USER, ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.config_validation import custom_serializer
from test_cts400 import MemoryUnit

from custom_components.nilan_modbus import (
    binary_sensor,
    config_flow,
    cts400,
    fan,
    number,
    sensor,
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
        self.board = AsyncMock(spec=CTS400, write_attempted=True)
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
        for method, translation in (
            (self.board.set_fan_level, "write_failed"),
            (self.board.read, "readback_failed"),
        ):
            with self.subTest(translation=translation):
                old_effect = method.side_effect
                method.side_effect = OSError("test link down")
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
        for platform in (binary_sensor, fan, number, sensor):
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
            ("running", {"running", "ventilation"}),
            ("fan_level_setpoint", {"fan_level_setpoint"}),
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
