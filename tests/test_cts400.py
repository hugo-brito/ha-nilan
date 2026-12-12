"""Hardware-free tests at the ModbusUnit boundary (no HA state or transport)."""

import asyncio
import unittest
from unittest.mock import patch

from modbus_connection import ModbusProtocolError

from custom_components.nilan_modbus import cts400
from custom_components.nilan_modbus.cts400 import CTS400, BoardError


class MemoryUnit:
    """Only the populated addresses exist. A preset write does NOT change I63."""

    def __init__(self):
        self.inputs = {
            23: 1, 24: 456, 25: 436, 26: 0,
            27: 0xFFCE, 28: 183, 29: 215, 30: 0xFFFF, 31: 478,
            49: 0, 50: 0, 51: 49, 52: 49, 53: 0,
            63: 1, 72: 1, 74: 0, 91: 0, 110: 68,
        }
        self.holding = {45: 135, 48: 0, 50: 90, 69: 2, 70: 1}
        self.calls = []

    async def read_input_registers(self, address, count):
        self.calls.append(("I", address, count))
        await asyncio.sleep(0)
        return [self.inputs[a] for a in range(address, address + count)]

    async def read_holding_registers(self, address, count):
        self.calls.append(("H", address, count))
        await asyncio.sleep(0)
        return [self.holding[a] for a in range(address, address + count)]

    async def write_register(self, address, value):
        self.calls.append(("W", address, value))
        await asyncio.sleep(0)
        self.holding[address] = value
        # A successful ModbusUnit FC06 call returns None, not the written word.

    @property
    def writes(self):
        return [(a, v) for kind, a, v in self.calls if kind == "W"]


class CTS400Tests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.unit = MemoryUnit()
        self.board = CTS400(self.unit)

    async def test_complete_read_only_snapshot_without_gap_reads(self):
        expected = {
            "outdoor_temperature": -5.0, "supply_temperature": 18.3,
            "extract_temperature": 21.5, "exhaust_temperature": -0.1, "humidity": 47.8,
            "extract_fan": 45.6, "supply_fan": 43.6, "after_heater_percent": 0.0,
            "fan_level": 1, "fan_level_setpoint": 2, "filter_days_remaining": 68,
            "alarm_status": 0, "alarm_code_1": 49, "alarm_code_2": 49, "alarm_code_3": 0,
            "season_threshold": 13.5, "filter_interval": 90, "bypass_open": True,
            "filter_change": False, "winter_mode": True, "after_heating": False,
            "deicing": False, "running": True, "alarm": False,
        }
        data = await self.board.read()
        self.assertEqual(data, expected)
        for key, value in expected.items():  # int 1 is not Boolean telemetry.
            self.assertIs(type(data[key]), type(value), key)
        self.assertEqual(self.unit.writes, [])
        for space, registers in (("I", self.unit.inputs), ("H", self.unit.holding)):
            self.assertCountEqual(
                [a for kind, start, n in self.unit.calls if kind == space
                 for a in range(start, start + n)],
                registers.keys(),
            )

    async def test_status_uses_raw_i50_not_codes_and_signed_temperatures_only(self):
        self.unit.inputs.update({
            26: 750, 27: 0x8000, 28: 0x7FFF, 49: 1, 50: 0xFFFF,
            51: 0, 52: 0, 53: 0, 63: 0, 74: 1, 91: 1, 110: 0,
        })
        self.unit.holding.update({69: 4, 70: 0})
        data = await self.board.read()
        self.assertEqual(
            (data["outdoor_temperature"], data["supply_temperature"]), (-3276.8, 3276.7)
        )
        self.assertEqual(data["alarm_status"], 65535)
        self.assertIs(data["alarm"], True)
        self.assertEqual((data["filter_change"], data["filter_days_remaining"]), (True, 0))
        self.assertEqual(
            (data["after_heating"], data["after_heater_percent"], data["deicing"]),
            (True, 75.0, True),
        )
        self.assertEqual(
            (data["running"], data["fan_level_setpoint"], data["fan_level"]), (False, 4, 0)
        )

    async def test_only_the_fitted_extra_sensor_is_read(self):
        self.unit.inputs.update({47: 825, 48: 19})
        for option, expected in ((2, {"co2": 825}), (1, {"voc": 19}), (0, {})):
            with self.subTest(option=option):
                self.unit.calls.clear()
                self.unit.holding[48] = option
                data = await self.board.read()
                self.assertEqual({k: data[k] for k in ("voc", "co2") if k in data}, expected)
                extras = [a for space, start, n in self.unit.calls if space == "I"
                          for a in range(start, start + n) if a in (47, 48)]
                self.assertEqual(extras, {0: [], 1: [48], 2: [47]}[option])
                self.assertFalse(self.unit.writes)

    async def test_probe_is_a_read_and_rejects_malformed_or_invalid_words(self):
        self.unit.holding[70] = 0  # Stopped is reachable.
        await self.board.probe()
        self.assertEqual(self.unit.calls, [("H", 70, 1)])
        for bad in (None, (1,), [], [0, 1], [True], [1.0], [-1], [65536], [2]):
            with (
                self.subTest(bad=bad),
                patch.object(self.unit, "read_holding_registers", return_value=bad),
                self.assertRaises(BoardError),
            ):
                await self.board.probe()
        self.assertFalse(self.unit.writes)

    async def test_programming_failure_is_not_reported_as_a_transport_failure(self):
        with (
            patch.object(self.unit, "read_holding_registers", side_effect=TypeError("adapter bug")),
            self.assertRaisesRegex(TypeError, "adapter bug"),
        ):
            await self.board.probe()

    async def test_failed_or_partial_poll_does_not_return_stale_data(self):
        await self.board.read()
        for reply in ([1] * 8, [1] * 8 + [False]):
            with (
                patch.object(self.unit, "read_input_registers", return_value=reply),
                self.assertRaises(BoardError),
            ):
                await self.board.read()
        with (
            patch.object(self.unit, "read_input_registers", side_effect=ModbusProtocolError()),
            self.assertRaises(BoardError),
        ):
            await self.board.read()
        for space, address, bad in (("I", 63, 5), ("H", 69, 0), ("H", 70, 2), ("H", 48, 3)):
            regs = self.unit.inputs if space == "I" else self.unit.holding
            with (
                self.subTest(space=space, address=address),
                patch.dict(regs, {address: bad}),
                self.assertRaisesRegex(BoardError, f"{space}{address}"),
            ):
                await self.board.read()
        self.assertFalse(self.unit.writes)

    async def test_start_verifies_preset_before_run_and_checks_both_afterwards(self):
        self.unit.holding.update({69: 4, 70: 0})
        self.unit.inputs[63] = 0
        await self.board.set_fan_level(2)
        self.assertEqual(self.unit.calls, [
            ("H", 70, 1), ("H", 69, 1), ("W", 69, 2), ("H", 69, 1),
            ("H", 70, 1), ("W", 70, 1), ("H", 70, 1), ("H", 69, 1),
        ])
        data = await self.board.read()
        self.assertEqual(
            (data["running"], data["fan_level_setpoint"], data["fan_level"]), (True, 2, 0)
        )

    async def test_stop_preserves_preset_and_still_verifies_if_already_stopped(self):
        for run in (1, 0):
            with self.subTest(run=run):
                self.unit.holding.update({69: 3, 70: run})
                self.unit.calls.clear()
                await self.board.set_fan_level(0)
                writes = [("W", 70, 0)] if run else []
                self.assertEqual(
                    self.unit.calls, [("H", 70, 1), ("H", 69, 1), *writes, ("H", 70, 1)]
                )
                self.assertEqual(self.unit.holding[69], 3)

    async def test_turn_on_resumes_fresh_panel_preset_not_last_poll_or_i63(self):
        self.unit.holding[70] = 0
        self.assertEqual((await self.board.read())["fan_level_setpoint"], 2)
        self.unit.holding[69] = 4
        self.unit.calls.clear()
        await self.board.turn_on()
        self.assertEqual(self.unit.calls[:2], [("H", 70, 1), ("H", 69, 1)])
        self.assertEqual(self.unit.writes, [(69, 4), (70, 1)])
        self.assertEqual(self.unit.calls[-2:], [("H", 70, 1), ("H", 69, 1)])

    async def test_relative_boundaries_and_stopped_behavior(self):
        for run, preset, delta, writes in (
            (0, 3, -1, []), (0, 3, 1, [(69, 3), (70, 1)]),
            (1, 1, -1, [(70, 0)]), (1, 4, 1, [(69, 4)]), (1, 3, -1, [(69, 2)]),
        ):
            with self.subTest(run=run, preset=preset, delta=delta):
                self.unit.calls.clear()
                self.unit.holding.update({70: run, 69: preset})
                await self.board.step_fan(delta)
                self.assertEqual(self.unit.writes, writes)

    async def test_two_raises_queued_behind_a_poll_evaluate_in_order(self):
        entered, release = asyncio.Event(), asyncio.Event()
        read = self.unit.read_input_registers

        async def hold_first_read(address, count):
            entered.set()
            await release.wait()
            return await read(address, count)

        with patch.object(self.unit, "read_input_registers", hold_first_read):
            poll = asyncio.create_task(self.board.read())
            await asyncio.wait_for(entered.wait(), 1)
            before = self.unit.calls.copy()
            raises = [asyncio.create_task(self.board.step_fan(1)) for _ in range(2)]
            try:
                await asyncio.sleep(0)
                self.assertEqual(self.unit.calls, before)
            finally:
                release.set()
            snapshot, _, _ = await asyncio.gather(poll, *raises)
        self.assertEqual(snapshot["fan_level_setpoint"], 2)
        self.assertEqual(self.unit.writes, [(69, 3), (69, 4)])

    async def test_setting_preread_fc06_and_actual_readback(self):
        # Existing settings need not have been written on the UI's step grid.
        self.unit.holding.update({45: 131, 50: 0})
        for method, address, value, raw in (
            (self.board.set_season_threshold, 45, 5.0, 50),
            (self.board.set_season_threshold, 45, 12.5, 125),
            (self.board.set_season_threshold, 45, 20, 200),
            (self.board.set_filter_interval, 50, 30, 30),
            (self.board.set_filter_interval, 50, 360, 360),
        ):
            with self.subTest(address=address, value=value):
                self.unit.calls.clear()
                await method(value)
                self.assertEqual(
                    self.unit.calls, [("H", address, 1), ("W", address, raw), ("H", address, 1)]
                )

    async def test_invalid_requests_do_not_touch_the_transport(self):
        for method, values in (
            (self.board.set_fan_level, [-1, 5, True, 2.0, "1"]),
            (self.board.step_fan, [0, 2, -2, True, 1.0, "-1"]),
            (self.board.set_season_threshold, [
                4.5, 20.5, 12.25, 13.000000000000002, True, "13", 1 << 4096,
                float("nan"), float("inf"), -float("inf"),
            ]),
            (self.board.set_filter_interval, [0, 29, 45, 361, True, 30.0, "30"]),
        ):
            for value in values:
                with (
                    self.subTest(method=method.__name__, value=value),
                    self.assertRaises(BoardError),
                ):
                    await method(value)
        self.assertEqual(self.unit.calls, [])

    async def test_invalid_prerequisites_stop_before_any_write(self):
        for address, bad, method, args in (
            (70, 2, self.board.set_fan_level, (0,)),
            (69, 0, self.board.turn_on, ()),
            (69, True, self.board.step_fan, (-1,)),
            (45, 49, self.board.set_season_threshold, (10.5,)),
            (50, 361, self.board.set_filter_interval, (30,)),
        ):
            with (
                self.subTest(address=address, bad=bad),
                patch.dict(self.unit.holding, {address: bad}),
                self.assertRaisesRegex(BoardError, "no write attempted"),
            ):
                await method(*args)
        self.assertFalse(self.unit.writes)

    async def test_completed_write_is_not_confirmation(self):
        async def acknowledged_but_unchanged(address, value):
            self.unit.calls.append(("W", address, value))

        self.unit.holding[70] = 0
        with patch.object(self.unit, "write_register", acknowledged_but_unchanged):
            for address, raw, method, value in (
                (69, 3, self.board.set_fan_level, 3),
                (45, 125, self.board.set_season_threshold, 12.5),
                (50, 30, self.board.set_filter_interval, 30),
            ):
                with self.subTest(address=address):
                    self.unit.calls.clear()
                    with self.assertRaisesRegex(BoardError, f"H{address} read-back.*indeterminate"):
                        await method(value)
                    self.assertEqual(self.unit.writes, [(address, raw)])
                    self.assertEqual(self.unit.calls[-1], ("H", address, 1))

    async def test_lost_or_malformed_write_response_never_starts_even_if_applied(self):
        write = self.unit.write_register
        for failure in (ModbusProtocolError(), TimeoutError(), True):
            async def uncertain(address, value, *, failure=failure):
                await write(address, value)
                if isinstance(failure, Exception):
                    raise failure
                return failure

            self.unit.holding.update({69: 2, 70: 0})
            self.unit.calls.clear()
            with (
                self.subTest(failure=failure),
                patch.object(self.unit, "write_register", uncertain),
            ):
                with self.assertRaisesRegex(BoardError, "indeterminate"):
                    await self.board.set_fan_level(3)
                self.assertEqual(self.unit.calls, [("H", 70, 1), ("H", 69, 1), ("W", 69, 3)])
                self.assertEqual((self.unit.holding[69], self.unit.holding[70]), (3, 0))

    async def test_only_a_fresh_valid_stopped_state_permits_start(self):
        write = self.unit.write_register
        for state in (1, 2):
            async def changed_during_preset(address, value, *, state=state):
                await write(address, value)
                if address == 69:
                    self.unit.holding[70] = state

            self.unit.holding[70] = 0
            self.unit.calls.clear()
            with (
                self.subTest(state=state),
                patch.object(self.unit, "write_register", changed_during_preset),
            ):
                if state == 1:  # Panel has already started it.
                    await self.board.set_fan_level(3)
                else:
                    with self.assertRaisesRegex(BoardError, "H70.*indeterminate"):
                        await self.board.set_fan_level(3)
                self.assertEqual(self.unit.writes, [(69, 3)])

    async def test_external_preset_change_during_start_is_not_confirmed(self):
        write = self.unit.write_register
        self.unit.holding[70] = 0

        async def panel_changes_preset(address, value):
            await write(address, value)
            if address == 70:
                self.unit.holding[69] = 1

        with (
            patch.object(self.unit, "write_register", panel_changes_preset),
            self.assertRaisesRegex(BoardError, "H69 read-back.*indeterminate"),
        ):
            await self.board.set_fan_level(4)
        self.assertEqual(self.unit.writes, [(69, 4), (70, 1)])  # No compensation.

    async def test_deadline_includes_queue_wait_and_expired_request_never_executes(self):
        entered, release = asyncio.Event(), asyncio.Event()
        read = self.unit.read_holding_registers

        async def held_read(address, count):
            words = await read(address, count)
            entered.set()
            await release.wait()
            return words

        with patch.object(self.unit, "read_holding_registers", held_read):
            holder = asyncio.create_task(self.board.probe())
            await asyncio.wait_for(entered.wait(), 1)
            try:
                with (
                    patch.object(cts400, "_TIMEOUT", 0.05),
                    self.assertRaisesRegex(BoardError, "timed out.*no write attempted"),
                ):
                    await self.board.set_filter_interval(60)
            finally:
                release.set()
                await holder
        await self.board.probe()
        self.assertEqual(self.unit.calls, [("H", 70, 1), ("H", 70, 1)])

    async def test_timeout_or_caller_cancellation_after_applied_write(self):
        write = self.unit.write_register
        for cancel in (False, True):
            entered = asyncio.Event()

            async def applied_but_pending(address, value, *, entered=entered):
                await write(address, value)
                entered.set()
                await asyncio.Event().wait()

            self.unit.calls.clear()
            self.unit.holding.update({69: 2, 70: 0})
            with (
                self.subTest(cancel=cancel),
                patch.object(self.unit, "write_register", applied_but_pending),
                patch.object(cts400, "_TIMEOUT", 30 if cancel else 0.05),
            ):
                request = asyncio.create_task(self.board.set_fan_level(4))
                await asyncio.wait_for(entered.wait(), 1)
                if cancel:
                    request.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await request
                else:
                    with self.assertRaisesRegex(BoardError, "timed out.*indeterminate"):
                        await request
                self.assertEqual(self.unit.writes, [(69, 4)])
                self.assertEqual((self.unit.holding[69], self.unit.holding[70]), (4, 0))
                await self.board.probe()  # The failed transaction released its lock.

    async def test_ten_pending_commands_including_active_and_cancelled_waiter_cleanup(self):
        entered, release = asyncio.Event(), asyncio.Event()
        write = self.unit.write_register

        async def held_write(address, value):
            entered.set()
            await release.wait()
            await write(address, value)

        with patch.object(self.unit, "write_register", held_write):
            active = asyncio.create_task(self.board.set_fan_level(3))
            await asyncio.wait_for(entered.wait(), 1)
            waiting = [asyncio.create_task(self.board.set_filter_interval(60)) for _ in range(9)]
            try:
                await asyncio.sleep(0)
                with self.assertRaisesRegex(BoardError, "queue full.*no write attempted"):
                    await asyncio.wait_for(self.board.set_fan_level(0), 1)
                cancelled = waiting.pop()
                cancelled.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await cancelled
                waiting.append(asyncio.create_task(self.board.step_fan(-1)))
            finally:
                release.set()
                await asyncio.gather(active, *waiting)
        self.assertEqual(self.unit.writes, [(69, 3), *[(50, 60)] * 8, (69, 2)])
