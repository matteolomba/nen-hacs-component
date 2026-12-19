from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfEnergy, UnitOfPower, UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, UTILITY_ELECTRICITY, UTILITY_GAS
from .coordinator import NenDataCoordinator
from .models import subscription_identity


@dataclass(frozen=True)
class NenSensorDescription(SensorEntityDescription):
    value_fn: Callable[[dict], Any] = lambda _: None
    utility: str = UTILITY_ELECTRICITY  # UTILITY_ELECTRICITY or UTILITY_GAS


def _effective_unit_cost(sub: dict) -> float | None:
    """Monthly rate divided by the previous month's consumption.

    A rough all-in price per unit: it uses the rate actually charged, so it
    includes the fixed quota spread over the consumption.
    """
    rate = (sub.get("contract") or {}).get("monthly_rate")
    consumption = (sub.get("consumptions") or {}).get("previous_month")
    if rate is None or not consumption:
        return None
    return round(rate / consumption, 4)


ELECTRICITY_SENSORS: tuple[NenSensorDescription, ...] = (
    NenSensorDescription(
        key="ee_consumption_ytd",
        name="Monthly Consumption",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        utility=UTILITY_ELECTRICITY,
        value_fn=lambda sub: (sub.get("consumptions") or {}).get("ytd"),
    ),
    NenSensorDescription(
        key="ee_consumption_cap",
        name="Annual Cap",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=0,
        utility=UTILITY_ELECTRICITY,
        value_fn=lambda sub: (sub.get("consumptions") or {}).get("cap"),
    ),
    NenSensorDescription(
        key="ee_consumption_cap_usage",
        name="Annual Cap Usage",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="%",
        suggested_display_precision=1,
        utility=UTILITY_ELECTRICITY,
        value_fn=lambda sub: (sub.get("consumptions") or {}).get(
            "cap_usage_percentage"
        ),
    ),
    NenSensorDescription(
        key="ee_consumption_latest",
        name="Last Day Consumption",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        utility=UTILITY_ELECTRICITY,
        value_fn=lambda sub: (sub.get("consumptions") or {}).get("latest_value"),
    ),
    NenSensorDescription(
        key="ee_previous_month",
        name="Previous Month Consumption",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        utility=UTILITY_ELECTRICITY,
        value_fn=lambda sub: (sub.get("consumptions") or {}).get("previous_month"),
    ),
    NenSensorDescription(
        key="ee_peak_current",
        name="Power Peak (Current Month)",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        suggested_display_precision=2,
        utility=UTILITY_ELECTRICITY,
        value_fn=lambda sub: (sub.get("consumptions") or {}).get("peak_current"),
    ),
    NenSensorDescription(
        key="ee_peak_previous",
        name="Power Peak (Previous Month)",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        suggested_display_precision=2,
        utility=UTILITY_ELECTRICITY,
        value_fn=lambda sub: (sub.get("consumptions") or {}).get("peak_previous"),
    ),
    NenSensorDescription(
        key="ee_monthly_rate",
        name="Monthly Rate",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="EUR",
        suggested_display_precision=2,
        utility=UTILITY_ELECTRICITY,
        value_fn=lambda sub: sub.get("contract", {}).get("monthly_rate"),
    ),
    NenSensorDescription(
        key="ee_unit_price",
        name="Unit Price",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="EUR/kWh",
        suggested_display_precision=4,
        utility=UTILITY_ELECTRICITY,
        value_fn=lambda sub: sub.get("detail", {}).get("unit_price"),
    ),
    NenSensorDescription(
        key="ee_effective_unit_cost",
        name="Effective Unit Cost",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="EUR/kWh",
        suggested_display_precision=4,
        utility=UTILITY_ELECTRICITY,
        value_fn=_effective_unit_cost,
    ),
    NenSensorDescription(
        key="ee_last_bill_date",
        name="Last Bill Date",
        device_class=SensorDeviceClass.DATE,
        utility=UTILITY_ELECTRICITY,
        value_fn=lambda sub: sub.get("last_bill", {}).get("emission_date"),
    ),
    NenSensorDescription(
        key="ee_last_bill_charge_date",
        name="Last Bill Charge Date",
        device_class=SensorDeviceClass.DATE,
        utility=UTILITY_ELECTRICITY,
        value_fn=lambda sub: sub.get("last_bill", {}).get("charge_date"),
    ),
    NenSensorDescription(
        key="ee_last_bill_status",
        name="Last Bill Status",
        utility=UTILITY_ELECTRICITY,
        value_fn=lambda sub: sub.get("last_bill", {}).get("status"),
    ),
)

GAS_SENSORS: tuple[NenSensorDescription, ...] = (
    NenSensorDescription(
        key="ga_consumption_ytd",
        name="Monthly Consumption",
        device_class=SensorDeviceClass.GAS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        suggested_display_precision=2,
        utility=UTILITY_GAS,
        value_fn=lambda sub: (sub.get("consumptions") or {}).get("ytd"),
    ),
    NenSensorDescription(
        key="ga_consumption_latest",
        name="Last Month Consumption",
        device_class=SensorDeviceClass.GAS,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        suggested_display_precision=2,
        utility=UTILITY_GAS,
        value_fn=lambda sub: (sub.get("consumptions") or {}).get("latest_value"),
    ),
    NenSensorDescription(
        key="ga_previous_month",
        name="Previous Month Consumption",
        device_class=SensorDeviceClass.GAS,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        suggested_display_precision=2,
        utility=UTILITY_GAS,
        value_fn=lambda sub: (sub.get("consumptions") or {}).get("previous_month"),
    ),
    NenSensorDescription(
        key="ga_monthly_rate",
        name="Monthly Rate",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="EUR",
        suggested_display_precision=2,
        utility=UTILITY_GAS,
        value_fn=lambda sub: sub.get("contract", {}).get("monthly_rate"),
    ),
    NenSensorDescription(
        key="ga_unit_price",
        name="Unit Price",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="EUR/m³",
        suggested_display_precision=4,
        utility=UTILITY_GAS,
        value_fn=lambda sub: sub.get("detail", {}).get("unit_price"),
    ),
    NenSensorDescription(
        key="ga_effective_unit_cost",
        name="Effective Unit Cost",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="EUR/m³",
        suggested_display_precision=4,
        utility=UTILITY_GAS,
        value_fn=_effective_unit_cost,
    ),
    NenSensorDescription(
        key="ga_last_bill_date",
        name="Last Bill Date",
        device_class=SensorDeviceClass.DATE,
        utility=UTILITY_GAS,
        value_fn=lambda sub: sub.get("last_bill", {}).get("emission_date"),
    ),
    NenSensorDescription(
        key="ga_last_bill_charge_date",
        name="Last Bill Charge Date",
        device_class=SensorDeviceClass.DATE,
        utility=UTILITY_GAS,
        value_fn=lambda sub: sub.get("last_bill", {}).get("charge_date"),
    ),
    NenSensorDescription(
        key="ga_last_bill_status",
        name="Last Bill Status",
        utility=UTILITY_GAS,
        value_fn=lambda sub: sub.get("last_bill", {}).get("status"),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: NenDataCoordinator = hass.data[DOMAIN][entry.entry_id]
    subscriptions = coordinator.data.get("subscriptions", {})

    entities: list[NenSensor] = []
    for subscription_id, sub in subscriptions.items():
        descriptions = {
            UTILITY_ELECTRICITY: ELECTRICITY_SENSORS,
            UTILITY_GAS: GAS_SENSORS,
        }.get(sub.get("utility"), ())
        for desc in descriptions:
            entities.append(NenSensor(coordinator, entry, desc, subscription_id))

    async_add_entities(entities)


class NenSensor(CoordinatorEntity[NenDataCoordinator], SensorEntity):
    entity_description: NenSensorDescription
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: NenDataCoordinator,
        entry: ConfigEntry,
        description: NenSensorDescription,
        subscription_id: str,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        # The description's key doubles as its translation key: strings.json
        # holds the localised names under entity.sensor.<key>.
        self._attr_translation_key = description.key
        self._subscription_id = subscription_id

        legacy_ids = coordinator.data.get("legacy_subscription_ids", {})
        unique_prefix, device_suffix = subscription_identity(
            entry.entry_id,
            description.utility,
            subscription_id,
            legacy_ids,
        )
        self._attr_unique_id = f"{unique_prefix}_{description.key}"

        utility_key = (
            "electricity" if description.utility == UTILITY_ELECTRICITY else "gas"
        )
        sub = coordinator.data["subscriptions"][subscription_id]
        location = sub.get("home_name") or sub.get("home_address") or sub.get("pod")
        same_utility = [
            item
            for item in coordinator.data["subscriptions"].values()
            if item.get("utility") == description.utility
        ]
        with_location = len(same_utility) > 1 and location
        device_key = f"{utility_key}_with_location" if with_location else utility_key
        placeholders = {"location": location} if with_location else None
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{entry.entry_id}_{device_suffix}")},
            translation_key=device_key,
            translation_placeholders=placeholders,
            configuration_url="https://nen.it",
        )

    @property
    def _subscription(self) -> dict:
        return self.coordinator.data["subscriptions"].get(self._subscription_id, {})

    @property
    def native_value(self) -> Any:
        return self.entity_description.value_fn(self._subscription)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        sub = self._subscription
        attrs: dict[str, Any] = {}

        attrs["home"] = sub.get("home_name")
        attrs["address"] = sub.get("home_address")
        attrs["pod"] = sub.get("pod")
        attrs["contract_status"] = sub.get("status")

        if self.entity_description.key.endswith("_ytd"):
            consumptions = sub.get("consumptions") or {}
            attrs["latest_date"] = consumptions.get("latest_date")
            for name, value in (consumptions.get("month") or {}).items():
                attrs[name] = value
            reading = consumptions.get("latest_reading") or {}
            attrs["reading_date"] = reading.get("date")
            for name, value in (reading.get("values") or {}).items():
                attrs[f"reading_{name}"] = value

        if self.entity_description.key.endswith("_cap_usage"):
            consumptions = sub.get("consumptions") or {}
            attrs["delta_percentage"] = consumptions.get("delta_percentage")

        if self.entity_description.key.endswith("_previous_month"):
            details = (sub.get("consumptions") or {}).get(
                "previous_month_details"
            ) or {}
            attrs["real_consumption"] = details.get("real")
            attrs["estimated_consumption"] = details.get("estimated")
            attrs["source"] = details.get("source")

        if self.entity_description.key.endswith("_effective_unit_cost"):
            attrs["monthly_rate"] = (sub.get("contract") or {}).get("monthly_rate")
            attrs["previous_month_consumption"] = (sub.get("consumptions") or {}).get(
                "previous_month"
            )

        if "monthly_rate" in self.entity_description.key:
            contract = sub.get("contract", {})
            attrs["contract_activation_date"] = contract.get("activation_date")
            attrs["contract_end_date"] = contract.get("end_date")
            attrs["contract_recalculation_date"] = contract.get("recalculation_date")
            attrs["offer_type"] = contract.get("offer_type")
            attrs["rate_before_discount"] = contract.get("monthly_rate_gross")
            attrs["discount"] = contract.get("discount")
            attrs["cost_breakdown"] = contract.get("cost_breakdown")

        if "last_bill" in self.entity_description.key:
            last_bill = sub.get("last_bill") or {}
            attrs["amount"] = last_bill.get("amount")
            attrs["number"] = last_bill.get("number")
            attrs["residual"] = last_bill.get("residual")

        return {k: v for k, v in attrs.items() if v is not None}
