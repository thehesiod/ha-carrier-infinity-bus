"""Listens to the ABCD bus through a TCP serial adapter. Read-only: it never writes to the socket."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send

from .const import READ_TIMEOUT, RECONNECT_MAX, STALE_AFTER, signal_new, signal_update
from .protocol import FrameParser, decode

_LOGGER = logging.getLogger(__name__)


@dataclass
class Unit:
    """Latest decoded values for one indoor or outdoor unit."""

    address: int
    values: dict[str, Any] = field(default_factory=dict)
    info: dict[str, str] = field(default_factory=dict)
    last_seen: float = 0.0

    @property
    def fresh(self) -> bool:
        return time.monotonic() - self.last_seen < STALE_AFTER


async def probe(host: str, port: int, timeout: float = 15) -> bool:
    """True when the adapter sends at least one CRC-valid frame within timeout."""
    reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), 10)
    try:
        parser = FrameParser()
        end = time.monotonic() + timeout
        while (left := end - time.monotonic()) > 0:
            chunk = await asyncio.wait_for(reader.read(4096), left)
            if not chunk:
                return False
            if parser.feed(chunk):
                return True
        return False
    except TimeoutError:
        return False
    finally:
        writer.close()


class InfinityBus:
    """Keeps a connection to the adapter open and decodes everything it hears."""

    def __init__(self, hass: HomeAssistant, entry_id: str, host: str, port: int) -> None:
        self.hass = hass
        self.entry_id = entry_id
        self.host = host
        self.port = port
        self.units: dict[int, Unit] = {}
        self.connected = False
        self.frames = 0
        self.last_frame: float = 0.0
        self._parser = FrameParser()
        self._task: asyncio.Task | None = None

    @callback
    def start(self) -> None:
        self._task = self.hass.async_create_background_task(self._run(), f"carrier_infinity_bus {self.host}")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    async def _run(self) -> None:
        delay = 1
        while True:
            writer = None
            try:
                reader, writer = await asyncio.wait_for(asyncio.open_connection(self.host, self.port), 10)
                _LOGGER.info("Connected to %s:%s", self.host, self.port)
                self._parser = FrameParser()
                connected_at = time.monotonic()
                while True:
                    # Each read only gets the time left before the valid-frame deadline, so garbage traffic can't
                    # stretch it: no CRC-valid frame for READ_TIMEOUT means the bus is gone.
                    remaining = READ_TIMEOUT - (time.monotonic() - max(self.last_frame, connected_at))
                    if remaining <= 0:
                        raise ConnectionError("no valid frames from the adapter")
                    chunk = await asyncio.wait_for(reader.read(4096), remaining)
                    if not chunk:
                        raise ConnectionError("adapter closed the connection")
                    if self._handle(chunk):
                        delay = 1
                        self._set_connected(True)
            except asyncio.CancelledError:
                raise
            except (OSError, TimeoutError, ConnectionError) as err:
                _LOGGER.debug("Bus connection to %s:%s: %s", self.host, self.port, err)
            finally:
                if writer:
                    writer.close()
            self._set_connected(False)
            await asyncio.sleep(delay)
            delay = min(delay * 2, RECONNECT_MAX)

    def _set_connected(self, value: bool) -> None:
        if self.connected != value:
            self.connected = value
            if not value:
                _LOGGER.warning("Lost the bus connection to %s:%s; retrying", self.host, self.port)
            async_dispatcher_send(self.hass, signal_update(self.entry_id))

    def _handle(self, chunk: bytes) -> bool:
        frames = self._parser.feed(chunk)
        if not frames:
            return False
        now = time.monotonic()
        self.frames += len(frames)
        self.last_frame = now
        changed = False
        for frame in frames:
            decoded = decode(frame)
            if decoded is None:
                continue
            addr, values = decoded
            unit = self.units.get(addr)
            if unit is None:
                unit = self.units[addr] = Unit(addr)
            was_fresh = unit.fresh
            # Thermostat writes are addressed to the unit; only its own replies prove it is alive.
            if frame.src == addr:
                unit.last_seen = now
            if info := values.pop("device_info", None):
                merged = {**unit.info, **info}
                if merged != unit.info:
                    unit.info = merged
                    changed = True
            new = [k for k in values if k not in unit.values]
            if any(unit.values.get(k) != v for k, v in values.items()) or not was_fresh:
                changed = True
            unit.values.update(values)
            if new:
                async_dispatcher_send(self.hass, signal_new(self.entry_id), addr, new)
        if changed:
            async_dispatcher_send(self.hass, signal_update(self.entry_id))
        return True

    def diagnostics(self) -> dict[str, Any]:
        return {
            "connected": self.connected,
            "frames": self.frames,
            "bad_bytes": self._parser.bad_bytes,
            "units": {
                f"{a:02x}": {"info": dict(u.info), "values": dict(u.values), "fresh": u.fresh}
                for a, u in self.units.items()
            },
        }
