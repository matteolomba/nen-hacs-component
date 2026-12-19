"""Tests for the pure parsing helpers in coordinator.py.

Payload shapes follow what the NeN API actually returns, including the
Italian decimal notation used for prices.
"""

import unittest
from datetime import date
from unittest.mock import patch

from custom_components.nen.coordinator import (
    _parse_bill,
    _parse_consumptions,
    _parse_contract,
    _parse_date,
    _parse_detail,
    _safe_float,
)


class PreviousMonthConsumptionTest(unittest.TestCase):
    @staticmethod
    def _parse(today: date, **consumptions: dict) -> dict:
        with patch("custom_components.nen.coordinator.date") as fake_date:
            fake_date.today.return_value = today
            return _parse_consumptions({"consumptions": consumptions})

    def test_past_months_aggregate_wins(self) -> None:
        parsed = self._parse(
            date(2026, 5, 15),
            pastMonths=[{"period": "2026-04", "realConsumption": 42.5}],
            g2={"data": [{"period": "2026-04-21T00:00:00.000+00:00", "value": 7.0}]},
        )

        self.assertEqual(parsed["previous_month"], 42.5)

    def test_real_past_months_format_is_understood(self) -> None:
        parsed = self._parse(
            date(2026, 12, 19),
            pastMonths=[
                {"period": "Oct, 2026", "realConsumption": "57"},
                {
                    "period": "Nov, 2026",
                    "realConsumption": "366",
                    "estimatedConsumption": "280",
                },
            ],
        )

        self.assertEqual(parsed["previous_month"], 366.0)

    def test_daily_series_is_summed_when_no_aggregate(self) -> None:
        days = [
            {"period": f"2026-04-{day:02d}T00:00:00.000+00:00", "value": 0.5}
            for day in range(1, 31)
        ]
        parsed = self._parse(date(2026, 5, 15), g2={"data": days})

        self.assertEqual(parsed["previous_month"], 15.0)

    def test_a_partial_daily_window_is_not_summed(self) -> None:
        parsed = self._parse(
            date(2026, 5, 15),
            g2={"data": [{"period": "2026-04-21T00:00:00.000+00:00", "value": 7.0}]},
        )

        self.assertIsNone(parsed["previous_month"])

    def test_a_missing_day_makes_the_daily_sum_unreliable(self) -> None:
        parsed = self._parse(
            date(2026, 5, 15),
            g2={
                "data": [
                    {"period": "2026-04-01T00:00:00.000+00:00", "value": 7.1},
                    {
                        "period": "2026-04-02T00:00:00.000+00:00",
                        "value": 9.9,
                        "isMissing": True,
                    },
                ]
            },
        )

        self.assertIsNone(parsed["previous_month"])

    def test_unusable_entries_are_skipped(self) -> None:
        days = [
            {"period": f"2026-04-{day:02d}T00:00:00.000+00:00", "value": 1.0}
            for day in range(1, 31)
        ]
        days[0] = {"period": "2026-04-01T00:00:00.000+00:00"}
        parsed = self._parse(
            date(2026, 5, 15),
            pastMonths=[{"period": "2026-04"}],
            g2={"data": days},
        )

        # The aggregate has no usable value and the day without a reading
        # leaves the month incomplete: no number is better than a wrong one.
        self.assertIsNone(parsed["previous_month"])

    def test_unparseable_periods_are_ignored(self) -> None:
        parsed = self._parse(
            date(2026, 5, 15),
            pastMonths=[{"period": "boh", "realConsumption": 42.5}],
            g2={"data": [{"period": "???", "value": 7.0}]},
        )

        self.assertIsNone(parsed["previous_month"])

    def test_no_data_leaves_it_unset(self) -> None:
        self.assertIsNone(self._parse(date(2026, 5, 15))["previous_month"])


class ConsumptionDetailsTest(unittest.TestCase):
    @staticmethod
    def _parse(today: date, payload: dict) -> dict:
        with patch("custom_components.nen.coordinator.date") as fake_date:
            fake_date.today.return_value = today
            return _parse_consumptions(payload)

    def test_previous_month_details_carry_real_and_estimated(self) -> None:
        parsed = self._parse(
            date(2026, 12, 19),
            {
                "consumptions": {
                    "pastMonths": [
                        {
                            "period": "Nov, 2026",
                            "realConsumption": "366",
                            "estimatedConsumption": "280",
                        }
                    ]
                }
            },
        )

        self.assertEqual(
            parsed["previous_month_details"],
            {"value": 366.0, "real": 366.0, "estimated": 280.0, "source": "pastMonths"},
        )

    def test_a_zero_real_month_does_not_fall_back_to_the_estimate(self) -> None:
        parsed = self._parse(
            date(2026, 12, 19),
            {
                "consumptions": {
                    "pastMonths": [
                        {
                            "period": "Nov, 2026",
                            "realConsumption": "0",
                            "estimatedConsumption": "280",
                        }
                    ]
                }
            },
        )

        self.assertEqual(parsed["previous_month"], 0.0)

    def test_peaks_readings_and_month_details_are_parsed(self) -> None:
        parsed = self._parse(
            date(2026, 5, 15),
            {
                "is2G": True,
                "isRoboActive": False,
                "annualConsumptions": {
                    "consumptionStartDate": "2026-05-01T00:00:00.000+00:00",
                    "missingValues": 2,
                    "partialValues": 15,
                    "g2EstimatedDays": 0,
                    "g2EstimatedConsumption": 0,
                    "distributorRealConsumption": 0,
                    "distributorEstimatedConsumption": 0,
                    "roboConsumption": 0,
                    "deltaPercentage": 0,
                    "maxConsumption": 3692,
                    "totalConsumption": 642.67,
                },
                "peaks": {
                    "g2Peaks": {"powerPeak": 4.408},
                    "pastMonths": [
                        {"period": "Mar, 2026", "powerPeak": "3.74"},
                        {"period": "Apr, 2026", "powerPeak": "4.86"},
                    ],
                },
                "readings": [
                    {
                        "date": "2026-04-30T02:00:00.000Z",
                        "period": "Apr, 2026",
                        "data": [{"name": "Fascia 1", "value": "4436"}],
                    },
                    {
                        "date": "2026-05-01T02:00:00.000Z",
                        "period": "May, 2026",
                        "data": [
                            {"name": "Fascia 1", "value": "4500"},
                            {"name": "Fascia 2", "value": "3957"},
                        ],
                    },
                ],
                "consumptions": {"pastMonths": [], "g2": {"data": []}},
            },
        )

        self.assertEqual(parsed["peak_current"], 4.408)
        self.assertEqual(parsed["peak_previous"], 4.86)
        self.assertEqual(
            parsed["latest_reading"],
            {
                "date": "2026-05-01T02:00:00.000Z",
                "values": {"Fascia 1": 4500.0, "Fascia 2": 3957.0},
            },
        )
        self.assertEqual(parsed["month"]["missing_values"], 2)
        self.assertEqual(parsed["month"]["partial_values"], 15)
        self.assertIs(parsed["month"]["is_2g"], True)
        self.assertIs(parsed["month"]["is_robo_active"], False)


class SafeFloatTest(unittest.TestCase):
    def test_italian_decimal_comma_is_accepted(self) -> None:
        self.assertEqual(_safe_float("0,13943"), 0.13943)

    def test_plain_numbers_pass_through(self) -> None:
        self.assertEqual(_safe_float(83.28), 83.28)
        self.assertEqual(_safe_float("29.8"), 29.8)
        self.assertEqual(_safe_float(0), 0.0)

    def test_unparseable_values_return_none(self) -> None:
        for value in (None, "", "n/a", {}, []):
            self.assertIsNone(_safe_float(value), msg=repr(value))


class ParseDateTest(unittest.TestCase):
    def test_iso_date_becomes_date_object(self) -> None:
        self.assertEqual(_parse_date("2034-10-01"), date(2034, 10, 1))

    def test_missing_or_invalid_returns_none(self) -> None:
        for value in (None, "", "01/10/2034", "not-a-date"):
            self.assertIsNone(_parse_date(value), msg=repr(value))


class ParseContractTest(unittest.TestCase):
    def test_electricity_contract(self) -> None:
        parsed = _parse_contract(
            {
                "subscriptionPrice": 83.28,
                "subscriptionDiscount": 0,
                "prospectedActivationDate": "2020-10-01",
                "renewalDate": "2034-10-01",
                "recalculationDate": "2026-10-01",
                "offerType": "EE_120",
            }
        )

        self.assertEqual(
            parsed,
            {
                "monthly_rate": 83.28,
                "monthly_rate_gross": 83.28,
                "discount": None,
                "cost_breakdown": None,
                "activation_date": date(2020, 10, 1),
                "end_date": date(2034, 10, 1),
                "recalculation_date": date(2026, 10, 1),
                "offer_type": "EE_120",
            },
        )

    def test_discount_is_subtracted_from_the_rate(self) -> None:
        parsed = _parse_contract(
            {"subscriptionPrice": 100.00, "subscriptionDiscount": -1}
        )

        self.assertEqual(parsed["monthly_rate"], 99.0)
        self.assertEqual(parsed["monthly_rate_gross"], 100.0)
        self.assertEqual(parsed["discount"], -1.0)

    def test_missing_discount_leaves_the_rate_untouched(self) -> None:
        parsed = _parse_contract({"subscriptionPrice": 29.8})

        self.assertEqual(parsed["monthly_rate"], 29.8)
        self.assertIsNone(parsed["discount"])

    def test_cost_breakdown_is_summarised(self) -> None:
        parsed = _parse_contract(
            {
                "subscriptionPrice": 83.28,
                "billDetails": [
                    {
                        "id": "notOnNeN",
                        "categoryLabel": "Che non dipendono da noi",
                        "categoryLabelValue": 35.54532973330833,
                        "expandedContent": [{"labelType": "Tasse", "value": 7.6}],
                    },
                    {
                        "id": "fixedPrice",
                        "categoryLabel": "Quota fissa",
                        "categoryLabelValue": 10,
                    },
                    {"id": "broken", "categoryLabel": "No value"},
                ],
            }
        )

        self.assertEqual(
            parsed["cost_breakdown"],
            [
                {
                    "id": "notOnNeN",
                    "label": "Che non dipendono da noi",
                    "value": 35.55,
                },
                {"id": "fixedPrice", "label": "Quota fissa", "value": 10.0},
            ],
        )

    def test_unusable_bill_details_yield_no_breakdown(self) -> None:
        for value in (None, [], {}, "nope", [1, 2]):
            self.assertIsNone(
                _parse_contract({"billDetails": value})["cost_breakdown"],
                msg=repr(value),
            )

    def test_empty_payload_yields_none_values(self) -> None:
        self.assertEqual(
            _parse_contract({}),
            {
                "monthly_rate": None,
                "monthly_rate_gross": None,
                "discount": None,
                "cost_breakdown": None,
                "activation_date": None,
                "end_date": None,
                "recalculation_date": None,
                "offer_type": None,
            },
        )


class ParseDetailTest(unittest.TestCase):
    def test_consumption_price_wins_over_price(self) -> None:
        parsed = _parse_detail(
            {
                "productVersion": {
                    "consumptionPrice": "0,13943",
                    "price": "0,129",
                    "annualFixedPrice": "121,3183",
                }
            }
        )

        self.assertEqual(parsed["unit_price"], 0.13943)
        self.assertEqual(parsed["annual_fixed_price"], 121.3183)

    def test_falls_back_to_price_when_consumption_price_missing(self) -> None:
        parsed = _parse_detail({"productVersion": {"price": "0,129"}})

        self.assertEqual(parsed["unit_price"], 0.129)
        self.assertIsNone(parsed["annual_fixed_price"])

    def test_missing_product_version(self) -> None:
        self.assertEqual(
            _parse_detail({}), {"unit_price": None, "annual_fixed_price": None}
        )


class ParseBillTest(unittest.TestCase):
    def test_full_invoice(self) -> None:
        parsed = _parse_bill(
            {
                "amount": "12,34",
                "emissionDate": "2026-04-01",
                "chargeDate": "2026-04-15",
                "status": "PAY_OK",
                "number": "2026/123",
                "residual": 0,
            }
        )

        self.assertEqual(
            parsed,
            {
                "amount": 12.34,
                "emission_date": date(2026, 4, 1),
                "charge_date": date(2026, 4, 15),
                "status": "PAY_OK",
                "number": "2026/123",
                "residual": 0.0,
            },
        )

    def test_missing_invoice_yields_empty_dict(self) -> None:
        self.assertEqual(_parse_bill(None), {})
        self.assertEqual(_parse_bill({}), {})


class ParseConsumptionsTest(unittest.TestCase):
    def test_smart_meter_readings_and_cap_percentage(self) -> None:
        parsed = _parse_consumptions(
            {
                "annualConsumptions": {
                    "totalConsumption": 1617.59,
                    "maxConsumption": 2630,
                    "deltaPercentage": 0,
                },
                "consumptions": {
                    "g2": {
                        "data": [
                            {"period": "2026-04-21T00:00:00.000+00:00", "value": 7.1},
                            {"period": "2026-04-22T00:00:00.000+00:00", "value": 8.306},
                        ]
                    }
                },
            }
        )

        self.assertEqual(parsed["ytd"], 1617.59)
        self.assertEqual(parsed["cap"], 2630.0)
        self.assertEqual(parsed["cap_usage_percentage"], 61.5)
        self.assertEqual(parsed["delta_percentage"], 0.0)
        self.assertEqual(parsed["latest_value"], 8.306)
        self.assertEqual(parsed["latest_date"], "2026-04-22T00:00:00.000+00:00")

    def test_missing_partial_and_zero_readings_are_skipped(self) -> None:
        parsed = _parse_consumptions(
            {
                "annualConsumptions": {},
                "consumptions": {
                    "g2": {
                        "data": [
                            {"period": "2026-04-20T00:00:00.000+00:00", "value": 5.0},
                            {"period": "2026-04-21T00:00:00.000+00:00", "value": 0},
                            {
                                "period": "2026-04-22T00:00:00.000+00:00",
                                "value": 9.9,
                                "isPartial": True,
                            },
                            {
                                "period": "2026-04-23T00:00:00.000+00:00",
                                "value": 9.9,
                                "isMissing": True,
                            },
                        ]
                    }
                },
            }
        )

        self.assertEqual(parsed["latest_value"], 5.0)
        self.assertEqual(parsed["latest_date"], "2026-04-20T00:00:00.000+00:00")

    def test_falls_back_to_past_months_for_non_smart_meters(self) -> None:
        parsed = _parse_consumptions(
            {
                "annualConsumptions": {"totalConsumption": 168.45},
                "consumptions": {
                    "g2": {"data": []},
                    "pastMonths": [
                        {"period": "2026-02", "realConsumption": 20.0},
                        {"period": "2026-03", "estimatedConsumption": 14.5},
                    ],
                },
            }
        )

        self.assertEqual(parsed["latest_value"], 14.5)
        self.assertEqual(parsed["latest_date"], "2026-03")

    def test_past_months_search_skips_back_over_unusable_entries(self) -> None:
        """The newest months can be empty; the search keeps walking backwards."""
        parsed = _parse_consumptions(
            {
                "annualConsumptions": {},
                "consumptions": {
                    "g2": {"data": []},
                    "pastMonths": [
                        {"period": "2026-01", "realConsumption": 31.0},
                        {"period": "2026-02", "realConsumption": 0},
                        {"period": "2026-03"},
                    ],
                },
            }
        )

        self.assertEqual(parsed["latest_value"], 31.0)
        self.assertEqual(parsed["latest_date"], "2026-01")

    def test_no_usable_past_month_leaves_the_value_unset(self) -> None:
        parsed = _parse_consumptions(
            {
                "consumptions": {
                    "g2": {"data": []},
                    "pastMonths": [{"period": "2026-03", "realConsumption": 0}],
                }
            }
        )

        self.assertIsNone(parsed["latest_value"])
        self.assertIsNone(parsed["latest_date"])

    def test_cap_percentage_is_none_without_a_cap(self) -> None:
        parsed = _parse_consumptions(
            {"annualConsumptions": {"totalConsumption": 100, "maxConsumption": 0}}
        )

        self.assertIsNone(parsed["cap_usage_percentage"])
        self.assertIsNone(parsed["latest_value"])


if __name__ == "__main__":
    unittest.main()
