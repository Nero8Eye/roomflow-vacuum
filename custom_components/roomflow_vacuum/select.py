"""Select: planning mode per robot (off, one run in the window, room by room when free)."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import RoomFlowVacuumConfigEntry
from .const import PLAN_MODES
from .entity_sync import StatusEntity, configured_robots, robot_device_info, setup_dynamic_entities
from .manager import RoomFlowVacuumManager


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RoomFlowVacuumConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create one planning-mode select per robot."""
    manager = entry.runtime_data
    sync = setup_dynamic_entities(
        hass,
        manager,
        async_add_entities,
        configured_robots,
        lambda robot_id, name: [PlanModeSelect(manager, entry.entry_id, str(robot_id), name)],
    )
    entry.async_on_unload(manager.add_listener(sync))


class PlanModeSelect(StatusEntity, SelectEntity):
    """Planning mode of one robot."""

    _attr_translation_key = "plan_mode"
    _attr_options = list(PLAN_MODES)
    _attr_icon = "mdi:calendar-clock"

    def __init__(self, manager: RoomFlowVacuumManager, entry_id: str, robot_id: str, robot_name: str) -> None:
        super().__init__(manager)
        self._robot_id = robot_id
        self._attr_unique_id = f"{entry_id}_{robot_id}_plan_mode"
        self._attr_device_info = robot_device_info(entry_id, robot_id, robot_name)

    @property
    def current_option(self) -> str | None:
        robot = self._manager.config.robots.get(self._robot_id)
        return robot.plan_mode if robot else None

    async def async_select_option(self, option: str) -> None:
        await self._manager.async_set_plan_mode(self._robot_id, option)
