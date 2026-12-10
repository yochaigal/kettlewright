from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import event
from sqlalchemy.orm import Mapped, Session, mapped_column

from .globals import Model, db


class PartyRoll(Model):
    __tablename__ = 'party_rolls'
    __table_args__ = (db.Index('ix_party_rolls_party_id_id', 'party_id', 'id'),)

    id: Mapped[int] = mapped_column(db.Integer, primary_key=True)
    party_id: Mapped[int] = mapped_column(db.Integer, db.ForeignKey('parties.id', ondelete='CASCADE'), nullable=False)
    # Keep the name and result even if the character is renamed or deleted.
    character_name: Mapped[str] = mapped_column(db.String(100), nullable=False)
    # NULL denotes a shared roll; private rolls belong to their original roller.
    private_user_id: Mapped[int | None] = mapped_column(
        db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=True
    )
    result: Mapped[str] = mapped_column(db.String(500), nullable=False)
    # The party's calendar_day when it happened (#581), so the calendar page shows each day's history; NULL before.
    calendar_day: Mapped[int | None] = mapped_column(db.Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None)
    )

    @classmethod
    def latest(cls, party_id: int, viewer_id: int | None) -> list[PartyRoll]:
        return (
            cls.query.filter_by(party_id=party_id)
            .filter(db.or_(cls.private_user_id.is_(None), cls.private_user_id == viewer_id))
            .order_by(cls.id.desc())
            .limit(20)
            .all()
        )


@event.listens_for(Session, 'before_flush')
def date_new_rolls(session: Session, context: Any, instances: Any) -> None:
    """Each new history entry is dated with its party's day (#581): after Next day, the new one."""
    from .party import Party

    for roll in [obj for obj in session.new if isinstance(obj, PartyRoll) and obj.calendar_day is None]:
        party = session.get(Party, roll.party_id) if roll.party_id is not None else None
        if party is not None:
            roll.calendar_day = party.calendar_day or 0
