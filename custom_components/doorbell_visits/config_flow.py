"""Config flow for Doorbell Visits."""

from __future__ import annotations

from typing import Any

import aiohttp
import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    ObjectSelector,
    SelectSelector,
    SelectSelectorConfig,
)

from . import config
from .const import (
    CONF_CAMERA,
    CONF_DOOR_SENSOR,
    CONF_DOOR_WINDOW,
    CONF_ENTRANCES,
    CONF_FRIGATE_URL,
    CONF_MIN_AREA,
    CONF_NIGHT_END,
    CONF_NIGHT_START,
    CONF_OTHER_DOORS,
    CONF_PEOPLE,
    DEFAULT_DOOR_WINDOW,
    DEFAULT_ENTRANCES,
    DEFAULT_FRIGATE_URL,
    DEFAULT_MIN_AREA,
    DEFAULT_NIGHT_END,
    DEFAULT_NIGHT_START,
    DOMAIN,
)
from .frigate import FrigateClient

HOUR = vol.All(vol.Coerce(int), vol.Range(min=0, max=23))


def _entrances(user_input: dict[str, Any]) -> list[dict[str, Any]]:
    """Turn the setup form into the entrance list."""
    front = {
        "name": "Front door",
        "camera": user_input[CONF_CAMERA],
        "contact": user_input.get(CONF_DOOR_SENSOR),
    }
    others = [
        {"name": contact.split(".", 1)[1], "camera": None, "contact": contact}
        for contact in user_input.get(CONF_OTHER_DOORS, [])
    ]
    return [front, *others]


class DoorbellVisitsConfigFlow(ConfigFlow, domain=DOMAIN):
    """A single entry for the house."""

    VERSION = 1

    def __init__(self) -> None:
        self._url = ""
        self._cameras: list[str] = []

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for Frigate's address and read its camera list."""
        errors: dict[str, str] = {}
        if user_input is not None:
            client = FrigateClient(self.hass, user_input[CONF_FRIGATE_URL])
            try:
                await client.async_get_version()
                cameras = await client.async_get_cameras()
            except (aiohttp.ClientError, TimeoutError, ValueError):
                errors["base"] = "cannot_connect"
            else:
                if cameras:
                    self._url = user_input[CONF_FRIGATE_URL]
                    self._cameras = cameras
                    return await self.async_step_camera()
                errors["base"] = "no_cameras"

        schema = vol.Schema(
            {vol.Required(CONF_FRIGATE_URL, default=DEFAULT_FRIGATE_URL): str}
        )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
        )

    async def async_step_camera(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick the doorbell camera from Frigate's own list, and the doors."""
        if user_input is not None:
            return self.async_create_entry(
                title="Doorbell Visits",
                data={CONF_FRIGATE_URL: self._url},
                options={CONF_ENTRANCES: _entrances(user_input)},
            )

        pick = SelectSelectorConfig(options=self._cameras, custom_value=False)
        doors = EntitySelectorConfig(domain="binary_sensor")
        many = EntitySelectorConfig(domain="binary_sensor", multiple=True)
        schema = vol.Schema(
            {
                vol.Required(CONF_CAMERA, default=self._cameras[0]): SelectSelector(pick),
                vol.Optional(CONF_DOOR_SENSOR): EntitySelector(doors),
                vol.Optional(CONF_OTHER_DOORS): EntitySelector(many),
            }
        )
        return self.async_show_form(step_id="camera", data_schema=schema)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return DoorbellVisitsOptionsFlow()


class DoorbellVisitsOptionsFlow(OptionsFlow):
    """Entrances, people and thresholds."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            for key, schema in (
                (CONF_ENTRANCES, config.ENTRANCES),
                (CONF_PEOPLE, config.PEOPLE),
            ):
                try:
                    schema(user_input[key])
                except vol.Invalid:
                    errors[key] = f"invalid_{key}"
            if not errors:
                return self.async_create_entry(data=user_input)

        schema = vol.Schema(
            {
                vol.Required(CONF_ENTRANCES, default=DEFAULT_ENTRANCES): ObjectSelector(),
                vol.Required(CONF_PEOPLE, default=config.default_people(self.hass)): ObjectSelector(),
                vol.Required(CONF_DOOR_WINDOW, default=DEFAULT_DOOR_WINDOW): vol.All(
                    vol.Coerce(int), vol.Range(min=0, max=600)
                ),
                vol.Required(CONF_MIN_AREA, default=DEFAULT_MIN_AREA): vol.All(
                    vol.Coerce(float), vol.Range(min=0, max=50)
                ),
                vol.Required(CONF_NIGHT_START, default=DEFAULT_NIGHT_START): HOUR,
                vol.Required(CONF_NIGHT_END, default=DEFAULT_NIGHT_END): HOUR,
            }
        )
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                schema, user_input or self.config_entry.options
            ),
            errors=errors,
        )
