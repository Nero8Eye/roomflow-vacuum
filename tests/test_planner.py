"""Tests for the configuration model and the planner."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from custom_components.roomflow_vacuum.config import ConfigError, build_config, normalize_user_config
from custom_components.roomflow_vacuum.const import (
    ROBOT_CLEANING,
    ROBOT_DONE,
    ROBOT_OFF,
    ROBOT_OUTSIDE_WINDOW,
    ROBOT_QUIET,
    ROBOT_WAITING,
    ROOM_DONE,
    ROOM_DUE,
    ROOM_NOT_DUE,
    ROOM_OCCUPIED,
    ROOM_QUIET,
    ROOM_SKIPPED,
    ROOM_UNREACHABLE,
)
from custom_components.roomflow_vacuum.planner import (
    AreaInfo,
    RobotLive,
    RoomRecord,
    Snapshot,
    manual_job,
    next_due_date,
    plan,
    rule_active,
)

NOON = datetime(2026, 11, 25, 12, 30)  # Wednesday
AFTERNOON = datetime(2026, 11, 25, 15, 0)
EVENING = datetime(2026, 11, 25, 20, 0)

AREAS = {
    "kuche": AreaInfo("Küche", "og1"),
    "gang_og1": AreaInfo("Gang OG1", "og1"),
    "badezimmerog1": AreaInfo("Badezimmer Klein", "og1"),
    "wohnzimmer": AreaInfo("Wohnzimmer", "og1"),
    "zimmer_eric": AreaInfo("Zimmer Eric", "og2"),
}


def make_config(**overrides):
    raw = {
        "robots": [
            {
                "id": "s7",
                "name": "S7",
                "entity_id": "vacuum.roborock_s7_maxv",
                "floors": [{"floor_id": "og1", "map": "Sommergasse 32"}],
                "plan_mode": "window",
                "window_start": "09:00",
                "window_end": "18:00",
                "empty_minutes": 10,
            }
        ],
        "rooms": {
            "kuche": {"enabled": True, "order": 1, "mode": "vac_and_mop"},
            "gang_og1": {"enabled": True, "order": 2, "mode": "vac_and_mop"},
            "badezimmerog1": {"enabled": True, "order": 3, "robot_room": "Badezimmer", "mode": "vac_and_mop"},
            "wohnzimmer": {"enabled": True, "order": 4, "interval_days": 2, "mode": "vacuum"},
            "zimmer_eric": {"enabled": True},
        },
        "quiet": [],
    }
    raw.update(overrides)
    return build_config(normalize_user_config(raw))


def snapshot(config, now, free=None, records=None, quiet=(), live=None):
    free_minutes = {area: 60.0 for area in AREAS}
    free_minutes.update(free or {})
    return Snapshot(
        now=now,
        config=config,
        areas=AREAS,
        records=records or {},
        free_minutes=free_minutes,
        active_quiet=tuple(quiet),
        robots={"s7": live or RobotLive(state="docked", available=True, active_floor="og1")},
    )


def test_normalize_requires_vacuum():
    with pytest.raises(ConfigError):
        normalize_user_config({"robots": [{"id": "x", "entity_id": "light.kitchen"}]})


def test_normalize_drops_unknown_robot_assignment():
    cfg = normalize_user_config(
        {"robots": [{"id": "a", "entity_id": "vacuum.a"}], "rooms": {"kuche": {"enabled": True, "robot_id": "zz"}}}
    )
    assert cfg["rooms"]["kuche"]["robot_id"] == ""


def test_window_mode_starts_one_job_with_all_free_rooms_of_one_mode():
    result = plan(snapshot(make_config(), AFTERNOON))
    job = result.robots["s7"].job
    assert job is not None
    assert job.rooms == ("kuche", "gang_og1", "badezimmerog1")
    assert job.mode == "vac_and_mop"
    assert result.rooms["zimmer_eric"].state == ROOM_UNREACHABLE


def test_window_mode_waits_while_a_room_is_occupied():
    result = plan(snapshot(make_config(), AFTERNOON, free={"kuche": None}))
    assert result.robots["s7"].job is None
    assert result.robots["s7"].state == ROBOT_WAITING
    assert result.rooms["kuche"].state == ROOM_OCCUPIED


def test_opportunistic_mode_cleans_free_rooms_only():
    config = make_config()
    config = replace(config, robots={"s7": replace(config.robots["s7"], plan_mode="opportunistic")})
    result = plan(snapshot(config, AFTERNOON, free={"kuche": None}))
    assert result.robots["s7"].job.rooms == ("gang_og1", "badezimmerog1")


def test_force_from_ignores_presence():
    config = make_config()
    config = replace(config, robots={"s7": replace(config.robots["s7"], force_from=14 * 60)})
    result = plan(snapshot(config, AFTERNOON, free={"kuche": 2.0}))
    assert "kuche" in result.robots["s7"].job.rooms


def test_room_empty_minutes_override():
    config = make_config()
    config = replace(config, rooms={**config.rooms, "kuche": replace(config.rooms["kuche"], empty_minutes=0)})
    result = plan(snapshot(config, AFTERNOON, free={"kuche": 0.0}))
    assert "kuche" in result.robots["s7"].job.rooms


def test_done_and_skipped_and_interval():
    records = {
        "kuche": RoomRecord(last_cleaned=AFTERNOON.replace(hour=10)),
        "gang_og1": RoomRecord(skip_date=AFTERNOON.date()),
        "wohnzimmer": RoomRecord(last_cleaned=AFTERNOON - timedelta(days=1)),
    }
    result = plan(snapshot(make_config(), AFTERNOON, records=records))
    assert result.rooms["kuche"].state == ROOM_DONE
    assert result.rooms["gang_og1"].state == ROOM_SKIPPED
    assert result.rooms["wohnzimmer"].state == ROOM_NOT_DUE
    assert result.rooms["badezimmerog1"].state == ROOM_DUE
    assert result.robots["s7"].job.rooms == ("badezimmerog1",)


def test_next_due_respects_interval_and_weekdays():
    config = make_config()
    room = replace(config.rooms["wohnzimmer"], weekdays=(0, 3))  # Monday, Thursday
    record = RoomRecord(last_cleaned=AFTERNOON)
    assert next_due_date(room, record, AFTERNOON.date()).isoformat() == "2026-11-30"


def test_outside_window_and_off():
    result = plan(snapshot(make_config(), EVENING))
    assert result.robots["s7"].state == ROBOT_OUTSIDE_WINDOW
    result = plan(snapshot(make_config(enabled=False), AFTERNOON))
    assert result.robots["s7"].state == ROBOT_OFF


def test_quiet_all_blocks_everything():
    config = make_config(quiet=[{"id": "nap", "name": "Mittagsschlaf", "kind": "time", "start": "12:00", "end": "15:00"}])
    rule = config.quiet[0]
    assert rule_active(rule, NOON)
    assert not rule_active(rule, AFTERNOON)
    result = plan(snapshot(config, NOON, quiet=[rule]))
    assert result.robots["s7"].state == ROBOT_QUIET
    assert result.robots["s7"].job is None
    assert result.rooms["kuche"].state == ROOM_QUIET


def test_quiet_rooms_scope_only_blocks_those_rooms():
    config = make_config(
        quiet=[{"id": "nap", "name": "Nap", "kind": "time", "start": "12:00", "end": "15:00", "scope": "rooms", "rooms": ["gang_og1"]}]
    )
    result = plan(snapshot(config, NOON, quiet=[config.quiet[0]]))
    assert result.rooms["gang_og1"].state == ROOM_QUIET
    assert result.robots["s7"].job.rooms == ("kuche", "badezimmerog1")


def test_entity_rule_with_sleep_state_and_prediction():
    config = make_config(
        quiet=[
            {
                "id": "eric",
                "name": "Eric schläft",
                "kind": "entity",
                "entity_id": "sensor.eric_schlafstatus",
                "lead_entity": "sensor.eric_naechster_schlaf",
                "lead_minutes": 30,
                "grace_minutes": 30,
            }
        ]
    )
    rule = config.quiet[0]
    assert rule_active(rule, NOON, "sleeping", None)
    assert not rule_active(rule, NOON, "awake", None)
    assert rule_active(rule, NOON, "awake", NOON + timedelta(minutes=20))
    assert not rule_active(rule, NOON, "awake", NOON + timedelta(minutes=45))
    assert not rule_active(rule, NOON, "awake", NOON - timedelta(minutes=45))


def test_overnight_time_rule_uses_start_day():
    config = make_config(
        quiet=[{"id": "night", "name": "Nacht", "kind": "time", "start": "22:00", "end": "07:00", "weekdays": [2]}]
    )
    rule = config.quiet[0]
    assert rule_active(rule, datetime(2026, 11, 25, 23, 0))  # Wednesday night
    assert rule_active(rule, datetime(2026, 11, 26, 6, 0))  # Thursday early, started Wednesday
    assert not rule_active(rule, datetime(2026, 11, 27, 6, 0))


def test_other_floor_is_unreachable_without_floor_change():
    config = make_config()
    robot = replace(
        config.robots["s7"],
        floors=(config.robots["s7"].floors[0], replace(config.robots["s7"].floors[0], floor_id="og2", map="OG2")),
    )
    config = replace(config, robots={"s7": robot})
    result = plan(snapshot(config, AFTERNOON))
    assert result.rooms["zimmer_eric"].state == ROOM_UNREACHABLE
    assert result.rooms["zimmer_eric"].reason == "other_floor"

    climber = replace(robot, change_floors=True)
    config = replace(config, robots={"s7": climber})
    result = plan(snapshot(config, AFTERNOON, records={a: RoomRecord(last_cleaned=AFTERNOON) for a in AREAS if a != "zimmer_eric"}))
    job = result.robots["s7"].job
    assert job.floor_id == "og2"
    assert job.rooms == ("zimmer_eric",)


def test_busy_robot_and_done():
    live = RobotLive(state="docked", available=True, active_floor="og1", has_job=True)
    assert plan(snapshot(make_config(), AFTERNOON, live=live)).robots["s7"].state == ROBOT_CLEANING
    records = {a: RoomRecord(last_cleaned=AFTERNOON) for a in AREAS}
    assert plan(snapshot(make_config(), AFTERNOON, records=records)).robots["s7"].state == ROBOT_DONE


def test_cooldown_waits():
    live = RobotLive(state="docked", available=True, active_floor="og1", cooldown=True)
    result = plan(snapshot(make_config(), AFTERNOON, live=live))
    assert result.robots["s7"].job is None
    assert result.robots["s7"].reason == "cooldown"


def test_manual_job_splits_by_mode():
    jobs = manual_job(make_config(), AREAS, ["kuche", "wohnzimmer", "gang_og1"])
    assert [(j.rooms, j.mode) for j in jobs] == [(("kuche", "gang_og1"), "vac_and_mop"), (("wohnzimmer",), "vacuum")]


# ------------------------------------------------------------------ cleaning durations

from custom_components.roomflow_vacuum.planner import (  # noqa: E402
    add_sample,
    done_threshold,
    expected_seconds,
    fit_before_quiet,
    learned_seconds,
    next_time_rule_start,
)


def test_samples_median_and_calibration_reset():
    record = RoomRecord()
    for seconds in (300, 420, 360, 900, 330, 310):
        record = add_sample(record, "vac_and_mop", seconds)
    assert len(record.durations["vac_and_mop"]) == 5
    value, count = learned_seconds(record, "vac_and_mop")
    assert (value, count) == (360.0, 5)
    record = add_sample(record, "vac_and_mop", 240, reset=True)
    assert learned_seconds(record, "vac_and_mop") == (240.0, 1)
    assert learned_seconds(record, "vacuum") == (None, 0)


def test_manual_duration_and_done_threshold():
    config = make_config()
    room = config.rooms["kuche"]
    record = add_sample(RoomRecord(), "vac_and_mop", 600)
    assert expected_seconds(room, record, "vac_and_mop") == 600
    assert done_threshold(room, record, "vac_and_mop", 120) == 480
    assert done_threshold(room, RoomRecord(), "vac_and_mop", 120) == 120
    manual = replace(room, duration_minutes=4, done_percent=50)
    assert expected_seconds(manual, record, "vac_and_mop") == 240
    assert done_threshold(manual, record, "vac_and_mop", 120) == 120
    tiny = replace(room, duration_minutes=1, done_percent=10)
    assert done_threshold(tiny, record, "", 120) == 30


def test_job_is_trimmed_before_upcoming_quiet():
    config = make_config(quiet=[{"id": "nap", "name": "Mittagsschlaf", "kind": "time", "start": "12:00", "end": "14:00"}])
    rule = config.quiet[0]
    now = datetime(2026, 11, 25, 11, 30)
    assert next_time_rule_start(rule, now) == datetime(2026, 11, 25, 12, 0)
    snap = replace(
        snapshot(config, now),
        durations={"kuche": 600.0, "gang_og1": 1000.0, "badezimmerog1": 300.0},
        upcoming_quiet=((rule, datetime(2026, 11, 25, 12, 0)),),
    )
    result = plan(snap)
    # Kitchen (10 min) fits; the corridor (16:40) would end after 12:00 incl. buffer; the bath (5 min) still fits after the kitchen.
    assert result.robots["s7"].job.rooms == ("kuche", "badezimmerog1")
    assert result.rooms["gang_og1"].state == ROOM_QUIET
    assert result.rooms["gang_og1"].reason == "before_quiet"
    assert result.rooms["gang_og1"].detail == "Mittagsschlaf"


def test_nothing_fits_before_quiet():
    config = make_config(quiet=[{"id": "nap", "name": "Nap", "kind": "time", "start": "12:00", "end": "14:00"}])
    now = datetime(2026, 11, 25, 11, 55)
    snap = replace(snapshot(config, now), upcoming_quiet=((config.quiet[0], datetime(2026, 11, 25, 12, 0)),))
    result = plan(snap)
    assert result.robots["s7"].job is None
    assert result.robots["s7"].state == ROBOT_QUIET
    assert result.robots["s7"].reason == "before_quiet"


def test_quiet_for_other_rooms_does_not_trim():
    config = make_config(
        quiet=[{"id": "nap", "name": "Nap", "kind": "time", "start": "12:00", "end": "14:00", "scope": "rooms", "rooms": ["wohnzimmer"]}]
    )
    now = datetime(2026, 11, 25, 11, 55)
    snap = replace(snapshot(config, now), upcoming_quiet=((config.quiet[0], datetime(2026, 11, 25, 12, 0)),))
    job, dropped = fit_before_quiet(plan(snap).robots["s7"].job, snap)
    assert job.rooms == ("kuche", "gang_og1", "badezimmerog1")
    assert dropped == {}
