"""Helpers for entities that exist once per room or robot and follow the configuration."""

from __future__ import annotations

from collections.abc import Callable, Hashable
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN
from .manager import RoomFlowVacuumManager


def hub_device_info(entry_id: str) -> DeviceInfo:
    """Device for the integration-wide entities."""
    return DeviceInfo(identifiers={(DOMAIN, entry_id)}, name="RoomFlow Vacuum")


def room_device_info(entry_id: str, room_id: str, room_name: str) -> DeviceInfo:
    """Device that groups all entities of one room."""
    return DeviceInfo(
        identifiers={(DOMAIN, f"{entry_id}_room_{room_id}")},
        name=f"RoomFlow Vacuum {room_name}",
        suggested_area=room_name,
        via_device=(DOMAIN, entry_id),
    )


def robot_device_info(entry_id: str, robot_id: str, robot_name: str) -> DeviceInfo:
    """Device that groups all entities of one robot."""
    return DeviceInfo(
        identifiers={(DOMAIN, f"{entry_id}_robot_{robot_id}")},
        name=f"RoomFlow Vacuum {robot_name}",
        via_device=(DOMAIN, entry_id),
    )


def enabled_rooms(manager: RoomFlowVacuumManager) -> dict[Hashable, Any]:
    """Room name for every enabled room that exists as an area, keyed by area id."""
    areas = manager.discovery.get("areas", {})
    return {
        room.id: areas[room.id]["name"]
        for room in manager.config.rooms.values()
        if room.enabled and room.id in areas
    }


def configured_robots(manager: RoomFlowVacuumManager) -> dict[Hashable, Any]:
    """Robot name for every configured robot, keyed by robot id."""
    return {robot.id: robot.name for robot in manager.config.robots.values()}


class StatusEntity(Entity):
    """Base for entities whose state follows the manager's status."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, manager: RoomFlowVacuumManager) -> None:
        self._manager = manager

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._manager.add_state_listener(self._handle_update))
        self.async_on_remove(self._manager.add_listener(self._handle_update))

    @callback
    def _handle_update(self) -> None:
        if self.hass is not None:
            self.async_write_ha_state()

    @callback
    def update_spec(self, spec: Any) -> None:
        """Entities keep their id when renamed; only their state changes."""


@callback
def setup_dynamic_entities(
    hass: HomeAssistant,
    manager: RoomFlowVacuumManager,
    async_add_entities: AddConfigEntryEntitiesCallback,
    wanted: Callable[[RoomFlowVacuumManager], dict[Hashable, Any]],
    factory: Callable[[Hashable, Any], list[Entity]],
) -> Callable[[], None]:
    """Create and remove entities whenever the configuration changes.

    Returns the sync callback; register it with `manager.add_listener` to follow later changes.
    """
    known: dict[Hashable, list[Entity]] = {}

    @callback
    def sync() -> None:
        specs = wanted(manager)
        registry = er.async_get(hass)
        for key in [k for k in known if k not in specs]:
            for entity in known.pop(key):
                if entity.entity_id:
                    registry.async_remove(entity.entity_id)

        new: list[Entity] = []
        for key, spec in specs.items():
            if key not in known:
                entities = factory(key, spec)
                known[key] = entities
                new.extend(entities)
        if new:
            async_add_entities(new)

    sync()
    return sync
