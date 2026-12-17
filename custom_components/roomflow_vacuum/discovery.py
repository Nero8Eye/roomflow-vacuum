"""Discovery of floors, areas, presence sensors, vacuum robots and notification services."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
    floor_registry as fr,
)

from .const import PRESENCE_DEVICE_CLASSES

# Keywords (in unique id, translation key or entity id) used to suggest companion entities of a robot.
_CURRENT_ROOM_HINTS = ("current_room", "aktueller_raum")
_MAP_HINTS = ("selected_map", "ausgewahlte_karte", "map")
_MODE_HINTS = ("cleaning_mode", "reinigungsmodus", "mop_mode", "clean_mode")
_MAINTENANCE_HINTS = ("remaining", "left", "verbleibend", "restzeit")


def _matches(entry: er.RegistryEntry, hints: tuple[str, ...]) -> bool:
    haystack = " ".join(
        part for part in (entry.unique_id, entry.translation_key or "", entry.entity_id) if part
    ).lower()
    return any(hint in haystack for hint in hints)


def _entry_area(entry: er.RegistryEntry, device_reg: dr.DeviceRegistry) -> str | None:
    if entry.area_id:
        return entry.area_id
    if entry.device_id:
        device = device_reg.async_get(entry.device_id)
        return device.area_id if device else None
    return None


def discover(hass: HomeAssistant) -> dict[str, Any]:
    """Return floors, areas with presence sensors, robots with suggested companions and notify targets."""
    area_reg = ar.async_get(hass)
    floor_reg = fr.async_get(hass)
    entity_reg = er.async_get(hass)
    device_reg = dr.async_get(hass)

    floors = [
        {"id": floor.floor_id, "name": floor.name, "level": floor.level}
        for floor in floor_reg.floors.values()
    ]
    floors.sort(key=lambda f: (f["level"] if f["level"] is not None else 0, f["name"]))

    areas: dict[str, dict[str, Any]] = {
        area.id: {"name": area.name, "floor_id": area.floor_id, "presence": []}
        for area in area_reg.areas.values()
    }

    names: dict[str, str] = {}
    by_device: dict[str, list[er.RegistryEntry]] = {}
    vacuums: list[er.RegistryEntry] = []
    for entry in entity_reg.entities.values():
        if entry.disabled_by:
            continue
        state = hass.states.get(entry.entity_id)
        names[entry.entity_id] = (
            (state.name if state else None) or entry.name or entry.original_name or entry.entity_id
        )
        if entry.device_id:
            by_device.setdefault(entry.device_id, []).append(entry)
        if entry.domain == "vacuum":
            vacuums.append(entry)
        device_class = entry.device_class or entry.original_device_class
        if entry.domain == "binary_sensor" and device_class in PRESENCE_DEVICE_CLASSES:
            area_id = _entry_area(entry, device_reg)
            if area_id in areas:
                areas[area_id]["presence"].append(entry.entity_id)

    for area in areas.values():
        area["presence"].sort()

    robots: list[dict[str, Any]] = []
    for vacuum in vacuums:
        siblings = by_device.get(vacuum.device_id or "", [])
        selects = sorted(e.entity_id for e in siblings if e.domain == "select")
        sensors = [e for e in siblings if e.domain == "sensor"]

        def first(entries: list[er.RegistryEntry], hints: tuple[str, ...]) -> str:
            for entry in entries:
                if _matches(entry, hints):
                    return entry.entity_id
            return ""

        select_entries = [e for e in siblings if e.domain == "select"]
        robots.append(
            {
                "entity_id": vacuum.entity_id,
                "name": names.get(vacuum.entity_id, vacuum.entity_id),
                "platform": vacuum.platform,
                "selects": selects,
                "sensors": sorted(e.entity_id for e in sensors),
                "suggest": {
                    "current_room_entity": first(sensors, _CURRENT_ROOM_HINTS),
                    "map_entity": first(select_entries, _MAP_HINTS),
                    "mode_entity": first(select_entries, _MODE_HINTS),
                    "maintenance_entities": sorted(
                        e.entity_id
                        for e in sensors
                        if _matches(e, _MAINTENANCE_HINTS) and (e.device_class or e.original_device_class) == "duration"
                    ),
                },
            }
        )
    robots.sort(key=lambda r: r["name"])

    persons = sorted(state.entity_id for state in hass.states.async_all("person"))
    notify = sorted(hass.services.async_services().get("notify", {}).keys())

    return {
        "floors": floors,
        "areas": areas,
        "robots": robots,
        "persons": persons,
        "notify": [n for n in notify if n not in ("send_message", "persistent_notification")],
        "names": names,
    }
