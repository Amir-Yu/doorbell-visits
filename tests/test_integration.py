"""Run the integration inside a real Home Assistant core (no live system)."""

import asyncio
from datetime import timedelta
import json
from pathlib import Path
import shutil
from unittest.mock import patch

import aiohttp
import pytest
import yaml

pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    async_capture_events,
    async_fire_mqtt_message,
    async_fire_time_changed,
    async_mock_service,
)

DOMAIN = "doorbell_visits"
CLIENT = "custom_components.doorbell_visits.frigate.FrigateClient"
URL = {"frigate_url": "http://frigate:5000"}
FORM = {
    "camera": "doorbell",
    "door_sensor": "binary_sensor.front_door",
    "other_door_sensors": ["binary_sensor.back_door"],
}


@pytest.fixture(autouse=True)
def _enable(enable_custom_integrations):
    return


async def cameras(_self):
    return ["doorbell", "garage"]


async def create_entry(hass: HomeAssistant, form=FORM):
    """Walk both setup steps like the UI does."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], URL)
    assert result["step_id"] == "camera"
    return await hass.config_entries.flow.async_configure(result["flow_id"], form)


def record(event_id, sub=None, end=True):
    now = dt_util.utcnow().timestamp()
    return {
        "id": event_id, "camera": "doorbell", "label": "person",
        "start_time": now, "end_time": now + 5 if end else None, "sub_label": sub,
        "data": {
            "box": [0.3, 0.2, 0.3, 0.6], "top_score": 0.9,
            "path_data": [[[0.2, 0.9], now], [[0.9, 0.9], now + 4]],
        },
    }


async def send(hass, kind, event):
    async_fire_mqtt_message(
        hass, "frigate/events", json.dumps({"type": kind, "after": event})
    )
    await hass.async_block_till_done()


async def advance(hass, freezer, seconds):
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_visit_end_to_end(hass: HomeAssistant, mqtt_mock, freezer):
    events = {"a": record("a", "alex")}
    hass.config.components.add("frigate")

    async def get_event(_self, event_id):
        return events.get(event_id)

    async def version(_self):
        return "0.18.4"

    with patch(f"{CLIENT}.async_get_event", get_event), patch(
        f"{CLIENT}.async_get_version", version
    ), patch(f"{CLIENT}.async_get_cameras", cameras):
        result = await create_entry(hass)
        assert result["type"] == "create_entry"
        await hass.async_block_till_done()

        started = async_capture_events(hass, f"{DOMAIN}_visit_started")
        done = async_capture_events(hass, f"{DOMAIN}_visit")

        await send(hass, "new", events["a"])
        assert started[0].data["visit_id"] == "a"
        busy = "binary_sensor.doorbell_visits_doorbell_visit_in_progress"
        assert hass.states.get(busy).state == "on"

        await send(hass, "end", events["a"])
        await advance(hass, freezer, 9)
        assert not done
        await advance(hass, freezer, 2)

        assert done[0].data["names"] == ["Alex"]
        assert done[0].data["direction"] == "arriving"
        assert done[0].data["image_path"].endswith("/a/snapshot.jpg")
        assert hass.states.get(busy).state == "off"
        last = hass.states.get("sensor.doorbell_visits_doorbell_last_visit")
        assert last.state == "arriving"

        log = await hass.services.async_call(
            DOMAIN, "get_visits", {}, blocking=True, return_response=True
        )
        assert [v["visit_id"] for v in log["visits"]] == ["a"]

        entry = hass.config_entries.async_entries(DOMAIN)[0]
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_frigate_down_uses_mqtt_record(hass: HomeAssistant, mqtt_mock, freezer):
    async def get_event(_self, event_id):
        return None

    async def version(_self):
        return "0.18.4"

    with patch(f"{CLIENT}.async_get_event", get_event), patch(
        f"{CLIENT}.async_get_version", version
    ), patch(f"{CLIENT}.async_get_cameras", cameras):
        result = await create_entry(hass)
        assert result["type"] == "create_entry"
        await hass.async_block_till_done()
        done = async_capture_events(hass, f"{DOMAIN}_visit")

        event = record("b")
        await send(hass, "new", event)
        await send(hass, "end", event)
        await advance(hass, freezer, 11)

        assert done[0].data["direction"] == "arriving"
        assert done[0].data["image_path"] is None  # no frigate integration


async def setup(hass, events):
    async def get_event(_self, event_id):
        return events.get(event_id)

    async def version(_self):
        return "0.18.4"

    patches = [
        patch(f"{CLIENT}.async_get_event", get_event),
        patch(f"{CLIENT}.async_get_version", version),
        patch(f"{CLIENT}.async_get_cameras", cameras),
    ]
    for item in patches:
        item.start()
    result = await create_entry(hass)
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    return patches


async def call(hass, action, data=None, response=False):
    return await hass.services.async_call(
        DOMAIN, action, data or {}, blocking=True, return_response=response
    )


async def test_presence_and_notification(hass: HomeAssistant, mqtt_mock, freezer):
    front = "binary_sensor.front_door"
    service = "binary_sensor.back_door"
    hass.states.async_set("person.alex", "home")
    hass.states.async_set(front, "unknown")  # the dead sensor
    hass.states.async_set(service, "off")
    event = record("a", "alex")
    start = event["start_time"]
    event["data"]["path_data"] = [[[0.9, 0.9], start], [[0.2, 0.9], start + 4]]
    patches = await setup(hass, {"a": event})
    changes = async_capture_events(hass, f"{DOMAIN}_presence_changed")
    presence = "sensor.doorbell_visits_alex_presence"
    assert hass.states.get(presence).state == "home"
    assert hass.states.get("sensor.doorbell_visits_coverage").state == "partial"

    await send(hass, "new", event)
    waiting = asyncio.ensure_future(
        call(hass, "compose_notification", {"visit_id": "a", "who": None}, True)
    )
    await send(hass, "end", event)
    await advance(hass, freezer, 11)

    text = await waiting
    assert text["found"]
    assert text["title"] == "\U0001F6AA Alex leaving"
    state = hass.states.get(presence)
    assert (state.state, state.attributes["confidence"]) == ("away", "medium")
    assert changes[0].data["to"] == "away"

    hass.states.async_set(service, "on")
    await hass.async_block_till_done()
    assert hass.states.get(presence).state == "home"  # the phone takes over

    await call(hass, "set_presence", {"person": "person.alex", "state": "away"})
    assert hass.states.get(presence).attributes["source"] == "manual"
    await call(hass, "reset_unknown_estimate")

    missing = await call(
        hass, "compose_notification", {"visit_id": "nope", "timeout": 0}, True
    )
    assert missing == {"found": False, "reason": "timeout"}

    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert await hass.config_entries.async_unload(entry.entry_id)
    for item in patches:
        item.stop()


async def test_options_reject_bad_entrances(hass: HomeAssistant, mqtt_mock, freezer):
    patches = await setup(hass, {})
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "entrances": [{"camera": "doorbell"}],
            "people": {"Alex": "person.alex"},
            "door_window": 60,
            "min_area_percent": 1.22,
            "night_start": 2,
            "night_end": 6,
        },
    )
    assert result["errors"] == {"entrances": "invalid_entrances"}
    assert await hass.config_entries.async_unload(entry.entry_id)
    for item in patches:
        item.stop()


async def settle():
    """Let tasks run without waiting for the automation to finish."""
    for _ in range(100):
        await asyncio.sleep(0)


async def test_automation_file_sends_notification(
    hass: HomeAssistant, mqtt_mock, freezer
):
    hass.config.components.add("frigate")
    event = record("a", "alex")
    patches = await setup(hass, {"a": event})

    phone = async_mock_service(hass, "notify", "mobile_app_phone")
    path = Path(__file__).parents[1] / "examples/notification.yaml"
    config = yaml.safe_load(path.read_text())
    assert await async_setup_component(hass, "automation", {"automation": [config]})
    await hass.async_block_till_done()

    for kind in ("new", "end"):
        async_fire_mqtt_message(
            hass, "frigate/events", json.dumps({"type": kind, "after": event})
        )
        await settle()
    freezer.tick(timedelta(seconds=11))
    async_fire_time_changed(hass)
    await settle()
    await hass.async_block_till_done(wait_background_tasks=True)

    assert len(phone) == 1
    assert phone[0].data["title"] == "\U0001F3E0 Alex arriving"
    assert phone[0].data["message"] == ""
    data = phone[0].data["data"]
    assert data["attachment"]["url"] == "/api/frigate/notifications/a/snapshot.jpg"
    assert data["push"]["sound"]["critical"] == 0

    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert await hass.config_entries.async_unload(entry.entry_id)
    for item in patches:
        item.stop()


async def test_setup_offers_frigate_cameras_only(hass: HomeAssistant, mqtt_mock, freezer):
    async def version(_self):
        return "0.18.4"

    with patch(f"{CLIENT}.async_get_version", version), patch(
        f"{CLIENT}.async_get_cameras", cameras
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": "user"}
        )
        result = await hass.config_entries.flow.async_configure(result["flow_id"], URL)
        assert result["step_id"] == "camera"
        pick = next(
            key for key in result["data_schema"].schema if key == "camera"
        )
        assert pick.default() == "doorbell"
        options = result["data_schema"].schema[pick].config["options"]
        assert options == ["doorbell", "garage"]

        # A mistyped name is refused instead of watching nothing.
        with pytest.raises(Exception):
            await hass.config_entries.flow.async_configure(
                result["flow_id"], {"camera": "doorball"}
            )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"camera": "garage"}
        )
        assert result["type"] == "create_entry"
        assert result["options"]["entrances"][0]["camera"] == "garage"
        await hass.async_block_till_done()


@pytest.mark.parametrize(
    ("cams", "error"),
    [(aiohttp.ClientError("down"), "cannot_connect"), ([], "no_cameras")],
)
async def test_setup_reports_frigate_problems(hass: HomeAssistant, mqtt_mock, freezer, cams, error):
    async def version(_self):
        return "0.18.4"

    async def get_cameras(_self):
        if isinstance(cams, Exception):
            raise cams
        return cams

    with patch(f"{CLIENT}.async_get_version", version), patch(
        f"{CLIENT}.async_get_cameras", get_cameras
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": "user"}
        )
        result = await hass.config_entries.flow.async_configure(result["flow_id"], URL)
        assert result["step_id"] == "user"
        assert result["errors"] == {"base": error}


async def test_stale_gps_does_not_keep_a_person_home(hass: HomeAssistant, mqtt_mock, freezer):
    hass.states.async_set("binary_sensor.front_door", "unknown")
    hass.states.async_set("binary_sensor.back_door", "off")
    hass.states.async_set("device_tracker.alex_gps", "home", {"source_type": "gps"})
    hass.states.async_set("device_tracker.alex_wifi", "home", {"source_type": "router"})
    hass.states.async_set(
        "person.alex", "home",
        {"device_trackers": ["device_tracker.alex_gps", "device_tracker.alex_wifi"]},
    )
    events: dict = {}
    patches = await setup(hass, events)
    presence = "sensor.doorbell_visits_alex_presence"
    assert hass.states.get(presence).state == "home"

    # The router loses the phone; GPS keeps its old fix so the person stays home
    hass.states.async_set("device_tracker.alex_wifi", "not_home", {"source_type": "router"})
    await hass.async_block_till_done()
    assert hass.states.get("person.alex").state == "home"
    assert hass.states.get(presence).state == "home"  # could be airplane mode

    # The camera sees someone unrecognized walk out: now it is real
    leaving = record("b")
    start = leaving["start_time"]
    leaving["data"]["path_data"] = [[[0.9, 0.9], start], [[0.2, 0.9], start + 4]]
    events["b"] = leaving
    await send(hass, "new", leaving)
    await send(hass, "end", leaving)
    await advance(hass, freezer, 11)
    assert hass.states.get(presence).state == "away"

    hass.states.async_set("device_tracker.alex_wifi", "home", {"source_type": "router"})
    await hass.async_block_till_done()
    assert hass.states.get(presence).state == "home"
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert await hass.config_entries.async_unload(entry.entry_id)
    for item in patches:
        item.stop()
