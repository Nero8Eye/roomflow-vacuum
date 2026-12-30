"""Sensors: cleaning state and last cleaning per room, planner state per robot."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import RoomFlowVacuumConfigEntry
from .const import ROBOT_STATES, ROOM_STATES
from .entity_sync import (
    StatusEntity,
    configured_robots,
    enabled_rooms,
    robot_device_info,
    room_device_info,
    setup_dynamic_entities,
)
from .manager import RoomFlowVacuumManager


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RoomFlowVacuumConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the room and robot sensors."""
    manager = entry.runtime_data
    sync_rooms = setup_dynamic_entities(
        hass,
        manager,
        async_add_entities,
        enabled_rooms,
        lambda room_id, name: [
            RoomStateSensor(manager, entry.entry_id, str(room_id), name),
            RoomLastCleanedSensor(manager, entry.entry_id, str(room_id), name),
        ],
    )
    sync_robots = setup_dynamic_entities(
        hass,
        manager,
        async_add_entities,
        configured_robots,
        lambda robot_id, name: [RobotStateSensor(manager, entry.entry_id, str(robot_id), name)],
    )
    entry.async_on_unload(manager.add_listener(sync_rooms))
    entry.async_on_unload(manager.add_listener(sync_robots))


class _RoomEntity(StatusEntity):
    def __init__(self, manager: RoomFlowVacuumManager, entry_id: str, room_id: str, room_name: str, key: str) -> None:
        super().__init__(manager)
        self._room_id = room_id
        self._attr_unique_id = f"{entry_id}_{room_id}_{key}"
        self._attr_device_info = room_device_info(entry_id, room_id, room_name)

    @property
    def _room(self) -> dict[str, Any]:
        return self._manager.cached_status()["rooms"].get(self._room_id, {})


class RoomStateSensor(_RoomEntity, SensorEntity):
    """Done, due, occupied, quiet, skipped … for one room."""

    _attr_translation_key = "room_state"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = list(ROOM_STATES)
    _attr_icon = "mdi:floor-plan"

    def __init__(self, manager: RoomFlowVacuumManager, entry_id: str, room_id: str, room_name: str) -> None:
        super().__init__(manager, entry_id, room_id, room_name, "state")

    @property
    def native_value(self) -> str | None:
        return self._room.get("state")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        room = self._room
        return {
            "area_id": self._room_id,
            "reason": room.get("reason"),
            "robot_id": room.get("robot_id"),
            "last_cleaned": room.get("last_cleaned"),
            "last_source": room.get("last_source"),
            "next_due": room.get("next_due"),
            "free_minutes": room.get("free_minutes"),
            "note": room.get("note"),
            "expected_minutes": room.get("expected_minutes"),
            "duration_source": room.get("duration_source"),
            "samples": room.get("samples"),
            "progress": room.get("progress"),
        }


class RoomLastCleanedSensor(_RoomEntity, SensorEntity):
    """Time of the last cleaning of a room, whoever started it."""

    _attr_translation_key = "last_cleaned"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:history"

    def __init__(self, manager: RoomFlowVacuumManager, entry_id: str, room_id: str, room_name: str) -> None:
        super().__init__(manager, entry_id, room_id, room_name, "last_cleaned")

    @property
    def native_value(self):
        raw = self._room.get("last_cleaned")
        return dt_util.parse_datetime(raw) if raw else None


class RobotStateSensor(StatusEntity, SensorEntity):
    """What the planner of a robot is doing or waiting for."""

    _attr_translation_key = "robot_state"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = list(ROBOT_STATES)
    _attr_icon = "mdi:robot-vacuum"

    def __init__(self, manager: RoomFlowVacuumManager, entry_id: str, robot_id: str, robot_name: str) -> None:
        super().__init__(manager)
        self._robot_id = robot_id
        self._attr_unique_id = f"{entry_id}_{robot_id}_planner"
        self._attr_device_info = robot_device_info(entry_id, robot_id, robot_name)

    @property
    def _robot(self) -> dict[str, Any]:
        return self._manager.cached_status()["robots"].get(self._robot_id, {})

    @property
    def native_value(self) -> str | None:
        return self._robot.get("state")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        robot = self._robot
        job = robot.get("job") or {}
        return {
            "reason": robot.get("reason"),
            "plan_mode": robot.get("plan_mode"),
            "vacuum": robot.get("entity_id"),
            "active_floor": robot.get("active_floor"),
            "due_rooms": robot.get("due_rooms"),
            "waiting_rooms": robot.get("waiting_rooms"),
            "job_rooms": job.get("rooms"),
            "job_remaining": job.get("remaining"),
            "job_eta": job.get("eta"),
            "problem": robot.get("problem"),
            "maintenance": [m["name"] for m in robot.get("maintenance", [])],
        }
