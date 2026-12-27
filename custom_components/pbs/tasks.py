"""Tracks the tasks that this integration starts.

PBS returns a UPID and does the work in the background. The tracker polls the task
until it is completed. Then it sends an event and updates the last-action entities.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from .api import PbsClient, PbsError
from .const import EVENT_TASK_FINISHED, LOGGER, TASK_POLL_INTERVAL


class PbsTaskTracker:
    def __init__(self, hass: HomeAssistant, client: PbsClient, title: str) -> None:
        self.hass = hass
        self.client = client
        self.title = title
        self.last: dict[str, Any] | None = None
        self._watching: dict[str, dict[str, Any]] = {}
        self._unsub: CALLBACK_TYPE | None = None
        self._listeners: list[Callable[[], None]] = []

    @property
    def running(self) -> bool:
        return bool(self._watching)

    @callback
    def async_add_listener(self, update: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(update)

        def _remove() -> None:
            self._listeners.remove(update)

        return _remove

    @callback
    def _notify(self) -> None:
        for update in list(self._listeners):
            update()

    @callback
    def async_track(self, upid: str, action: str, target: str, store: str) -> None:
        started = dt_util.utcnow()
        self._watching[upid] = {
            "upid": upid,
            "action": action,
            "target": target,
            "store": store,
            "started": started,
        }
        self.last = {**self._watching[upid], "state": "running", "finished": None}
        LOGGER.debug("Tracking %s task %s on %s", action, upid, target)

        if self._unsub is None:
            self._unsub = async_track_time_interval(
                self.hass, self._async_poll, TASK_POLL_INTERVAL
            )
        self._notify()

    @callback
    def async_record(self, action: str, target: str, store: str, state: str) -> None:
        """Record an action that has no UPID, for example prune."""
        now = dt_util.utcnow()
        self.last = {
            "upid": None,
            "action": action,
            "target": target,
            "store": store,
            "started": now,
            "finished": now,
            "state": state,
        }
        self._notify()

    async def _async_poll(self, _now: datetime) -> None:
        for upid, context in list(self._watching.items()):
            try:
                task = await self.client.get_task_status(upid)
            except PbsError as err:
                # A failed poll does not show that the task is completed.
                LOGGER.debug("Could not read task %s: %s", upid, err)
                continue

            if task.is_running:
                continue

            del self._watching[upid]
            outcome = task.outcome
            state = None if outcome is None else ("error" if task.is_failed else "ok")
            self.last = {
                **context,
                # The start time from PBS is more accurate than the time of the button
                # push.
                "started": task.start_time or context["started"],
                "state": state,
                "finished": task.end_time or dt_util.utcnow(),
                "status": outcome,
            }
            LOGGER.debug("Task %s finished: %s", upid, outcome)

            self.hass.bus.async_fire(
                EVENT_TASK_FINISHED,
                {
                    "server": self.title,
                    "upid": upid,
                    "action": context["action"],
                    "target": context["target"],
                    "datastore": context["store"],
                    "state": state,
                    "status": outcome,
                },
            )

        if not self._watching and self._unsub is not None:
            self._unsub()
            self._unsub = None
        self._notify()

    @callback
    def async_shutdown(self) -> None:
        if self._unsub is not None:
            self._unsub()
            self._unsub = None
        self._watching.clear()
        self._listeners.clear()
