"""Diagnostics: connection state and the latest decoded values per unit."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from . import InfinityBusConfigEntry


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: InfinityBusConfigEntry) -> dict[str, Any]:
    data = entry.runtime_data.diagnostics()
    for unit in data["units"].values():
        if "serial" in unit["info"]:
            unit["info"]["serial"] = "**REDACTED**"
    return data
