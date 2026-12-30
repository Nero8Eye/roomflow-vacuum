"""Websocket commands used by the editor panel and the dashboard card."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .config import ConfigError
from .const import DOMAIN, PLAN_MODES
from .manager import RoomFlowVacuumManager

_ACTIONS = (
    "clean",
    "skip",
    "unskip",
    "mark",
    "reset",
    "clean_due",
    "acknowledge",
    "plan_mode",
    "calibrate",
    "forget_durations",
)


def _manager(hass: HomeAssistant) -> RoomFlowVacuumManager | None:
    for entry in hass.config_entries.async_entries(DOMAIN):
        manager = getattr(entry, "runtime_data", None)
        if manager is not None:
            return manager
    return None


def async_register_websocket_commands(hass: HomeAssistant) -> None:
    """Register all commands of this integration."""
    websocket_api.async_register_command(hass, ws_get_state)
    websocket_api.async_register_command(hass, ws_save_config)
    websocket_api.async_register_command(hass, ws_status)
    websocket_api.async_register_command(hass, ws_action)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/get_state"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_get_state(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Return the stored configuration, fresh discovery data and the live status."""
    manager = _manager(hass)
    if manager is None:
        connection.send_error(msg["id"], "not_loaded", "RoomFlow Vacuum is not loaded")
        return
    connection.send_result(
        msg["id"],
        {"config": manager.user_config, "discovery": manager.refresh_discovery(), "status": manager.status()},
    )


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/save_config", vol.Required("config"): dict}
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_save_config(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Validate, store and apply a configuration."""
    manager = _manager(hass)
    if manager is None:
        connection.send_error(msg["id"], "not_loaded", "RoomFlow Vacuum is not loaded")
        return
    try:
        saved = await manager.async_save_user_config(msg["config"])
    except ConfigError as err:
        connection.send_error(msg["id"], "invalid_config", str(err))
        return
    connection.send_result(msg["id"], {"config": saved})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/status"})
@websocket_api.async_response
async def ws_status(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Return the live state of all rooms and robots (also used by the dashboard card)."""
    manager = _manager(hass)
    if manager is None:
        connection.send_error(msg["id"], "not_loaded", "RoomFlow Vacuum is not loaded")
        return
    status = manager.status(include_log=connection.user.is_admin)
    status["floors"] = manager.discovery.get("floors", [])
    connection.send_result(msg["id"], status)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/action",
        vol.Required("action"): vol.In(_ACTIONS),
        vol.Optional("area_ids", default=[]): [str],
        vol.Optional("robot_id"): str,
        vol.Optional("mode"): vol.In(PLAN_MODES),
    }
)
@websocket_api.async_response
async def ws_action(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Run a room or robot action from the panel or the card."""
    manager = _manager(hass)
    if manager is None:
        connection.send_error(msg["id"], "not_loaded", "RoomFlow Vacuum is not loaded")
        return
    action = msg["action"]
    areas = msg["area_ids"]
    robot_id = msg.get("robot_id")
    if action in ("clean_due", "acknowledge", "plan_mode") and robot_id not in manager.config.robots:
        connection.send_error(msg["id"], "unknown_robot", "Unknown robot")
        return
    result: dict[str, Any] = {}
    try:
        if action == "clean":
            result["not_started"] = await manager.async_clean_rooms(areas, robot_id)
        elif action == "skip":
            await manager.async_set_skip(areas, True)
        elif action == "unskip":
            await manager.async_set_skip(areas, False)
        elif action == "mark":
            await manager.async_mark_cleaned(areas)
        elif action == "reset":
            await manager.async_reset_rooms(areas)
        elif action == "calibrate":
            if len(areas) != 1:
                connection.send_error(msg["id"], "invalid", "Calibration needs exactly one room")
                return
            result["not_started"] = await manager.async_calibrate(areas[0])
        elif action == "forget_durations":
            await manager.async_forget_durations(areas)
        elif action == "clean_due":
            result["not_started"] = await manager.async_clean_due(robot_id)
        elif action == "acknowledge":
            await manager.async_acknowledge(robot_id)
        elif action == "plan_mode":
            if not connection.user.is_admin:
                connection.send_error(msg["id"], "unauthorized", "Only administrators can change the planning")
                return
            await manager.async_set_plan_mode(robot_id, msg.get("mode", "off"))
    except HomeAssistantError as err:
        connection.send_error(msg["id"], "failed", str(err))
        return
    connection.send_result(msg["id"], result)
