"""Small sheets for party hirelings and character (or hireling) pets."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from flask import url_for
from sqlalchemy.orm import Mapped, mapped_column, relationship

from kettlewright import system

from .game_stats import SystemStats
from .globals import Model, db

if TYPE_CHECKING:
    from .character import Character
    from .party import Party
from .types import Container, Item, JSONText, LenientInteger, json_list


class Companion(SystemStats, Model):
    __tablename__ = 'companions'
    KEEPS_CONDITIONS = False  # No conditions on a companion's sheet.
    id: Mapped[int] = mapped_column(db.Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(db.String(10), nullable=False)
    character_id: Mapped[int | None] = mapped_column(
        db.Integer, db.ForeignKey('characters.id', ondelete='CASCADE'), index=True
    )
    party_id: Mapped[int | None] = mapped_column(
        db.Integer, db.ForeignKey('parties.id', ondelete='CASCADE'), index=True
    )
    hireling_id: Mapped[int | None] = mapped_column(
        db.Integer, db.ForeignKey('companions.id', ondelete='CASCADE'), index=True
    )
    name: Mapped[str] = mapped_column(db.String(100), nullable=False)
    role: Mapped[str] = mapped_column(db.String(100), nullable=False, default='')
    hp: Mapped[int | None] = mapped_column(db.Integer)
    hp_max: Mapped[int | None] = mapped_column(db.Integer)
    strength: Mapped[int | None] = mapped_column(db.Integer)
    strength_max: Mapped[int | None] = mapped_column(db.Integer)
    dexterity: Mapped[int | None] = mapped_column(db.Integer)
    dexterity_max: Mapped[int | None] = mapped_column(db.Integer)
    willpower: Mapped[int | None] = mapped_column(db.Integer)
    willpower_max: Mapped[int | None] = mapped_column(db.Integer)
    armor: Mapped[int] = mapped_column(db.Integer, nullable=False, default=0)
    image_url: Mapped[str | None] = mapped_column(db.String(512))
    custom_image: Mapped[bool] = mapped_column(db.Boolean, nullable=False, default=False, server_default='0')
    attack: Mapped[str] = mapped_column(db.String(200), nullable=False, default='')
    daily_cost: Mapped[int] = mapped_column(db.Integer, nullable=False, default=0)
    gold: Mapped[int] = mapped_column(LenientInteger, nullable=False, default=0)
    notes: Mapped[str] = mapped_column(db.Text, nullable=False, default='')
    items: Mapped[str] = mapped_column(db.Text, nullable=False, default='[]')
    containers: Mapped[str] = mapped_column(db.Text, nullable=False, default='[{"id": 0, "name": "Main", "slots": 10}]')
    item_list = JSONText[list[Item]]('items', json_list)
    container_list = JSONText[list[Container]]('containers', json_list)
    public_notes: Mapped[str] = mapped_column(db.Text, nullable=False, default='', server_default='')
    shared: Mapped[bool] = mapped_column(db.Boolean, nullable=False, default=True)
    # Stats of the game system that have no column of their own (#487; see game_stats.py).
    system_stats: Mapped[str] = mapped_column(db.Text, nullable=False, default='{}', server_default='{}')
    character: Mapped[Character | None] = relationship(
        'Character', backref=db.backref('pets', cascade='all, delete-orphan', order_by='Companion.id')
    )
    party: Mapped[Party | None] = relationship(
        'Party', backref=db.backref('party_companions', cascade='all, delete-orphan', order_by='Companion.id')
    )
    hireling: Mapped[Companion | None] = relationship(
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

    if TYPE_CHECKING:  # Made by backrefs on the other models.
        pets: Mapped[list[Companion]]

    @property
    def portrait_src(self) -> str:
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
    def attack_dice(self) -> list[str]:
        from app.lib.monsters import attack_dice

        return attack_dice(self.attack)

    def armorValue(self) -> int:
        return system().armor_value(self.item_list, base=self.armor)

    def export(self) -> dict[str, Any]:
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
