"""Tests for the refresh button.

`NenRefreshButton` extends `CoordinatorEntity`, which only needs a
coordinator object, so the entity is built directly.
"""

import json
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

from custom_components.nen.button import NenRefreshButton, async_setup_entry
from custom_components.nen.const import DOMAIN

SUB = {"id": "ee-1", "utility": "EE", "status": "ACTIVE"}


def make_coordinator(legacy_ids: dict | None = None) -> MagicMock:
    coordinator = MagicMock()
    coordinator.data = {
        "subscriptions": {"ee-1": SUB},
        "legacy_subscription_ids": legacy_ids
        if legacy_ids is not None
        else {"EE": "ee-1"},
    }
    coordinator.async_refresh = AsyncMock()
    return coordinator


def make_button(legacy_ids: dict | None = None) -> tuple[NenRefreshButton, MagicMock]:
    coordinator = make_coordinator(legacy_ids)
    entry = MagicMock()
    entry.entry_id = "entry"
    return NenRefreshButton(coordinator, entry, "ee-1"), coordinator


class RefreshButtonTest(unittest.IsolatedAsyncioTestCase):
    async def test_setup_adds_one_button_per_subscription(self) -> None:
        hass = MagicMock()
        hass.data = {DOMAIN: {"entry": make_coordinator()}}
        entry = MagicMock()
        entry.entry_id = "entry"
        added: list = []

        await async_setup_entry(hass, entry, added.extend)

        self.assertEqual(len(added), 1)
        self.assertIsInstance(added[0], NenRefreshButton)

    async def test_press_asks_the_coordinator_for_a_refresh(self) -> None:
        button, coordinator = make_button()

        await button.async_press()

        coordinator.async_refresh.assert_awaited_once()

    def test_legacy_subscription_keeps_the_device_suffix(self) -> None:
        button, _ = make_button()

        self.assertEqual(button.unique_id, "entry_refresh")
        self.assertEqual(button.device_info["identifiers"], {(DOMAIN, "entry_EE")})

    def test_second_subscription_gets_its_own_ids(self) -> None:
        button, _ = make_button(legacy_ids={})

        self.assertEqual(button.unique_id, "entry_ee-1_refresh")
        self.assertEqual(button.device_info["identifiers"], {(DOMAIN, "entry_ee-1")})

    def test_the_button_name_is_translated(self) -> None:
        root = Path(__file__).parent.parent / "custom_components" / "nen"

        for relative in (
            "strings.json",
            "translations/en.json",
            "translations/it.json",
        ):
            with self.subTest(file=relative):
                data = json.loads((root / relative).read_text(encoding="utf-8"))
                self.assertIn("refresh", data["button"])
