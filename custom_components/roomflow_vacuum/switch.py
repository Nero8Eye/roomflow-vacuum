"""Switches: automatic planning on/off and "not needed today" per room."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import RoomFlowVacuumConfigEntry
from .entity_sync import StatusEntity, enabled_rooms, hub_device_info, room_device_info, setup_dynamic_entities
from .manager import RoomFlowVacuumManager


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RoomFlowVacuumConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the global switch and one skip switch per enabled room."""
    manager = entry.runtime_data
    async_add_entities([PlanningSwitch(manager, entry.entry_id)])
    sync = setup_dynamic_entities(
        hass,
        manager,
        async_add_entities,
        enabled_rooms,
        lambda room_id, name: [SkipTodaySwitch(manager, entry.entry_id, str(room_id), name)],
    )
    entry.async_on_unload(manager.add_listener(sync))


class PlanningSwitch(StatusEntity, SwitchEntity):
    """Turns the automatic planning of all robots on or off."""

    _attr_translation_key = "planning"
    _attr_icon = "mdi:robot-vacuum-variant"

    def __init__(self, manager: RoomFlowVacuumManager, entry_id: str) -> None:
        super().__init__(manager)
        self._attr_unique_id = f"{entry_id}_planning"
        self._attr_device_info = hub_device_info(entry_id)

    @property
    def is_on(self) -> bool:
        return self._manager.enabled

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._manager.async_set_enabled(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._manager.async_set_enabled(False)


class SkipTodaySwitch(StatusEntity, SwitchEntity):
    """On while a room is marked as "not needed today"; resets itself at midnight."""

    _attr_translation_key = "skip_today"
    _attr_icon = "mdi:broom"

    def __init__(self, manager: RoomFlowVacuumManager, entry_id: str, room_id: str, room_name: str) -> None:
        super().__init__(manager)
        self._room_id = room_id
        self._attr_unique_id = f"{entry_id}_{room_id}_skip_today"
        self._attr_device_info = room_device_info(entry_id, room_id, room_name)

    @property
    def is_on(self) -> bool:
        return self._manager.is_skipped(self._room_id)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._manager.async_set_skip([self._room_id], True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._manager.async_set_skip([self._room_id], False)
