from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from .globals import Model, db

if TYPE_CHECKING:
    from .campaign import Campaign, MapPin, PartyPresentation
    from .companion import Companion
    from .user import User
from .types import Container, Item, JSONText, json_list


class Party(Model):
    __tablename__ = 'parties'
    __table_args__ = (db.Index('ix_parties_owner_party_url', 'owner', 'party_url'),)

    id: Mapped[int] = mapped_column(db.Integer, primary_key=True)
    owner: Mapped[int | None] = mapped_column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'))
    # The Warden's campaign this party plays in (several parties can share one, as in West Marches).
    campaign_id: Mapped[int | None] = mapped_column(
        db.Integer, db.ForeignKey('campaigns.id', ondelete='SET NULL'), index=True
    )
    # Character creation: the official Cairn backgrounds besides the campaign modules' ones.
    official_backgrounds: Mapped[bool] = mapped_column(
        db.Boolean, nullable=False, default=True, server_default=db.true()
    )
    # Cairn Barebones creation: the official d100 background table besides the campaign modules' backgrounds.
    official_barebones: Mapped[bool] = mapped_column(db.Boolean, nullable=False, default=True, server_default=db.true())
    # The art of new bestiary monsters: 'kettlewright' or 'oozejar' (app/lib/monsters.py MONSTER_ARTS).
    monster_art: Mapped[str] = mapped_column(
        db.String(20), nullable=False, default='kettlewright', server_default='kettlewright'
    )
    created_at: Mapped[datetime | None] = mapped_column(db.DateTime(timezone=True), server_default=func.now())

    name: Mapped[str] = mapped_column(db.String(64), nullable=False)
    description: Mapped[str | None] = mapped_column(db.String(2000))
    # Its picture (#476), set by the Warden: on the party page and as its wiki's cover.
    image: Mapped[str] = mapped_column(db.String(2000), nullable=False, default='', server_default='')
    notes: Mapped[str | None] = mapped_column(db.String(2000))
    members: Mapped[str | None] = mapped_column(db.String(2000))
    subowners: Mapped[str | None] = mapped_column(db.String(2000))
    join_code: Mapped[str | None] = mapped_column(db.String(64), index=True)
    party_url: Mapped[str | None] = mapped_column(db.String(200))
    owner_username: Mapped[str | None] = mapped_column(db.String(100))
    items: Mapped[str | None] = mapped_column(db.String)
    containers: Mapped[str | None] = mapped_column(db.String)
    item_list = JSONText[list[Item]]('items', json_list)
    container_list = JSONText[list[Container]]('containers', json_list)
    events: Mapped[str | None] = mapped_column(db.String)
    version: Mapped[int] = mapped_column(db.Integer, nullable=False, default=0)
    # The party's day in the game system's calendar (#147): days since its first (Vald: 1 Mourning 7728), and the
    # nights it has camped (Make Camp moves the day on).
    calendar_day: Mapped[int] = mapped_column(db.Integer, nullable=False, default=0, server_default='0')
    calendar_nights: Mapped[int] = mapped_column(db.Integer, nullable=False, default=0, server_default='0')
    # The watch of the party's day (#604): 0 morning, 1 afternoon, 2 night. Travel spends one; a new day starts at 0.
    calendar_watch: Mapped[int] = mapped_column(db.Integer, nullable=False, default=0, server_default='0')
    # Which calendar the party page shows (#147): '' the game system's (Cairn: Vald), 'days' a plain day count, 'off'.
    calendar_style: Mapped[str] = mapped_column(db.String(8), nullable=False, default='', server_default='')
    # The weather of one of its days (app/lib/weather.py): {'day', 'season', 'kind'}. None until one is rolled.
    weather: Mapped[dict[str, Any] | None] = mapped_column(db.JSON(none_as_null=True), nullable=True)
    # Players may draw the dungeon on the whiteboard (#547) unless the Warden turns it off.
    players_draw_dungeon: Mapped[bool] = mapped_column(
        db.Boolean, nullable=False, default=True, server_default=db.true()
    )

    if TYPE_CHECKING:  # Made by backrefs on the other models.
        calendar_notes: Mapped[list[CalendarNote]]
        campaign: Mapped[Campaign | None]
        content_presentations: Mapped[list[PartyPresentation]]
        map_pins: Mapped[list[MapPin]]
        party_companions: Mapped[list[Companion]]
        party_owner: Mapped[User | None]

    @property
    def hirelings(self) -> list[Companion]:
        return [c for c in self.party_companions if c.kind == 'hireling']

    @property
    def monsters(self) -> list[Companion]:
        return [c for c in self.party_companions if c.kind == 'monster']

    def to_dict(self) -> dict[str, Any]:
        return {
            'id': self.id,
            'owner': self.owner,
            'created_at': self.created_at,
            'name': self.name,
            'description': self.description,
            'notes': self.notes,
            'members': self.members,
            # excluding join_code so that it's not exposed to users
            'party_url': self.party_url,
            'owner_username': self.owner_username,
            'items': self.items,
            'containers': self.containers,
            'events': self.events,
        }


class CalendarNote(Model):
    """A note on a day of the party's calendar (#581), by its Warden or a player: what happened, or what's to come.
    day is the party's calendar_day it is on (Party.calendar_day counts the same way)."""

    __tablename__ = 'calendar_notes'
    id: Mapped[int] = mapped_column(db.Integer, primary_key=True)
    party_id: Mapped[int] = mapped_column(
        db.Integer, db.ForeignKey('parties.id', ondelete='CASCADE'), nullable=False, index=True
    )
    day: Mapped[int] = mapped_column(db.Integer, nullable=False)
    user_id: Mapped[int] = mapped_column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    text: Mapped[str] = mapped_column(db.String(500), nullable=False)
    created_at: Mapped[datetime | None] = mapped_column(db.DateTime(timezone=True), server_default=func.now())
    user: Mapped[User] = relationship('User', backref=db.backref('calendar_notes', cascade='all, delete-orphan'))
    party: Mapped[Party] = relationship(
        'Party', backref=db.backref('calendar_notes', cascade='all, delete-orphan', passive_deletes=True)
    )


class JournalEntry(Model):
    """An entry in the party's journal (#655): what happened, told by a player as one of their characters, as
    themselves, or by the Warden. day is the party's calendar_day it tells of (Party.calendar_day counts the same way),
    kept even while the party's calendar is off. character_name keeps the name it was written under, as the roll history
    does; empty for an entry written as the player (out of character) or as the Warden. An entry outlives its writer's
    account (user_id NULL) and character (character_id NULL): it is the party's story."""

    __tablename__ = 'journal_entries'
    id: Mapped[int] = mapped_column(db.Integer, primary_key=True)
    party_id: Mapped[int] = mapped_column(
        db.Integer, db.ForeignKey('parties.id', ondelete='CASCADE'), nullable=False, index=True
    )
    user_id: Mapped[int | None] = mapped_column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'))
    character_id: Mapped[int | None] = mapped_column(db.Integer, db.ForeignKey('characters.id', ondelete='SET NULL'))
    character_name: Mapped[str] = mapped_column(db.String(100), nullable=False, default='', server_default='')
    day: Mapped[int] = mapped_column(db.Integer, nullable=False)
    title: Mapped[str] = mapped_column(db.String(200), nullable=False, default='', server_default='')
    text: Mapped[str] = mapped_column(db.Text, nullable=False)
    created_at: Mapped[datetime | None] = mapped_column(db.DateTime(timezone=True), server_default=func.now())
    edited_at: Mapped[datetime | None] = mapped_column(db.DateTime(timezone=True))
    user: Mapped[User | None] = relationship('User')
    party: Mapped[Party] = relationship(
        'Party', backref=db.backref('journal_entries', cascade='all, delete-orphan', passive_deletes=True)
    )


class Star(Model):
    """Something someone starred (#476): a bookmark, listed first on their Campaigns page.

    kind is party, module, article, map or background; target_id the party, module or article (a map is
    its article); a background is its module and its name."""

    __tablename__ = 'stars'
    id: Mapped[int] = mapped_column(db.Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(db.String(20), nullable=False)
    target_id: Mapped[int] = mapped_column(db.Integer, nullable=False)
    name: Mapped[str] = mapped_column(db.String(200), nullable=False, default='', server_default='')
    created_at: Mapped[datetime | None] = mapped_column(db.DateTime(timezone=True), server_default=func.now())
    user: Mapped[User] = relationship('User', backref=db.backref('stars', cascade='all, delete-orphan'))
    __table_args__ = (db.UniqueConstraint('user_id', 'kind', 'target_id', 'name', name='uq_star'),)
