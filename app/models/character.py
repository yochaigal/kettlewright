from __future__ import annotations

import json
from datetime import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from kettlewright import system

from .game_stats import SystemStats
from .globals import Model, db

if TYPE_CHECKING:
    from .companion import Companion
    from .user import User
from .types import Container, Item, JSONText, LenientInteger, json_dict, json_list

BACKGROUND_FIELDS = (
    'background_table1_question',
    'background_table1_answer',
    'background_table2_question',
    'background_table2_answer',
)

# Rules edition a character was made with. Barebones characters have no bonds,
# omens or background tables, so their sheets leave those sections out.
EDITION_SECOND = '2e'
EDITION_BAREBONES = 'barebones'
EDITIONS = (EDITION_SECOND, EDITION_BAREBONES)


class Character(SystemStats, Model):
    __tablename__ = 'characters'
    __table_args__ = (db.Index('ix_characters_owner_url_name', 'owner', 'url_name'),)

    id: Mapped[int] = mapped_column(db.Integer, primary_key=True)
    url_name: Mapped[str | None] = mapped_column(db.String(100))
    owner: Mapped[int | None] = mapped_column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'))
    owner_username: Mapped[str | None] = mapped_column(db.String(100))
    created_at: Mapped[datetime | None] = mapped_column(db.DateTime(timezone=True), server_default=func.now())

    name: Mapped[str] = mapped_column(db.String(64), nullable=False)
    background: Mapped[str] = mapped_column(db.String(64), nullable=False)
    custom_name: Mapped[str | None] = mapped_column(db.String(64))
    custom_background: Mapped[str | None] = mapped_column(db.String(64))
    strength: Mapped[int | None] = mapped_column(db.Integer)
    strength_max: Mapped[int | None] = mapped_column(db.Integer)
    dexterity: Mapped[int | None] = mapped_column(db.Integer)
    dexterity_max: Mapped[int | None] = mapped_column(db.Integer)
    willpower: Mapped[int | None] = mapped_column(db.Integer)
    willpower_max: Mapped[int | None] = mapped_column(db.Integer)
    hp: Mapped[int | None] = mapped_column(db.Integer)
    hp_max: Mapped[int | None] = mapped_column(db.Integer)
    deprived: Mapped[bool | None] = mapped_column(db.Boolean)
    panicked: Mapped[bool | None] = mapped_column(db.Boolean)
    dead: Mapped[bool] = mapped_column(db.Boolean, nullable=False, default=False, server_default='0')
    items: Mapped[str | None] = mapped_column(db.String)
    containers: Mapped[str | None] = mapped_column(db.String)
    gold: Mapped[int | None] = mapped_column(
        LenientInteger
    )  # Old rows may hold text here (#600): it reads as a number.
    description: Mapped[str | None] = mapped_column(db.String(2000))
    traits: Mapped[str | None] = mapped_column(db.String(2000))
    notes: Mapped[str | None] = mapped_column(db.String(2000))
    background_table1_question: Mapped[str | None] = mapped_column(db.String(2000))
    background_table1_answer: Mapped[str | None] = mapped_column(db.String(2000))
    background_table2_question: Mapped[str | None] = mapped_column(db.String(2000))
    background_table2_answer: Mapped[str | None] = mapped_column(db.String(2000))

    bonds: Mapped[str | None] = mapped_column(db.String(2000))
    scars: Mapped[str | None] = mapped_column(db.String(2000))
    omens: Mapped[str | None] = mapped_column(db.String(2000))
    custom_image: Mapped[bool | None] = mapped_column(db.Boolean)
    image_url: Mapped[str | None] = mapped_column(db.String(512))
    armor: Mapped[str | None] = mapped_column(db.String(16))
    # The scars picked from the table (#553), as JSON: each pending until the player applies its effect, then the
    # summary of what was rolled and changed (app/lib/scars.py).
    scar_effects: Mapped[str] = mapped_column(db.Text, nullable=False, default='[]', server_default='[]')
    # Stats of the game system that have no column of their own (#487; see game_stats.py).
    system_stats: Mapped[str] = mapped_column(db.Text, nullable=False, default='{}', server_default='{}')
    # The game system's creation choices and the sheet's lists (kettlewright, #487): JSON, see app/lib/sheet_lists.py.
    system_choices: Mapped[str] = mapped_column(db.Text, nullable=False, default='{}', server_default='{}')
    sheet_lists: Mapped[str] = mapped_column(db.Text, nullable=False, default='{}', server_default='{}')
    party_code: Mapped[str | None] = mapped_column(db.String(64))
    party_id: Mapped[int | None] = mapped_column(db.Integer, index=True)
    edition: Mapped[str] = mapped_column(
        db.String(16), nullable=False, default=EDITION_SECOND, server_default=EDITION_SECOND
    )

    # Typed views of the JSON columns (types.py).
    item_list = JSONText[list[Item]]('items', json_list)
    container_list = JSONText[list[Container]]('containers', json_list)

    if TYPE_CHECKING:  # Made by backrefs on the other models.
        character_owner: Mapped[User | None]
        pets: Mapped[list[Companion]]

    def to_dict(self) -> dict[str, Any]:  # convert to python dictionary
        return {
            'id': self.id,
            'url_name': self.url_name,
            'owner': self.owner,
            'owner_username': self.owner_username,
            'created_at': self.created_at,
            'name': self.name,
            'background': self.background,
            'strength': self.strength,
            'strength_max': self.strength_max,
        }

    @property
    def is_barebones(self) -> bool:
        return self.edition == EDITION_BAREBONES

    def __repr__(self) -> str:
        return f'<Character {self.name}>'

    # The rules below are the game system's (kettlewright, #487): the one the instance plays.

    def active_conditions(self) -> tuple[str, ...]:
        return tuple(key for key in system().condition_keys if getattr(self, key, False))

    # HP that counts right now, and its maximum (Cairn: 0 with a full inventory or Panicked).
    def hpValue(self) -> list[int | None]:
        return [
            system().effective_hp(self.hp, self.occupiedMainSlots(), self.active_conditions(), self.mainCapacity()),
            self.hp_max,
        ]

    # The main inventory's size: its container's slots, or from a stat (kettlewright: Strength + 8).
    def mainCapacity(self) -> int:
        rules = system()
        stats = {stat.key: self.get_stat(stat.key) for stat in rules.stats} if rules.inventory.capacity_from else None
        return rules.capacity(self.container_list, stats)

    # Returns True if the main inventory is full.
    def overburdened(self) -> bool:
        return self.occupiedMainSlots() >= self.mainCapacity()

    # Carrying more than it can (kettlewright: some tests are harder).
    def overloaded(self) -> bool:
        return self.occupiedMainSlots() > self.mainCapacity()

    # Armor from the items carried, up to the system's maximum.
    def armorValue(self) -> int:
        rules = system()  # An armor class reads a stat's modifier (DEX, kettlewright).
        stats = {stat.key: self.get_stat(stat.key) for stat in rules.stats} if rules.armor.base_stat else None
        return rules.armor_value(self.item_list, stats=stats)

    # Slots used in the main inventory, coins included (#507).
    def occupiedMainSlots(self) -> int:
        return system().inventory.occupied_main_slots(self.item_list, self.gold)

    # Free slots in the main inventory; extra containers have their own capacity.
    def freeMainSlots(self) -> int:
        return max(0, self.mainCapacity() - self.occupiedMainSlots())

    # The game system's creation choices made ({'class': 'fighter'}) and the sheet's lists (kettlewright, #487).
    def choices(self) -> dict[str, str]:
        return system().choices_made(json_dict(self.system_choices))

    def set_choices(self, choices: Mapping[str, Any] | None) -> None:
        self.system_choices = json.dumps(system().choices_made(choices), sort_keys=True)

    def choice_labels(self) -> list[str]:
        return system().choice_labels(self.choices())

    def lists(self) -> dict[str, list[dict[str, Any]]]:
        """{list key: [entry, ...]} for the system's lists; an entry: {'id', 'name', 'note', 'uses', 'uses_max',
        'stat', 'lost'}."""
        data = json_dict(self.sheet_lists)
        return {
            entry.key: [e for e in data.get(entry.key, []) if isinstance(e, dict)] for entry in system().sheet_lists
        }

    def save_lists(self, lists: Mapping[str, list[dict[str, Any]]]) -> None:
        self.sheet_lists = json.dumps(lists, sort_keys=True)

    def restore_lists(self) -> None:
        """A rest: lost entries come back and uses refill (kettlewright: Rest.restores)."""
        lists = self.lists()
        for entries in lists.values():
            for entry in entries:
                entry['lost'] = False
                if entry.get('uses_max') is not None:
                    entry['uses'] = entry['uses_max']
        self.save_lists(lists)

    # The exported sheet as a dictionary; JSON and Markdown exports both use it.
    def export_data(self) -> dict[str, Any]:
        excluded = {'id', 'party_id', 'party_code', 'created_at', 'url_name', 'owner_username', 'owner', 'scar_effects'}
        data = {
            column.name: getattr(self, column.name) for column in self.__table__.columns if column.name not in excluded
        }
        # A game system's stats without a column (#487) are listed like the others: {'luck': 7, 'luck_max': 9}.
        data.update(self._extra_stats())
        data['game_system'] = system().key  # The system it plays: another instance only imports one of its own.
        data['items'] = self.item_list
        data['containers'] = self.container_list
        data['armor'] = self.armorValue()
        data['pets'] = [pet.export() for pet in self.pets]
        data['system_choices'] = self.choices()
        data['sheet_lists'] = self.lists()
        return data

    # Serialize object to JSON
    def toJSON(self) -> str:
        return json.dumps(self.export_data(), indent=4, sort_keys=True)
