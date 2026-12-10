from sqlalchemy.sql import func
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash
from itsdangerous import URLSafeTimedSerializer as Serializer
from flask import current_app
import sys
import json
from .globals import db
from .types import LenientInteger
from .game_stats import SystemStats
from kettlewright import system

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


class Character(SystemStats, db.Model):
    __tablename__ = 'characters'

    id = db.Column(db.Integer, primary_key=True)
    url_name = db.Column(db.String(100))
    owner = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'))
    owner_username = db.Column(db.String(100))
    created_at = db.Column(db.DateTime(timezone=True), server_default=func.now())

    name = db.Column(db.String(64), nullable=False)
    background = db.Column(db.String(64), nullable=False)
    custom_name = db.Column(db.String(64))
    custom_background = db.Column(db.String(64))
    strength = db.Column(db.Integer)
    strength_max = db.Column(db.Integer)
    dexterity = db.Column(db.Integer)
    dexterity_max = db.Column(db.Integer)
    willpower = db.Column(db.Integer)
    willpower_max = db.Column(db.Integer)
    hp = db.Column(db.Integer)
    hp_max = db.Column(db.Integer)
    deprived = db.Column(db.Boolean)
    panicked = db.Column(db.Boolean)
    dead = db.Column(db.Boolean, nullable=False, default=False, server_default='0')
    items = db.Column(db.String)
    containers = db.Column(db.String)
    gold = db.Column(LenientInteger)  # Old rows may hold text here (#600): it reads as a number.
    description = db.Column(db.String(2000))
    traits = db.Column(db.String(2000))
    notes = db.Column(db.String(2000))
    background_table1_question = db.Column(db.String(2000))
    background_table1_answer = db.Column(db.String(2000))
    background_table2_question = db.Column(db.String(2000))
    background_table2_answer = db.Column(db.String(2000))

    bonds = db.Column(db.String(2000))
    scars = db.Column(db.String(2000))
    omens = db.Column(db.String(2000))
    custom_image = db.Column(db.Boolean)
    image_url = db.Column(db.String(512))
    armor = db.Column(db.String(16))
    # The scars picked from the table (#553), as JSON: each pending until the player applies its effect, then the
    # summary of what was rolled and changed (app/lib/scars.py).
    scar_effects = db.Column(db.Text, nullable=False, default='[]', server_default='[]')
    # Stats of the game system that have no column of their own (#487; see game_stats.py).
    system_stats = db.Column(db.Text, nullable=False, default='{}', server_default='{}')
    # The game system's creation choices and the sheet's lists (kettlewright, #487): JSON, see app/lib/sheet_lists.py.
    system_choices = db.Column(db.Text, nullable=False, default='{}', server_default='{}')
    sheet_lists = db.Column(db.Text, nullable=False, default='{}', server_default='{}')
    party_code = db.Column(db.String(64))
    party_id = db.Column(db.Integer)
    edition = db.Column(db.String(16), nullable=False, default=EDITION_SECOND, server_default=EDITION_SECOND)

    def to_dict(self):  # convert to python dictionary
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
    def is_barebones(self):
        return self.edition == EDITION_BAREBONES

    def __repr__(self):
        return f'<Character {self.name}>'

    # The rules below are the game system's (kettlewright, #487): the one the instance plays.

    def active_conditions(self):
        return tuple(key for key in system().condition_keys if getattr(self, key, False))

    # HP that counts right now, and its maximum (Cairn: 0 with a full inventory or Panicked).
    def hpValue(self):
        return [
            system().effective_hp(self.hp, self.occupiedMainSlots(), self.active_conditions(), self.mainCapacity()),
            self.hp_max,
        ]

    # The main inventory's size: its container's slots, or from a stat (kettlewright: Strength + 8).
    def mainCapacity(self):
        rules = system()
        stats = {stat.key: self.get_stat(stat.key) for stat in rules.stats} if rules.inventory.capacity_from else None
        return rules.capacity(_json_list(self.containers), stats)

    # Returns True if the main inventory is full.
    def overburdened(self):
        return self.occupiedMainSlots() >= self.mainCapacity()

    # Carrying more than it can (kettlewright: some tests are harder).
    def overloaded(self):
        return self.occupiedMainSlots() > self.mainCapacity()

    # Armor from the items carried, up to the system's maximum.
    def armorValue(self):
        rules = system()  # An armor class reads a stat's modifier (DEX, kettlewright).
        stats = {stat.key: self.get_stat(stat.key) for stat in rules.stats} if rules.armor.base_stat else None
        return rules.armor_value(_json_list(self.items), stats=stats)

    # Slots used in the main inventory, coins included (#507).
    def occupiedMainSlots(self):
        return system().inventory.occupied_main_slots(_json_list(self.items), self.gold)

    # Free slots in the main inventory; extra containers have their own capacity.
    def freeMainSlots(self):
        return max(0, self.mainCapacity() - self.occupiedMainSlots())

    # The game system's creation choices made ({'class': 'fighter'}) and the sheet's lists (kettlewright, #487).
    def choices(self):
        return system().choices_made(_json_dict(self.system_choices))

    def set_choices(self, choices):
        self.system_choices = json.dumps(system().choices_made(choices), sort_keys=True)

    def choice_labels(self):
        return system().choice_labels(self.choices())

    def lists(self):
        """{list key: [entry, ...]} for the system's lists; an entry: {'id', 'name', 'note', 'uses', 'uses_max',
        'stat', 'lost'}."""
        data = _json_dict(self.sheet_lists)
        return {
            entry.key: [e for e in data.get(entry.key, []) if isinstance(e, dict)] for entry in system().sheet_lists
        }

    def save_lists(self, lists):
        self.sheet_lists = json.dumps(lists, sort_keys=True)

    def restore_lists(self):
        """A rest: lost entries come back and uses refill (kettlewright: Rest.restores)."""
        lists = self.lists()
        for entries in lists.values():
            for entry in entries:
                entry['lost'] = False
                if entry.get('uses_max') is not None:
                    entry['uses'] = entry['uses_max']
        self.save_lists(lists)

    # The exported sheet as a dictionary; JSON and Markdown exports both use it.
    def export_data(self):
        excluded = {'id', 'party_id', 'party_code', 'created_at', 'url_name', 'owner_username', 'owner', 'scar_effects'}
        data = {
            column.name: getattr(self, column.name) for column in self.__table__.columns if column.name not in excluded
        }
        # A game system's stats without a column (#487) are listed like the others: {'luck': 7, 'luck_max': 9}.
        data.update(self._extra_stats())
        data['game_system'] = system().key  # The system it plays: another instance only imports one of its own.
        data['items'] = _json_list(self.items)
        data['containers'] = json.loads(self.containers or '[]')
        data['armor'] = self.armorValue()
        data['pets'] = [pet.export() for pet in self.pets]
        data['system_choices'] = self.choices()
        data['sheet_lists'] = self.lists()
        return data

    # Serialize object to JSON
    def toJSON(self):
        return json.dumps(self.export_data(), indent=4, sort_keys=True)


def _json_list(text):
    """A stored JSON list of objects (items, containers): [] when it isn't one, and without entries that aren't
    objects (#600)."""
    try:
        data = json.loads(text or '[]')
    except (TypeError, ValueError):
        return []
    return [entry for entry in data if isinstance(entry, dict)] if isinstance(data, list) else []


def _json_dict(text):
    try:
        data = json.loads(text or '{}')
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}
