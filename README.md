# Doorbell Visits

A Home Assistant custom integration that turns Frigate person events at your doorbell into
**visits**: who came (Frigate face recognition), which way each person went, the best snapshot,
and whether it was a false detection. It also keeps track of who is at home.

**Status:** early. Tested against recorded events and a test Home Assistant.

## Requirements
- Home Assistant with the MQTT integration
- Frigate 0.18+ publishing to MQTT, with person detection (and face recognition for names)
- The Frigate integration, for snapshot links
- A camera where walking toward the door moves to the right in the picture
  (change `entering_when` under **Configure** if it is the other way)

## Install

**1.** Open the integration in your Marketplace, select **Install**, and restart if asked:

[![Open the Doorbell Visits repository in the Home Assistant Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=Amir-Yu&repository=doorbell-visits&category=integration)

**2.** Then add it:

[![Add the Doorbell Visits integration to Home Assistant.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=doorbell_visits)

Or by hand:

1. **Settings → Marketplace → Add from link**, enter `https://github.com/Amir-Yu/doorbell-visits`
   (on Home Assistant older than 2026.11: HACS → ⋮ → Custom repositories, type Integration).
2. Open **Doorbell Visits** in the list, select **Install**, and restart if Home Assistant asks.
3. **Settings → Devices & services → Add integration → Doorbell Visits**. Enter the Frigate URL; the next step
   lists Frigate's cameras to choose from, and you pick your door sensors.

Face names are matched to Home Assistant persons by name; change the map under **Configure**.

## Visits
A visit closes after 10 s without a person event (90 s at most). Each person in it gets their own
direction; the overall one is `mixed` when they differ. Someone who turns back is reported as
`out_and_back` or `came_and_left`, and presence follows the last leg.

| Item | Meaning |
|---|---|
| Event `doorbell_visits_visit_started` | `{camera, visit_id, start}` |
| Event `doorbell_visits_visit` | `direction`, `names`, `people`, `best_event_id`, `image_path`, `night`, `critical_candidate`, … |
| `sensor.doorbell_visits_<camera>_last_visit` | Direction, payload as attributes |
| `binary_sensor.doorbell_visits_<camera>_visit_in_progress` | On while a visit is open |

## Who's home
| Entity | Meaning |
|---|---|
| `sensor.doorbell_visits_<person>_presence` | home / away / unknown, with `confidence`, `source`, `since`, `conflict`, `last_crossing` |
| `sensor.doorbell_visits_people_home` | Count and names |
| `sensor.doorbell_visits_unknown_inside_estimate` | Estimate; resets at 04:00 |
| `sensor.doorbell_visits_coverage` | `partial` while an entrance has no camera |
| `binary_sensor.doorbell_visits_house_empty` | **Not for security decisions** |

Event `doorbell_visits_presence_changed` reports changes. `person.*` is only read, never changed.

- A crossing needs the door to open within 60 s; with it, confidence is high.
- While a door sensor is unknown or unavailable, or none is set, the camera alone moves
  recognized people only (medium confidence).
- The camera wins over the phone for 10 minutes, then the newer of the two wins.
- Opening a door that has no camera lets the phones take over.
- A phone that only left the Wi-Fi (the router lost it, GPS still says home) could be in
  airplane mode. It counts as away only if the camera saw an unrecognized person walk out
  within 20 minutes of the Wi-Fi loss.

## Actions
`get_visits`, `compose_notification` (waits for a visit and returns title, body, critical),
`set_presence`, `reset_unknown_estimate`.

## Options
Entrances, face-name-to-person map, door window, minimum box size and night hours, under
**Configure** on the integration.

## Notification
See [examples/notification.yaml](examples/notification.yaml).

## Tests
```bash
python3 -m unittest discover -s tests -p "test_[ap]*.py"   # logic only, no dependencies

# full, inside a Home Assistant core (Python 3.14)
uv venv -p 3.14 /tmp/dv && VIRTUAL_ENV=/tmp/dv uv pip install \
  pytest-homeassistant-custom-component==0.13.375 paho-mqtt \
  habluetooth==7.1.2 bleak==3.0.2 bleak-retry-connector==4.7.1
/tmp/dv/bin/python -m pytest
```
