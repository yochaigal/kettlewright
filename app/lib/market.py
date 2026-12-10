from __future__ import annotations

from app.lib.data import load_market
from app.lib.translations import translate_term
from typing import Any


class Market:
    def __init__(self) -> None:
        self.market = load_market()
        self.filter = ""
        self.categories: list[str] = []  # empty means all

    def set_categories(self, cats: list[Any]) -> None:
        self.categories = cats

    def set_filter(self, filter: str) -> None:
        self.filter = filter

    def get_market_items(self) -> list[dict[str, Any]]:
        items = []
        for it in self.market:
            if len(self.categories) > 0 and it["category"] not in self.categories:
                continue
            if self.filter != "" and it["name"].find(self.filter) == -1:
                continue
            items.append(it)
        return items

    def find_item_by_name(self, name: str) -> dict[str, Any] | None:
        for it in self.market:
            if it["name"] == name:
                return it
        return None

    def find_item_by_label(self, label: str) -> dict[str, Any] | None:
        """Find the item whose English or translated name the item editor submitted."""
        for it in self.market:
            if label in (it["name"], translate_term(it["name"], 'equipment')):
                return it
        return None

    def buy(self, items: list[str]) -> list[dict[str, Any]]:
        result = []
        for name in items:
            it = self.find_item_by_name(name)
            if it == None:
                continue
            item = {
                "name": name,
                "tags": [],
                "uses": 0,
                "max_uses": 0,
                "charges": 0,
                "max_charges": 0,
                "description": "",
            }
            if "tags" in it:
                item["tags"] = it["tags"]
            if "uses" in it["tags"]:
                item["uses"] = it["uses"]
            if "charges" in it["tags"]:
                item["charges"] = it["charges"]
                item["max_charges"] = it["charges"]
            if "description" in it:
                item["description"] = it["description"]
            result.append(item)
        return result
