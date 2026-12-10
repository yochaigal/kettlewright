"""One expiring, single-use challenge per account (a code by email, or from an authenticator app), and the
computers a user trusts to skip it (#583)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy.orm import Mapped, mapped_column, relationship

from .globals import Model, db

if TYPE_CHECKING:
    from .user import User


class MFAChallenge(Model):
    __tablename__ = 'mfa_challenges'
    user_id: Mapped[int] = mapped_column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    nonce: Mapped[str] = mapped_column(db.String(64), nullable=False, unique=True)
    code_hash: Mapped[str] = mapped_column(db.String(64), nullable=False)
    binding: Mapped[str] = mapped_column(db.String(64), nullable=False)
    purpose: Mapped[str] = mapped_column(db.String(10), nullable=False)
    expires: Mapped[int] = mapped_column(db.Integer, nullable=False)
    sent_at: Mapped[int] = mapped_column(db.Integer, nullable=False)
    attempts: Mapped[int] = mapped_column(db.Integer, nullable=False, default=0)
    user: Mapped[User] = relationship('User', backref=db.backref('mfa_challenges', cascade='all, delete-orphan'))


class TrustedDevice(Model):
    """A browser where its user chose "Trust this computer": signing in there skips the code until it expires.
    Only the hash of the browser's cookie is kept; a changed password, email or verification setting ends it."""

    __tablename__ = 'trusted_devices'
    id: Mapped[int] = mapped_column(db.Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True
    )
    token_hash: Mapped[str] = mapped_column(db.String(64), nullable=False, unique=True)
    binding: Mapped[str] = mapped_column(db.String(64), nullable=False)
    created: Mapped[int] = mapped_column(db.Integer, nullable=False)
    expires: Mapped[int] = mapped_column(db.Integer, nullable=False)
    user: Mapped[User] = relationship('User', backref=db.backref('trusted_devices', cascade='all, delete-orphan'))
