"""Constants shared by the RoomFlow Vacuum integration (free of Home Assistant imports)."""

from __future__ import annotations

DOMAIN = "roomflow_vacuum"
VERSION = "0.2.0"

STORAGE_KEY = "roomflow_vacuum.config"
STATE_STORAGE_KEY = "roomflow_vacuum.state"
STORAGE_VERSION = 1
CONFIG_VERSION = 1

PANEL_URL_PATH = "roomflow-vacuum"
STATIC_URL = "/roomflow_vacuum_static"
PANEL_ELEMENT = "roomflow-vacuum-panel"
CARD_FILE = "roomflow-vacuum-card.js"

# Planning modes of a robot.
PLAN_OFF = "off"
PLAN_WINDOW = "window"  # one run with all due rooms once they are free
PLAN_OPPORTUNISTIC = "opportunistic"  # each due room as soon as it is free
PLAN_MODES = (PLAN_OFF, PLAN_WINDOW, PLAN_OPPORTUNISTIC)

# What happens to a running job when a quiet time starts.
QUIET_RETURN = "return"
QUIET_PAUSE = "pause"
QUIET_CONTINUE = "continue"
QUIET_ACTIONS = (QUIET_RETURN, QUIET_PAUSE, QUIET_CONTINUE)

QUIET_KIND_TIME = "time"
QUIET_KIND_ENTITY = "entity"
QUIET_KINDS = (QUIET_KIND_TIME, QUIET_KIND_ENTITY)

SCOPE_ALL = "all"
SCOPE_ROOMS = "rooms"
SCOPES = (SCOPE_ALL, SCOPE_ROOMS)

# States reported for a room.
ROOM_CLEANING = "cleaning"
ROOM_DONE = "done"
ROOM_SKIPPED = "skipped"
ROOM_NOT_DUE = "not_due"
ROOM_QUIET = "quiet"
ROOM_OCCUPIED = "occupied"
ROOM_UNREACHABLE = "unreachable"
ROOM_DUE = "due"
ROOM_STATES = (
    ROOM_CLEANING,
    ROOM_DONE,
    ROOM_SKIPPED,
    ROOM_NOT_DUE,
    ROOM_QUIET,
    ROOM_OCCUPIED,
    ROOM_UNREACHABLE,
    ROOM_DUE,
)

# States reported for a robot's planner.
ROBOT_OFF = "off"
ROBOT_OUTSIDE_WINDOW = "outside_window"
ROBOT_WAITING = "waiting"
ROBOT_CLEANING = "cleaning"
ROBOT_QUIET = "quiet"
ROBOT_PROBLEM = "problem"
ROBOT_DONE = "done"
ROBOT_BUSY = "busy"
ROBOT_UNAVAILABLE = "unavailable"
ROBOT_STATES = (
    ROBOT_OFF,
    ROBOT_OUTSIDE_WINDOW,
    ROBOT_WAITING,
    ROBOT_CLEANING,
    ROBOT_QUIET,
    ROBOT_PROBLEM,
    ROBOT_DONE,
    ROBOT_BUSY,
    ROBOT_UNAVAILABLE,
)

# Sources of a "room cleaned" record.
SOURCE_PLANNER = "planner"
SOURCE_MANUAL = "manual"
SOURCE_EXTERNAL = "external"
SOURCE_MARKED = "marked"
SOURCE_CALIBRATION = "calibration"

# Home Assistant vacuum activities.
VACUUM_CLEANING = "cleaning"
VACUUM_DOCKED = "docked"
VACUUM_RETURNING = "returning"
VACUUM_IDLE = "idle"
VACUUM_PAUSED = "paused"
VACUUM_ERROR = "error"

PRESENCE_DEVICE_CLASSES = ("motion", "occupancy", "presence")

# Default states of a sleep or "do not disturb" entity that count as quiet.
DEFAULT_QUIET_STATES = ("sleeping", "asleep", "on")

DEFAULT_WINDOW_START = "09:00"
DEFAULT_WINDOW_END = "18:00"
DEFAULT_EMPTY_MINUTES = 10
DEFAULT_MIN_DWELL_SECONDS = 120
DEFAULT_START_TIMEOUT = 300
DEFAULT_ABORT_SECONDS = 90
DEFAULT_STUCK_MINUTES = 10
DEFAULT_RETRIES = 1
DEFAULT_RETRY_DELAY = 60
DEFAULT_LEAD_MINUTES = 30
DEFAULT_GRACE_MINUTES = 30

# Seconds the robot gets to load another map before a job starts.
MAP_SWITCH_DELAY = 20

# Seconds a robot must stay at or on its way to the dock before a job counts as finished.
# Robots that wash their mop mid-run report "docked" or "returning" for a while and then continue.
END_SETTLE_SECONDS = 180

# Learned cleaning durations.
DEFAULT_DONE_PERCENT = 80  # share of the usual duration after which a room counts as cleaned
DURATION_SAMPLES = 5  # measured runs kept per room and cleaning mode
MIN_DONE_SECONDS = 30  # a room never counts as cleaned after less time than this
MIN_SAMPLE_SECONDS = 30  # shorter measurements are ignored (passing through, aborted)
UNKNOWN_ROOM_MINUTES = 10  # assumed duration of a room without a known duration
QUIET_FIT_BUFFER_MINUTES = 5  # margin between the expected end of a run and an upcoming quiet time
