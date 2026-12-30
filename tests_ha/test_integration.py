"""End-to-end tests: setup, entities, jobs, abort detection, quiet time and external cleanings."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar, floor_registry as fr
from homeassistant.util import dt as dt_util

DOMAIN = "roomflow_vacuum"
VACUUM = "vacuum.roborock_s7_maxv"
ROOM_SENSOR = "sensor.roborock_s7_maxv_aktueller_raum"
FEATURES = 30524 | 16384


@pytest.fixture
async def setup(hass: HomeAssistant):
    hass.config.components.update({"http", "frontend", "panel_custom"})
    hass.http = MagicMock(async_register_static_paths=AsyncMock())
    floors = fr.async_get(hass)
    areas = ar.async_get(hass)
    og1 = floors.async_create("OG1", level=1)
    for name in ("Küche", "Gang OG1", "Badezimmer Klein"):
        areas.async_create(name, floor_id=og1.floor_id)
    hass.states.async_set(VACUUM, "docked", {"supported_features": FEATURES})
    hass.states.async_set(ROOM_SENSOR, "Küche", {"options": ["Küche", "Gang OG1", "Badezimmer"]})
    hass.states.async_set("binary_sensor.kueche_presence", "off", {"device_class": "occupancy"})
    clean = async_mock_service(hass, "vacuum", "clean_area")
    back = async_mock_service(hass, "vacuum", "return_to_base")
    async_mock_service(hass, "notify", "mobile_app_test")

    entry = MockConfigEntry(domain=DOMAIN, title="RoomFlow Vacuum", unique_id=DOMAIN)
    entry.add_to_hass(hass)
    with patch("homeassistant.components.panel_custom.async_register_panel", AsyncMock()), patch(
        "homeassistant.components.frontend.add_extra_js_url"
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    manager = entry.runtime_data
    area_ids = {a.name: a.id for a in areas.async_list_areas()}
    await manager.async_save_user_config(
        {
            "robots": [
                {
                    "id": "s7",
                    "name": "S7",
                    "entity_id": VACUUM,
                    "current_room_entity": ROOM_SENSOR,
                    "floors": [{"floor_id": og1.floor_id}],
                    "plan_mode": "off",
                    "window_start": "00:00",
                    "window_end": "00:00",
                    "empty_minutes": 0,
                    "abort_seconds": 60,
                    "min_dwell": 30,
                }
            ],
            "rooms": {
                area_ids["Küche"]: {"enabled": True, "order": 1, "presence": ["binary_sensor.kueche_presence"]},
                area_ids["Gang OG1"]: {"enabled": True, "order": 2},
                area_ids["Badezimmer Klein"]: {"enabled": True, "order": 3, "robot_room": "Badezimmer"},
            },
            "notify": {"targets": ["mobile_app_test"]},
        }
    )
    await hass.async_block_till_done()
    return {"manager": manager, "areas": area_ids, "clean": clean, "back": back, "entry": entry}


async def test_entities_created(hass: HomeAssistant, setup):
    states = hass.states.async_entity_ids()
    assert any(e.startswith("sensor.roomflow_vacuum_kuche") for e in states), states
    assert any(e.startswith("switch.roomflow_vacuum_kuche") for e in states)
    assert any(e.startswith("select.roomflow_vacuum_s7") for e in states)
    status = setup["manager"].status()
    assert {r["state"] for r in status["rooms"].values()} == {"due"}
    assert status["robots"]["s7"]["state"] == "off"


async def test_planner_job_and_completion(hass: HomeAssistant, setup):
    manager = setup["manager"]
    await manager.async_set_plan_mode("s7", "window")
    await hass.async_block_till_done()
    assert len(setup["clean"]) == 1
    call = setup["clean"][0]
    assert call.data["cleaning_area_id"] == [setup["areas"][n] for n in ("Küche", "Gang OG1", "Badezimmer Klein")]

    now = dt_util.now()
    hass.states.async_set(VACUUM, "cleaning", {"supported_features": FEATURES})
    with patch("homeassistant.util.dt.now", return_value=now + timedelta(seconds=10)):
        await manager.async_evaluate()
    hass.states.async_set(VACUUM, "returning", {"supported_features": FEATURES})
    with patch("homeassistant.util.dt.now", return_value=now + timedelta(minutes=20)):
        await manager.async_evaluate()
    assert manager.status()["robots"]["s7"]["job"] is not None
    hass.states.async_set(VACUUM, "docked", {"supported_features": FEATURES})
    with patch("homeassistant.util.dt.now", return_value=now + timedelta(minutes=24)):
        await manager.async_evaluate()
    status = manager.status()
    assert {r["state"] for r in status["rooms"].values()} == {"done"}
    assert status["robots"]["s7"]["job"] is None


async def test_early_abort_retries_then_fails(hass: HomeAssistant, setup):
    manager = setup["manager"]
    kitchen = setup["areas"]["Küche"]
    now = dt_util.now()
    await manager.async_clean_rooms([kitchen])
    assert len(setup["clean"]) == 1
    hass.states.async_set(VACUUM, "cleaning", {"supported_features": FEATURES})
    with patch("homeassistant.util.dt.now", return_value=now + timedelta(seconds=5)):
        await manager.async_evaluate()
    hass.states.async_set(VACUUM, "idle", {"supported_features": FEATURES})
    with patch("homeassistant.util.dt.now", return_value=now + timedelta(seconds=16)):
        await manager.async_evaluate()
    assert manager.status()["robots"]["s7"]["job"]["phase"] == "retry_wait"
    with patch("homeassistant.util.dt.now", return_value=now + timedelta(seconds=90)):
        await manager.async_evaluate()
    assert len(setup["clean"]) == 2
    with patch("homeassistant.util.dt.now", return_value=now + timedelta(seconds=90 + 400)):
        await manager.async_evaluate()
    status = manager.status()["robots"]["s7"]
    assert status["job"] is None
    assert status["problem"] == "start_timeout"
    assert len(setup["back"]) == 1


async def test_external_cleaning_is_detected(hass: HomeAssistant, setup):
    manager = setup["manager"]
    bath = setup["areas"]["Badezimmer Klein"]
    now = dt_util.now()
    hass.states.async_set(VACUUM, "cleaning", {"supported_features": FEATURES})
    hass.states.async_set(ROOM_SENSOR, "Badezimmer", {"options": ["Küche", "Gang OG1", "Badezimmer"]})
    for seconds in (0, 10, 20, 30, 40):
        with patch("homeassistant.util.dt.now", return_value=now + timedelta(seconds=seconds)):
            await manager.async_evaluate()
    room = manager.status()["rooms"][bath]
    assert room["last_source"] == "external"
    assert room["state"] in ("done", "cleaning")


async def test_quiet_time_sends_robot_home(hass: HomeAssistant, setup):
    manager = setup["manager"]
    kitchen = setup["areas"]["Küche"]
    hass.states.async_set("sensor.eric_schlafstatus", "awake")
    raw = dict(manager.user_config)
    raw["quiet"] = [{"id": "eric", "name": "Eric", "kind": "entity", "entity_id": "sensor.eric_schlafstatus"}]
    await manager.async_save_user_config(raw)
    now = dt_util.now()
    await manager.async_clean_rooms([kitchen])
    hass.states.async_set(VACUUM, "cleaning", {"supported_features": FEATURES})
    with patch("homeassistant.util.dt.now", return_value=now + timedelta(seconds=10)):
        await manager.async_evaluate()
    hass.states.async_set("sensor.eric_schlafstatus", "sleeping")
    with patch("homeassistant.util.dt.now", return_value=now + timedelta(seconds=20)):
        await manager.async_evaluate()
    assert len(setup["back"]) == 1
    hass.states.async_set(VACUUM, "returning", {"supported_features": FEATURES})
    with patch("homeassistant.util.dt.now", return_value=now + timedelta(seconds=30)):
        await manager.async_evaluate()
    status = manager.status()
    assert status["robots"]["s7"]["job"] is None
    assert status["rooms"][kitchen]["state"] == "quiet"


async def test_skip_switch(hass: HomeAssistant, setup):
    kitchen = setup["areas"]["Küche"]
    switch = next(e for e in hass.states.async_entity_ids("switch") if e.startswith("switch.roomflow_vacuum_kuche"))
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch}, blocking=True)
    await hass.async_block_till_done()
    assert setup["manager"].status()["rooms"][kitchen]["state"] == "skipped"
    assert hass.states.get(switch).state == "on"


async def test_mop_wash_mid_run_does_not_end_job(hass: HomeAssistant, setup):
    manager = setup["manager"]
    kitchen = setup["areas"]["Küche"]
    now = dt_util.now()
    await manager.async_clean_rooms([kitchen])
    hass.states.async_set(VACUUM, "cleaning", {"supported_features": FEATURES})
    hass.states.async_set(ROOM_SENSOR, "Gang OG1", {"options": ["Küche", "Gang OG1", "Badezimmer"]})
    with patch("homeassistant.util.dt.now", return_value=now + timedelta(seconds=10)):
        await manager.async_evaluate()
    hass.states.async_set(VACUUM, "docked", {"supported_features": FEATURES})
    with patch("homeassistant.util.dt.now", return_value=now + timedelta(minutes=5)):
        await manager.async_evaluate()
    hass.states.async_set(VACUUM, "cleaning", {"supported_features": FEATURES})
    with patch("homeassistant.util.dt.now", return_value=now + timedelta(minutes=6)):
        await manager.async_evaluate()
    with patch("homeassistant.util.dt.now", return_value=now + timedelta(minutes=10)):
        await manager.async_evaluate()
    job = manager.status()["robots"]["s7"]["job"]
    assert job is not None and job["phase"] == "running"
    assert manager.status()["rooms"][kitchen]["state"] != "done"


async def _run_room(hass, manager, start, room_name, minutes, calibrate=False, area=None):
    """Simulate a single-room run that cleans for the given minutes and returns to the dock."""
    if calibrate:
        await manager.async_calibrate(area)
    else:
        await manager.async_clean_rooms([area])
    hass.states.async_set(ROOM_SENSOR, room_name, {"options": ["Küche", "Gang OG1", "Badezimmer"]})
    hass.states.async_set(VACUUM, "cleaning", {"supported_features": FEATURES})
    seconds = 0
    while seconds <= minutes * 60:
        with patch("homeassistant.util.dt.now", return_value=start + timedelta(seconds=seconds)):
            await manager.async_evaluate()
        seconds += 10
    hass.states.async_set(VACUUM, "docked", {"supported_features": FEATURES})
    for extra in (10, 200):
        with patch("homeassistant.util.dt.now", return_value=start + timedelta(seconds=seconds + extra)):
            await manager.async_evaluate()
    return start + timedelta(seconds=seconds + 200)


async def test_calibration_learns_and_replaces(hass: HomeAssistant, setup):
    manager = setup["manager"]
    bath = setup["areas"]["Badezimmer Klein"]
    now = dt_util.now()
    end = await _run_room(hass, manager, now, "Badezimmer", 6, area=bath)
    room = manager.status()["rooms"][bath]
    assert room["samples"] == 1
    assert 5.5 <= room["learned_minutes"] <= 6.5
    assert room["duration_source"] == "learned"

    end = await _run_room(hass, manager, end + timedelta(hours=1), "Badezimmer", 9, area=bath)
    assert manager.status()["rooms"][bath]["samples"] == 2

    await _run_room(hass, manager, end + timedelta(hours=1), "Badezimmer", 4, calibrate=True, area=bath)
    room = manager.status()["rooms"][bath]
    assert room["samples"] == 1
    assert 3.5 <= room["learned_minutes"] <= 4.5
    log = manager.status()["robots"]["s7"]["log"]
    assert any(entry["code"] == "calibrated" for entry in log)


async def test_learned_duration_raises_done_threshold(hass: HomeAssistant, setup):
    manager = setup["manager"]
    bath = setup["areas"]["Badezimmer Klein"]
    raw = dict(manager.user_config)
    raw["rooms"] = {**raw["rooms"], bath: {**raw["rooms"][bath], "duration_minutes": 5, "done_percent": 80}}
    await manager.async_save_user_config(raw)
    now = dt_util.now()
    hass.states.async_set(VACUUM, "cleaning", {"supported_features": FEATURES})
    hass.states.async_set(ROOM_SENSOR, "Badezimmer", {"options": ["Küche", "Gang OG1", "Badezimmer"]})
    # 60 seconds passed the old 30-second minimum but not 80 % of 5 minutes.
    for seconds in range(0, 70, 10):
        with patch("homeassistant.util.dt.now", return_value=now + timedelta(seconds=seconds)):
            await manager.async_evaluate()
    room = manager.status()["rooms"][bath]
    assert room["last_source"] == ""
    assert room["state"] == "cleaning"
    assert room["progress"] == 20
    for seconds in range(70, 260, 10):
        with patch("homeassistant.util.dt.now", return_value=now + timedelta(seconds=seconds)):
            await manager.async_evaluate()
    assert manager.status()["rooms"][bath]["last_source"] == "external"


async def test_forget_durations(hass: HomeAssistant, setup):
    manager = setup["manager"]
    bath = setup["areas"]["Badezimmer Klein"]
    await _run_room(hass, manager, dt_util.now(), "Badezimmer", 3, area=bath)
    assert manager.status()["rooms"][bath]["samples"] == 1
    await manager.async_forget_durations([bath])
    assert manager.status()["rooms"][bath]["samples"] == 0
