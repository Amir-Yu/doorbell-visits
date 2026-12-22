"""Small client for the Frigate REST API."""

from __future__ import annotations

import logging

import aiohttp

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

_LOGGER = logging.getLogger(__name__)
TIMEOUT = aiohttp.ClientTimeout(total=10)


class FrigateClient:
    """Read events from Frigate."""

    def __init__(self, hass: HomeAssistant, url: str) -> None:
        self._session = async_get_clientsession(hass)
        self._url = url.rstrip("/")

    async def async_get_version(self) -> str:
        """Return the Frigate version. Raises if unreachable."""
        async with self._session.get(
            f"{self._url}/api/version", timeout=TIMEOUT, raise_for_status=True
        ) as response:
            return await response.text()

    async def async_get_cameras(self) -> list[str]:
        """Return the camera names Frigate knows. Raises if unreadable."""
        async with self._session.get(
            f"{self._url}/api/config", timeout=TIMEOUT, raise_for_status=True
        ) as response:
            cameras = (await response.json()).get("cameras")
        if not isinstance(cameras, dict):
            raise ValueError("Frigate config has no cameras")
        return sorted(cameras)

    async def async_get_event(self, event_id: str) -> dict | None:
        """Return one event, or None if it cannot be read."""
        try:
            async with self._session.get(
                f"{self._url}/api/events/{event_id}",
                timeout=TIMEOUT,
                raise_for_status=True,
            ) as response:
                return await response.json()
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            _LOGGER.warning("Cannot read Frigate event %s: %s", event_id, err)
            return None
