"""Configuration model: sanitising the stored user config and turning it into typed objects."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .const import (
    CONFIG_VERSION,
    DEFAULT_ABORT_SECONDS,
    DEFAULT_DONE_PERCENT,
    DEFAULT_EMPTY_MINUTES,
    DEFAULT_GRACE_MINUTES,
    DEFAULT_LEAD_MINUTES,
    DEFAULT_MIN_DWELL_SECONDS,
    DEFAULT_QUIET_STATES,
    DEFAULT_RETRIES,
    DEFAULT_START_TIMEOUT,
    DEFAULT_STUCK_MINUTES,
    DEFAULT_WINDOW_END,
    DEFAULT_WINDOW_START,
    PLAN_MODES,
    PLAN_WINDOW,
    QUIET_ACTIONS,
    QUIET_KIND_TIME,
    QUIET_KINDS,
    QUIET_RETURN,
    SCOPE_ALL,
    SCOPES,
)

_TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
_ID_RE = re.compile(r"^[a-z0-9_\-]{1,64}$")
ALL_WEEKDAYS = (0, 1, 2, 3, 4, 5, 6)

MAX_ROBOTS = 8
MAX_QUIET_RULES = 24


class ConfigError(ValueError):
    """Raised when a submitted configuration has an invalid shape."""


# ------------------------------------------------------------------ typed model


@dataclass(frozen=True)
class RobotFloor:
    """A floor a robot serves, optionally with the name of the map it uses there."""

    floor_id: str
    map: str = ""


@dataclass(frozen=True)
class Robot:
    """A vacuum robot with its planning settings."""

    id: str
    name: str
    entity_id: str
    current_room_entity: str = ""
    map_entity: str = ""
    mode_entity: str = ""
    floors: tuple[RobotFloor, ...] = ()
    change_floors: bool = False  # the robot can reach other floors itself (stairs), so maps may be switched
    plan_mode: str = PLAN_WINDOW
    window_start: int = 9 * 60
    window_end: int = 18 * 60
    weekdays: tuple[int, ...] = ALL_WEEKDAYS
    force_from: int | None = None  # minutes of day from which presence is ignored
    empty_minutes: int = DEFAULT_EMPTY_MINUTES
    require_away: bool = False
    away_entities: tuple[str, ...] = ()
    min_dwell: int = DEFAULT_MIN_DWELL_SECONDS
    start_timeout: int = DEFAULT_START_TIMEOUT
    abort_seconds: int = DEFAULT_ABORT_SECONDS
    stuck_minutes: int = DEFAULT_STUCK_MINUTES
    retries: int = DEFAULT_RETRIES
    maintenance_entities: tuple[str, ...] = ()

    @property
    def floor_ids(self) -> tuple[str, ...]:
        return tuple(f.floor_id for f in self.floors)

    def map_for_floor(self, floor_id: str | None) -> str:
        for item in self.floors:
            if item.floor_id == floor_id:
                return item.map
        return ""


@dataclass(frozen=True)
class Room:
    """Cleaning settings of a Home Assistant area."""

    id: str
    enabled: bool = False
    robot_id: str = ""
    robot_room: str = ""  # name the robot's current-room sensor reports for this area
    interval_days: int = 1
    weekdays: tuple[int, ...] = ALL_WEEKDAYS
    mode: str = ""  # option of the robot's cleaning-mode select; empty keeps the current mode
    order: int = 0
    presence: tuple[str, ...] | None = None  # None uses the presence sensors found in the area
    empty_minutes: int | None = None
    note: str = ""
    duration_minutes: int | None = None  # fixed cleaning duration; None uses the learned one
    done_percent: int = DEFAULT_DONE_PERCENT  # share of the duration after which the room counts as cleaned


@dataclass(frozen=True)
class QuietRule:
    """A period in which robots must not run (for all rooms or selected rooms)."""

    id: str
    name: str
    enabled: bool = True
    kind: str = QUIET_KIND_TIME
    start: int = 12 * 60
    end: int = 15 * 60
    weekdays: tuple[int, ...] = ALL_WEEKDAYS
    entity_id: str = ""
    states: tuple[str, ...] = DEFAULT_QUIET_STATES
    lead_entity: str = ""  # timestamp sensor with the next expected start (e.g. next sleep)
    lead_minutes: int = DEFAULT_LEAD_MINUTES
    grace_minutes: int = DEFAULT_GRACE_MINUTES
    scope: str = SCOPE_ALL
    rooms: tuple[str, ...] = ()
    action: str = QUIET_RETURN


@dataclass(frozen=True)
class Notify:
    """Where and when to send push notifications."""

    targets: tuple[str, ...] = ()
    on_abort: bool = True
    on_done: bool = False
    on_maintenance: bool = True


@dataclass(frozen=True)
class Config:
    """The complete typed configuration."""

    enabled: bool = True
    robots: dict[str, Robot] = field(default_factory=dict)
    rooms: dict[str, Room] = field(default_factory=dict)
    quiet: tuple[QuietRule, ...] = ()
    notify: Notify = field(default_factory=Notify)


# ------------------------------------------------------------------ helpers


def parse_time(value: Any, default: str | None = None) -> int | None:
    """Return minutes of day for "HH:MM", or the default (None when the default is None)."""
    if isinstance(value, str):
        match = _TIME_RE.match(value.strip())
        if match:
            return int(match.group(1)) * 60 + int(match.group(2))
    if default is None:
        return None
    return parse_time(default)


def format_time(minutes: int | None) -> str:
    """Format minutes of day as "HH:MM" (empty for None)."""
    if minutes is None:
        return ""
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _bool(value: Any, default: bool) -> bool:
    return value if isinstance(value, bool) else default


def _int(value: Any, default: int, low: int, high: int) -> int:
    if isinstance(value, bool):
        return default
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def _str(value: Any, default: str = "", max_len: int = 200) -> str:
    if not isinstance(value, str):
        return default
    return value.strip()[:max_len]


def _entity(value: Any, domains: tuple[str, ...] | None = None) -> str:
    text = _str(value)
    if "." not in text:
        return ""
    if domains and text.split(".", 1)[0] not in domains:
        return ""
    return text


def _entities(value: Any, domains: tuple[str, ...] | None = None) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    seen: list[str] = []
    for item in value:
        entity_id = _entity(item, domains)
        if entity_id and entity_id not in seen:
            seen.append(entity_id)
    return tuple(seen)


def _weekdays(value: Any) -> tuple[int, ...]:
    if not isinstance(value, list):
        return ALL_WEEKDAYS
    days = sorted({int(d) for d in value if isinstance(d, int) and not isinstance(d, bool) and 0 <= d <= 6})
    return tuple(days)


def _strings(value: Any, max_items: int = 20) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    out: list[str] = []
    for item in value[:max_items]:
        text = _str(item, max_len=64)
        if text and text not in out:
            out.append(text)
    return tuple(out)


def _ident(value: Any, fallback: str) -> str:
    text = _str(value, max_len=64).lower()
    return text if _ID_RE.match(text) else fallback


# ------------------------------------------------------------------ normalisation


def _normalize_robot(raw: Any, index: int) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ConfigError(f"robot {index} must be an object")
    entity_id = _entity(raw.get("entity_id"), ("vacuum",))
    if not entity_id:
        raise ConfigError(f"robot {index} needs a vacuum entity")
    floors: list[dict[str, str]] = []
    for item in raw.get("floors") or []:
        if not isinstance(item, dict):
            continue
        floor_id = _str(item.get("floor_id"), max_len=64)
        if floor_id and all(f["floor_id"] != floor_id for f in floors):
            floors.append({"floor_id": floor_id, "map": _str(item.get("map"), max_len=100)})
    plan = raw.get("plan_mode")
    force_from = parse_time(raw.get("force_from"))
    return {
        "id": _ident(raw.get("id"), f"robot_{index + 1}"),
        "name": _str(raw.get("name"), entity_id, 60) or entity_id,
        "entity_id": entity_id,
        "current_room_entity": _entity(raw.get("current_room_entity"), ("sensor", "select")),
        "map_entity": _entity(raw.get("map_entity"), ("select",)),
        "mode_entity": _entity(raw.get("mode_entity"), ("select",)),
        "floors": floors,
        "change_floors": _bool(raw.get("change_floors"), False),
        "plan_mode": plan if plan in PLAN_MODES else PLAN_WINDOW,
        "window_start": format_time(parse_time(raw.get("window_start"), DEFAULT_WINDOW_START)),
        "window_end": format_time(parse_time(raw.get("window_end"), DEFAULT_WINDOW_END)),
        "weekdays": list(_weekdays(raw.get("weekdays"))),
        "force_from": format_time(force_from),
        "empty_minutes": _int(raw.get("empty_minutes"), DEFAULT_EMPTY_MINUTES, 0, 240),
        "require_away": _bool(raw.get("require_away"), False),
        "away_entities": list(_entities(raw.get("away_entities"), ("person", "device_tracker", "group", "zone"))),
        "min_dwell": _int(raw.get("min_dwell"), DEFAULT_MIN_DWELL_SECONDS, 10, 1800),
        "start_timeout": _int(raw.get("start_timeout"), DEFAULT_START_TIMEOUT, 20, 900),
        "abort_seconds": _int(raw.get("abort_seconds"), DEFAULT_ABORT_SECONDS, 0, 1800),
        "stuck_minutes": _int(raw.get("stuck_minutes"), DEFAULT_STUCK_MINUTES, 1, 240),
        "retries": _int(raw.get("retries"), DEFAULT_RETRIES, 0, 5),
        "maintenance_entities": list(_entities(raw.get("maintenance_entities"), ("sensor",))),
    }


def _normalize_room(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raw = {}
    presence = raw.get("presence")
    empty = raw.get("empty_minutes")
    duration = raw.get("duration_minutes")
    return {
        "enabled": _bool(raw.get("enabled"), False),
        "robot_id": _str(raw.get("robot_id"), max_len=64),
        "robot_room": _str(raw.get("robot_room"), max_len=100),
        "interval_days": _int(raw.get("interval_days"), 1, 1, 60),
        "weekdays": list(_weekdays(raw.get("weekdays"))),
        "mode": _str(raw.get("mode"), max_len=64),
        "order": _int(raw.get("order"), 0, -999, 999),
        "presence": None if presence is None else list(_entities(presence, ("binary_sensor", "input_boolean"))),
        "empty_minutes": None if empty in (None, "") else _int(empty, DEFAULT_EMPTY_MINUTES, 0, 240),
        "note": _str(raw.get("note"), max_len=200),
        "duration_minutes": None if duration in (None, "", 0) else _int(duration, 10, 1, 240),
        "done_percent": _int(raw.get("done_percent"), DEFAULT_DONE_PERCENT, 10, 100),
    }


def _normalize_quiet(raw: Any, index: int) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ConfigError(f"quiet rule {index} must be an object")
    kind = raw.get("kind")
    scope = raw.get("scope")
    action = raw.get("action")
    states = _strings(raw.get("states")) if isinstance(raw.get("states"), list) else DEFAULT_QUIET_STATES
    return {
        "id": _ident(raw.get("id"), f"quiet_{index + 1}"),
        "name": _str(raw.get("name"), f"Ruhezeit {index + 1}", 60) or f"Ruhezeit {index + 1}",
        "enabled": _bool(raw.get("enabled"), True),
        "kind": kind if kind in QUIET_KINDS else QUIET_KIND_TIME,
        "start": format_time(parse_time(raw.get("start"), "12:00")),
        "end": format_time(parse_time(raw.get("end"), "15:00")),
        "weekdays": list(_weekdays(raw.get("weekdays"))),
        "entity_id": _entity(raw.get("entity_id")),
        "states": list(states),
        "lead_entity": _entity(raw.get("lead_entity"), ("sensor", "input_datetime")),
        "lead_minutes": _int(raw.get("lead_minutes"), DEFAULT_LEAD_MINUTES, 0, 240),
        "grace_minutes": _int(raw.get("grace_minutes"), DEFAULT_GRACE_MINUTES, 0, 240),
        "scope": scope if scope in SCOPES else SCOPE_ALL,
        "rooms": list(_strings(raw.get("rooms"), 100)),
        "action": action if action in QUIET_ACTIONS else QUIET_RETURN,
    }


def normalize_user_config(raw: Any) -> dict[str, Any]:
    """Return a clean, complete user configuration.

    Unknown keys are dropped and missing values get defaults. Only structural problems that
    the editor should report (for example a robot without a vacuum) raise ConfigError.
    """
    if not isinstance(raw, dict):
        raw = {}
    robots_raw = raw.get("robots") or []
    if not isinstance(robots_raw, list):
        raise ConfigError("robots must be a list")
    if len(robots_raw) > MAX_ROBOTS:
        raise ConfigError(f"at most {MAX_ROBOTS} robots are supported")
    robots = [_normalize_robot(item, i) for i, item in enumerate(robots_raw)]
    ids = [r["id"] for r in robots]
    if len(set(ids)) != len(ids):
        raise ConfigError("robot ids must be unique")

    rooms_raw = raw.get("rooms") or {}
    if not isinstance(rooms_raw, dict):
        raise ConfigError("rooms must be an object")
    rooms = {str(area_id)[:64]: _normalize_room(value) for area_id, value in rooms_raw.items() if area_id}
    for room in rooms.values():
        if room["robot_id"] and room["robot_id"] not in ids:
            room["robot_id"] = ""

    quiet_raw = raw.get("quiet") or []
    if not isinstance(quiet_raw, list):
        raise ConfigError("quiet must be a list")
    if len(quiet_raw) > MAX_QUIET_RULES:
        raise ConfigError(f"at most {MAX_QUIET_RULES} quiet rules are supported")
    quiet = [_normalize_quiet(item, i) for i, item in enumerate(quiet_raw)]
    quiet_ids = [q["id"] for q in quiet]
    if len(set(quiet_ids)) != len(quiet_ids):
        raise ConfigError("quiet rule ids must be unique")

    notify_raw = raw.get("notify") if isinstance(raw.get("notify"), dict) else {}
    targets = [
        t for t in _strings(notify_raw.get("targets"))
        if re.match(r"^[a-z0-9_]+$", t.removeprefix("notify."))
    ]
    return {
        "version": CONFIG_VERSION,
        "enabled": _bool(raw.get("enabled"), True),
        "robots": robots,
        "rooms": rooms,
        "quiet": quiet,
        "notify": {
            "targets": [t.removeprefix("notify.") for t in targets],
            "on_abort": _bool(notify_raw.get("on_abort"), True),
            "on_done": _bool(notify_raw.get("on_done"), False),
            "on_maintenance": _bool(notify_raw.get("on_maintenance"), True),
        },
    }


def build_config(user: dict[str, Any]) -> Config:
    """Turn a normalised user configuration into typed objects."""
    robots: dict[str, Robot] = {}
    for raw in user.get("robots", []):
        robots[raw["id"]] = Robot(
            id=raw["id"],
            name=raw["name"],
            entity_id=raw["entity_id"],
            current_room_entity=raw["current_room_entity"],
            map_entity=raw["map_entity"],
            mode_entity=raw["mode_entity"],
            floors=tuple(RobotFloor(f["floor_id"], f["map"]) for f in raw["floors"]),
            change_floors=raw["change_floors"],
            plan_mode=raw["plan_mode"],
            window_start=parse_time(raw["window_start"], DEFAULT_WINDOW_START) or 0,
            window_end=parse_time(raw["window_end"], DEFAULT_WINDOW_END) or 0,
            weekdays=tuple(raw["weekdays"]),
            force_from=parse_time(raw["force_from"]),
            empty_minutes=raw["empty_minutes"],
            require_away=raw["require_away"],
            away_entities=tuple(raw["away_entities"]),
            min_dwell=raw["min_dwell"],
            start_timeout=raw["start_timeout"],
            abort_seconds=raw["abort_seconds"],
            stuck_minutes=raw["stuck_minutes"],
            retries=raw["retries"],
            maintenance_entities=tuple(raw["maintenance_entities"]),
        )

    rooms = {
        area_id: Room(
            id=area_id,
            enabled=raw["enabled"],
            robot_id=raw["robot_id"],
            robot_room=raw["robot_room"],
            interval_days=raw["interval_days"],
            weekdays=tuple(raw["weekdays"]),
            mode=raw["mode"],
            order=raw["order"],
            presence=None if raw["presence"] is None else tuple(raw["presence"]),
            empty_minutes=raw["empty_minutes"],
            note=raw["note"],
            duration_minutes=raw.get("duration_minutes"),
            done_percent=raw.get("done_percent", DEFAULT_DONE_PERCENT),
        )
        for area_id, raw in user.get("rooms", {}).items()
    }

    quiet = tuple(
        QuietRule(
            id=raw["id"],
            name=raw["name"],
            enabled=raw["enabled"],
            kind=raw["kind"],
            start=parse_time(raw["start"], "12:00") or 0,
            end=parse_time(raw["end"], "15:00") or 0,
            weekdays=tuple(raw["weekdays"]),
            entity_id=raw["entity_id"],
            states=tuple(raw["states"]),
            lead_entity=raw["lead_entity"],
            lead_minutes=raw["lead_minutes"],
            grace_minutes=raw["grace_minutes"],
            scope=raw["scope"],
            rooms=tuple(raw["rooms"]),
            action=raw["action"],
        )
        for raw in user.get("quiet", [])
    )

    notify_raw = user.get("notify", {})
    notify = Notify(
        targets=tuple(notify_raw.get("targets", ())),
        on_abort=notify_raw.get("on_abort", True),
        on_done=notify_raw.get("on_done", False),
        on_maintenance=notify_raw.get("on_maintenance", True),
    )
    return Config(enabled=user.get("enabled", True), robots=robots, rooms=rooms, quiet=quiet, notify=notify)


def robot_for_room(config: Config, room: Room, area_floor: str | None) -> Robot | None:
    """The robot responsible for a room: the assigned one, otherwise the only robot serving its floor.

    A robot without configured floors serves every floor.
    """
    if room.robot_id:
        return config.robots.get(room.robot_id)
    candidates = [r for r in config.robots.values() if not r.floors or (area_floor and area_floor in r.floor_ids)]
    if len(candidates) == 1:
        return candidates[0]
    return None

