"""Coordinators for data that changes at different rates.

The host load changes each minute. The backup groups change after some hours. The
certificates change approximately one time each year.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import PbsAuthError, PbsClient, PbsError, PbsNotFoundError, PbsPermissionError
from .api.models import (
    ActiveOperations,
    BackupGroup,
    CertificateInfo,
    DatastoreConfig,
    DatastoreUsage,
    DiskInfo,
    GcStatus,
    JobStatus,
    NodeStatus,
    ServiceInfo,
    Snapshot,
    SubscriptionInfo,
    TaskInfo,
    UpdateInfo,
    VersionInfo,
)
from .const import (
    CAP_ACTIVE_OPERATIONS,
    CAP_CERTIFICATES,
    CAP_DATASTORE_CONFIG,
    CAP_DISKS,
    CAP_JOBS,
    CAP_NAMESPACES,
    CAP_NODE_STATUS,
    CAP_SERVICES,
    CAP_SUBSCRIPTION,
    CAP_TASKS,
    CAP_UPDATES,
    CONF_ALLOW_DESTRUCTIVE,
    CONF_ALLOW_WRITE,
    CONF_DATASTORES,
    LOGGER,
    SCAN_INTERVAL_FAST,
    SCAN_INTERVAL_MEDIUM,
    SCAN_INTERVAL_SLOW,
    SNAPSHOT_THROTTLE_EVERY,
    SNAPSHOT_THROTTLE_LIMIT,
    TASK_HISTORY_LIMIT,
)
from .tasks import PbsTaskTracker


class Capabilities:
    """Keeps a list of the endpoints that the token cannot read.

    This is a usual condition. It hides only the applicable entities.
    """

    def __init__(self) -> None:
        self.missing: set[str] = set()

    def mark_missing(self, capability: str, error: Exception) -> None:
        """Write only one log message for each endpoint."""
        if capability not in self.missing:
            LOGGER.warning(
                "PBS denied access to '%s' (%s). The related entities stay "
                "unavailable. PBS needs the ACL for the user and for the token",
                capability,
                error,
            )
            self.missing.add(capability)

    def mark_available(self, capability: str) -> None:
        if capability in self.missing:
            LOGGER.info("PBS access to '%s' operates again", capability)
            self.missing.discard(capability)

    def has(self, capability: str) -> bool:
        return capability not in self.missing


@dataclass(slots=True)
class GroupStats:
    """Totals for one backup group.

    The coordinator calculates them one time for the full datastore. Thus, one
    snapshot call is sufficient.
    """

    key: str
    backup_type: str
    backup_id: str
    namespace: str
    last_backup: datetime | None = None
    owner: str | None = None
    snapshot_count: int = 0
    total_size: int | None = None
    verify_ok: int = 0
    verify_failed: int = 0
    verify_none: int = 0
    protected: int = 0
    oldest: datetime | None = None
    newest: datetime | None = None
    label: str | None = None

    @property
    def verify_state(self) -> str:
        """Return the worst verification state in the group."""
        if self.verify_failed:
            return "failed"
        if self.verify_ok and not self.verify_none:
            return "ok"
        if self.verify_ok:
            return "partial"
        return "none"

    @property
    def display_name(self) -> str:
        """Return the name of the device.

        PVE writes the guest name into the snapshot comment. The type and the ID stay
        in the name, so that the user can find the guest in PVE.
        """
        if self.label:
            return f"{self.label} ({self.backup_type.upper()} {self.backup_id})"
        return f"{self.backup_type.capitalize()} {self.backup_id}"

    @property
    def age_days(self) -> float | None:
        if self.last_backup is None:
            return None
        delta = datetime.now(UTC) - self.last_backup
        return round(delta.total_seconds() / 86400, 2)


@dataclass(slots=True)
class DatastoreData:
    store: str
    config: DatastoreConfig | None = None
    gc: GcStatus | None = None
    groups: dict[str, BackupGroup] = field(default_factory=dict)
    stats: dict[str, GroupStats] = field(default_factory=dict)
    namespaces: list[str] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    snapshot_details_available: bool = False

    @property
    def group_count(self) -> int:
        return len(self.groups) or self.counts.get("groups", 0)

    @property
    def snapshot_count(self) -> int:
        if self.snapshot_details_available:
            return sum(stat.snapshot_count for stat in self.stats.values())
        return self.counts.get("snapshots", 0)

    @property
    def verify_ok(self) -> int:
        return sum(stat.verify_ok for stat in self.stats.values())

    @property
    def verify_failed(self) -> int:
        return sum(stat.verify_failed for stat in self.stats.values())

    @property
    def verify_none(self) -> int:
        return sum(stat.verify_none for stat in self.stats.values())

    @property
    def oldest_snapshot(self) -> datetime | None:
        stamps = [stat.oldest for stat in self.stats.values() if stat.oldest]
        return min(stamps) if stamps else None

    @property
    def newest_snapshot(self) -> datetime | None:
        stamps = [stat.newest for stat in self.stats.values() if stat.newest]
        return max(stamps) if stamps else None


@dataclass(slots=True)
class FastData:
    node: NodeStatus | None = None
    usage: dict[str, DatastoreUsage] = field(default_factory=dict)
    active: dict[str, ActiveOperations] = field(default_factory=dict)
    running_tasks: list[TaskInfo] = field(default_factory=list)

    def task_running(self, worker_type: str, worker_id: str | None = None) -> bool:
        """Return True while a task of this type is in progress.

        The GC endpoint cannot give this data. Its UPID is from the last completed
        run.
        """
        return any(
            task.worker_type == worker_type
            and (worker_id is None or task.worker_id_decoded == worker_id)
            for task in self.running_tasks
        )


@dataclass(slots=True)
class MediumData:
    datastores: dict[str, DatastoreData] = field(default_factory=dict)
    jobs: list[JobStatus] = field(default_factory=list)
    failed_tasks: list[TaskInfo] = field(default_factory=list)

    def failed_within(self, days: int) -> int:
        cutoff = datetime.now(UTC) - timedelta(days=days)
        return sum(
            1
            for task in self.failed_tasks
            if task.start_time is not None and task.start_time >= cutoff
        )

    def all_groups(self) -> list[tuple[str, GroupStats]]:
        return [
            (store, stats)
            for store, data in self.datastores.items()
            for stats in data.stats.values()
        ]

    @property
    def last_failed_task(self) -> TaskInfo | None:
        dated = [task for task in self.failed_tasks if task.start_time]
        if not dated:
            return None
        return max(dated, key=lambda task: task.start_time)


@dataclass(slots=True)
class SlowData:
    version: VersionInfo | None = None
    services: list[ServiceInfo] = field(default_factory=list)
    subscription: SubscriptionInfo | None = None
    updates: list[UpdateInfo] = field(default_factory=list)
    certificates: list[CertificateInfo] = field(default_factory=list)
    disks: list[DiskInfo] = field(default_factory=list)

    @property
    def expiring_certificate(self) -> CertificateInfo | None:
        dated = [cert for cert in self.certificates if cert.not_after]
        if not dated:
            return None
        return min(dated, key=lambda cert: cert.not_after)

    @property
    def failed_services(self) -> list[ServiceInfo]:
        return [
            service
            for service in self.services
            if service.is_enabled and not service.is_running
        ]

    @property
    def unhealthy_disks(self) -> list[DiskInfo]:
        return [disk for disk in self.disks if disk.is_healthy is False]


class PbsBaseCoordinator[DataT](DataUpdateCoordinator[DataT]):
    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: PbsClient,
        capabilities: Capabilities,
        *,
        name: str,
        interval: timedelta,
    ) -> None:
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name=f"{entry.title} ({name})",
            update_interval=interval,
        )
        self.client = client
        self.capabilities = capabilities
        self.entry = entry

    @property
    def stores(self) -> list[str]:
        return list(self.entry.options.get(CONF_DATASTORES) or [])

    async def _async_update_data(self) -> DataT:
        try:
            return await self._async_fetch()
        except PbsAuthError as err:
            raise ConfigEntryAuthFailed(
                "Proxmox Backup Server rejected the API token"
            ) from err
        except PbsError as err:
            raise UpdateFailed(str(err)) from err

    async def _async_fetch(self) -> DataT:
        raise NotImplementedError

    async def _guard[T](
        self, capability: str, awaitable: Awaitable[T], default: T
    ) -> T:
        """Return ``default`` if the token has no privilege for this call."""
        try:
            result = await awaitable
        except (PbsPermissionError, PbsNotFoundError) as err:
            self.capabilities.mark_missing(capability, err)
            return default
        self.capabilities.mark_available(capability)
        return result


class PbsFastCoordinator(PbsBaseCoordinator[FastData]):
    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: PbsClient,
        capabilities: Capabilities,
    ) -> None:
        super().__init__(
            hass, entry, client, capabilities, name="fast", interval=SCAN_INTERVAL_FAST
        )

    async def _async_fetch(self) -> FastData:
        stores = self.stores
        node, usage, tasks, *operations = await asyncio.gather(
            self._guard(CAP_NODE_STATUS, self.client.get_node_status(), None),
            self.client.get_datastore_usage(),
            self._guard(CAP_TASKS, self.client.get_tasks(limit=50, running=True), []),
            *[
                self._guard(
                    CAP_ACTIVE_OPERATIONS,
                    self.client.get_active_operations(store),
                    None,
                )
                for store in stores
            ],
        )
        active = {
            store: operation
            for store, operation in zip(stores, operations, strict=False)
            if operation is not None
        }
        return FastData(
            node=node,
            usage={store: usage[store] for store in stores if store in usage},
            active=active,
            running_tasks=[task for task in tasks if task.is_running],
        )


class PbsMediumCoordinator(PbsBaseCoordinator[MediumData]):
    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: PbsClient,
        capabilities: Capabilities,
    ) -> None:
        super().__init__(
            hass,
            entry,
            client,
            capabilities,
            name="medium",
            interval=SCAN_INTERVAL_MEDIUM,
        )
        self._cycle = 0
        self._snapshots_throttled = False

    @property
    def snapshots_throttled(self) -> bool:
        """Return True if the coordinator reads snapshots only one time each hour."""
        return self._snapshots_throttled

    async def _async_fetch(self) -> MediumData:
        self._cycle += 1
        fetch_snapshots = (
            not self._snapshots_throttled or self._cycle % SNAPSHOT_THROTTLE_EVERY == 1
        )

        since = int((datetime.now(UTC) - timedelta(days=7)).timestamp())
        configs, jobs, failed = await asyncio.gather(
            self._guard(CAP_DATASTORE_CONFIG, self.client.get_datastore_config(), {}),
            self._guard(CAP_JOBS, self.client.get_jobs(), []),
            self._guard(
                CAP_TASKS,
                self.client.get_tasks(
                    limit=TASK_HISTORY_LIMIT, errors=True, since=since
                ),
                [],
            ),
        )

        datastores = {
            store: await self._async_fetch_store(store, configs, fetch_snapshots)
            for store in self.stores
        }

        total_snapshots = sum(data.snapshot_count for data in datastores.values())
        if total_snapshots > SNAPSHOT_THROTTLE_LIMIT and not self._snapshots_throttled:
            self._snapshots_throttled = True
            LOGGER.info(
                "There are %s snapshots. The integration now reads them "
                "approximately one time each hour",
                total_snapshots,
            )

        return MediumData(
            datastores=datastores,
            jobs=jobs,
            failed_tasks=[task for task in failed if task.is_failed],
        )

    async def _async_fetch_store(
        self,
        store: str,
        configs: dict[str, DatastoreConfig],
        fetch_snapshots: bool,
    ) -> DatastoreData:
        namespaces, counts, gc = await asyncio.gather(
            self._guard(CAP_NAMESPACES, self.client.get_namespaces(store), [""]),
            self.client.get_datastore_counts(store),
            self.client.get_gc_status(store),
        )

        groups: dict[str, BackupGroup] = {}
        snapshots: list[Snapshot] = []
        for namespace in namespaces or [""]:
            for group in await self.client.get_groups(store, namespace):
                groups[group.key] = group
            if fetch_snapshots:
                snapshots.extend(await self.client.get_snapshots(store, namespace))

        previous = (self.data.datastores.get(store) if self.data else None) or None
        if fetch_snapshots:
            stats = _aggregate(groups, snapshots)
            details_available = True
        else:
            stats = previous.stats if previous else {}
            details_available = bool(stats)

        return DatastoreData(
            store=store,
            config=configs.get(store),
            gc=gc,
            groups=groups,
            stats=stats,
            namespaces=list(namespaces or [""]),
            counts=counts,
            snapshot_details_available=details_available,
        )


class PbsSlowCoordinator(PbsBaseCoordinator[SlowData]):
    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: PbsClient,
        capabilities: Capabilities,
    ) -> None:
        super().__init__(
            hass, entry, client, capabilities, name="slow", interval=SCAN_INTERVAL_SLOW
        )

    async def _async_fetch(self) -> SlowData:
        (
            version,
            services,
            subscription,
            updates,
            certificates,
            disks,
        ) = await asyncio.gather(
            self.client.get_version(),
            self._guard(CAP_SERVICES, self.client.get_services(), []),
            self._guard(CAP_SUBSCRIPTION, self.client.get_subscription(), None),
            self._guard(CAP_UPDATES, self.client.get_updates(), []),
            self._guard(CAP_CERTIFICATES, self.client.get_certificates(), []),
            self._guard(CAP_DISKS, self.client.get_disks(), []),
        )
        return SlowData(
            version=version,
            services=services,
            subscription=subscription,
            updates=updates,
            certificates=certificates,
            disks=disks,
        )


@dataclass(slots=True)
class PbsRuntimeData:
    client: PbsClient
    capabilities: Capabilities
    fast: PbsFastCoordinator
    medium: PbsMediumCoordinator
    slow: PbsSlowCoordinator
    tasks: PbsTaskTracker
    root_id: str

    @property
    def allow_write(self) -> bool:
        return bool(self.medium.entry.options.get(CONF_ALLOW_WRITE, False))

    @property
    def allow_destructive(self) -> bool:
        return bool(
            self.allow_write
            and self.medium.entry.options.get(CONF_ALLOW_DESTRUCTIVE, False)
        )

    def coordinator(self, source: str) -> PbsBaseCoordinator[Any]:
        return {"fast": self.fast, "medium": self.medium, "slow": self.slow}[source]


type PbsConfigEntry = ConfigEntry[PbsRuntimeData]


def _aggregate(
    groups: dict[str, BackupGroup], snapshots: list[Snapshot]
) -> dict[str, GroupStats]:
    stats: dict[str, GroupStats] = {
        key: GroupStats(
            key=key,
            backup_type=group.backup_type,
            backup_id=group.backup_id,
            namespace=group.namespace,
            last_backup=group.last_backup,
            owner=group.owner,
            label=group.comment,
        )
        for key, group in groups.items()
    }

    for snapshot in snapshots:
        key = snapshot.group_key
        if key not in stats:
            # The group is new since the first of the two calls.
            stats[key] = GroupStats(
                key=key,
                backup_type=snapshot.backup_type,
                backup_id=snapshot.backup_id,
                namespace=snapshot.namespace,
                owner=snapshot.owner,
            )
        _fold_snapshot(stats[key], snapshot)

    for stat in stats.values():
        # The first call did not contain this group. Its newest snapshot is the last
        # backup.
        if stat.last_backup is None:
            stat.last_backup = stat.newest

    return stats


def _fold_snapshot(stat: GroupStats, snapshot: Snapshot) -> None:
    stat.snapshot_count += 1
    if snapshot.size is not None:
        stat.total_size = (stat.total_size or 0) + snapshot.size
    if snapshot.protected:
        stat.protected += 1

    state = (snapshot.verify_state or "").lower()
    if state == "ok":
        stat.verify_ok += 1
    elif state:
        stat.verify_failed += 1
    else:
        stat.verify_none += 1

    stamp = snapshot.backup_time
    if stamp is None:
        return
    if stat.oldest is None or stamp < stat.oldest:
        stat.oldest = stamp
    if stat.newest is None or stamp > stat.newest:
        stat.newest = stamp
        # PVE writes the guest name into the snapshot comment.
        if snapshot.comment:
            stat.label = snapshot.comment
