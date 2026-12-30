"""Glue between Home Assistant and the planner: collects live facts, runs jobs and keeps the daily state."""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Any

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
    floor_registry as fr,
)
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .config import Config, Robot, Room, build_config, normalize_user_config, robot_for_room
from .const import (
    DEFAULT_RETRY_DELAY,
    END_SETTLE_SECONDS,
    MAP_SWITCH_DELAY,
    MIN_SAMPLE_SECONDS,
    PLAN_MODES,
    QUIET_CONTINUE,
    QUIET_PAUSE,
    QUIET_RETURN,
    SCOPE_ALL,
    SOURCE_CALIBRATION,
    SOURCE_EXTERNAL,
    SOURCE_MANUAL,
    SOURCE_MARKED,
    SOURCE_PLANNER,
    STATE_STORAGE_KEY,
    STORAGE_KEY,
    STORAGE_VERSION,
    VACUUM_CLEANING,
    VACUUM_DOCKED,
    VACUUM_ERROR,
    VACUUM_IDLE,
    VACUUM_PAUSED,
    VACUUM_RETURNING,
)
from .discovery import discover
from .planner import (
    AreaInfo,
    Job,
    Plan,
    RobotLive,
    RoomRecord,
    Snapshot,
    add_sample,
    done_threshold,
    expected_seconds,
    learned_seconds,
    manual_job,
    next_time_rule_start,
    plan,
    rule_active,
)

_LOGGER = logging.getLogger(__name__)

_TICK = timedelta(seconds=10)
_REBUILD_DEBOUNCE_SECONDS = 2.0
_COOLDOWN = timedelta(minutes=15)
_QUIET_LOOKAHEAD = timedelta(hours=12)
_MAX_DAILY_FAILURES = 2
_LOG_SIZE = 60

# Feature bit of vacuum.clean_area (VacuumEntityFeature.CLEAN_AREA).
_FEATURE_CLEAN_AREA = 16384

_PHASE_MAP = "map"  # waiting for the robot to load another map
_PHASE_STARTING = "starting"  # command sent, waiting for the robot to report cleaning
_PHASE_RUNNING = "running"
_PHASE_QUIET_PAUSED = "quiet_paused"  # paused because a quiet time started
_PHASE_RETRY = "retry_wait"

_MESSAGES = {
    "de": {
        "title": "Saugroboter",
        "aborted": "{robot}: Reinigung von {rooms} abgebrochen ({reason}). Neuer Versuch in einer Minute.",
        "failed": "{robot}: Reinigung von {rooms} fehlgeschlagen ({reason}). Bitte Roboter prüfen.",
        "done": "{robot}: {rooms} gereinigt.",
        "maintenance": "{robot}: Wartung fällig – {items}.",
        "no_clean_area": "{robot} unterstützt keine Raumreinigung (vacuum.clean_area).",
        "start_timeout": "Start nicht bestätigt",
        "aborted_early": "kurz nach dem Start gestoppt",
        "stuck": "steht still",
        "error": "Gerätefehler",
        "command_failed": "Befehl fehlgeschlagen",
    },
    "en": {
        "title": "Vacuum robot",
        "aborted": "{robot}: cleaning of {rooms} stopped ({reason}). Retrying in a minute.",
        "failed": "{robot}: cleaning of {rooms} failed ({reason}). Please check the robot.",
        "done": "{robot}: {rooms} cleaned.",
        "maintenance": "{robot}: maintenance due – {items}.",
        "no_clean_area": "{robot} does not support room cleaning (vacuum.clean_area).",
        "start_timeout": "start not confirmed",
        "aborted_early": "stopped right after starting",
        "stuck": "not moving",
        "error": "device error",
        "command_failed": "command failed",
    },
}


@dataclass
class JobRun:
    """A job in progress."""

    robot_id: str
    rooms: list[str]
    floor_id: str | None
    mode: str
    source: str
    created: datetime
    phase: str = _PHASE_STARTING
    phase_since: datetime | None = None
    started_at: datetime | None = None
    attempts: int = 1
    stuck_since: datetime | None = None
    ended_since: datetime | None = None
    retry_at: datetime | None = None
    interrupted: bool = False
    quiet_at_start: frozenset[str] = frozenset()
    cleaned: set[str] = field(default_factory=set)
    calibration: bool = False  # a single-room run that measures how long the room takes
    mode_key: str = ""  # cleaning mode the run was started with, used for learned durations
    room_seconds: dict[str, float] = field(default_factory=dict)  # time spent cleaning in each room
    cleaning_seconds: float = 0.0  # time the robot reported "cleaning" during this run
    last_tick: datetime | None = None

    @property
    def remaining(self) -> list[str]:
        return [r for r in self.rooms if r not in self.cleaned]


@dataclass
class DwellTracker:
    """Time a robot spends in each of its rooms during one cleaning session."""

    room: str | None = None
    last_tick: datetime | None = None
    seconds: dict[str, float] = field(default_factory=dict)


@dataclass
class RobotRuntime:
    """Non-persistent per-robot state."""

    job: JobRun | None = None
    dwell: DwellTracker = field(default_factory=DwellTracker)
    cooldown_until: datetime | None = None
    problem: str = ""
    failures_today: int = 0
    failures_date: date | None = None
    maintenance_notified: set[str] = field(default_factory=set)
    log: deque = field(default_factory=lambda: deque(maxlen=_LOG_SIZE))


class RoomFlowVacuumManager:
    """Owns configuration, daily room state and robot jobs."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self._state_store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STATE_STORAGE_KEY)
        self.user_config: dict[str, Any] = normalize_user_config({})
        self.config: Config = build_config(self.user_config)
        self.discovery: dict[str, Any] = {"floors": [], "areas": {}, "robots": [], "persons": [], "notify": [], "names": {}}
        self._areas: dict[str, AreaInfo] = {}
        self._records: dict[str, RoomRecord] = {}
        self._runtime: dict[str, RobotRuntime] = {}
        self._plan: Plan | None = None
        self._active_quiet_ids: set[str] = set()
        self._lock = asyncio.Lock()
        self._unsub_tick: CALLBACK_TYPE | None = None
        self._unsub_registry: list[CALLBACK_TYPE] = []
        self._rebuild_handle: asyncio.TimerHandle | None = None
        self._listeners: list[Callable[[], None]] = []
        self._state_listeners: list[Callable[[], None]] = []
        self._last_published: Any = None

    # -------------------------------------------------------------- lifecycle

    async def async_start(self) -> None:
        """Load stored data, discover the home and start the periodic evaluation."""
        stored = await self._store.async_load()
        try:
            self.user_config = normalize_user_config(stored)
        except ValueError as err:
            _LOGGER.warning("Stored configuration is invalid and was reset: %s", err)
            self.user_config = normalize_user_config({})
        self.config = build_config(self.user_config)
        self._load_records(await self._state_store.async_load())
        self._rebuild()

        self._unsub_tick = async_track_time_interval(self.hass, self._async_tick, _TICK)
        for event_type in (
            ar.EVENT_AREA_REGISTRY_UPDATED,
            fr.EVENT_FLOOR_REGISTRY_UPDATED,
            er.EVENT_ENTITY_REGISTRY_UPDATED,
            dr.EVENT_DEVICE_REGISTRY_UPDATED,
        ):
            self._unsub_registry.append(self.hass.bus.async_listen(event_type, self._on_registry_update))

    async def async_stop(self) -> None:
        """Stop timers and flush the daily state."""
        if self._rebuild_handle is not None:
            self._rebuild_handle.cancel()
            self._rebuild_handle = None
        if self._unsub_tick:
            self._unsub_tick()
            self._unsub_tick = None
        for unsub in self._unsub_registry:
            unsub()
        self._unsub_registry.clear()
        await self._state_store.async_save(self._records_data())

    @callback
    def add_listener(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Register a callback for configuration changes (entities are created or removed)."""
        self._listeners.append(listener)

        @callback
        def remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return remove

    @callback
    def add_state_listener(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Register a callback for status changes (entities refresh their state)."""
        self._state_listeners.append(listener)

        @callback
        def remove() -> None:
            if listener in self._state_listeners:
                self._state_listeners.remove(listener)

        return remove

    @callback
    def _notify_config_listeners(self) -> None:
        for listener in list(self._listeners):
            listener()

    @callback
    def _publish(self) -> None:
        snapshot = self.status(include_log=False)
        if snapshot != self._last_published:
            self._last_published = snapshot
            for listener in list(self._state_listeners):
                listener()

    def cached_status(self) -> dict[str, Any]:
        """The status of the last evaluation (without log), as shown by the entities."""
        if self._last_published is None:
            self._last_published = self.status(include_log=False)
        return self._last_published

    # -------------------------------------------------------------- registry and config

    @callback
    def _on_registry_update(self, _event: Event) -> None:
        if self._rebuild_handle is not None:
            self._rebuild_handle.cancel()
        self._rebuild_handle = self.hass.loop.call_later(_REBUILD_DEBOUNCE_SECONDS, self._debounced_rebuild)

    @callback
    def _debounced_rebuild(self) -> None:
        self._rebuild_handle = None
        self._rebuild()
        self._notify_config_listeners()

    @callback
    def _rebuild(self) -> None:
        self.discovery = discover(self.hass)
        self._areas = {
            area_id: AreaInfo(name=info["name"], floor_id=info["floor_id"])
            for area_id, info in self.discovery["areas"].items()
        }
        for robot_id in self.config.robots:
            self._runtime.setdefault(robot_id, RobotRuntime())
        for robot_id in [r for r in self._runtime if r not in self.config.robots]:
            self._runtime.pop(robot_id)

    def refresh_discovery(self) -> dict[str, Any]:
        """Re-read the registries for the editor."""
        self._rebuild()
        return self.discovery

    async def async_save_user_config(self, raw: dict[str, Any]) -> dict[str, Any]:
        """Validate, store and apply a configuration from the editor."""
        normalized = normalize_user_config(raw)
        self.user_config = normalized
        self.config = build_config(normalized)
        await self._store.async_save(normalized)
        self._rebuild()
        self._notify_config_listeners()
        await self.async_evaluate()
        return normalized

    @property
    def enabled(self) -> bool:
        return self.config.enabled

    async def async_set_enabled(self, enabled: bool) -> None:
        """Turn the automatic planning on or off."""
        raw = dict(self.user_config)
        raw["enabled"] = enabled
        await self.async_save_user_config(raw)

    async def async_set_plan_mode(self, robot_id: str, mode: str) -> None:
        """Switch the planning mode of one robot."""
        if mode not in PLAN_MODES:
            raise HomeAssistantError(f"Unknown planning mode: {mode}")
        raw = dict(self.user_config)
        raw["robots"] = [dict(r, plan_mode=mode) if r["id"] == robot_id else r for r in raw["robots"]]
        await self.async_save_user_config(raw)

    # -------------------------------------------------------------- daily room records

    def _load_records(self, data: Any) -> None:
        self._records = {}
        rooms = data.get("rooms", {}) if isinstance(data, dict) else {}
        for area_id, raw in rooms.items():
            if not isinstance(raw, dict):
                continue
            last = dt_util.parse_datetime(raw["last_cleaned"]) if raw.get("last_cleaned") else None
            skip = None
            if raw.get("skip_date"):
                try:
                    skip = date.fromisoformat(raw["skip_date"])
                except ValueError:
                    skip = None
            durations: dict[str, tuple[float, ...]] = {}
            for mode, samples in (raw.get("durations") or {}).items():
                if isinstance(samples, list):
                    values = tuple(float(v) for v in samples if isinstance(v, (int, float)) and v > 0)
                    if values:
                        durations[str(mode)] = values
            self._records[area_id] = RoomRecord(
                last_cleaned=dt_util.as_local(last) if last else None,
                last_source=str(raw.get("last_source", "")),
                skip_date=skip,
                durations=durations,
            )

    def _records_data(self) -> dict[str, Any]:
        return {
            "rooms": {
                area_id: {
                    "last_cleaned": rec.last_cleaned.isoformat() if rec.last_cleaned else None,
                    "last_source": rec.last_source,
                    "skip_date": rec.skip_date.isoformat() if rec.skip_date else None,
                    "durations": {mode: list(values) for mode, values in rec.durations.items()},
                }
                for area_id, rec in self._records.items()
            }
        }

    @callback
    def _save_records(self) -> None:
        self._state_store.async_delay_save(self._records_data, 5)

    @callback
    def _mark_cleaned(self, area_ids: list[str] | set[str], source: str, when: datetime | None = None) -> None:
        when = when or dt_util.now()
        for area_id in area_ids:
            old = self._records.get(area_id, RoomRecord())
            self._records[area_id] = replace(old, last_cleaned=when, last_source=source)
        self._save_records()

    async def async_set_skip(self, area_ids: list[str], skip: bool) -> None:
        """Mark rooms as "not needed today" (or undo it)."""
        today = dt_util.now().date()
        for area_id in area_ids:
            old = self._records.get(area_id, RoomRecord())
            self._records[area_id] = replace(old, skip_date=today if skip else None)
        self._save_records()
        await self.async_evaluate()

    def is_skipped(self, area_id: str) -> bool:
        record = self._records.get(area_id)
        return record is not None and record.skip_date == dt_util.now().date()

    async def async_mark_cleaned(self, area_ids: list[str]) -> None:
        """Record rooms as cleaned now, for example after cleaning by hand."""
        self._mark_cleaned(area_ids, SOURCE_MARKED)
        await self.async_evaluate()

    async def async_reset_rooms(self, area_ids: list[str]) -> None:
        """Forget the last cleaning of rooms so they become due again."""
        for area_id in area_ids:
            old = self._records.get(area_id, RoomRecord())
            self._records[area_id] = replace(old, last_cleaned=None, last_source="")
        self._save_records()
        await self.async_evaluate()

    async def async_forget_durations(self, area_ids: list[str]) -> None:
        """Delete the learned cleaning durations of rooms."""
        for area_id in area_ids:
            old = self._records.get(area_id, RoomRecord())
            self._records[area_id] = replace(old, durations={})
        self._save_records()
        await self.async_evaluate()

    # -------------------------------------------------------------- cleaning durations

    def _robot_mode(self, robot: Robot | None) -> str:
        """The cleaning mode currently selected on the robot, if it exposes one."""
        if robot is None or not robot.mode_entity:
            return ""
        state = self._state(robot.mode_entity)
        return "" if state in (None, STATE_UNAVAILABLE, STATE_UNKNOWN) else state

    def _room_robot(self, room: Room) -> Robot | None:
        area = self._areas.get(room.id)
        return robot_for_room(self.config, room, area.floor_id if area else None)

    def _room_mode(self, room: Room) -> str:
        """Mode a room is cleaned with: its own setting, otherwise the robot's current mode."""
        return room.mode or self._robot_mode(self._room_robot(room))

    def expected_room_seconds(self, area_id: str, mode: str | None = None) -> float | None:
        """Usual cleaning time of a room (manual value or learned median)."""
        room = self.config.rooms.get(area_id)
        if room is None:
            return None
        record = self._records.get(area_id, RoomRecord())
        return expected_seconds(room, record, self._room_mode(room) if mode is None else mode)

    def _done_seconds(self, robot: Robot, area_id: str, mode: str) -> float:
        room = self.config.rooms.get(area_id)
        if room is None:
            return float(robot.min_dwell)
        return done_threshold(room, self._records.get(area_id, RoomRecord()), mode, float(robot.min_dwell))

    def _learn(self, area_id: str, mode: str, seconds: float, calibration: bool) -> bool:
        if area_id not in self.config.rooms or seconds < MIN_SAMPLE_SECONDS:
            return False
        old = self._records.get(area_id, RoomRecord())
        self._records[area_id] = add_sample(old, mode, seconds, reset=calibration)
        self._save_records()
        return True

    # -------------------------------------------------------------- live facts

    def _state(self, entity_id: str) -> str | None:
        if not entity_id:
            return None
        state = self.hass.states.get(entity_id)
        return state.state if state else None

    def _robot_live(self, robot: Robot, now: datetime) -> RobotLive:
        runtime = self._runtime.setdefault(robot.id, RobotRuntime())
        state = self._state(robot.entity_id) or STATE_UNAVAILABLE
        available = state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)
        active_floor = None
        if robot.map_entity and any(f.map for f in robot.floors):
            current_map = self._state(robot.map_entity)
            for item in robot.floors:
                if item.map and item.map == current_map:
                    active_floor = item.floor_id
                    break
        return RobotLive(
            state=state,
            available=available,
            active_floor=active_floor,
            has_job=runtime.job is not None,
            problem=bool(runtime.problem),
            away_ok=self._away_ok(robot),
            cooldown=runtime.cooldown_until is not None and now < runtime.cooldown_until,
        )

    def _away_ok(self, robot: Robot) -> bool:
        if not robot.require_away:
            return True
        entities = robot.away_entities or tuple(self.discovery.get("persons", []))
        return all(self._state(e) not in ("home", "on") for e in entities)

    def presence_entities(self, room: Room) -> tuple[str, ...]:
        """Explicitly chosen sensors, otherwise the presence sensors found in the area."""
        if room.presence is not None:
            return room.presence
        return tuple(self.discovery.get("areas", {}).get(room.id, {}).get("presence", []))

    def _free_minutes(self, room: Room, now: datetime) -> float | None:
        entities = self.presence_entities(room)
        latest: datetime | None = None
        for entity_id in entities:
            state = self.hass.states.get(entity_id)
            if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                continue
            if state.state == "on":
                return None
            if latest is None or state.last_changed > latest:
                latest = state.last_changed
        if latest is None:
            return float("inf")
        return max(0.0, (now - latest).total_seconds() / 60)

    def _active_quiet(self, now: datetime) -> tuple:
        active = []
        for rule in self.config.quiet:
            lead_at = None
            if rule.lead_entity:
                raw = self._state(rule.lead_entity)
                parsed = dt_util.parse_datetime(raw) if raw else None
                lead_at = dt_util.as_local(parsed) if parsed else None
            if rule_active(rule, now, self._state(rule.entity_id), lead_at):
                active.append(rule)
        return tuple(active)

    def _upcoming_quiet(self, now: datetime, active: tuple) -> tuple:
        """Quiet times that are not active yet but start within the next hours."""
        active_ids = {rule.id for rule in active}
        upcoming = []
        for rule in self.config.quiet:
            if not rule.enabled or rule.id in active_ids:
                continue
            start = next_time_rule_start(rule, now)
            if start is None and rule.lead_entity:
                raw = self._state(rule.lead_entity)
                parsed = dt_util.parse_datetime(raw) if raw else None
                if parsed is not None:
                    candidate = dt_util.as_local(parsed) - timedelta(minutes=rule.lead_minutes)
                    if candidate > now and candidate.weekday() in rule.weekdays:
                        start = candidate
            if start is not None and start - now <= _QUIET_LOOKAHEAD:
                upcoming.append((rule, start))
        return tuple(upcoming)

    def _snapshot(self, now: datetime) -> Snapshot:
        cleaning: set[str] = set()
        for robot in self.config.robots.values():
            runtime = self._runtime.get(robot.id)
            if runtime is None or self._state(robot.entity_id) != VACUUM_CLEANING:
                continue
            current = runtime.dwell.room
            if current and current in self.config.rooms:
                cleaning.add(current)
            elif runtime.job and not robot.current_room_entity:
                cleaning.update(runtime.job.remaining)
        active = self._active_quiet(now)
        enabled = [room for room in self.config.rooms.values() if room.enabled]
        return Snapshot(
            now=now,
            config=self.config,
            areas=self._areas,
            records=self._records,
            free_minutes={room.id: self._free_minutes(room, now) for room in enabled},
            active_quiet=active,
            robots={robot.id: self._robot_live(robot, now) for robot in self.config.robots.values()},
            cleaning_rooms=frozenset(cleaning),
            durations={room.id: self.expected_room_seconds(room.id) for room in enabled},
            upcoming_quiet=self._upcoming_quiet(now, active),
        )

    # -------------------------------------------------------------- evaluation loop

    async def _async_tick(self, _now: datetime) -> None:
        await self.async_evaluate()

    async def async_evaluate(self) -> None:
        """Track robots, supervise jobs and start new ones when the planner says so."""
        async with self._lock:
            now = dt_util.now()
            for robot in self.config.robots.values():
                runtime = self._runtime.setdefault(robot.id, RobotRuntime())
                if runtime.failures_date != now.date():
                    runtime.failures_date = now.date()
                    runtime.failures_today = 0
                self._track_dwell(robot, runtime, now)
                self._check_maintenance(robot, runtime)

            snapshot = self._snapshot(now)
            self._active_quiet_ids = {rule.id for rule in snapshot.active_quiet}

            for robot in self.config.robots.values():
                runtime = self._runtime[robot.id]
                if runtime.job is not None:
                    await self._supervise(robot, runtime, now, snapshot)
                elif runtime.problem and snapshot.robots[robot.id].state == VACUUM_DOCKED:
                    if runtime.failures_today < _MAX_DAILY_FAILURES:
                        runtime.problem = ""
                        self._log(robot.id, "problem_cleared")

            snapshot = self._snapshot(now)
            self._plan = plan(snapshot)
            for robot_id, result in self._plan.robots.items():
                if result.job is not None:
                    await self._start_job(self.config.robots[robot_id], result.job, SOURCE_PLANNER, now, snapshot)
            if any(result.job for result in self._plan.robots.values()):
                self._plan = plan(self._snapshot(now))
        self._publish()

    # -------------------------------------------------------------- dwell tracking

    def _area_for_robot_room(self, robot: Robot, name: str | None) -> str | None:
        if not name:
            return None
        fallback = None
        for room in self.config.rooms.values():
            area = self._areas.get(room.id)
            if area is None:
                continue
            responsible = robot_for_room(self.config, room, area.floor_id)
            if responsible is not None and responsible.id != robot.id:
                continue
            if room.robot_room and room.robot_room == name:
                return room.id
            if not room.robot_room and area.name == name:
                fallback = room.id
        if fallback:
            return fallback
        for area_id, area in self._areas.items():
            if area.name == name and area_id not in self.config.rooms:
                return area_id
        return None

    def _track_dwell(self, robot: Robot, runtime: RobotRuntime, now: datetime) -> None:
        dwell = runtime.dwell
        state = self._state(robot.entity_id)
        if not robot.current_room_entity:
            return
        if state != VACUUM_CLEANING:
            if state in (VACUUM_DOCKED, STATE_UNAVAILABLE) and dwell.seconds:
                if runtime.job is None:
                    self._learn_external(robot, dwell)
                runtime.dwell = DwellTracker()
            else:
                dwell.last_tick = None
            return
        area_id = self._area_for_robot_room(robot, self._state(robot.current_room_entity))
        if dwell.last_tick is not None and dwell.room is not None:
            elapsed = (now - dwell.last_tick).total_seconds()
            if 0 < elapsed < 120:
                dwell.seconds[dwell.room] = dwell.seconds.get(dwell.room, 0.0) + elapsed
                job = runtime.job
                if job is not None:
                    job.room_seconds[dwell.room] = job.room_seconds.get(dwell.room, 0.0) + elapsed
                mode = job.mode_key if job is not None else self._robot_mode(robot)
                if dwell.seconds[dwell.room] >= self._done_seconds(robot, dwell.room, mode):
                    self._dwell_reached(robot, runtime, dwell.room, now)
        dwell.room = area_id
        dwell.last_tick = now

    def _learn_external(self, robot: Robot, dwell: DwellTracker) -> None:
        """Learn from a cleaning started outside this integration (app, button) once it is over."""
        mode = self._robot_mode(robot)
        for area_id, seconds in dwell.seconds.items():
            if seconds >= self._done_seconds(robot, area_id, mode):
                self._learn(area_id, mode, seconds, calibration=False)

    def _dwell_reached(self, robot: Robot, runtime: RobotRuntime, area_id: str, now: datetime) -> None:
        record = self._records.get(area_id)
        job = runtime.job
        if job is not None and area_id in job.rooms:
            if area_id in job.cleaned:
                return
            job.cleaned.add(area_id)
            self._mark_cleaned([area_id], job.source, now)
            return
        if area_id not in self.config.rooms:
            return
        if record is not None and record.last_cleaned is not None and record.last_cleaned.date() == now.date():
            if record.last_cleaned >= now - timedelta(hours=1):
                return
        self._mark_cleaned([area_id], SOURCE_EXTERNAL, now)
        self._log(robot.id, "external_room", rooms=[area_id])

    # -------------------------------------------------------------- jobs

    async def _call(self, domain: str, service: str, data: dict[str, Any] | None = None, entity_id: str = "") -> bool:
        try:
            await self.hass.services.async_call(
                domain, service, data or {}, target={"entity_id": entity_id} if entity_id else None, blocking=True
            )
        except (HomeAssistantError, ValueError) as err:
            _LOGGER.warning("Calling %s.%s for %s failed: %s", domain, service, entity_id, err)
            return False
        return True

    def _supports_clean_area(self, robot: Robot) -> bool:
        state = self.hass.states.get(robot.entity_id)
        features = int(state.attributes.get("supported_features", 0)) if state else 0
        return bool(features & _FEATURE_CLEAN_AREA)

    async def async_calibrate(self, area_id: str) -> list[str]:
        """Clean one room on its own and remember how long it took (replaces learned values)."""
        return await self.async_clean_rooms([area_id], calibration=True)

    async def async_clean_rooms(
        self, area_ids: list[str], robot_id: str | None = None, calibration: bool = False
    ) -> list[str]:
        """Start cleaning the given rooms now, ignoring presence and quiet times.

        Returns the rooms that could not be started (no robot, robot busy or unavailable).
        """
        now = dt_util.now()
        skipped: list[str] = []
        async with self._lock:
            snapshot = self._snapshot(now)
            for job in manual_job(self.config, self._areas, area_ids, robot_id):
                robot = self.config.robots[job.robot_id]
                live = snapshot.robots[robot.id]
                runtime = self._runtime.setdefault(robot.id, RobotRuntime())
                if not live.available or runtime.job is not None or live.state not in (VACUUM_DOCKED, VACUUM_IDLE, VACUUM_PAUSED):
                    skipped.extend(job.rooms)
                    continue
                runtime.problem = ""
                source = SOURCE_CALIBRATION if calibration else SOURCE_MANUAL
                await self._start_job(robot, job, source, now, snapshot, calibration=calibration)
                snapshot = self._snapshot(now)
            known = {a for job in manual_job(self.config, self._areas, area_ids, robot_id) for a in job.rooms}
            skipped.extend(a for a in area_ids if a not in known)
            self._plan = plan(self._snapshot(now))
        self._publish()
        return skipped

    async def async_clean_due(self, robot_id: str) -> list[str]:
        """Clean every due room of a robot now (presence and quiet times are ignored)."""
        if self._plan is None:
            await self.async_evaluate()
        result = self._plan.robots.get(robot_id) if self._plan else None
        rooms = list(result.due_rooms) if result else []
        if not rooms:
            return []
        return await self.async_clean_rooms(rooms, robot_id)

    async def async_acknowledge(self, robot_id: str) -> None:
        """Clear a robot's problem so that the planner may use it again today."""
        runtime = self._runtime.get(robot_id)
        if runtime is None:
            return
        runtime.problem = ""
        runtime.failures_today = 0
        self._log(robot_id, "problem_acknowledged")
        await self.async_evaluate()

    async def _start_job(
        self, robot: Robot, job: Job, source: str, now: datetime, snapshot: Snapshot, calibration: bool = False
    ) -> None:
        runtime = self._runtime.setdefault(robot.id, RobotRuntime())
        if not self._supports_clean_area(robot):
            runtime.problem = "no_clean_area"
            self._log(robot.id, "no_clean_area")
            await self._notify("no_clean_area", robot=robot.name)
            return
        run = JobRun(
            robot_id=robot.id,
            rooms=list(job.rooms),
            floor_id=job.floor_id,
            mode=job.mode,
            source=source,
            created=now,
            phase_since=now,
            quiet_at_start=frozenset(rule.id for rule in snapshot.active_quiet),
            calibration=calibration,
            mode_key=job.mode or self._robot_mode(robot),
        )
        runtime.job = run
        runtime.dwell = DwellTracker()
        target_map = robot.map_for_floor(job.floor_id)
        live = snapshot.robots.get(robot.id)
        if (
            robot.map_entity
            and target_map
            and robot.change_floors
            and live is not None
            and live.active_floor is not None
            and live.active_floor != job.floor_id
        ):
            if await self._call("select", "select_option", {"option": target_map}, robot.map_entity):
                run.phase = _PHASE_MAP
                self._log(robot.id, "map_switch", map=target_map)
                return
        await self._send_clean(robot, run, now)

    async def _send_clean(self, robot: Robot, run: JobRun, now: datetime) -> None:
        if run.mode and robot.mode_entity:
            state = self.hass.states.get(robot.mode_entity)
            options = state.attributes.get("options", []) if state else []
            if run.mode in options and state.state != run.mode:
                await self._call("select", "select_option", {"option": run.mode}, robot.mode_entity)
        rooms = run.remaining
        ok = await self._call("vacuum", "clean_area", {"cleaning_area_id": rooms}, robot.entity_id)
        run.phase = _PHASE_STARTING
        run.phase_since = now
        run.stuck_since = None
        self._log(robot.id, "job_started" if run.attempts == 1 else "job_retry", rooms=rooms, source=run.source)
        if not ok:
            await self._job_failed(robot, self._runtime[robot.id], run, now, "command_failed")

    def _quiet_hits(self, run: JobRun, snapshot: Snapshot) -> list:
        hits = []
        for rule in snapshot.active_quiet:
            if rule.id in run.quiet_at_start or rule.action == QUIET_CONTINUE:
                continue
            if rule.scope == SCOPE_ALL or any(room in rule.rooms for room in run.remaining):
                hits.append(rule)
        return hits

    async def _supervise(self, robot: Robot, runtime: RobotRuntime, now: datetime, snapshot: Snapshot) -> None:
        run = runtime.job
        if run is None:
            return
        state = snapshot.robots[robot.id].state
        since = run.phase_since or run.created

        if run.phase == _PHASE_MAP:
            if (now - since).total_seconds() >= MAP_SWITCH_DELAY:
                await self._send_clean(robot, run, now)
            return

        if run.phase == _PHASE_RETRY:
            if run.retry_at is not None and now >= run.retry_at:
                await self._send_clean(robot, run, now)
            return

        if state == VACUUM_CLEANING and run.phase in (_PHASE_RUNNING, _PHASE_STARTING):
            if run.last_tick is not None and 0 < (now - run.last_tick).total_seconds() < 120:
                run.cleaning_seconds += (now - run.last_tick).total_seconds()
            run.last_tick = now
        else:
            run.last_tick = None

        if run.phase == _PHASE_STARTING:
            if state == VACUUM_CLEANING:
                run.phase = _PHASE_RUNNING
                run.phase_since = now
                run.started_at = run.started_at or now
            elif (now - since).total_seconds() >= robot.start_timeout:
                await self._job_failed(robot, runtime, run, now, "start_timeout")
            return

        hits = self._quiet_hits(run, snapshot)

        if run.phase == _PHASE_QUIET_PAUSED:
            if state in (VACUUM_DOCKED, VACUUM_RETURNING):
                self._finish(robot, runtime, run, now, interrupted=True)
            elif not hits:
                if await self._call("vacuum", "start", {}, robot.entity_id):
                    run.phase = _PHASE_RUNNING
                    run.phase_since = now
                    self._log(robot.id, "quiet_resumed")
            return

        # Running.
        if hits and not run.interrupted:
            rule = hits[0]
            if rule.action == QUIET_PAUSE:
                if await self._call("vacuum", "pause", {}, robot.entity_id):
                    run.phase = _PHASE_QUIET_PAUSED
                    run.phase_since = now
                    self._log(robot.id, "quiet_paused", rule=rule.name)
                    return
            if rule.action in (QUIET_RETURN, QUIET_PAUSE):
                if await self._call("vacuum", "return_to_base", {}, robot.entity_id):
                    run.interrupted = True
                    self._log(robot.id, "quiet_return", rule=rule.name)
                    return

        if state == VACUUM_CLEANING:
            run.stuck_since = None
            run.ended_since = None
            return

        ran = (now - (run.started_at or now)).total_seconds()
        if state in (VACUUM_RETURNING, VACUUM_DOCKED):
            if run.interrupted:
                self._finish(robot, runtime, run, now, interrupted=True)
                return
            if run.ended_since is None:
                run.ended_since = now
                return
            if (now - run.ended_since).total_seconds() < END_SETTLE_SECONDS:
                return
            ran = (run.ended_since - (run.started_at or run.ended_since)).total_seconds()
            if ran < robot.abort_seconds:
                await self._job_failed(robot, runtime, run, now, "aborted_early")
            else:
                self._finish(robot, runtime, run, now, interrupted=False)
            return
        run.ended_since = None

        if state == VACUUM_ERROR:
            await self._job_failed(robot, runtime, run, now, "error")
            return

        if state in (VACUUM_IDLE, VACUUM_PAUSED):
            if ran < robot.abort_seconds and not run.interrupted:
                await self._job_failed(robot, runtime, run, now, "aborted_early")
                return
            if run.stuck_since is None:
                run.stuck_since = now
            elif (now - run.stuck_since) >= timedelta(minutes=robot.stuck_minutes):
                await self._job_failed(robot, runtime, run, now, "stuck")

    def _finish(self, robot: Robot, runtime: RobotRuntime, run: JobRun, now: datetime, interrupted: bool) -> None:
        if not interrupted:
            remaining = run.remaining
            if remaining:
                self._mark_cleaned(remaining, run.source, now)
            run.cleaned.update(remaining)
            self._learn_from_run(robot, run)
        elif run.calibration:
            self._log(robot.id, "calibration_failed", rooms=run.rooms)
        runtime.job = None
        runtime.cooldown_until = now + _COOLDOWN
        self._log(robot.id, "job_interrupted" if interrupted else "job_done", rooms=sorted(run.cleaned))
        if not interrupted and self.config.notify.on_done:
            self.hass.async_create_task(
                self._notify("done", robot=robot.name, rooms=self._room_names(run.rooms))
            )

    def _learn_from_run(self, robot: Robot, run: JobRun) -> None:
        """Store measured room times of a run that ended normally."""
        if robot.current_room_entity:
            measured = {area_id: run.room_seconds.get(area_id, 0.0) for area_id in run.rooms}
        elif len(run.rooms) == 1:
            measured = {run.rooms[0]: run.cleaning_seconds}
        else:
            measured = {}
        learned = [a for a, seconds in measured.items() if self._learn(a, run.mode_key, seconds, run.calibration)]
        if run.calibration:
            if learned:
                self._log(robot.id, "calibrated", rooms=learned, minutes=round(measured[learned[0]] / 60, 1))
            else:
                self._log(robot.id, "calibration_failed", rooms=run.rooms)

    async def _job_failed(self, robot: Robot, runtime: RobotRuntime, run: JobRun, now: datetime, reason: str) -> None:
        remaining = run.remaining
        if run.calibration:
            self._log(robot.id, "calibration_failed", rooms=run.rooms)
        if run.attempts <= robot.retries and remaining and reason != "command_failed" and not run.calibration:
            run.attempts += 1
            run.phase = _PHASE_RETRY
            run.phase_since = now
            run.retry_at = now + timedelta(seconds=DEFAULT_RETRY_DELAY)
            run.started_at = None
            run.ended_since = None
            self._log(robot.id, "job_aborted", reason=reason, rooms=remaining)
            if self.config.notify.on_abort:
                await self._notify("aborted", robot=robot.name, rooms=self._room_names(remaining), reason=self._text(reason))
            return
        runtime.job = None
        runtime.problem = reason
        runtime.failures_today += 1
        runtime.cooldown_until = now + _COOLDOWN
        self._log(robot.id, "job_failed", reason=reason, rooms=remaining)
        if self._state(robot.entity_id) in (VACUUM_IDLE, VACUUM_PAUSED):
            await self._call("vacuum", "return_to_base", {}, robot.entity_id)
        if self.config.notify.on_abort:
            await self._notify("failed", robot=robot.name, rooms=self._room_names(remaining), reason=self._text(reason))

    # -------------------------------------------------------------- maintenance

    def maintenance_due(self, robot: Robot) -> list[dict[str, Any]]:
        """Maintenance sensors of a robot whose remaining time has run out."""
        due = []
        for entity_id in robot.maintenance_entities:
            raw = self._state(entity_id)
            try:
                value = float(raw) if raw is not None else None
            except ValueError:
                value = None
            if value is not None and value <= 0:
                due.append({"entity_id": entity_id, "name": self._entity_name(entity_id), "value": value})
        return due

    def _check_maintenance(self, robot: Robot, runtime: RobotRuntime) -> None:
        due = self.maintenance_due(robot)
        ids = {item["entity_id"] for item in due}
        runtime.maintenance_notified &= ids
        fresh = [item for item in due if item["entity_id"] not in runtime.maintenance_notified]
        if fresh and self.config.notify.on_maintenance:
            runtime.maintenance_notified |= {item["entity_id"] for item in fresh}
            self.hass.async_create_task(
                self._notify("maintenance", robot=robot.name, items=", ".join(self._short_name(robot, i["name"]) for i in fresh))
            )
        elif fresh:
            runtime.maintenance_notified |= {item["entity_id"] for item in fresh}

    # -------------------------------------------------------------- notifications and log

    def _lang(self) -> dict[str, str]:
        language = (self.hass.config.language or "en").split("-")[0]
        return _MESSAGES.get(language, _MESSAGES["en"])

    def _text(self, key: str) -> str:
        return self._lang().get(key, key)

    async def _notify(self, key: str, **params: Any) -> None:
        texts = self._lang()
        message = texts[key].format(**params)
        _LOGGER.info("%s", message)
        for target in self.config.notify.targets:
            try:
                await self.hass.services.async_call(
                    "notify", target, {"title": texts["title"], "message": message}, blocking=False
                )
            except (HomeAssistantError, ValueError) as err:
                _LOGGER.warning("Notification via notify.%s failed: %s", target, err)

    def _entity_name(self, entity_id: str) -> str:
        state = self.hass.states.get(entity_id)
        return state.name if state else entity_id

    @staticmethod
    def _short_name(robot: Robot, name: str) -> str:
        for prefix in (robot.name + " ", robot.name):
            if name.startswith(prefix):
                return name[len(prefix):].strip() or name
        return name

    def _room_names(self, area_ids: list[str]) -> str:
        return ", ".join(self._areas[a].name if a in self._areas else a for a in area_ids)

    def _log(self, robot_id: str, code: str, **data: Any) -> None:
        runtime = self._runtime.setdefault(robot_id, RobotRuntime())
        runtime.log.appendleft({"time": dt_util.now().isoformat(timespec="seconds"), "code": code, **data})

    # -------------------------------------------------------------- status

    def _job_eta(self, robot: Robot, job: JobRun, now: datetime) -> str | None:
        """Expected end of a job from the usual durations of its open rooms."""
        total = 0.0
        for area_id in job.remaining:
            expected = self.expected_room_seconds(area_id, job.mode_key)
            if expected is None:
                return None
            total += max(0.0, expected - job.room_seconds.get(area_id, 0.0))
        return (now + timedelta(seconds=total)).isoformat(timespec="minutes")

    def status(self, include_log: bool = True) -> dict[str, Any]:
        """Live state of all rooms and robots for the panel, the card and the entities."""
        now = dt_util.now()
        result_plan = self._plan
        rooms: dict[str, Any] = {}
        for room in self.config.rooms.values():
            if not room.enabled or room.id not in self._areas:
                continue
            area = self._areas[room.id]
            info = result_plan.rooms.get(room.id) if result_plan else None
            record = self._records.get(room.id, RoomRecord())
            free = self._free_minutes(room, now)
            mode = self._room_mode(room)
            expected = expected_seconds(room, record, mode)
            learned, samples = learned_seconds(record, mode)
            progress = None
            room_robot = self._room_robot(room)
            if info is not None and info.state == "cleaning" and expected and room_robot is not None:
                seconds = self._runtime.get(room_robot.id, RobotRuntime()).dwell.seconds.get(room.id, 0.0)
                progress = min(100, round(seconds / expected * 100))
            rooms[room.id] = {
                "name": area.name,
                "floor_id": area.floor_id,
                "state": info.state if info else "due",
                "reason": info.reason if info else "",
                "robot_id": info.robot_id if info else "",
                "last_cleaned": record.last_cleaned.isoformat() if record.last_cleaned else None,
                "last_source": record.last_source,
                "next_due": info.next_due.isoformat() if info and info.next_due else None,
                "skipped": record.skip_date == now.date(),
                "note": room.note,
                "free_minutes": None if free is None else (None if free == float("inf") else round(free)),
                "has_presence": bool(self.presence_entities(room)),
                "order": room.order,
                "detail": info.detail if info else "",
                "mode": mode,
                "expected_minutes": None if expected is None else round(expected / 60, 1),
                "duration_source": "manual" if room.duration_minutes else ("learned" if learned is not None else ""),
                "learned_minutes": None if learned is None else round(learned / 60, 1),
                "samples": samples,
                "done_percent": room.done_percent,
                "progress": progress,
            }

        robots: dict[str, Any] = {}
        for robot in self.config.robots.values():
            runtime = self._runtime.setdefault(robot.id, RobotRuntime())
            info = result_plan.robots.get(robot.id) if result_plan else None
            job = runtime.job
            live = self._robot_live(robot, now)
            robots[robot.id] = {
                "name": robot.name,
                "entity_id": robot.entity_id,
                "state": info.state if info else "waiting",
                "reason": info.reason if info else "",
                "plan_mode": robot.plan_mode,
                "vacuum_state": live.state,
                "active_floor": live.active_floor,
                "due_rooms": list(info.due_rooms) if info else [],
                "waiting_rooms": list(info.waiting_rooms) if info else [],
                "job": None
                if job is None
                else {
                    "rooms": job.rooms,
                    "remaining": job.remaining,
                    "phase": job.phase,
                    "attempts": job.attempts,
                    "source": job.source,
                    "interrupted": job.interrupted,
                    "calibration": job.calibration,
                    "eta": self._job_eta(robot, job, now),
                },
                "problem": runtime.problem,
                "cooldown_until": runtime.cooldown_until.isoformat() if live.cooldown and runtime.cooldown_until else None,
                "maintenance": self.maintenance_due(robot),
            }
            if include_log:
                robots[robot.id]["log"] = list(runtime.log)

        return {
            "enabled": self.config.enabled,
            "rooms": rooms,
            "robots": robots,
            "quiet": [
                {"id": rule.id, "name": rule.name, "active": rule.id in self._active_quiet_ids}
                for rule in self.config.quiet
            ],
        }
