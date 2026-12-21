"""Constants for Doorbell Visits."""

DOMAIN = "doorbell_visits"

CONF_CAMERA = "camera"
CONF_DOOR_SENSOR = "door_sensor"
CONF_OTHER_DOORS = "other_door_sensors"
CONF_CONTACT = "contact"
CONF_DIRECTION_MODE = "direction_mode"
CONF_DOOR_WINDOW = "door_window"
CONF_ENTERING_WHEN = "entering_when"
CONF_ENTRANCES = "entrances"
CONF_FRIGATE_URL = "frigate_url"
CONF_MIN_AREA = "min_area_percent"
CONF_NAME = "name"
CONF_NIGHT_END = "night_end"
CONF_NIGHT_START = "night_start"
CONF_PEOPLE = "people"

DEFAULT_FRIGATE_URL = "http://ccab4aaf-frigate-fa:5000"
# 60000 px of the 2560x1920 detect frame
DEFAULT_MIN_AREA = 1.22
DEFAULT_NIGHT_START = 2
DEFAULT_NIGHT_END = 6
DEFAULT_DOOR_WINDOW = 60
DEFAULT_CAMERA = "doorbell"
DEFAULT_ENTRANCES = [
    {"name": "Front door", "camera": DEFAULT_CAMERA},
]
DAILY_RESET_HOUR = 4

TOPIC_EVENTS = "frigate/events"
TOPIC_TRACKED = "frigate/tracked_object_update"

EVENT_VISIT_STARTED = f"{DOMAIN}_visit_started"
EVENT_VISIT = f"{DOMAIN}_visit"
EVENT_PRESENCE = f"{DOMAIN}_presence_changed"

LOG_SIZE = 300
STORAGE_VERSION = 1
SIGNAL_CAMERA = DOMAIN + "_camera_{}"
SIGNAL_HOUSE = DOMAIN + "_house"
SIGNAL_VISIT = DOMAIN + "_visit_stored"
