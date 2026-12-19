"""Refresh button: poll NeN again right now."""

from __future__ import annotations

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import NenDataCoordinator
from .models import subscription_identity


class NenRefreshButton(CoordinatorEntity[NenDataCoordinator], ButtonEntity):
    """Ask the coordinator to poll NeN again right now.

    One per subscription device: pressing any of them refreshes the whole
    account, the coordinator has a single data set.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "refresh"
    _attr_device_class = ButtonDeviceClass.UPDATE

    def __init__(
        self,
        coordinator: NenDataCoordinator,
        entry: ConfigEntry,
        subscription_id: str,
    ) -> None:
        super().__init__(coordinator)
        sub = coordinator.data["subscriptions"][subscription_id]
        legacy_ids = coordinator.data.get("legacy_subscription_ids", {})
        unique_prefix, device_suffix = subscription_identity(
            entry.entry_id, sub.get("utility"), subscription_id, legacy_ids
        )
        self._attr_unique_id = f"{unique_prefix}_refresh"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{entry.entry_id}_{device_suffix}")}
        )

    async def async_press(self) -> None:
        await self.coordinator.async_refresh()


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: NenDataCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        NenRefreshButton(coordinator, entry, subscription_id)
        for subscription_id in coordinator.data.get("subscriptions", {})
    )
