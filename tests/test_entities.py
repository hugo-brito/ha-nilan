"""HA boundary tests. No network, serial hardware or third-party test fixtures."""

import asyncio
import unittest
from tempfile import TemporaryDirectory
from types import MappingProxyType
from unittest.mock import AsyncMock, call, patch

import probatio
from homeassistant.config_entries import SOURCE_USER, ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.config_validation import custom_serializer

from custom_components.nilan_modbus import config_flow, fan, number, sensor
from custom_components.nilan_modbus.const import DOMAIN
from custom_components.nilan_modbus.coordinator import NilanCoordinator
from custom_components.nilan_modbus.cts400 import CTS400


class EntityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.hass = HomeAssistant(self.enterContext(TemporaryDirectory()))
        self.entry = ConfigEntry(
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
        self.snapshot = {
            "running": True,
            "fan_level": 1,
            "fan_level_setpoint": 2,
            "season_threshold": 15.0,
            "filter_interval": 180,
        }
        self.board = AsyncMock(spec=CTS400)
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

    async def test_write_and_readback_failures_remain_unavailable_until_poll(self):
        for method, translation in (
            (self.board.set_fan_level, "write_failed"),
            (self.board.read, "readback_failed"),
        ):
            with self.subTest(translation=translation):
                old_effect = method.side_effect
                method.side_effect = OSError("test link down")
                with (
                    self.assertLogs(self.coordinator.logger, "ERROR"),
                    self.assertRaises(HomeAssistantError) as ctx,
                ):
                    await self.fan.async_set_percentage(75)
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
        async def hold_read():
            await asyncio.Event().wait()

        self.board.read.side_effect = hold_read
        with (
            patch("custom_components.nilan_modbus.coordinator._COMMAND_TIMEOUT", 0.01),
            self.assertLogs(self.coordinator.logger, "ERROR"),
            self.assertRaises(HomeAssistantError) as ctx,
        ):
            await self.fan.async_set_percentage(75)
        self.assertEqual(ctx.exception.translation_key, "readback_failed")
        self.assertFalse(self.fan.available)
        self.board.read.side_effect = self.snapshot.copy
        await self.coordinator.async_refresh()
        self.assertTrue(self.fan.available)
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
