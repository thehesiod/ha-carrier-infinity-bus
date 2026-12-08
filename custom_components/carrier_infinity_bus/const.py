"""Constants for the Carrier Infinity bus integration."""

DOMAIN = "carrier_infinity_bus"
DEFAULT_PORT = 4196
MANUFACTURER = "Carrier"

# A unit with no frames for this long is shown as unavailable.
STALE_AFTER = 120
# Reconnect when the adapter sends nothing for this long.
READ_TIMEOUT = 60
RECONNECT_MAX = 60


def signal_new(entry_id: str) -> str:
    """Dispatcher signal: (address, keys) seen for the first time."""
    return f"{DOMAIN}_{entry_id}_new"


def signal_update(entry_id: str) -> str:
    """Dispatcher signal: values or connection state changed."""
    return f"{DOMAIN}_{entry_id}_update"
