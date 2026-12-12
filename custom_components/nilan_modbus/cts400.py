"""CTS400 / ES1077 register I/O. Addresses are direct, not one-based offsets.

H51 filter reset is intentionally absent: it self-clears, ModbusUnit does not
expose the FC06 echo, and an already-reset timer cannot prove a new pulse.
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Iterator
from contextlib import asynccontextmanager, contextmanager
from typing import Literal

from modbus_connection import ModbusError, ModbusUnit

_TIMEOUT = 30.0  # One budget for waiting for the board AND completing the operation.
_MAX_COMMANDS = 10  # Includes the active command.
_WRITE_VALUES = {
    45: range(50, 201, 5),   # Season threshold, tenths of a degree
    50: range(30, 361, 30),  # Filter interval, days (not the reset pulse)
    69: range(1, 5),         # Stored fan preset; 0 is not a preset
    70: range(2),            # 0 stop, 1 run
}


class BoardError(Exception):
    """Request rejected, read failed, or write outcome not confirmed.

    An indeterminate write may already have taken effect. Read again rather
    than blindly retrying or attempting to undo it.
    """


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
            raise BoardError(detail) from exc
        finally:
            if command:
                self._commands -= 1

    async def probe(self) -> None:
        """Check reachability and a valid H70, not a model ID or firmware version."""
        async with self._transaction() as io:
            await io.value("H", 70, 0, 1)

    async def read(self) -> dict[str, int | float | bool]:
        """Read a fresh snapshot; never join blocks across unverified addresses."""
        async with self._transaction() as io:
            bypass, extract, supply, heater, t1, t2, t3, t4, rh = await io.words("I", 23, 9)
            due, status, code1, code2, code3 = await io.words("I", 49, 5)
            preset, run = await io.words("H", 69, 2)

            data: dict[str, int | float | bool] = {
                "outdoor_temperature": _temperature(t1),
                "supply_temperature": _temperature(t2),
                "extract_temperature": _temperature(t3),
                "exhaust_temperature": _temperature(t4),
                "humidity": _bounded("I31", rh, 0, 1000) / 10,
                "extract_fan": _bounded("I24", extract, 0, 1000) / 10,
                "supply_fan": _bounded("I25", supply, 0, 1000) / 10,
                # I26/I74 are status, including zero/off on a heaterless unit.
                "after_heater_percent": _bounded("I26", heater, 0, 1000) / 10,
                "fan_level": await io.value("I", 63, 0, 4),
                "fan_level_setpoint": _bounded("H69", preset, 1, 4),
                "filter_days_remaining": await io.value("I", 110, 0, 360),
                "alarm_status": status,
                "alarm_code_1": code1,
                "alarm_code_2": code2,
                "alarm_code_3": code3,
                "season_threshold": await io.value("H", 45, 50, 200) / 10,
                "filter_interval": await io.value("H", 50, 0, 360),
                "bypass_open": bool(_bounded("I23", bypass, 0, 1)),
                "filter_change": bool(_bounded("I49", due, 0, 1)),
                "winter_mode": bool(await io.value("I", 72, 0, 1)),
                "after_heating": bool(await io.value("I", 74, 0, 1)),
                "deicing": bool(await io.value("I", 91, 0, 1)),
                "running": bool(_bounded("H70", run, 0, 1)),
                "alarm": status != 0,  # Codes can be nonzero even when idle.
            }
            option = await io.value("H", 48, 0, 2)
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

    async def _set_setting(self, address: int, raw: int, low: int, high: int) -> None:
        async with self._transaction(command=True) as io:
            await io.value("H", address, low, high)
            await io.write(address, raw)
            await io.expect(address, raw)
