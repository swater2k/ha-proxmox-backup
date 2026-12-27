"""Base classes for the entities.

Devices: PBS instance -> datastore -> backup group. ``via_device`` connects each level
to the level above it.
"""

from __future__ import annotations

from typing import Any

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER, MODEL_DATASTORE, MODEL_GROUP, MODEL_SERVER
from .coordinator import GroupStats, PbsBaseCoordinator, PbsConfigEntry, PbsRuntimeData


def instance_device_info(entry: PbsConfigEntry) -> DeviceInfo:
    runtime = entry.runtime_data
    version = runtime.slow.data.version if runtime.slow.data else None
    return DeviceInfo(
        identifiers={(DOMAIN, runtime.root_id)},
        name=entry.title,
        manufacturer=MANUFACTURER,
        model=MODEL_SERVER,
        sw_version=version.full if version else None,
        configuration_url=runtime.client.base_url,
    )


def datastore_device_id(runtime: PbsRuntimeData, store: str) -> str:
    return f"{runtime.root_id}_datastore_{store}"


def datastore_device_info(entry: PbsConfigEntry, store: str) -> DeviceInfo:
    runtime = entry.runtime_data
    return DeviceInfo(
        identifiers={(DOMAIN, datastore_device_id(runtime, store))},
        name=f"Datastore {store}",
        manufacturer=MANUFACTURER,
        model=MODEL_DATASTORE,
        via_device=(DOMAIN, runtime.root_id),
    )


def group_device_id(runtime: PbsRuntimeData, store: str, key: str) -> str:
    return f"{runtime.root_id}_group_{store}_{key}"


def group_device_info(
    entry: PbsConfigEntry, store: str, stats: GroupStats
) -> DeviceInfo:
    runtime = entry.runtime_data
    return DeviceInfo(
        identifiers={(DOMAIN, group_device_id(runtime, store, stats.key))},
        name=stats.display_name,
        manufacturer=MANUFACTURER,
        model=MODEL_GROUP,
        via_device=(DOMAIN, datastore_device_id(runtime, store)),
    )


class PbsInstanceEntity(CoordinatorEntity[PbsBaseCoordinator[Any]]):
    _attr_has_entity_name = True

    def __init__(
        self,
        entry: PbsConfigEntry,
        coordinator: PbsBaseCoordinator[Any],
        key: str,
    ) -> None:
        super().__init__(coordinator)
        self.entry = entry
        self._attr_unique_id = f"{entry.runtime_data.root_id}_{key}"
        self._attr_device_info = instance_device_info(entry)


class PbsDatastoreEntity(CoordinatorEntity[PbsBaseCoordinator[Any]]):
    _attr_has_entity_name = True

    def __init__(
        self,
        entry: PbsConfigEntry,
        coordinator: PbsBaseCoordinator[Any],
        store: str,
        key: str,
    ) -> None:
        super().__init__(coordinator)
        self.entry = entry
        self.store = store
        self._attr_unique_id = f"{entry.runtime_data.root_id}_datastore_{store}_{key}"
        self._attr_device_info = datastore_device_info(entry, store)


class PbsGroupEntity(CoordinatorEntity[PbsBaseCoordinator[Any]]):
    """The group key includes the namespace.

    Thus, two guests with the same VMID in different namespaces have different
    devices.
    """

    _attr_has_entity_name = True

    def __init__(
        self,
        entry: PbsConfigEntry,
        coordinator: PbsBaseCoordinator[Any],
        store: str,
        stats: GroupStats,
        key: str,
    ) -> None:
        super().__init__(coordinator)
        self.entry = entry
        self.store = store
        self.group_key = stats.key
        self._attr_unique_id = (
            f"{entry.runtime_data.root_id}_group_{store}_{stats.key}_{key}"
        )
        self._attr_device_info = group_device_info(entry, store, stats)

    @property
    def stats(self) -> GroupStats | None:
        data = self.coordinator.data.datastores.get(self.store)
        return data.stats.get(self.group_key) if data else None

    @property
    def available(self) -> bool:
        return super().available and self.stats is not None
