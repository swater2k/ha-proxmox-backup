from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import health
from .const import CAP_DISKS, CAP_SERVICES, CONF_STALE_DAYS, DEFAULT_STALE_DAYS
from .coordinator import GroupStats, PbsConfigEntry
from .entity import PbsDatastoreEntity, PbsGroupEntity, PbsInstanceEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PbsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    runtime = entry.runtime_data
    entities: list[BinarySensorEntity] = [
        PbsConnectivitySensor(entry, runtime.fast),
        PbsServiceProblemSensor(entry, runtime.slow),
        PbsDiskProblemSensor(entry, runtime.slow),
        PbsOverallProblemSensor(entry, runtime.medium),
        PbsActionRunningSensor(entry, runtime.fast),
    ]

    for store in runtime.medium.stores:
        entities.append(PbsGcRunningSensor(entry, runtime.fast, store))
        entities.append(PbsMaintenanceSensor(entry, runtime.medium, store))
        entities.append(PbsDatastoreProblemSensor(entry, runtime.fast, store))

    async_add_entities(entities)

    known: set[tuple[str, str]] = set()

    @callback
    def _async_add_dynamic() -> None:
        medium = runtime.medium.data
        if medium is None:
            return
        new: list[BinarySensorEntity] = []
        for store, data in medium.datastores.items():
            for stats in data.stats.values():
                ident = (store, stats.key)
                if ident in known:
                    continue
                known.add(ident)
                new.append(PbsBackupStaleSensor(entry, runtime.medium, store, stats))
        if new:
            async_add_entities(new)

    _async_add_dynamic()
    entry.async_on_unload(runtime.medium.async_add_listener(_async_add_dynamic))


class PbsConnectivitySensor(PbsInstanceEntity, BinarySensorEntity):
    """Shows if the PBS API answers.

    This sensor is always available. Thus, an automation can send an alarm when the
    server is down.
    """

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_translation_key = "connectivity"

    def __init__(self, entry: PbsConfigEntry, coordinator) -> None:
        super().__init__(entry, coordinator, "connectivity")

    @property
    def available(self) -> bool:
        return True

    @property
    def is_on(self) -> bool:
        return self.coordinator.last_update_success


class PbsServiceProblemSensor(PbsInstanceEntity, BinarySensorEntity):
    """On if an enabled PBS service does not operate."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_translation_key = "service_problem"

    def __init__(self, entry: PbsConfigEntry, coordinator) -> None:
        super().__init__(entry, coordinator, "service_problem")

    @property
    def available(self) -> bool:
        return (
            super().available
            and self.entry.runtime_data.capabilities.has(CAP_SERVICES)
            and bool(self.coordinator.data.services)
        )

    @property
    def is_on(self) -> bool:
        return bool(self.coordinator.data.failed_services)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "failed_services": [
                service.service for service in self.coordinator.data.failed_services
            ]
        }


class PbsDiskProblemSensor(PbsInstanceEntity, BinarySensorEntity):
    """On if a disk reports a SMART failure."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_translation_key = "disk_problem"

    def __init__(self, entry: PbsConfigEntry, coordinator) -> None:
        super().__init__(entry, coordinator, "disk_problem")

    @property
    def available(self) -> bool:
        return (
            super().available
            and self.entry.runtime_data.capabilities.has(CAP_DISKS)
            and bool(self.coordinator.data.disks)
        )

    @property
    def is_on(self) -> bool:
        return bool(self.coordinator.data.unhealthy_disks)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "disks": [
                {
                    "name": disk.name,
                    "model": disk.model,
                    "status": disk.status,
                    "wearout": disk.wearout,
                    "used": disk.used,
                }
                for disk in self.coordinator.data.disks
            ]
        }


class PbsOverallProblemSensor(PbsInstanceEntity, BinarySensorEntity):
    """On if there is a warning or a critical problem on this PBS.

    An attribute contains the problems.
    """

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_translation_key = "overall_problem"

    def __init__(self, entry: PbsConfigEntry, coordinator) -> None:
        super().__init__(entry, coordinator, "overall_problem")

    def _findings(self) -> list[health.Finding]:
        runtime = self.entry.runtime_data
        return health.instance_findings(
            runtime.fast.data,
            runtime.medium.data,
            runtime.slow.data,
            dict(self.entry.options),
        )

    @property
    def is_on(self) -> bool:
        return bool(self._findings())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        findings = self._findings()
        return {
            "status": health.worst(findings),
            "findings": [finding.message for finding in findings],
        }


class PbsGcRunningSensor(PbsDatastoreEntity, BinarySensorEntity):
    """On while garbage collection is in progress.

    The data comes from the task list. The GC endpoint keeps the UPID of the last
    completed run.
    """

    _attr_device_class = BinarySensorDeviceClass.RUNNING
    _attr_translation_key = "gc_running"

    def __init__(self, entry: PbsConfigEntry, coordinator, store: str) -> None:
        super().__init__(entry, coordinator, store, "gc_running")

    @property
    def is_on(self) -> bool:
        return self.coordinator.data.task_running("garbage_collection", self.store)


class PbsMaintenanceSensor(PbsDatastoreEntity, BinarySensorEntity):
    _attr_translation_key = "maintenance"

    def __init__(self, entry: PbsConfigEntry, coordinator, store: str) -> None:
        super().__init__(entry, coordinator, store, "maintenance")

    @property
    def is_on(self) -> bool:
        data = self.coordinator.data.datastores.get(self.store)
        return bool(data and data.config and data.config.in_maintenance)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data.datastores.get(self.store)
        mode = data.config.maintenance_mode if data and data.config else None
        return {"mode": mode}


class PbsDatastoreProblemSensor(PbsDatastoreEntity, BinarySensorEntity):
    """On if the datastore has a problem.

    The usage comes from the fast coordinator. The other data comes from the medium
    coordinator.
    """

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_translation_key = "datastore_problem"

    def __init__(self, entry: PbsConfigEntry, coordinator, store: str) -> None:
        super().__init__(entry, coordinator, store, "problem")

    def _findings(self) -> list[health.Finding]:
        return health.datastore_findings(
            self.store,
            self.coordinator.data,
            self.entry.runtime_data.medium.data,
            dict(self.entry.options),
        )

    @property
    def is_on(self) -> bool:
        return bool(self._findings())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        findings = self._findings()
        return {
            "status": health.worst(findings),
            "reasons": [finding.message for finding in findings],
        }


class PbsBackupStaleSensor(PbsGroupEntity, BinarySensorEntity):
    """On if the newest backup of a group is older than the threshold."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_translation_key = "backup_stale"

    def __init__(
        self, entry: PbsConfigEntry, coordinator, store: str, stats: GroupStats
    ) -> None:
        super().__init__(entry, coordinator, store, stats, "backup_stale")

    @property
    def is_on(self) -> bool:
        stats = self.stats
        if stats is None:
            return False
        age = stats.age_days
        if age is None:
            return True
        return age > self.entry.options.get(CONF_STALE_DAYS, DEFAULT_STALE_DAYS)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        stats = self.stats
        return {
            "age_days": stats.age_days if stats else None,
            "threshold_days": self.entry.options.get(
                CONF_STALE_DAYS, DEFAULT_STALE_DAYS
            ),
        }


class PbsActionRunningSensor(PbsInstanceEntity, BinarySensorEntity):
    """On while an action from Home Assistant is in progress."""

    _attr_device_class = BinarySensorDeviceClass.RUNNING
    _attr_translation_key = "action_running"

    def __init__(self, entry: PbsConfigEntry, coordinator) -> None:
        super().__init__(entry, coordinator, "action_running")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            self.entry.runtime_data.tasks.async_add_listener(self.async_write_ha_state)
        )

    @property
    def is_on(self) -> bool:
        return self.entry.runtime_data.tasks.running
