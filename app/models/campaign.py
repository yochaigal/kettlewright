"""Warden originals and independently published party knowledge.

Map roots, locations and paths share the same publication boundary. Geometry
contains no player-facing prose.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from sqlalchemy import event
from sqlalchemy.orm import Mapped, Session, declared_attr, mapped_column, relationship

from .globals import Model, db

if TYPE_CHECKING:
    from .job import Job
    from .party import Party
    from .user import User


class Versioned:
    version = db.Column(db.Integer, nullable=False, default=1)

    @declared_attr.directive
    def __mapper_args__(cls) -> dict[str, Any]:
        return {'version_id_col': cls.version}


class Campaign(Versioned, Model):
    __tablename__ = 'campaigns'
    id: Mapped[int] = mapped_column(db.Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    name: Mapped[str] = mapped_column(db.String(200), nullable=False)
    # Its picture (#476): the campaign's cover. Empty: the first picture in its articles.
    image: Mapped[str] = mapped_column(db.String(2000), nullable=False, default='', server_default='')
    owner: Mapped[User] = relationship('User', backref=db.backref('campaigns', cascade='all, delete-orphan'))
    # Its parties (several at once for a West Marches game), created in it; the first comes with the
    # campaign. A party can be deleted, or moved to another of the Warden's campaigns.
    parties: Mapped[list[Party]] = relationship('Party', backref='campaign', order_by='Party.id')
    entries: Mapped[list[ContentEntry]] = relationship('ContentEntry', backref='campaign')
    modules: Mapped[list[Module]] = relationship(
        'Module', backref='campaign', cascade='all, delete-orphan', order_by='Module.id'
    )


class Module(Versioned, Model):
    """Content a campaign is built from: articles, notes, maps, backgrounds and items.

    Created in the campaign (blank or randomly generated), added from the Modules
    Marketplace (slug names the bundled module) or uploaded; exported as an archive."""

    __tablename__ = 'modules'
    id: Mapped[int] = mapped_column(db.Integer, primary_key=True)
    campaign_id: Mapped[int] = mapped_column(
        db.Integer, db.ForeignKey('campaigns.id', ondelete='CASCADE'), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(db.String(200), nullable=False)
    slug: Mapped[str] = mapped_column(db.String(64), nullable=False, default='', server_default='')
    # Its front page (Markdown): an added module's credits, links and license; empty for a new module.
    description: Mapped[str] = mapped_column(db.Text, nullable=False, default='', server_default='')
    # Custom backgrounds, in the format of background_data.json (name -> background); NULL means none.
    backgrounds: Mapped[Any | None] = mapped_column(db.JSON, nullable=True)
    # Items (#476): gear, relics and spellbooks to send the party (app/lib/module_items.py); NULL means none.
    items: Mapped[Any | None] = mapped_column(db.JSON, nullable=True)
    # Monsters (#567): to add to a party as it meets them (app/lib/module_monsters.py); NULL means none.
    monsters: Mapped[Any | None] = mapped_column(db.JSON, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(db.DateTime(timezone=True), server_default=db.func.now())
    entries: Mapped[list[ContentEntry]] = relationship('ContentEntry', backref='module')

    if TYPE_CHECKING:  # Made by backrefs on the other models.
        campaign: Mapped[Campaign]
        jobs: Mapped[list[Job]]


class ContentEntry(Versioned, Model):
    __tablename__ = 'content_entries'
    id: Mapped[int] = mapped_column(db.Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    campaign_id: Mapped[int | None] = mapped_column(
        db.Integer, db.ForeignKey('campaigns.id', ondelete='SET NULL'), index=True
    )
    # The module it belongs to, in its campaign. Only party notes have none.
    module_id: Mapped[int | None] = mapped_column(
        db.Integer, db.ForeignKey('modules.id', ondelete='SET NULL'), index=True
    )
    parent_id: Mapped[int | None] = mapped_column(
        db.Integer, db.ForeignKey('content_entries.id', ondelete='SET NULL'), index=True
    )
    parent: Mapped[ContentEntry | None] = relationship(
        'ContentEntry', remote_side='ContentEntry.id', backref='children'
    )
    category: Mapped[str] = mapped_column(db.String(20), nullable=False)
    title: Mapped[str] = mapped_column(db.String(200), nullable=False, default='')
    body: Mapped[str] = mapped_column(db.Text, nullable=False, default='')
    # Its own picture (#476), apart from the text: a stored upload (/material-images/…) or an image URL.
    # Shown above the text and on its card; parties it was revealed to see it too.
    image: Mapped[str] = mapped_column(db.String(2000), nullable=False, default='', server_default='')
    # A party note's sketch (Excalidraw, like a map's drawing), below its text.
    drawing: Mapped[Any | None] = mapped_column(db.JSON, nullable=True)
    # A party note a player wrote (#651): who. The note still belongs to the party's Warden (owner_id), like a pin's;
    # NULL for the Warden's notes and those from before.
    created_by: Mapped[int | None] = mapped_column(
        db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True
    )
    source_path: Mapped[str] = mapped_column(db.String(500), nullable=False, default='', server_default='')
    reference_key: Mapped[str] = mapped_column(db.String(32), nullable=False, unique=True, default=lambda: uuid4().hex)
    references: Mapped[Any] = mapped_column(db.JSON, nullable=False, default=dict, server_default='{}')
    is_heart: Mapped[bool] = mapped_column(db.Boolean, nullable=False, default=False, server_default=db.false())
    path_type: Mapped[str] = mapped_column(db.String(20), nullable=False, default='standard')
    owner: Mapped[User] = relationship(
        'User', foreign_keys=[owner_id], backref=db.backref('content_entries', cascade='all, delete-orphan')
    )
    presentations: Mapped[list[PartyPresentation]] = relationship(
        'PartyPresentation', cascade='all, delete-orphan', backref='entry'
    )
    links: Mapped[list[ContentLink]] = relationship(
        'ContentLink', foreign_keys='ContentLink.source_id', cascade='all, delete-orphan'
    )
    incoming_links: Mapped[list[ContentLink]] = relationship(
        'ContentLink', foreign_keys='ContentLink.target_id', cascade='all, delete-orphan'
    )

    if TYPE_CHECKING:  # Made by backrefs on the other models.
        campaign: Mapped[Campaign | None]
        children: Mapped[list[ContentEntry]]
        map_edges: Mapped[list[MapEdge]]
        map_nodes: Mapped[list[MapNode]]
        module: Mapped[Module | None]
        pin: Mapped[MapPin | None]
        pointcrawl: Mapped[PointcrawlMap | None]


class ContentLink(Model):
    __tablename__ = 'content_links'
    source_id: Mapped[int] = mapped_column(
        db.Integer, db.ForeignKey('content_entries.id', ondelete='CASCADE'), primary_key=True
    )
    target_id: Mapped[int] = mapped_column(
        db.Integer, db.ForeignKey('content_entries.id', ondelete='CASCADE'), primary_key=True
    )


class CampaignImport(Model):
    __tablename__ = 'campaign_imports'
    id: Mapped[str] = mapped_column(db.String(32), primary_key=True)
    owner_id: Mapped[int] = mapped_column(
        db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None)
    )
    consumed: Mapped[bool] = mapped_column(db.Boolean, nullable=False, default=False)
    payload: Mapped[Any] = mapped_column(db.JSON, nullable=False)


class PartyPresentation(Versioned, Model):
    __tablename__ = 'party_presentations'
    id: Mapped[int] = mapped_column(db.Integer, primary_key=True)
    entry_id: Mapped[int] = mapped_column(
        db.Integer, db.ForeignKey('content_entries.id', ondelete='CASCADE'), nullable=False
    )
    party_id: Mapped[int] = mapped_column(
        db.Integer, db.ForeignKey('parties.id', ondelete='CASCADE'), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(db.String(200), nullable=False)
    body: Mapped[str] = mapped_column(db.Text, nullable=False, default='')
    references: Mapped[Any] = mapped_column(db.JSON, nullable=False, default=dict, server_default='{}')
    path_type: Mapped[str] = mapped_column(db.String(20), nullable=False, default='standard')
    published: Mapped[bool] = mapped_column(db.Boolean, nullable=False, default=True)
    # For a map: this party's fog over the drawing (whiteboard format), uncovered by the Warden.
    fog: Mapped[Any | None] = mapped_column(db.JSON, nullable=True)
    fog_version: Mapped[int] = mapped_column(db.Integer, nullable=False, default=0, server_default='0')
    # For a hex map (#520): where this party is and the hexes it went through, {'hex': 'c,r', 'log': [...]}.
    travel: Mapped[Any | None] = mapped_column(db.JSON, nullable=True)
    party: Mapped[Party] = relationship(
        'Party', backref=db.backref('content_presentations', cascade='all, delete-orphan')
    )
    __table_args__ = (db.UniqueConstraint('entry_id', 'party_id', name='uq_presentation_entry_party'),)

    if TYPE_CHECKING:  # Made by backrefs on the other models.
        entry: Mapped[ContentEntry]


class MapPin(Model):
    """A pin a party placed on a revealed map: a party note (title and text) with a position."""

    __tablename__ = 'map_pins'
    id: Mapped[int] = mapped_column(db.Integer, primary_key=True)
    map_id: Mapped[int] = mapped_column(
        db.Integer, db.ForeignKey('pointcrawl_maps.id', ondelete='CASCADE'), nullable=False
    )
    party_id: Mapped[int] = mapped_column(db.Integer, db.ForeignKey('parties.id', ondelete='CASCADE'), nullable=False)
    entry_id: Mapped[int] = mapped_column(
        db.Integer, db.ForeignKey('content_entries.id', ondelete='CASCADE'), nullable=False, unique=True
    )
    x: Mapped[float] = mapped_column(db.Float, nullable=False)
    y: Mapped[float] = mapped_column(db.Float, nullable=False)
    color: Mapped[str | None] = mapped_column(
        db.String(16), nullable=True
    )  # One of PIN_COLORS (#533); none is the first, red.
    created_by: Mapped[int | None] = mapped_column(
        db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True
    )
    created_at: Mapped[datetime | None] = mapped_column(db.DateTime(timezone=True), server_default=db.func.now())
    entry: Mapped[ContentEntry] = relationship(
        'ContentEntry', backref=db.backref('pin', uselist=False, cascade='all, delete-orphan')
    )
    party: Mapped[Party] = relationship('Party', backref=db.backref('map_pins', cascade='all, delete-orphan'))
    __table_args__ = (db.Index('ix_map_pins_map_party', 'map_id', 'party_id'),)

    if TYPE_CHECKING:  # Made by backrefs on the other models.
        map: Mapped[PointcrawlMap]


class PointcrawlMap(Versioned, Model):
    __tablename__ = 'pointcrawl_maps'
    id: Mapped[int] = mapped_column(db.Integer, primary_key=True)
    entry_id: Mapped[int] = mapped_column(
        db.Integer, db.ForeignKey('content_entries.id', ondelete='CASCADE'), nullable=False, unique=True
    )
    kind: Mapped[str] = mapped_column(db.String(20), nullable=False, default='dungeon')
    drawing: Mapped[Any | None] = mapped_column(db.JSON, nullable=True)
    # Its campaign's World Map (#482, #488): the party's World Map button opens it. One per campaign
    # (app/lib/campaigns.py set_world_map); on the map, so deleting the map clears it.
    world_map: Mapped[bool] = mapped_column(db.Boolean, nullable=False, default=False, server_default=db.false())
    # How big pin labels are drawn (#482): 'small', 'medium' or 'large' (PIN_SIZES); the Warden sets it.
    pin_size: Mapped[str] = mapped_column(db.String(10), nullable=False, default='medium', server_default='medium')
    # A hex map's grid (#520): orientation, hex size, columns, rows and its painted hexes (app/lib/hexes.py).
    hex_grid: Mapped[Any | None] = mapped_column(db.JSON, nullable=True)
    entry: Mapped[ContentEntry] = relationship(
        'ContentEntry', backref=db.backref('pointcrawl', uselist=False, cascade='all, delete-orphan')
    )
    nodes: Mapped[list[MapNode]] = relationship(
        'MapNode', foreign_keys='MapNode.map_id', cascade='all, delete-orphan', backref='map'
    )
    edges: Mapped[list[MapEdge]] = relationship('MapEdge', cascade='all, delete-orphan', backref='map')
    entrances: Mapped[list[MapNode]] = relationship(
        'MapNode', foreign_keys='MapNode.nested_map_id', backref='nested_map'
    )
    pins: Mapped[list[MapPin]] = relationship('MapPin', cascade='all, delete-orphan', backref='map')


class MapNode(Model):
    __tablename__ = 'map_nodes'
    id: Mapped[int] = mapped_column(db.Integer, primary_key=True)
    map_id: Mapped[int] = mapped_column(
        db.Integer, db.ForeignKey('pointcrawl_maps.id', ondelete='CASCADE'), nullable=False, index=True
    )
    entry_id: Mapped[int] = mapped_column(
        db.Integer, db.ForeignKey('content_entries.id', ondelete='CASCADE'), nullable=False, index=True
    )
    number: Mapped[int] = mapped_column(db.Integer, nullable=False)
    x: Mapped[float] = mapped_column(db.Float, nullable=False)
    y: Mapped[float] = mapped_column(db.Float, nullable=False)
    geometry: Mapped[Any | None] = mapped_column(db.JSON, nullable=True)
    nested_map_id: Mapped[int | None] = mapped_column(
        db.Integer, db.ForeignKey('pointcrawl_maps.id', ondelete='SET NULL'), index=True
    )
    # A pin revealed with its map (#482): parties shown the map are shown this point too. New pins start with it on.
    reveal: Mapped[bool] = mapped_column(db.Boolean, nullable=False, default=False, server_default=db.false())
    entry: Mapped[ContentEntry] = relationship(
        'ContentEntry', backref=db.backref('map_nodes', cascade='all, delete-orphan')
    )
    outgoing: Mapped[list[MapEdge]] = relationship(
        'MapEdge', foreign_keys='MapEdge.source_id', cascade='all, delete-orphan'
    )
    incoming: Mapped[list[MapEdge]] = relationship(
        'MapEdge', foreign_keys='MapEdge.target_id', cascade='all, delete-orphan'
    )
    __table_args__ = (db.UniqueConstraint('map_id', 'entry_id', name='uq_map_location'),)

    if TYPE_CHECKING:  # Made by backrefs on the other models.
        map: Mapped[PointcrawlMap]
        nested_map: Mapped[PointcrawlMap | None]


class MapEdge(Model):
    __tablename__ = 'map_edges'
    id: Mapped[int] = mapped_column(db.Integer, primary_key=True)
    map_id: Mapped[int] = mapped_column(
        db.Integer, db.ForeignKey('pointcrawl_maps.id', ondelete='CASCADE'), nullable=False, index=True
    )
    entry_id: Mapped[int] = mapped_column(
        db.Integer, db.ForeignKey('content_entries.id', ondelete='CASCADE'), nullable=False, unique=True
    )
    source_id: Mapped[int] = mapped_column(
        db.Integer, db.ForeignKey('map_nodes.id', ondelete='CASCADE'), nullable=False
    )
    target_id: Mapped[int] = mapped_column(
        db.Integer, db.ForeignKey('map_nodes.id', ondelete='CASCADE'), nullable=False
    )
    entry: Mapped[ContentEntry] = relationship(
        'ContentEntry', backref=db.backref('map_edges', cascade='all, delete-orphan')
    )

    if TYPE_CHECKING:  # Made by backrefs on the other models.
        map: Mapped[PointcrawlMap]


@event.listens_for(Session, 'before_flush')
def file_new_articles(session: Session, context: Any, instances: Any) -> None:
    """Every article belongs to a module of its campaign (party notes excepted).

    Code that creates articles names their module; anything else lands in its parent's
    module, else the campaign's first module (created when the campaign has none)."""
    pending = [
        obj
        for obj in session.new
        if isinstance(obj, ContentEntry)
        and obj.module is None
        and obj.module_id is None
        and obj.category != 'party_note'
    ]
    while pending:
        waiting = []
        for entry in pending:
            parent = entry.parent
            if parent is not None and parent.module is None and parent.module_id is None and parent in pending:
                waiting.append(entry)  # File its parent first.
                continue
            module = parent.module if parent is not None else None
            campaign = entry.campaign or (session.get(Campaign, entry.campaign_id) if entry.campaign_id else None)
            if module is None and campaign is not None:
                module = campaign.modules[0] if campaign.modules else Module(campaign=campaign, title=campaign.name)
                session.add(module)
            entry.module = module
        if len(waiting) == len(pending):
            break
        pending = waiting


MIRRORED = ('title', 'body', 'path_type', 'references')


@event.listens_for(Session, 'before_flush')
def mirror_revealed_articles(session: Session, context: Any, instances: Any) -> None:
    """A party sees the original: changing an article changes what every party it was revealed to reads.

    There are no party versions; a party's copy (PartyPresentation) always mirrors the original."""
    from sqlalchemy import inspect as inspect_state

    for entry in [obj for obj in session.dirty if isinstance(obj, ContentEntry)]:
        state = inspect_state(entry)
        if not any(state.attrs[name].history.has_changes() for name in MIRRORED):
            continue
        for row in entry.presentations:
            row.title, row.body, row.path_type = entry.title, entry.body, entry.path_type
            row.references = dict(entry.references or {})
