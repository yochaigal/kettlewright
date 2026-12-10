"""Small sheets for party hirelings and character (or hireling) pets."""

from flask import url_for
from .globals import db
from .types import Container, Item, JSONText, LenientInteger, json_list
from kettlewright import system
from .game_stats import SystemStats


class Companion(SystemStats, db.Model):
    __tablename__ = 'companions'
    KEEPS_CONDITIONS = False  # No conditions on a companion's sheet.
    id = db.Column(db.Integer, primary_key=True)
    kind = db.Column(db.String(10), nullable=False)
    character_id = db.Column(db.Integer, db.ForeignKey('characters.id', ondelete='CASCADE'), index=True)
    party_id = db.Column(db.Integer, db.ForeignKey('parties.id', ondelete='CASCADE'), index=True)
    hireling_id = db.Column(db.Integer, db.ForeignKey('companions.id', ondelete='CASCADE'), index=True)
    name = db.Column(db.String(100), nullable=False)
    role = db.Column(db.String(100), nullable=False, default='')
    hp = db.Column(db.Integer)
    hp_max = db.Column(db.Integer)
    strength = db.Column(db.Integer)
    strength_max = db.Column(db.Integer)
    dexterity = db.Column(db.Integer)
    dexterity_max = db.Column(db.Integer)
    willpower = db.Column(db.Integer)
    willpower_max = db.Column(db.Integer)
    armor = db.Column(db.Integer, nullable=False, default=0)
    image_url = db.Column(db.String(512))
    custom_image = db.Column(db.Boolean, nullable=False, default=False, server_default='0')
    attack = db.Column(db.String(200), nullable=False, default='')
    daily_cost = db.Column(db.Integer, nullable=False, default=0)
    gold = db.Column(LenientInteger, nullable=False, default=0)
    notes = db.Column(db.Text, nullable=False, default='')
    items = db.Column(db.Text, nullable=False, default='[]')
    containers = db.Column(db.Text, nullable=False, default='[{"id": 0, "name": "Main", "slots": 10}]')
    item_list = JSONText[list[Item]]('items', json_list)
    container_list = JSONText[list[Container]]('containers', json_list)
    public_notes = db.Column(db.Text, nullable=False, default='', server_default='')
    shared = db.Column(db.Boolean, nullable=False, default=True)
    # Stats of the game system that have no column of their own (#487; see game_stats.py).
    system_stats = db.Column(db.Text, nullable=False, default='{}', server_default='{}')
    character = db.relationship(
        'Character', backref=db.backref('pets', cascade='all, delete-orphan', order_by='Companion.id')
    )
    party = db.relationship(
        'Party', backref=db.backref('party_companions', cascade='all, delete-orphan', order_by='Companion.id')
    )
    hireling = db.relationship(
        'Companion', remote_side=[id], backref=db.backref('pets', cascade='all, delete-orphan', order_by='Companion.id')
    )
    __table_args__ = (
        db.CheckConstraint(
            "(kind IN ('hireling', 'monster') AND party_id IS NOT NULL AND character_id IS NULL AND hireling_id IS NULL) OR "
            "(kind = 'pet' AND party_id IS NULL AND ((character_id IS NOT NULL AND hireling_id IS NULL) OR "
            "(character_id IS NULL AND hireling_id IS NOT NULL)))",
            name='companion_parent',
        ),
    )

    @property
    def portrait_src(self):
        if self.custom_image and self.image_url:
            return self.image_url
        portrait = self.image_url
        if not portrait and self.kind == 'monster':
            from app.lib.monsters import monster_portrait

            portrait = monster_portrait(
                self.role or self.name, self.party.monster_art if self.party else 'kettlewright'
            )
        return url_for('static', filename='images/portraits/' + (portrait or 'default-portrait.webp'))

    @property
    def attack_dice(self):
        from app.lib.monsters import attack_dice

        return attack_dice(self.attack)

    def armorValue(self):
        return system().armor_value(self.item_list, base=self.armor)

    def export(self):
        fields = (
            'name',
            'role',
            'hp',
            'hp_max',
            'strength',
            'strength_max',
            'dexterity',
            'dexterity_max',
            'willpower',
            'willpower_max',
            'armor',
            'attack',
            'gold',
            'notes',
            'image_url',
            'custom_image',
        )
        result = {field: getattr(self, field) for field in fields}
        result.update(items=self.item_list, containers=self.container_list)
        return result
