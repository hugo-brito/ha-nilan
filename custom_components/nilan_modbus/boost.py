"""The state of a boost: the highest speed for some hours, then back to the earlier one."""

import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)
BOOST_LEVEL = 4
MIN_HOURS, DEFAULT_HOURS, MAX_HOURS = 1, 6, 24


def _store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    return Store(hass, 1, f"{DOMAIN}.{entry_id}", atomic_writes=True)


def _issue(entry_id: str) -> str:
    return f"boost_not_ended_{entry_id}"


async def async_remove_boost(hass: HomeAssistant, entry_id: str) -> None:
    """Remove everything about the boost of a unit that is removed."""
    ir.async_delete_issue(hass, DOMAIN, _issue(entry_id))
    await _store(hass, entry_id).async_remove()


class Boost:
    """Remembers how to end a boost, also after a restart or a power cut.

    The speed to return to is saved before the speed changes. It stays until a
    reading shows another speed than the boost's. Without an end time, or after
    it, the boost is over and the unit still has to go back.
    """

    def __init__(
        self, hass: HomeAssistant, entry_id: str, on_end: Callable[[], None]
    ) -> None:
        self._hass = hass
        self._entry_id = entry_id
        self._store = _store(hass, entry_id)
        self._on_end = on_end
        self._cancel_timer: CALLBACK_TYPE | None = None
        self.hours = DEFAULT_HOURS
        self.return_level: int | None = None
        self.ends: datetime | None = None

    @property
    def active(self) -> bool:
        return self.ends is not None and dt_util.utcnow() < self.ends

    @property
    def over(self) -> bool:
        """Whether the unit still has to go back to its earlier speed."""
        return self.return_level is not None and not self.active

    async def async_load(self) -> None:
        """Never stops the integration: ventilation control matters more than a boost."""
        try:
            if (saved := await self._store.async_load()) is None:
                return
            hours, level, ends = saved["hours"], saved["return_level"], None
            if saved["ends"] is not None:
                ends = dt_util.as_utc(datetime.fromisoformat(saved["ends"]))
            if hours not in range(MIN_HOURS, MAX_HOURS + 1) or level not in (
                None,
                *range(1, BOOST_LEVEL),
            ):
                raise ValueError("Value out of range")
        except Exception:
            _LOGGER.exception("Could not read the saved boost. Check the ventilation speed")
            return
        self.hours, self.return_level = hours, level
        self.ends = ends if level is not None else None
        self._set_timer()

    async def async_set_hours(self, hours: int) -> None:
        """Only for the next boost."""
        self.hours = hours
        await self._async_save()

    async def async_prepare(self, return_level: int) -> None:
        """Save the way back. Until async_begin, a failure means going back."""
        self.return_level, self.ends = return_level, None
        try:
            await self._async_save()
            # Home Assistant only logs a failed save, for example on a full disk.
            saved = await _store(self._hass, self._entry_id).async_load()
            if saved is None or saved["return_level"] != return_level:
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="boost_not_saved"
                )
        except BaseException:
            await self.async_forget()
            raise

    async def async_begin(self) -> None:
        self.ends = dt_util.utcnow() + timedelta(hours=self.hours)
        await self._async_save()

    async def async_finish(self) -> None:
        """End it now. The unit still has to go back."""
        self.ends = None
        await self._async_save()

    async def async_forget(self) -> None:
        """The unit no longer runs at the speed of the boost."""
        self.return_level = self.ends = None
        ir.async_delete_issue(self._hass, DOMAIN, _issue(self._entry_id))
        await self._async_save()

    @callback
    def report_not_ended(self, err: Exception) -> None:
        """Tell the owner. It goes away when the boost is forgotten."""
        _LOGGER.warning(
            "Could not return to speed %s after the boost: %s", self.return_level, err
        )
        ir.async_create_issue(
            self._hass,
            DOMAIN,
            _issue(self._entry_id),
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="boost_not_ended",
            translation_placeholders={"level": str(self.return_level)},
        )

    async def _async_save(self) -> None:
        self._set_timer()
        await self._store.async_save(
            {
                "hours": self.hours,
                "return_level": self.return_level,
                "ends": self.ends.isoformat() if self.ends else None,
            }
        )

    def _set_timer(self) -> None:
        self.cancel_timer()
        if self.active:
            assert self.ends is not None
            self._cancel_timer = async_track_point_in_utc_time(
                self._hass, self._timer_ended, self.ends
            )

    @callback
    def _timer_ended(self, _now: datetime) -> None:
        self._cancel_timer = None
        self._on_end()

    @callback
    def cancel_timer(self) -> None:
        if self._cancel_timer is not None:
            self._cancel_timer()
            self._cancel_timer = None
