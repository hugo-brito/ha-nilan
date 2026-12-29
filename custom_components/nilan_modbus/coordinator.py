"""Poll and control a single CTS400 without interleaving board operations."""

import asyncio
import logging
from collections.abc import Awaitable, Callable

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from modbus_connection import ModbusError

from .boost import BOOST_LEVEL, Boost
from .const import CONF_UNIT_ID, DOMAIN, MODEL, POLL_INTERVAL
from .cts400 import CTS400, BoardError, NoFilterIntervalError

_LOGGER = logging.getLogger(__name__)
_IO_ERRORS = (BoardError, ModbusError, OSError)
# The board also protects standalone callers. HA commands must be admitted
# *before* they can wait behind a poll or another command's readback.
_MAX_OUTSTANDING_COMMANDS = 10
_COMMAND_TIMEOUT = 30.0
_SNAPSHOT_RESERVE = 5.0  # Kept free after a filter reset to publish fresh readings.
type Snapshot = dict[str, int | float | bool]
type NilanConfigEntry = ConfigEntry[NilanCoordinator]


class NilanCoordinator(DataUpdateCoordinator[Snapshot]):
    """One coherent snapshot per unit, including after a successful command."""

    def __init__(
        self, hass: HomeAssistant, entry: NilanConfigEntry, board: CTS400
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=entry.title,
            update_interval=POLL_INTERVAL,
            # Notify after every read. A poll queued behind a failed command
            # started while all was well, so HA would see no change to report.
            always_update=True,
        )
        self._board = board
        # HA serializes frames on the shared link. This lock additionally keeps
        # a *whole* multi-frame command/readback together for this controller.
        self._board_lock = asyncio.Lock()
        self._outstanding_commands = 0
        self._unloading = False
        assert entry.unique_id is not None
        self.unit_key = entry.unique_id
        self.device_info = DeviceInfo(
            identifiers={(DOMAIN, self.unit_key)},
            manufacturer="Nilan",
            model=MODEL,
            name=f"Nilan CTS400 (unit {entry.data[CONF_UNIT_ID]})",
        )
        self.boost = Boost(hass, entry.entry_id, self._read_soon)


    async def _async_update_data(self) -> Snapshot:
        async with self._board_lock:
            if self._unloading:
                raise UpdateFailed("The CTS400 entry is unloading")
            try:
                return await self._async_settle_boost(await self._board.read())
            except _IO_ERRORS as err:
                raise UpdateFailed(str(err)) from err

    async def _async_settle_boost(self, snapshot: Snapshot) -> Snapshot:
        """Compare every reading with the boost: put the speed back, or forget the boost.

        Works from what the unit reports, so a restart, a lost connection or a
        change on the unit's own panel can't make it miss the end.
        """
        boost = self.boost
        if boost.return_level is None:
            return snapshot
        if (
            boost.over
            and snapshot.get("running") is True
            and snapshot.get("fan_level_setpoint") == BOOST_LEVEL
        ):
            try:
                await self._board.replace_level(BOOST_LEVEL, boost.return_level)
            except BoardError as err:
                # The next reading tries again. The other readings still count.
                boost.report_not_ended(err)
            snapshot = await self._board.read()

        level = snapshot.get("fan_level_setpoint")
        if level is None or "running" not in snapshot:
            return snapshot  # A missing reading is not a change by someone.
        if level != BOOST_LEVEL:
            await boost.async_forget()
        elif not snapshot["running"] and boost.active:
            # Stopping ends a boost. The unit keeps the boost's speed for its next
            # start, and only then goes back: a stopped unit is left alone.
            await boost.async_finish()
        return snapshot

    async def _async_write(self, command: Callable[[], Awaitable[None]]) -> None:
        self._check_writable()
        if self._outstanding_commands >= _MAX_OUTSTANDING_COMMANDS:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="command_queue_full"
            )
        # Admission is atomic on the HA event loop: no await before increment.
        deadline = self.hass.loop.time() + _COMMAND_TIMEOUT
        self._outstanding_commands += 1
        failure_key: str | None = None
        try:
            async with asyncio.timeout_at(deadline), self._board_lock:
                # Recheck both conditions immediately before handing work to
                # the board. A queued task must not run after unload/expiry.
                self._check_writable()
                if self.hass.loop.time() >= deadline:
                    raise TimeoutError

                failure_key = "write_failed"
                # A command that starts with a read must not inherit the last one's.
                self._board.write_attempted = False
                await command()
                failure_key = "readback_failed"
                snapshot = await self._board.read()
                self.async_set_updated_data(await self._async_settle_boost(snapshot))
        except _IO_ERRORS as err:
            if failure_key is None:
                # The command timed out in our queue: no board I/O occurred
                # and the last confirmed state is still as valid as before.
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="command_expired"
                ) from err
            written = (
                err.write_attempted
                if isinstance(err, BoardError)
                else self._board.write_attempted
            )
            if failure_key == "write_failed" and not written:
                # Only reads were sent, so the last readings still stand. If the
                # link is down, the next poll reports it.
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="command_not_sent"
                ) from err
            self._distrust_readings(err)
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key=failure_key
            ) from err
        except asyncio.CancelledError:
            if failure_key == "readback_failed" or (
                failure_key is not None and self._board.write_attempted
            ):
                # Cancellation may arrive after a frame was sent. Do not retry
                # it or keep advertising the previous snapshot as confirmed.
                self._distrust_readings(UpdateFailed("CTS400 command interrupted"))
            raise
        finally:
            self._outstanding_commands -= 1

    def _distrust_readings(self, err: Exception) -> None:
        """Mark the entities unavailable and read again now, not at the next poll."""
        self.async_set_update_error(err)
        self._read_soon()

    @callback
    def _read_soon(self) -> None:
        assert self.config_entry is not None
        self.config_entry.async_create_background_task(
            self.hass, self.async_refresh(), f"{self.name} - read now"
        )

    def _check_writable(self) -> None:
        if self._unloading:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="entry_unloading"
            )
        if not self.last_update_success:
            # Also covers a command that was admitted just before an earlier
            # write failed. Wait for a fresh poll rather than writing blind.
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="unit_unavailable"
            )

    async def async_prepare_unload(self) -> None:
        """Drain in-flight I/O before HA releases this entry's shared unit."""
        self._unloading = True
        async with self._board_lock:
            await self.async_shutdown()

    async def async_shutdown(self) -> None:
        self.boost.cancel_timer()
        await super().async_shutdown()

    async def async_start_boost(self) -> None:
        async def start() -> None:
            if self.boost.active:
                return  # A second tap.
            snapshot = await self._board.read()
            level = snapshot.get("fan_level_setpoint")
            if (
                level is not None
                and level < BOOST_LEVEL
                and snapshot.get("running") is True
                and snapshot.get("alarm") is False
                and snapshot.get("deicing") is False
            ):
                await self.boost.async_prepare(int(level))
                try:
                    if await self._board.replace_level(int(level), BOOST_LEVEL):
                        await self.boost.async_begin()
                        return
                except (BoardError, asyncio.CancelledError):
                    if not self._board.write_attempted:
                        await self.boost.async_forget()
                    raise
                await self.boost.async_forget()
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="boost_not_ready"
            )

        await self._async_write(start)

    async def async_end_boost(self) -> None:
        async def end() -> None:
            # Decided here, because a start may have been ahead in the queue.
            if self.boost.active:
                await self.boost.async_finish()

        # The reading after every command puts the speed back.
        await self._async_write(end)
    async def async_set_fan_level(self, level: int) -> None:
        async def set_level() -> None:
            await self._board.set_fan_level(level)
            if level and self.boost.over:
                # Chosen after the boost, so it replaces the speed to return to.
                await self.boost.async_forget()

        await self._async_write(set_level)

    async def async_turn_on(self) -> None:
        await self._async_write(self._board.turn_on)

    async def async_step_fan(self, delta: int) -> None:
        await self._async_write(lambda: self._board.step_fan(delta))

    async def async_set_season_threshold(self, value: float) -> None:
        await self._async_write(lambda: self._board.set_season_threshold(value))

    async def async_set_filter_interval(self, value: int) -> None:
        await self._async_write(lambda: self._board.set_filter_interval(value))

    async def async_reset_filter(self) -> None:
        settle_by = self.hass.loop.time() + _COMMAND_TIMEOUT - _SNAPSHOT_RESERVE
        confirmed = False

        async def reset() -> None:
            nonlocal confirmed
            try:
                confirmed = await self._board.reset_filter(settle_by)
            except NoFilterIntervalError as err:
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="no_filter_interval"
                ) from err

        await self._async_write(reset)
        # The snapshot just published may be the first read to show the reset.
        days = self.data.get("filter_days_remaining")
        confirmed = confirmed or (
            days is not None
            and days == self.data.get("filter_interval")
            and self.data.get("filter_change") is False
        )
        if not confirmed:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="reset_not_visible"
            )
