"""Binary sensors: quiet time active, problem and maintenance per robot."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import RoomFlowVacuumConfigEntry
from .entity_sync import (
    StatusEntity,
    configured_robots,
    hub_device_info,
    robot_device_info,
    setup_dynamic_entities,
)
from .manager import RoomFlowVacuumManager


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RoomFlowVacuumConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the quiet-time sensor and the robot sensors."""
    manager = entry.runtime_data
    async_add_entities([QuietActiveSensor(manager, entry.entry_id)])
    sync = setup_dynamic_entities(
        hass,
        manager,
        async_add_entities,
        configured_robots,
        lambda robot_id, name: [
            RobotProblemSensor(manager, entry.entry_id, str(robot_id), name),
            RobotMaintenanceSensor(manager, entry.entry_id, str(robot_id), name),
        ],
    )
    entry.async_on_unload(manager.add_listener(sync))


class QuietActiveSensor(StatusEntity, BinarySensorEntity):
    """On while any quiet time is active."""

    _attr_translation_key = "quiet_active"
    _attr_icon = "mdi:sleep"

    def __init__(self, manager: RoomFlowVacuumManager, entry_id: str) -> None:
        super().__init__(manager)
        self._attr_unique_id = f"{entry_id}_quiet_active"
        self._attr_device_info = hub_device_info(entry_id)

    @property
    def _active(self) -> list[dict[str, Any]]:
        return [q for q in self._manager.cached_status()["quiet"] if q["active"]]

    @property
    def is_on(self) -> bool:
        return bool(self._active)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"active": [q["name"] for q in self._active]}


class _RobotBinary(StatusEntity, BinarySensorEntity):
    def __init__(self, manager: RoomFlowVacuumManager, entry_id: str, robot_id: str, robot_name: str, key: str) -> None:
        super().__init__(manager)
        self._robot_id = robot_id
        self._attr_unique_id = f"{entry_id}_{robot_id}_{key}"
        self._attr_device_info = robot_device_info(entry_id, robot_id, robot_name)

    @property
    def _robot(self) -> dict[str, Any]:
        return self._manager.cached_status()["robots"].get(self._robot_id, {})


class RobotProblemSensor(_RobotBinary):
    """On when the last job failed and could not be recovered."""

    _attr_translation_key = "problem"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, manager: RoomFlowVacuumManager, entry_id: str, robot_id: str, robot_name: str) -> None:
        super().__init__(manager, entry_id, robot_id, robot_name, "problem")

    @property
    def is_on(self) -> bool:
        return bool(self._robot.get("problem"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"reason": self._robot.get("problem") or None}


class RobotMaintenanceSensor(_RobotBinary):
    """On while a maintenance counter of the robot has run out."""

    _attr_translation_key = "maintenance"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_icon = "mdi:wrench-clock"

    def __init__(self, manager: RoomFlowVacuumManager, entry_id: str, robot_id: str, robot_name: str) -> None:
        super().__init__(manager, entry_id, robot_id, robot_name, "maintenance")

    @property
    def is_on(self) -> bool:
        return bool(self._robot.get("maintenance"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"due": [m["name"] for m in self._robot.get("maintenance", [])]}
