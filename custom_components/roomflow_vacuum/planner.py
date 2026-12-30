"""Pure planning logic: which rooms are due, what blocks them and which job a robot should run next.

Nothing in here talks to Home Assistant; the manager collects the live facts into a `Snapshot`
and executes the returned decisions. That keeps the rules easy to test.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from statistics import median

from .config import Config, QuietRule, Robot, Room, robot_for_room
from .const import (
    DURATION_SAMPLES,
    MIN_DONE_SECONDS,
    PLAN_OFF,
    PLAN_OPPORTUNISTIC,
    PLAN_WINDOW,
    QUIET_FIT_BUFFER_MINUTES,
    QUIET_KIND_ENTITY,
    QUIET_KIND_TIME,
    ROBOT_BUSY,
    ROBOT_CLEANING,
    ROBOT_DONE,
    ROBOT_OFF,
    ROBOT_OUTSIDE_WINDOW,
    ROBOT_PROBLEM,
    ROBOT_QUIET,
    ROBOT_UNAVAILABLE,
    ROBOT_WAITING,
    ROOM_CLEANING,
    ROOM_DONE,
    ROOM_DUE,
    ROOM_NOT_DUE,
    ROOM_OCCUPIED,
    ROOM_QUIET,
    ROOM_SKIPPED,
    ROOM_UNREACHABLE,
    SCOPE_ALL,
    UNKNOWN_ROOM_MINUTES,
    VACUUM_DOCKED,
)


# ------------------------------------------------------------------ input / output


@dataclass(frozen=True)
class AreaInfo:
    """Name and floor of a Home Assistant area."""

    name: str
    floor_id: str | None


@dataclass(frozen=True)
class RoomRecord:
    """Persistent daily state of a room."""

    last_cleaned: datetime | None = None
    last_source: str = ""
    skip_date: date | None = None
    # Measured cleaning times in seconds per cleaning mode ("" = mode not known), newest last.
    durations: dict[str, tuple[float, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class RobotLive:
    """Live facts about a robot collected by the manager."""

    state: str = "unavailable"
    available: bool = False
    active_floor: str | None = None  # floor whose map is loaded; None when the robot has no map info
    has_job: bool = False  # a job started by this integration is in progress
    problem: bool = False  # the last job failed and could not be recovered
    away_ok: bool = True  # the "everybody away" condition holds (or is not required)
    cooldown: bool = False  # a job ended a short while ago; give people and the dock a break


@dataclass(frozen=True)
class Snapshot:
    """Everything the planner needs to decide."""

    now: datetime
    config: Config
    areas: dict[str, AreaInfo]
    records: dict[str, RoomRecord]
    free_minutes: dict[str, float | None]  # minutes an area has been empty; None while occupied
    active_quiet: tuple[QuietRule, ...]
    robots: dict[str, RobotLive]
    cleaning_rooms: frozenset[str] = frozenset()
    durations: dict[str, float | None] = field(default_factory=dict)  # expected seconds per room
    upcoming_quiet: tuple[tuple[QuietRule, datetime], ...] = ()  # rules not active yet and their start


@dataclass
class RoomStatus:
    """Result for one room."""

    state: str
    robot_id: str = ""
    reason: str = ""
    last_cleaned: datetime | None = None
    last_source: str = ""
    next_due: date | None = None
    detail: str = ""  # e.g. the name of the quiet time a room does not fit before


@dataclass(frozen=True)
class Job:
    """Rooms one robot should clean in one go."""

    robot_id: str
    rooms: tuple[str, ...]
    floor_id: str | None
    mode: str = ""


@dataclass
class RobotStatus:
    """Result for one robot."""

    state: str
    job: Job | None = None
    due_rooms: list[str] = field(default_factory=list)
    waiting_rooms: list[str] = field(default_factory=list)
    reason: str = ""


@dataclass
class Plan:
    """Complete planner output."""

    rooms: dict[str, RoomStatus]
    robots: dict[str, RobotStatus]


# ------------------------------------------------------------------ quiet times


def _minutes(now: datetime) -> int:
    return now.hour * 60 + now.minute


def time_rule_active(rule: QuietRule, now: datetime) -> bool:
    """A time window is active on its weekdays; windows past midnight belong to their start day."""
    minute = _minutes(now)
    weekday = now.weekday()
    if rule.start == rule.end:
        return weekday in rule.weekdays
    if rule.start < rule.end:
        return weekday in rule.weekdays and rule.start <= minute < rule.end
    if minute >= rule.start:
        return weekday in rule.weekdays
    if minute < rule.end:
        return (weekday - 1) % 7 in rule.weekdays
    return False


def entity_rule_active(
    rule: QuietRule, now: datetime, state: str | None, lead_at: datetime | None
) -> bool:
    """An entity rule is active while the entity is in a quiet state or a predicted start is near."""
    if now.weekday() not in rule.weekdays:
        return False
    if state is not None and state in rule.states:
        return True
    if lead_at is not None:
        start = lead_at - timedelta(minutes=rule.lead_minutes)
        end = lead_at + timedelta(minutes=rule.grace_minutes)
        return start <= now <= end
    return False


def rule_active(rule: QuietRule, now: datetime, state: str | None = None, lead_at: datetime | None = None) -> bool:
    """Evaluate a quiet rule with the entity facts the manager looked up."""
    if not rule.enabled:
        return False
    if rule.kind == QUIET_KIND_TIME:
        return time_rule_active(rule, now)
    if rule.kind == QUIET_KIND_ENTITY:
        return entity_rule_active(rule, now, state, lead_at)
    return False


def quiet_rule_for(rules: tuple[QuietRule, ...], area_id: str) -> QuietRule | None:
    """The first active rule that covers an area."""
    for rule in rules:
        if rule.scope == SCOPE_ALL or area_id in rule.rooms:
            return rule
    return None


def next_time_rule_start(rule: QuietRule, now: datetime) -> datetime | None:
    """The next start of a time rule within the coming two days, or None."""
    if not rule.enabled or rule.kind != QUIET_KIND_TIME or not rule.weekdays:
        return None
    base = now.replace(second=0, microsecond=0)
    for offset in range(3):
        day = base + timedelta(days=offset)
        start = day.replace(hour=rule.start // 60, minute=rule.start % 60)
        if start > now and start.weekday() in rule.weekdays:
            return start
    return None


# ------------------------------------------------------------------ cleaning durations


def duration_key(mode: str) -> str:
    """Storage key of a cleaning mode (the empty key collects runs with an unknown mode)."""
    return mode or ""


def add_sample(record: RoomRecord, mode: str, seconds: float, reset: bool = False) -> RoomRecord:
    """Return the record with a new measured duration; a calibration (reset) replaces older ones."""
    key = duration_key(mode)
    old = () if reset else record.durations.get(key, ())
    samples = (*old, round(float(seconds), 1))[-DURATION_SAMPLES:]
    return replace(record, durations={**record.durations, key: samples})


def learned_seconds(record: RoomRecord, mode: str) -> tuple[float | None, int]:
    """Median of the measured durations for a mode and the number of samples behind it."""
    samples = record.durations.get(duration_key(mode), ())
    if not samples:
        return None, 0
    return float(median(samples)), len(samples)


def expected_seconds(room: Room, record: RoomRecord, mode: str) -> float | None:
    """How long a room usually takes: the manual value if set, otherwise the learned median."""
    if room.duration_minutes:
        return room.duration_minutes * 60.0
    value, _count = learned_seconds(record, mode)
    return value


def done_threshold(room: Room, record: RoomRecord, mode: str, fallback: float) -> float:
    """Seconds a robot must spend in a room before it counts as cleaned."""
    expected = expected_seconds(room, record, mode)
    if expected is None:
        return fallback
    return max(MIN_DONE_SECONDS, expected * room.done_percent / 100)


# ------------------------------------------------------------------ due logic


def is_due(room: Room, record: RoomRecord, today: date) -> bool:
    """Due when today is a cleaning weekday and the interval since the last cleaning has passed."""
    if today.weekday() not in room.weekdays:
        return False
    if record.last_cleaned is None:
        return True
    return (today - record.last_cleaned.date()).days >= room.interval_days


def next_due_date(room: Room, record: RoomRecord, today: date) -> date | None:
    """The next day (today included) on which the room becomes due."""
    if not room.weekdays:
        return None
    earliest = today
    if record.last_cleaned is not None:
        earliest = max(today, record.last_cleaned.date() + timedelta(days=room.interval_days))
    if record.last_cleaned is not None and record.last_cleaned.date() == today:
        earliest = max(earliest, today + timedelta(days=1))
    for offset in range(8):
        candidate = earliest + timedelta(days=offset)
        if candidate.weekday() in room.weekdays:
            return candidate
    return None


def _room_sort_key(room: Room, areas: dict[str, AreaInfo]) -> tuple[int, str]:
    area = areas.get(room.id)
    return (room.order, area.name if area else room.id)


def in_window(robot: Robot, now: datetime) -> bool:
    """Whether the planning window of a robot is open now."""
    if now.weekday() not in robot.weekdays:
        return False
    minute = _minutes(now)
    if robot.window_start == robot.window_end:
        return True
    if robot.window_start < robot.window_end:
        return robot.window_start <= minute < robot.window_end
    return minute >= robot.window_start or minute < robot.window_end


def _forced(robot: Robot, now: datetime) -> bool:
    return robot.force_from is not None and _minutes(now) >= robot.force_from


def _floor_reachable(robot: Robot, live: RobotLive, floor_id: str | None) -> bool:
    if robot.floors and floor_id not in robot.floor_ids:
        return False
    if robot.change_floors or len(robot.floors) <= 1 or live.active_floor is None:
        return True
    return floor_id == live.active_floor


def _is_free(snapshot: Snapshot, room: Room, robot: Robot) -> bool:
    free = snapshot.free_minutes.get(room.id)
    if free is None:
        return False
    needed = room.empty_minutes if room.empty_minutes is not None else robot.empty_minutes
    return free >= needed


# ------------------------------------------------------------------ planning


def _choose_job(robot: Robot, live: RobotLive, rooms: list[Room], snapshot: Snapshot) -> Job | None:
    """Group candidate rooms by floor and cleaning mode and return the first group."""
    if not rooms:
        return None
    floor_of = {room.id: snapshot.areas[room.id].floor_id if room.id in snapshot.areas else None for room in rooms}
    floor = floor_of[rooms[0].id]
    if live.active_floor is not None and any(floor_of[r.id] == live.active_floor for r in rooms):
        floor = live.active_floor
    on_floor = [r for r in rooms if floor_of[r.id] == floor]
    mode = on_floor[0].mode
    group = tuple(r.id for r in on_floor if r.mode == mode)
    return Job(robot_id=robot.id, rooms=group, floor_id=floor, mode=mode)


def _quiet_start_for(snapshot: Snapshot, area_id: str) -> tuple[datetime, QuietRule] | None:
    """The earliest upcoming quiet time that covers an area."""
    best: tuple[datetime, QuietRule] | None = None
    for rule, start in snapshot.upcoming_quiet:
        if rule.action == "continue":
            continue
        if rule.scope == SCOPE_ALL or area_id in rule.rooms:
            if best is None or start < best[0]:
                best = (start, rule)
    return best


def fit_before_quiet(job: Job, snapshot: Snapshot) -> tuple[Job | None, dict[str, str]]:
    """Drop the rooms of a job that would still be cleaned when a quiet time starts.

    Rooms are taken in job order; a room fits when the run up to and including it ends
    (plus a small buffer) before the next quiet time that covers it. Rooms without a known
    duration count with a default. Returns the trimmed job (None if empty) and the dropped
    rooms with the name of the quiet time they collide with.
    """
    elapsed = 0.0
    kept: list[str] = []
    dropped: dict[str, str] = {}
    buffer = QUIET_FIT_BUFFER_MINUTES * 60
    for area_id in job.rooms:
        seconds = snapshot.durations.get(area_id) or UNKNOWN_ROOM_MINUTES * 60.0
        limit = _quiet_start_for(snapshot, area_id)
        end = snapshot.now + timedelta(seconds=elapsed + seconds + buffer)
        if limit is not None and end > limit[0]:
            dropped[area_id] = limit[1].name
            continue
        kept.append(area_id)
        elapsed += seconds
    if not kept:
        return None, dropped
    return replace(job, rooms=tuple(kept)), dropped


def plan(snapshot: Snapshot) -> Plan:
    """Compute the state of every enabled room and the next action of every robot."""
    config = snapshot.config
    now = snapshot.now
    today = now.date()
    room_status: dict[str, RoomStatus] = {}
    candidates: dict[str, list[Room]] = {robot_id: [] for robot_id in config.robots}
    due_by_robot: dict[str, list[str]] = {robot_id: [] for robot_id in config.robots}
    waiting_by_robot: dict[str, list[str]] = {robot_id: [] for robot_id in config.robots}
    quiet_by_robot: dict[str, list[str]] = {robot_id: [] for robot_id in config.robots}

    rooms = sorted(
        (room for room in config.rooms.values() if room.enabled and room.id in snapshot.areas),
        key=lambda r: _room_sort_key(r, snapshot.areas),
    )

    for room in rooms:
        area = snapshot.areas[room.id]
        record = snapshot.records.get(room.id, RoomRecord())
        robot = robot_for_room(config, room, area.floor_id)
        status = RoomStatus(
            state=ROOM_DUE,
            robot_id=robot.id if robot else "",
            last_cleaned=record.last_cleaned,
            last_source=record.last_source,
            next_due=next_due_date(room, record, today),
        )
        room_status[room.id] = status

        if room.id in snapshot.cleaning_rooms:
            status.state = ROOM_CLEANING
            continue
        if record.last_cleaned is not None and record.last_cleaned.date() == today:
            status.state = ROOM_DONE
            continue
        if record.skip_date == today:
            status.state = ROOM_SKIPPED
            continue
        if not is_due(room, record, today):
            status.state = ROOM_NOT_DUE
            continue
        if robot is None:
            status.state = ROOM_UNREACHABLE
            status.reason = "no_robot"
            continue
        live = snapshot.robots.get(robot.id, RobotLive())
        due_by_robot[robot.id].append(room.id)
        if not live.available:
            status.state = ROOM_UNREACHABLE
            status.reason = "robot_unavailable"
            continue
        if not _floor_reachable(robot, live, area.floor_id):
            status.state = ROOM_UNREACHABLE
            status.reason = "other_floor"
            continue
        rule = quiet_rule_for(snapshot.active_quiet, room.id)
        if rule is not None:
            status.state = ROOM_QUIET
            status.reason = rule.name
            quiet_by_robot[robot.id].append(room.id)
            continue
        if not _is_free(snapshot, room, robot) and not _forced(robot, now):
            status.state = ROOM_OCCUPIED
            waiting_by_robot[robot.id].append(room.id)
            continue
        candidates[robot.id].append(room)

    robot_status: dict[str, RobotStatus] = {}
    for robot in config.robots.values():
        live = snapshot.robots.get(robot.id, RobotLive())
        result = RobotStatus(
            state=ROBOT_WAITING,
            due_rooms=due_by_robot[robot.id],
            waiting_rooms=waiting_by_robot[robot.id],
        )
        robot_status[robot.id] = result
        ready = candidates[robot.id]

        if not live.available:
            result.state = ROBOT_UNAVAILABLE
        elif live.has_job:
            result.state = ROBOT_CLEANING
        elif live.problem:
            result.state = ROBOT_PROBLEM
        elif live.state != VACUUM_DOCKED:
            result.state = ROBOT_BUSY
        elif not config.enabled or robot.plan_mode == PLAN_OFF:
            result.state = ROBOT_OFF
        elif not in_window(robot, now):
            result.state = ROBOT_OUTSIDE_WINDOW
        elif not due_by_robot[robot.id]:
            result.state = ROBOT_DONE
        elif live.cooldown:
            result.state = ROBOT_WAITING
            result.reason = "cooldown"
        elif not live.away_ok and not _forced(robot, now):
            result.state = ROBOT_WAITING
            result.reason = "not_away"
        elif robot.plan_mode == PLAN_WINDOW:
            blocked = waiting_by_robot[robot.id]
            if quiet_by_robot[robot.id] and not ready and not blocked:
                result.state = ROBOT_QUIET
            elif blocked or not ready:
                result.state = ROBOT_WAITING
                result.reason = "occupied" if blocked else "unreachable"
            else:
                result.job = _choose_job(robot, live, ready, snapshot)
        elif robot.plan_mode == PLAN_OPPORTUNISTIC:
            if ready:
                result.job = _choose_job(robot, live, ready, snapshot)
            elif quiet_by_robot[robot.id] and not waiting_by_robot[robot.id]:
                result.state = ROBOT_QUIET
            else:
                result.state = ROBOT_WAITING
                result.reason = "occupied" if waiting_by_robot[robot.id] else "unreachable"

        if result.job is not None and snapshot.upcoming_quiet:
            result.job, dropped = fit_before_quiet(result.job, snapshot)
            for area_id, rule_name in dropped.items():
                room_status[area_id].state = ROOM_QUIET
                room_status[area_id].reason = "before_quiet"
                room_status[area_id].detail = rule_name
            if result.job is None:
                result.state = ROBOT_QUIET
                result.reason = "before_quiet"

    return Plan(rooms=room_status, robots=robot_status)


def manual_job(
    config: Config,
    areas: dict[str, AreaInfo],
    area_ids: list[str],
    robot_id: str | None = None,
) -> list[Job]:
    """Jobs for an explicit request (button or service), split per robot, floor and mode.

    Rooms keep the requested order; rooms without a responsible robot are left out.
    """
    groups: dict[tuple[str, str | None, str], list[str]] = {}
    for area_id in area_ids:
        area = areas.get(area_id)
        if area is None:
            continue
        room = config.rooms.get(area_id) or Room(id=area_id)
        robot = config.robots.get(robot_id) if robot_id else robot_for_room(config, room, area.floor_id)
        if robot is None:
            continue
        key = (robot.id, area.floor_id, room.mode)
        groups.setdefault(key, []).append(area_id)
    return [Job(robot_id=key[0], rooms=tuple(ids), floor_id=key[1], mode=key[2]) for key, ids in groups.items()]
