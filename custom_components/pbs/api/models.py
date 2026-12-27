"""Models for the API of Proxmox Backup Server.

PBS adds and removes fields between releases. Thus, a missing key must not cause an
error. ``raw`` keeps the full answer for the diagnostics.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any


def as_int(value: Any, default: int | None = None) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def as_float(value: Any, default: float | None = None) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def as_bool(value: Any) -> bool:
    """PBS uses 0 and 1, but also true and false."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return False


def as_timestamp(value: Any) -> datetime | None:
    """Convert a UNIX timestamp to a datetime with time zone.

    PBS uses 0 for "never".
    """
    seconds = as_int(value)
    if not seconds or seconds <= 0:
        return None
    try:
        return datetime.fromtimestamp(seconds, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return None


# These values show the lifecycle of a task, not its result.
_LIFECYCLE = {"running", "stopped"}

_ESCAPE_RE = re.compile(r"\\+x([0-9a-fA-F]{2})")


def unescape_worker_id(value: str | None) -> str | None:
    r"""Decode the worker ID in a UPID.

    Example: ``local\x2dbackup`` becomes ``local-backup``.
    """
    if not value:
        return value
    return _ESCAPE_RE.sub(lambda match: chr(int(match.group(1), 16)), value)


def percentage(used: int | None, total: int | None) -> float | None:
    if used is None or not total:
        return None
    return round(used / total * 100, 2)


@dataclass(slots=True)
class VersionInfo:
    version: str | None
    release: str | None
    repoid: str | None
    raw: dict[str, Any] = field(repr=False, default_factory=dict)

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> VersionInfo:
        return cls(
            version=raw.get("version"),
            release=raw.get("release"),
            repoid=raw.get("repoid"),
            raw=raw,
        )

    @property
    def full(self) -> str | None:
        if self.version and self.release:
            return f"{self.version}-{self.release}"
        return self.version


@dataclass(slots=True)
class NodeStatus:
    uptime: int | None
    cpu: float | None
    wait: float | None
    load: list[float]
    memory_total: int | None
    memory_used: int | None
    swap_total: int | None
    swap_used: int | None
    root_total: int | None
    root_used: int | None
    root_available: int | None
    kernel_version: str | None
    fingerprint: str | None
    raw: dict[str, Any] = field(repr=False, default_factory=dict)

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> NodeStatus:
        memory = raw.get("memory") or {}
        swap = raw.get("swap") or {}
        root = raw.get("root") or {}
        info = raw.get("info") or {}
        load = [
            value
            for value in (as_float(entry) for entry in raw.get("loadavg") or [])
            if value is not None
        ]
        root_total = as_int(root.get("total"))
        root_used = as_int(root.get("used"))
        root_avail = as_int(root.get("avail"))
        if root_used is None and root_total is not None and root_avail is not None:
            root_used = root_total - root_avail
        return cls(
            uptime=as_int(raw.get("uptime")),
            cpu=as_float(raw.get("cpu")),
            wait=as_float(raw.get("wait")),
            load=load,
            memory_total=as_int(memory.get("total")),
            memory_used=as_int(memory.get("used")),
            swap_total=as_int(swap.get("total")),
            swap_used=as_int(swap.get("used")),
            root_total=root_total,
            root_used=root_used,
            root_available=root_avail,
            kernel_version=raw.get("kversion"),
            fingerprint=info.get("fingerprint"),
            raw=raw,
        )

    @property
    def cpu_percent(self) -> float | None:
        """PBS reports a fraction from 0 to 1."""
        return None if self.cpu is None else round(self.cpu * 100, 2)

    @property
    def wait_percent(self) -> float | None:
        return None if self.wait is None else round(self.wait * 100, 2)

    @property
    def memory_percent(self) -> float | None:
        return percentage(self.memory_used, self.memory_total)

    @property
    def swap_percent(self) -> float | None:
        return percentage(self.swap_used, self.swap_total)

    @property
    def root_percent(self) -> float | None:
        return percentage(self.root_used, self.root_total)

    def load_at(self, index: int) -> float | None:
        return self.load[index] if len(self.load) > index else None


@dataclass(slots=True)
class ServiceInfo:
    service: str
    name: str | None
    state: str | None
    unit_state: str | None

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> ServiceInfo:
        return cls(
            service=raw.get("service") or raw.get("name") or "unknown",
            name=raw.get("name") or raw.get("desc"),
            state=raw.get("state"),
            unit_state=raw.get("unit-state"),
        )

    @property
    def is_running(self) -> bool:
        return (self.state or "").lower() == "running"

    @property
    def is_enabled(self) -> bool:
        return (self.unit_state or "").lower() in {"enabled", "enabled-runtime"}


@dataclass(slots=True)
class CertificateInfo:
    filename: str | None
    not_after: datetime | None
    not_before: datetime | None
    subject: str | None
    issuer: str | None

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> CertificateInfo:
        return cls(
            filename=raw.get("filename"),
            not_after=as_timestamp(raw.get("notafter")),
            not_before=as_timestamp(raw.get("notbefore")),
            subject=raw.get("subject"),
            issuer=raw.get("issuer"),
        )


@dataclass(slots=True)
class DiskInfo:
    name: str
    devpath: str | None
    model: str | None
    size: int | None
    status: str | None
    wearout: float | None
    used: str | None

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> DiskInfo:
        devpath = raw.get("devpath")
        name = raw.get("name") or (devpath.rsplit("/", 1)[-1] if devpath else "disk")
        wearout = as_float(raw.get("wearout"))
        return cls(
            name=name,
            devpath=devpath,
            model=raw.get("model"),
            size=as_int(raw.get("size")),
            status=raw.get("status"),
            wearout=wearout,
            used=raw.get("used"),
        )

    @property
    def is_healthy(self) -> bool | None:
        """Return None if the disk gives no SMART result."""
        status = (self.status or "").lower()
        if status in {"passed", "ok"}:
            return True
        if status in {"failed", "bad"}:
            return False
        return None


@dataclass(slots=True)
class SubscriptionInfo:
    status: str | None
    product_name: str | None
    message: str | None

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> SubscriptionInfo:
        return cls(
            status=(raw.get("status") or None),
            product_name=raw.get("productname"),
            message=raw.get("message"),
        )


@dataclass(slots=True)
class TaskInfo:
    upid: str
    worker_type: str | None
    worker_id: str | None
    user: str | None
    start_time: datetime | None
    end_time: datetime | None
    status: str | None
    exit_status: str | None

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> TaskInfo:
        """Read a task from one of two endpoints.

        The task list has the result in ``status`` ("OK", "WARNINGS: 3" or an error
        text). The status endpoint has the lifecycle in ``status`` ("running",
        "stopped") and the result in ``exitstatus``.
        """
        return cls(
            upid=raw.get("upid") or "",
            worker_type=raw.get("type") or raw.get("worker_type"),
            worker_id=raw.get("id") or raw.get("worker_id"),
            user=raw.get("user"),
            start_time=as_timestamp(raw.get("starttime")),
            end_time=as_timestamp(raw.get("endtime")),
            status=raw.get("status"),
            exit_status=raw.get("exitstatus"),
        )

    @property
    def worker_id_decoded(self) -> str | None:
        return unescape_worker_id(self.worker_id)

    @property
    def outcome(self) -> str | None:
        """Return the result of the task, or None if the result is not known."""
        if self.exit_status:
            return self.exit_status
        if self.status and self.status.lower() not in _LIFECYCLE:
            return self.status
        return None

    @property
    def is_running(self) -> bool:
        status = (self.status or "").lower()
        if status == "running":
            return True
        if status == "stopped" or self.exit_status:
            return False
        return self.end_time is None and not self.status

    @property
    def is_failed(self) -> bool:
        """Return True for all results other than ``OK``.

        A result with warnings (``WARNINGS: 3``) is also a failure. A task without a
        result is not a failure.
        """
        outcome = self.outcome
        return outcome is not None and not outcome.startswith("OK")

    @property
    def description(self) -> str:
        if self.worker_id:
            return f"{self.worker_type}: {self.worker_id}"
        return self.worker_type or self.upid


@dataclass(slots=True)
class UpdateInfo:
    package: str
    version: str | None
    old_version: str | None
    title: str | None

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> UpdateInfo:
        return cls(
            package=raw.get("Package") or raw.get("package") or "unknown",
            version=raw.get("Version") or raw.get("version"),
            old_version=raw.get("OldVersion") or raw.get("old_version"),
            title=raw.get("Title") or raw.get("title"),
        )


@dataclass(slots=True)
class DatastoreUsage:
    store: str
    total: int | None
    used: int | None
    available: int | None
    estimated_full: datetime | None
    error: str | None

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> DatastoreUsage:
        return cls(
            store=raw.get("store") or "",
            total=as_int(raw.get("total")),
            used=as_int(raw.get("used")),
            available=as_int(raw.get("avail")),
            estimated_full=as_timestamp(raw.get("estimated-full-date")),
            error=raw.get("error"),
        )

    @property
    def used_percent(self) -> float | None:
        return percentage(self.used, self.total)


@dataclass(slots=True)
class GcStatus:
    last_upid: str | None
    last_run_state: str | None
    last_run_endtime: datetime | None
    duration: int | None
    schedule: str | None
    next_run: datetime | None
    index_data_bytes: int | None
    disk_bytes: int | None
    removed_bytes: int | None
    pending_bytes: int | None
    still_bad: int | None
    raw: dict[str, Any] = field(repr=False, default_factory=dict)

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> GcStatus:
        return cls(
            # PBS 4.2 sets only "upid". It is the UPID of the last completed run. It
            # does not show that a run is in progress.
            last_upid=raw.get("last-run-upid") or raw.get("upid"),
            last_run_state=raw.get("last-run-state"),
            last_run_endtime=as_timestamp(raw.get("last-run-endtime")),
            duration=as_int(raw.get("duration")),
            schedule=raw.get("schedule"),
            next_run=as_timestamp(raw.get("next-run")),
            index_data_bytes=as_int(raw.get("index-data-bytes")),
            disk_bytes=as_int(raw.get("disk-bytes")),
            removed_bytes=as_int(raw.get("removed-bytes")),
            pending_bytes=as_int(raw.get("pending-bytes")),
            still_bad=as_int(raw.get("still-bad")),
            raw=raw,
        )

    @property
    def state(self) -> str:
        """Return the result of the last completed run.

        The task list shows if a run is in progress.
        """
        if not self.last_run_state:
            return "unknown"
        if self.last_run_state.startswith("OK"):
            return "ok"
        return "error"

    @property
    def deduplication_factor(self) -> float | None:
        """Return the same deduplication factor as the PBS web interface.

        This is the referenced data divided by the data on the disk.
        """
        if not self.index_data_bytes or not self.disk_bytes:
            return None
        return round(self.index_data_bytes / self.disk_bytes, 2)


@dataclass(slots=True)
class DatastoreConfig:
    name: str
    path: str | None
    comment: str | None
    gc_schedule: str | None
    maintenance_mode: str | None
    notify: str | None
    raw: dict[str, Any] = field(repr=False, default_factory=dict)

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> DatastoreConfig:
        return cls(
            name=raw.get("name") or raw.get("store") or "",
            path=raw.get("path"),
            comment=raw.get("comment"),
            gc_schedule=raw.get("gc-schedule"),
            maintenance_mode=raw.get("maintenance-mode"),
            notify=raw.get("notify"),
            raw=raw,
        )

    @property
    def in_maintenance(self) -> bool:
        return bool(self.maintenance_mode)


@dataclass(slots=True)
class ActiveOperations:
    read: int
    write: int

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> ActiveOperations:
        return cls(
            read=as_int(raw.get("read"), 0) or 0,
            write=as_int(raw.get("write"), 0) or 0,
        )


@dataclass(slots=True)
class BackupGroup:
    backup_type: str
    backup_id: str
    namespace: str
    last_backup: datetime | None
    backup_count: int
    owner: str | None
    comment: str | None

    @classmethod
    def from_api(cls, raw: dict[str, Any], namespace: str = "") -> BackupGroup:
        return cls(
            backup_type=raw.get("backup-type") or "host",
            backup_id=str(raw.get("backup-id") or ""),
            namespace=raw.get("ns") or namespace or "",
            last_backup=as_timestamp(raw.get("last-backup")),
            backup_count=as_int(raw.get("backup-count"), 0) or 0,
            owner=raw.get("owner"),
            comment=raw.get("comment"),
        )

    @property
    def key(self) -> str:
        """Return a stable ID that includes the namespace."""
        prefix = f"{self.namespace}/" if self.namespace else ""
        return f"{prefix}{self.backup_type}/{self.backup_id}"


@dataclass(slots=True)
class Snapshot:
    backup_type: str
    backup_id: str
    namespace: str
    backup_time: datetime | None
    size: int | None
    owner: str | None
    protected: bool
    comment: str | None
    verify_state: str | None

    @classmethod
    def from_api(cls, raw: dict[str, Any], namespace: str = "") -> Snapshot:
        verification = raw.get("verification") or {}
        return cls(
            backup_type=raw.get("backup-type") or "host",
            backup_id=str(raw.get("backup-id") or ""),
            namespace=raw.get("ns") or namespace or "",
            backup_time=as_timestamp(raw.get("backup-time")),
            size=as_int(raw.get("size")),
            owner=raw.get("owner"),
            protected=as_bool(raw.get("protected")),
            comment=raw.get("comment"),
            verify_state=verification.get("state"),
        )

    @property
    def group_key(self) -> str:
        prefix = f"{self.namespace}/" if self.namespace else ""
        return f"{prefix}{self.backup_type}/{self.backup_id}"


@dataclass(slots=True)
class JobStatus:
    job_id: str
    kind: str
    store: str | None
    schedule: str | None
    comment: str | None
    disabled: bool
    last_run_state: str | None
    last_run_endtime: datetime | None
    last_run_upid: str | None
    next_run: datetime | None

    @classmethod
    def from_api(cls, raw: dict[str, Any], kind: str) -> JobStatus:
        return cls(
            job_id=raw.get("id") or "",
            kind=kind,
            store=raw.get("store"),
            schedule=raw.get("schedule"),
            comment=raw.get("comment"),
            disabled=as_bool(raw.get("disable")),
            last_run_state=raw.get("last-run-state"),
            last_run_endtime=as_timestamp(raw.get("last-run-endtime")),
            last_run_upid=raw.get("last-run-upid"),
            next_run=as_timestamp(raw.get("next-run")),
        )

    @property
    def state(self) -> str:
        if self.disabled:
            return "disabled"
        if not self.last_run_state:
            return "unknown"
        if self.last_run_state.startswith("OK"):
            return "ok"
        return "error"
