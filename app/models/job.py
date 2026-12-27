"""A campaign's jobs (#465): West Marches missions the Warden posts and a party takes.

A job belongs to one of the campaign's modules, as its articles do (a module may bring jobs: type: Jobs files). Its
quest-giver and destination are names, linked to the campaign's article of that title if there is one (#667); taking
the job shows those articles to the party. Its status runs
draft (the Warden's alone) → posted (on every party's board) → taken (by one party) → done or failed.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy.orm import Mapped, mapped_column, relationship

from .globals import Model, db

if TYPE_CHECKING:
    from .campaign import Campaign, ContentEntry, Module
    from .party import Party

STATUSES = ('draft', 'posted', 'taken', 'done', 'failed')


class Job(Model):
    __tablename__ = 'jobs'
    id: Mapped[int] = mapped_column(db.Integer, primary_key=True)
    campaign_id: Mapped[int] = mapped_column(
        db.Integer, db.ForeignKey('campaigns.id', ondelete='CASCADE'), nullable=False, index=True
    )
    module_id: Mapped[int] = mapped_column(
        db.Integer, db.ForeignKey('modules.id', ondelete='CASCADE'), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(db.String(200), nullable=False)
    pay: Mapped[str] = mapped_column(db.String(200), nullable=False, default='', server_default='')
    details: Mapped[str] = mapped_column(db.Text, nullable=False, default='', server_default='')
    travel: Mapped[str] = mapped_column(db.String(500), nullable=False, default='', server_default='')
    giver_id: Mapped[int | None] = mapped_column(
        db.Integer, db.ForeignKey('content_entries.id', ondelete='SET NULL'), nullable=True
    )
    destination_id: Mapped[int | None] = mapped_column(
        db.Integer, db.ForeignKey('content_entries.id', ondelete='SET NULL'), nullable=True
    )
    # Their names as written (#667): what a job without the article shows, or whose article was deleted.
    giver_name: Mapped[str] = mapped_column(db.String(200), nullable=False, default='', server_default='')
    destination_name: Mapped[str] = mapped_column(db.String(200), nullable=False, default='', server_default='')
    status: Mapped[str] = mapped_column(db.String(10), nullable=False, default='draft', server_default='draft')
    party_id: Mapped[int | None] = mapped_column(
        db.Integer, db.ForeignKey('parties.id', ondelete='SET NULL'), nullable=True, index=True
    )
    created_at: Mapped[datetime | None] = mapped_column(db.DateTime(timezone=True), server_default=db.func.now())
    updated_at: Mapped[datetime | None] = mapped_column(
        db.DateTime(timezone=True), server_default=db.func.now(), onupdate=db.func.now()
    )

    campaign: Mapped[Campaign] = relationship('Campaign')
    module: Mapped[Module] = relationship(
        'Module', backref=db.backref('jobs', cascade='all, delete-orphan', order_by='Job.id')
    )
    giver: Mapped[ContentEntry | None] = relationship('ContentEntry', foreign_keys=[giver_id])
    destination: Mapped[ContentEntry | None] = relationship('ContentEntry', foreign_keys=[destination_id])
    party: Mapped[Party | None] = relationship('Party')
