"""RoomFlow Vacuum: room based planning for vacuum robots with quiet times, presence and daily room state."""

from __future__ import annotations

from pathlib import Path

import voluptuous as vol

from homeassistant.components import frontend, panel_custom
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import CARD_FILE, DOMAIN, PANEL_ELEMENT, PANEL_URL_PATH, STATIC_URL, VERSION
from .manager import RoomFlowVacuumManager
from .websocket_api import async_register_websocket_commands

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

PLATFORMS = ["binary_sensor", "button", "select", "sensor", "switch"]

type RoomFlowVacuumConfigEntry = ConfigEntry[RoomFlowVacuumManager]

_FRONTEND_DIR = Path(__file__).parent / "frontend"
_STATIC_REGISTERED = f"{DOMAIN}_static_registered"

_AREAS = vol.All(cv.ensure_list, [cv.string])
_SCHEMA_ROOMS = vol.Schema({vol.Required("area_id"): _AREAS, vol.Optional("robot_id"): cv.string})
_SCHEMA_ROBOT = vol.Schema({vol.Required("robot_id"): cv.string})
_SCHEMA_SKIP = vol.Schema({vol.Required("area_id"): _AREAS, vol.Optional("skip", default=True): cv.boolean})
_SCHEMA_AREAS = vol.Schema({vol.Required("area_id"): _AREAS})
_SCHEMA_AREA = vol.Schema({vol.Required("area_id"): cv.string})


def get_manager(hass: HomeAssistant) -> RoomFlowVacuumManager | None:
    """The manager of the loaded config entry, if any."""
    for entry in hass.config_entries.async_entries(DOMAIN):
        manager = getattr(entry, "runtime_data", None)
        if manager is not None:
            return manager
    return None


def _require_manager(hass: HomeAssistant) -> RoomFlowVacuumManager:
    manager = get_manager(hass)
    if manager is None:
        raise ServiceValidationError("RoomFlow Vacuum is not loaded")
    return manager


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the websocket API, the static files, the dashboard card and the services."""
    async_register_websocket_commands(hass)
    if not hass.data.get(_STATIC_REGISTERED):
        await hass.http.async_register_static_paths(
            [StaticPathConfig(STATIC_URL, str(_FRONTEND_DIR), cache_headers=False)]
        )
        frontend.add_extra_js_url(hass, f"{STATIC_URL}/{CARD_FILE}?v={VERSION}")
        hass.data[_STATIC_REGISTERED] = True

    async def clean_rooms(call: ServiceCall) -> ServiceResponse:
        manager = _require_manager(hass)
        skipped = await manager.async_clean_rooms(call.data["area_id"], call.data.get("robot_id"))
        return {"not_started": skipped}

    async def clean_due(call: ServiceCall) -> ServiceResponse:
        manager = _require_manager(hass)
        if call.data["robot_id"] not in manager.config.robots:
            raise ServiceValidationError(f"Unknown robot: {call.data['robot_id']}")
        skipped = await manager.async_clean_due(call.data["robot_id"])
        return {"not_started": skipped}

    async def set_skip(call: ServiceCall) -> None:
        await _require_manager(hass).async_set_skip(call.data["area_id"], call.data["skip"])

    async def mark_cleaned(call: ServiceCall) -> None:
        await _require_manager(hass).async_mark_cleaned(call.data["area_id"])

    async def reset_rooms(call: ServiceCall) -> None:
        await _require_manager(hass).async_reset_rooms(call.data["area_id"])

    async def calibrate_room(call: ServiceCall) -> ServiceResponse:
        skipped = await _require_manager(hass).async_calibrate(call.data["area_id"])
        return {"not_started": skipped}

    async def forget_durations(call: ServiceCall) -> None:
        await _require_manager(hass).async_forget_durations(call.data["area_id"])

    async def acknowledge(call: ServiceCall) -> None:
        await _require_manager(hass).async_acknowledge(call.data["robot_id"])

    hass.services.async_register(
        DOMAIN, "clean_rooms", clean_rooms, schema=_SCHEMA_ROOMS, supports_response=SupportsResponse.OPTIONAL
    )
    hass.services.async_register(
        DOMAIN, "clean_due", clean_due, schema=_SCHEMA_ROBOT, supports_response=SupportsResponse.OPTIONAL
    )
    hass.services.async_register(DOMAIN, "set_skip", set_skip, schema=_SCHEMA_SKIP)
    hass.services.async_register(DOMAIN, "mark_cleaned", mark_cleaned, schema=_SCHEMA_AREAS)
    hass.services.async_register(DOMAIN, "reset_rooms", reset_rooms, schema=_SCHEMA_AREAS)
    hass.services.async_register(DOMAIN, "acknowledge", acknowledge, schema=_SCHEMA_ROBOT)
    hass.services.async_register(
        DOMAIN, "calibrate_room", calibrate_room, schema=_SCHEMA_AREA, supports_response=SupportsResponse.OPTIONAL
    )
    hass.services.async_register(DOMAIN, "forget_durations", forget_durations, schema=_SCHEMA_AREAS)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: RoomFlowVacuumConfigEntry) -> bool:
    """Start the manager and register the editor panel."""
    manager = RoomFlowVacuumManager(hass)
    await manager.async_start()
    entry.runtime_data = manager

    await panel_custom.async_register_panel(
        hass,
        webcomponent_name=PANEL_ELEMENT,
        frontend_url_path=PANEL_URL_PATH,
        module_url=f"{STATIC_URL}/roomflow-vacuum-panel.js?v={VERSION}",
        sidebar_title="RoomFlow Vacuum",
        sidebar_icon="mdi:robot-vacuum-variant",
        require_admin=True,
        config={},
        embed_iframe=False,
    )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    hass.async_create_task(manager.async_evaluate())
    return True


async def async_unload_entry(hass: HomeAssistant, entry: RoomFlowVacuumConfigEntry) -> bool:
    """Stop the manager and remove the panel."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.async_stop()
        frontend.async_remove_panel(hass, PANEL_URL_PATH)
    return unloaded
