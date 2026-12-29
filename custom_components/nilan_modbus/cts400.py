"""CTS400 / ES1077 register I/O. Addresses are direct, not one-based offsets.

H51 filter reset self-clears, so it is confirmed through I110 and I49 instead.
The Modbus library rejects an FC06 reply that differs from the request, but a
timer that was already full cannot prove a new pulse.
"""

import asyncio
import logging
import math
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager, suppress
from typing import Literal

from modbus_connection import ModbusError, ModbusUnit

_LOGGER = logging.getLogger(__name__)
_TIMEOUT = 30.0  # One budget for waiting for the board AND completing the operation.
_RETRY_TIMEOUT = 5.0  # For all of the second read, so a dead link is still reported soon.
_RESET_WINDOW = 20.0  # The reference unit showed a reset after 0.3 to 48 s, not at once.
_RESET_INTERVAL = 1.0
_MAX_COMMANDS = 10  # Includes the active command.
_WRITE_VALUES = {
    45: range(50, 201, 5),   # Season threshold, tenths of a degree
    50: range(30, 361, 30),  # Filter interval, days (not the reset pulse)
    51: range(1, 2),         # Filter reset pulse
    69: range(1, 5),         # Stored fan preset; 0 is not a preset
    70: range(2),            # 0 stop, 1 run
}


class BoardError(Exception):
    """Request rejected, read failed, or write outcome not confirmed.

    An indeterminate write may already have taken effect. Read again rather
    than blindly retrying or attempting to undo it.
    """

    def __init__(self, message: str, *, write_attempted: bool = False) -> None:
        super().__init__(message)
        self.write_attempted = write_attempted


class NoFilterIntervalError(BoardError):
    """H50 is 0, so a filter reset has no interval to return to."""


class _ExchangeError(Exception):
    """Failure within a transaction, before classifying its write outcome."""


@contextmanager
def _device_io(action: str) -> Iterator[None]:
    """Translate transport failures at the boundary, not external cancellation."""
    try:
        yield
    except TimeoutError as exc:
        raise _ExchangeError(f"{action} timed out") from exc
    except (ModbusError, OSError) as exc:
        raise _ExchangeError(f"{action} failed") from exc


def _bounded(register: str, word: int, low: int, high: int) -> int:
    if not low <= word <= high:
        raise _ExchangeError(f"{register} outside {low}..{high}")
    return word


def _temperature(word: int) -> float:
    return (word - 65536 if word & 0x8000 else word) / 10


def _tenths(word: int) -> float:
    return word / 10


class _Exchange:
    """One serialized operation; the write-attempt marker belongs to it alone."""

    def __init__(self, unit: ModbusUnit) -> None:
        self.unit = unit
        self.write_attempted = False

    async def words(
        self, space: Literal["H", "I"], address: int, count: int = 1
    ) -> list[int]:
        read = (
            self.unit.read_holding_registers
            if space == "H"
            else self.unit.read_input_registers
        )
        with _device_io(f"Read {space}{address}"):
            words = await read(address, count)
        if (
            not isinstance(words, list)
            or len(words) != count
            or any(type(w) is not int or not 0 <= w <= 0xFFFF for w in words)
        ):
            raise _ExchangeError(f"Invalid {space}{address} response: expected {count} words")
        return words

    async def value(
        self, space: Literal["H", "I"], address: int, low: int = 0, high: int = 65535
    ) -> int:
        (word,) = await self.words(space, address)
        return _bounded(f"{space}{address}", word, low, high)

    async def write(self, address: int, value: int) -> None:
        if type(value) is not int or value not in _WRITE_VALUES.get(address, ()):
            raise _ExchangeError("Register or value outside approved write range")
        self.write_attempted = True  # A lost response does not imply a lost write.
        with _device_io(f"Write H{address}"):
            response: Awaitable[object] = self.unit.write_register(address, value)
            result = await response
        # ModbusUnit returns None on success, not a frame or an echoed value.
        if result is not None:
            raise _ExchangeError(f"Unexpected H{address} write response")

    async def expect(self, address: int, expected: int) -> None:
        if await self.value("H", address) != expected:
            raise _ExchangeError(f"H{address} read-back differs from requested value")


class CTS400:
    """One board on a caller-owned ModbusUnit; no cached or optimistic state."""

    # Whether the last command to end got as far as a write. A cancelled command
    # raises CancelledError, which cannot carry this the way BoardError does.
    write_attempted = False

    def __init__(self, unit: ModbusUnit) -> None:
        self._unit = unit
        self._lock = asyncio.Lock()
        self._commands = 0

    @asynccontextmanager
    async def _transaction(self, *, command: bool = False) -> AsyncIterator[_Exchange]:
        if command and self._commands >= _MAX_COMMANDS:
            raise BoardError("Command queue full; no write attempted")
        io = _Exchange(self._unit)
        if command:
            self._commands += 1
        try:
            async with asyncio.timeout(_TIMEOUT), self._lock:
                yield io
        except (TimeoutError, _ExchangeError) as exc:
            detail = "CTS400 operation timed out" if isinstance(exc, TimeoutError) else str(exc)
            if command:
                detail += (
                    "; write outcome indeterminate" if io.write_attempted else "; no write attempted"
                )
            raise BoardError(detail, write_attempted=io.write_attempted) from exc
        finally:
            if command:
                self._commands -= 1
                self.write_attempted = io.write_attempted

    async def probe(self) -> None:
        """Check reachability and a valid H70, not a model ID or firmware version."""
        async with self._transaction() as io:
            await io.value("H", 70, 0, 1)

    async def read(self) -> dict[str, int | float | bool]:
        """Read a fresh snapshot, once more if a reply is lost or makes no sense.

        If the second read still has one value outside its range, that value is left out.
        """
        async with self._transaction() as io:
            try:
                return await self._snapshot(io, odd_values=0)
            except _ExchangeError as exc:
                _LOGGER.debug("%s; reading the CTS400 once more", exc)
            async with asyncio.timeout(_RETRY_TIMEOUT):
                return await self._snapshot(io, odd_values=1)

    async def _snapshot(
        self, io: _Exchange, *, odd_values: int
    ) -> dict[str, int | float | bool]:
        """Read every block; never join blocks across unverified addresses."""
        bypass, extract, supply, heater, t1, t2, t3, t4, rh = await io.words("I", 23, 9)
        due, status, code1, code2, code3 = await io.words("I", 49, 5)
        preset, run = await io.words("H", 69, 2)

        ranged: tuple[
            tuple[str, str, int, int, int, Callable[[int], int | float | bool]], ...
        ] = (
            ("humidity", "I31", rh, 0, 1000, _tenths),
            ("extract_fan", "I24", extract, 0, 1000, _tenths),
            ("supply_fan", "I25", supply, 0, 1000, _tenths),
            # I26/I74 are status, including zero/off on a heaterless unit.
            ("after_heater_percent", "I26", heater, 0, 1000, _tenths),
            ("fan_level", "I63", await io.value("I", 63), 0, 4, int),
            ("fan_level_setpoint", "H69", preset, 1, 4, int),
            ("filter_days_remaining", "I110", await io.value("I", 110), 0, 360, int),
            ("season_threshold", "H45", await io.value("H", 45), 50, 200, _tenths),
            ("filter_interval", "H50", await io.value("H", 50), 0, 360, int),
            ("bypass_open", "I23", bypass, 0, 1, bool),
            ("filter_change", "I49", due, 0, 1, bool),
            ("winter_mode", "I72", await io.value("I", 72), 0, 1, bool),
            ("after_heating", "I74", await io.value("I", 74), 0, 1, bool),
            ("deicing", "I91", await io.value("I", 91), 0, 1, bool),
            ("running", "H70", run, 0, 1, bool),
        )
        data: dict[str, int | float | bool] = {}
        for key, register, word, low, high, convert in ranged:
            if low <= word <= high:
                data[key] = convert(word)
            else:
                _LOGGER.debug("%s outside %s..%s; %s left out", register, low, high, key)
        if len(ranged) - len(data) > odd_values:
            # Several odd values mean the replies are wrong, such as all zeros, which
            # would otherwise read as no alarm.
            raise _ExchangeError("CTS400 readings are outside their range")

        data |= {
            "outdoor_temperature": _temperature(t1),
            "supply_temperature": _temperature(t2),
            "extract_temperature": _temperature(t3),
            "exhaust_temperature": _temperature(t4),
        }
        if "filter_change" in data:
            # Any alarm word is valid, so only I49 can show that this reply is wrong.
            data |= {
                "alarm_status": status,
                "alarm_code_1": code1,
                "alarm_code_2": code2,
                "alarm_code_3": code3,
                "alarm": status != 0,  # Codes can be nonzero even when idle.
            }
        option = await io.value("H", 48)
        if option == 1:
            data["voc"] = await io.value("I", 48)
        elif option == 2:
            data["co2"] = await io.value("I", 47)
        return data

    async def set_fan_level(self, level: int) -> None:
        """Stop at 0, or verify a preset before starting. Never infer airflow."""
        if type(level) is not int or not 0 <= level <= 4:
            raise BoardError("Fan level must be an integer from 0 to 4; no write attempted")
        await self._fan_command(level=level)

    async def turn_on(self) -> None:
        """Resume the controller's stored preset, sampled at execution time."""
        await self._fan_command()

    async def step_fan(self, delta: int) -> None:
        """Raise or lower one level relative to H69, serialized with other commands."""
        if type(delta) is not int or delta not in (-1, 1):
            raise BoardError("Fan step must be -1 or +1; no write attempted")
        await self._fan_command(delta=delta)

    async def _fan_command(self, *, level: int | None = None, delta: int = 0) -> None:
        async with self._transaction(command=True) as io:
            run = await io.value("H", 70, 0, 1)
            preset = await io.value("H", 69, 1, 4)
            if level is None:
                # When stopped, "+" resumes the preset and "-" leaves it intact.
                if run:
                    level = min(4, preset + delta)
                else:
                    level = 0 if delta < 0 else preset
            if level == 0:
                if run:
                    await io.write(70, 0)
                await io.expect(70, 0)
                return

            await io.write(69, level)
            await io.expect(69, level)
            # The panel may have changed run/stop since the initial read.
            if await io.value("H", 70, 0, 1) == 0:
                await io.write(70, 1)
            await io.expect(70, 1)
            await io.expect(69, level)

    async def replace_level(self, current: int, level: int) -> bool:
        """Change the speed only if the unit still runs at the given one. Never starts it."""
        async with self._transaction(command=True) as io:
            if (
                await io.value("H", 70, 0, 1) == 0
                or await io.value("H", 69, 1, 4) != current
            ):
                return False
            await io.write(69, level)
            await io.expect(69, level)
            return True

    async def set_season_threshold(self, value: float) -> None:
        """Set the summer/winter threshold, not a target room temperature."""
        # Check bounds before arithmetic (also rejects infinities/NaN and huge ints).
        if type(value) not in (int, float) or not 5 <= value <= 20 or value % 0.5 != 0:
            raise BoardError(
                "Season threshold must be 5..20 °C in 0.5 °C steps; no write attempted"
            )
        await self._set_setting(45, int(value * 10), 50, 200)

    async def set_filter_interval(self, value: int) -> None:
        """Change the configured interval without pulsing the filter-reset register."""
        if type(value) is not int or value not in _WRITE_VALUES[50]:
            raise BoardError(
                "Filter interval must be 30..360 days in 30-day steps; no write attempted"
            )
        # Zero is a valid existing H50, not an approved new interval.
        await self._set_setting(50, value, 0, 360)

    async def reset_filter(self, settle_by: float = math.inf) -> bool:
        """Pulse H51 once; return whether I110 and I49 then showed the reset.

        If the timer was already full, True cannot prove that this pulse did it.
        I50 is not checked, because it can clear later. settle_by is a loop time.
        """
        async with self._transaction(command=True) as io:
            interval = await io.value("H", 50, 0, 360)
            if interval == 0:
                raise NoFilterIntervalError("H50 is 0; no write attempted")
            await io.value("I", 110, 0, 360)
            await io.value("I", 49, 0, 1)
            await io.write(51, 1)
            settle_by = min(settle_by, asyncio.get_running_loop().time() + _RESET_WINDOW)
            with suppress(TimeoutError):
                async with asyncio.timeout_at(settle_by):
                    while True:
                        # The write was acknowledged, so a lost read only costs time.
                        with suppress(_ExchangeError):
                            if (
                                await io.value("I", 110) == interval
                                and await io.value("I", 49) == 0
                            ):
                                return True
                        await asyncio.sleep(_RESET_INTERVAL)
            return False

    async def _set_setting(self, address: int, raw: int, low: int, high: int) -> None:
        async with self._transaction(command=True) as io:
            await io.value("H", address, low, high)
            await io.write(address, raw)
            await io.expect(address, raw)
