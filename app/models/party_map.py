from typing import Any

from sqlalchemy.orm import Mapped, mapped_column

from .globals import Model, db


class PartyMap(Model):
    __tablename__ = 'party_maps'

    party_id: Mapped[int] = mapped_column(db.Integer, db.ForeignKey('parties.id', ondelete='CASCADE'), primary_key=True)
    drawing: Mapped[Any] = mapped_column(db.JSON, nullable=False)
    version: Mapped[int] = mapped_column(db.Integer, nullable=False, default=1)
    generation: Mapped[int] = mapped_column(db.Integer, nullable=False, default=1)
    fog_version: Mapped[int] = mapped_column(db.Integer, nullable=False, default=0)
    fog: Mapped[Any] = mapped_column(
        db.JSON, nullable=False, default=lambda: {'enabled': False, 'base': 'covered', 'strokes': [], 'applied': []}
    )
