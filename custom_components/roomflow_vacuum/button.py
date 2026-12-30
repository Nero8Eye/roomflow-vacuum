"""Buttons: clean a room now, clean all due rooms of a robot now, acknowledge a robot problem."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import RoomFlowVacuumConfigEntry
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
    """Create the room and robot buttons."""
    manager = entry.runtime_data
    sync_rooms = setup_dynamic_entities(
        hass,
        manager,
        async_add_entities,
        enabled_rooms,
        lambda room_id, name: [
            CleanRoomButton(manager, entry.entry_id, str(room_id), name),
            MarkCleanedButton(manager, entry.entry_id, str(room_id), name),
            CalibrateButton(manager, entry.entry_id, str(room_id), name),
        ],
    )
    sync_robots = setup_dynamic_entities(
        hass,
        manager,
        async_add_entities,
        configured_robots,
        lambda robot_id, name: [
            CleanDueButton(manager, entry.entry_id, str(robot_id), name),
            AcknowledgeButton(manager, entry.entry_id, str(robot_id), name),
        ],
    )
    entry.async_on_unload(manager.add_listener(sync_rooms))
    entry.async_on_unload(manager.add_listener(sync_robots))


class _RoomButton(StatusEntity, ButtonEntity):
    def __init__(self, manager: RoomFlowVacuumManager, entry_id: str, room_id: str, room_name: str, key: str) -> None:
        super().__init__(manager)
        self._room_id = room_id
        self._attr_unique_id = f"{entry_id}_{room_id}_{key}"
        self._attr_device_info = room_device_info(entry_id, room_id, room_name)


class CleanRoomButton(_RoomButton):
    """Cleans the room right away, regardless of presence and quiet times."""

    _attr_translation_key = "clean_now"
    _attr_icon = "mdi:play-circle-outline"

    def __init__(self, manager: RoomFlowVacuumManager, entry_id: str, room_id: str, room_name: str) -> None:
        super().__init__(manager, entry_id, room_id, room_name, "clean_now")

    async def async_press(self) -> None:
        await self._manager.async_clean_rooms([self._room_id])


class MarkCleanedButton(_RoomButton):
    """Records the room as cleaned now (for example after cleaning by hand)."""

    _attr_translation_key = "mark_cleaned"
    _attr_icon = "mdi:check-circle-outline"

    def __init__(self, manager: RoomFlowVacuumManager, entry_id: str, room_id: str, room_name: str) -> None:
        super().__init__(manager, entry_id, room_id, room_name, "mark_cleaned")

    async def async_press(self) -> None:
        await self._manager.async_mark_cleaned([self._room_id])


class CalibrateButton(_RoomButton):
    """Cleans the room on its own and remembers how long it took."""

    _attr_translation_key = "calibrate"
    _attr_icon = "mdi:timer-cog-outline"

    def __init__(self, manager: RoomFlowVacuumManager, entry_id: str, room_id: str, room_name: str) -> None:
        super().__init__(manager, entry_id, room_id, room_name, "calibrate")

    async def async_press(self) -> None:
        await self._manager.async_calibrate(self._room_id)


class _RobotButton(StatusEntity, ButtonEntity):
    def __init__(self, manager: RoomFlowVacuumManager, entry_id: str, robot_id: str, robot_name: str, key: str) -> None:
        super().__init__(manager)
        self._robot_id = robot_id
        self._attr_unique_id = f"{entry_id}_{robot_id}_{key}"
        self._attr_device_info = robot_device_info(entry_id, robot_id, robot_name)


class CleanDueButton(_RobotButton):
    """Cleans every due room of the robot now."""

    _attr_translation_key = "clean_due"
    _attr_icon = "mdi:robot-vacuum"

    def __init__(self, manager: RoomFlowVacuumManager, entry_id: str, robot_id: str, robot_name: str) -> None:
        super().__init__(manager, entry_id, robot_id, robot_name, "clean_due")

    async def async_press(self) -> None:
        await self._manager.async_clean_due(self._robot_id)


class AcknowledgeButton(_RobotButton):
    """Clears a problem so that the planner uses the robot again today."""

    _attr_translation_key = "acknowledge"
    _attr_icon = "mdi:check-decagram-outline"

    def __init__(self, manager: RoomFlowVacuumManager, entry_id: str, robot_id: str, robot_name: str) -> None:
        super().__init__(manager, entry_id, robot_id, robot_name, "acknowledge")

    async def async_press(self) -> None:
        await self._manager.async_acknowledge(self._robot_id)
