from __future__ import annotations

import logging
from datetime import timedelta
from typing import Final

DOMAIN: Final = "pbs"
LOGGER: Final = logging.getLogger(__package__)

MANUFACTURER: Final = "Proxmox"
MODEL_SERVER: Final = "Proxmox Backup Server"
MODEL_DATASTORE: Final = "PBS Datastore"
MODEL_GROUP: Final = "PBS Backup Group"

CONF_TOKEN_ID: Final = "token_id"
CONF_TOKEN_SECRET: Final = "token_secret"
CONF_DATASTORES: Final = "datastores"

CONF_STALE_DAYS: Final = "stale_days"
CONF_USAGE_WARNING: Final = "usage_warning"
CONF_USAGE_CRITICAL: Final = "usage_critical"
CONF_GC_WARNING_DAYS: Final = "gc_warning_days"
CONF_ALLOW_WRITE: Final = "allow_write"
CONF_ALLOW_DESTRUCTIVE: Final = "allow_destructive"

DEFAULT_PORT: Final = 8007
DEFAULT_VERIFY_SSL: Final = False
DEFAULT_STALE_DAYS: Final = 2
DEFAULT_USAGE_WARNING: Final = 80
DEFAULT_USAGE_CRITICAL: Final = 90
DEFAULT_GC_WARNING_DAYS: Final = 3

SCAN_INTERVAL_FAST: Final = timedelta(seconds=60)
SCAN_INTERVAL_MEDIUM: Final = timedelta(minutes=5)
SCAN_INTERVAL_SLOW: Final = timedelta(hours=6)

# With more snapshots than this limit, the integration reads the snapshots
# approximately one time each hour. This keeps the load on PBS low.
SNAPSHOT_THROTTLE_LIMIT: Final = 1500
SNAPSHOT_THROTTLE_EVERY: Final = 12

# The values are days.
FAILED_TASK_WINDOWS: Final = {"24h": 1, "7d": 7}
TASK_HISTORY_LIMIT: Final = 500

SERVICE_RUN_GC: Final = "run_garbage_collection"
SERVICE_VERIFY: Final = "verify"
SERVICE_PRUNE: Final = "prune"
SERVICE_FORGET_GROUP: Final = "forget_group"
SERVICE_FORGET_SNAPSHOT: Final = "forget_snapshot"
SERVICE_SET_PROTECTED: Final = "set_protected"

EVENT_TASK_FINISHED: Final = "pbs_task_finished"
EVENT_DESTRUCTIVE_ACTION: Final = "pbs_destructive_action"

TASK_POLL_INTERVAL: Final = timedelta(seconds=15)

# PBS has no "none" mode. This value clears the maintenance mode.
MAINTENANCE_OFF: Final = "none"
MAINTENANCE_MODES: Final = [MAINTENANCE_OFF, "read-only", "offline"]

KEEP_WINDOWS: Final = ("last", "hourly", "daily", "weekly", "monthly", "yearly")

# Names of the endpoints that need special privileges.
CAP_NODE_STATUS: Final = "node_status"
CAP_SERVICES: Final = "services"
CAP_SUBSCRIPTION: Final = "subscription"
CAP_UPDATES: Final = "updates"
CAP_CERTIFICATES: Final = "certificates"
CAP_DISKS: Final = "disks"
CAP_TASKS: Final = "tasks"
CAP_JOBS: Final = "jobs"
CAP_ACTIVE_OPERATIONS: Final = "active_operations"
CAP_DATASTORE_CONFIG: Final = "datastore_config"
CAP_NAMESPACES: Final = "namespaces"
