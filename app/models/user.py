from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any, NoReturn

from flask import current_app
from flask_login import UserMixin
from itsdangerous import URLSafeTimedSerializer as Serializer
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func
from werkzeug.security import check_password_hash, generate_password_hash

from .globals import Model, db

if TYPE_CHECKING:
    from .campaign import Campaign, ContentEntry
    from .character import Character
    from .discord import DiscordAccount, DiscordChannel, DiscordSelection
    from .mfa import MFAChallenge, TrustedDevice
    from .party import CalendarNote, Party, Star


class User(UserMixin, Model):
    __tablename__ = 'users'
    id: Mapped[int] = mapped_column(db.Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(db.DateTime(timezone=True), server_default=func.now(), nullable=False)
    last_login: Mapped[datetime | None] = mapped_column(db.DateTime(timezone=True), default=func.now())
    email: Mapped[str | None] = mapped_column(db.String(100), unique=True)
    password_hash: Mapped[str | None] = mapped_column(db.String(100))
    username: Mapped[str | None] = mapped_column(db.String(1000), unique=True)
    mfa_enabled: Mapped[bool] = mapped_column(db.Boolean, nullable=False, default=False, server_default='0')
    # An authenticator app's key (#583), encrypted (app/lib/mfa.py); NULL means codes come by email.
    totp_secret: Mapped[str | None] = mapped_column(db.String(200), nullable=True)
    # The last app code's time step used, so a code can't sign in twice.
    totp_last_step: Mapped[int | None] = mapped_column(db.Integer, nullable=True)
    # The Google account linked for "Sign in with Google": its stable id (`sub`), and its email to show.
    google_sub: Mapped[str | None] = mapped_column(db.String(255), unique=True, nullable=True)
    google_email: Mapped[str | None] = mapped_column(db.String(255), nullable=True)
    confirmed: Mapped[bool | None] = mapped_column(db.Boolean, default=False)
    characters: Mapped[list[Character]] = relationship(
        'Character', backref='character_owner', cascade='all, delete-orphan'
    )
    parties: Mapped[list[Party]] = relationship('Party', backref='party_owner', cascade='all, delete-orphan')
    discord_account: Mapped[DiscordAccount | None] = relationship(
        'DiscordAccount', uselist=False, cascade='all, delete-orphan'
    )
    discord_selections: Mapped[list[DiscordSelection]] = relationship('DiscordSelection', cascade='all, delete-orphan')
    discord_channels: Mapped[list[DiscordChannel]] = relationship('DiscordChannel', cascade='all, delete-orphan')

    if TYPE_CHECKING:  # Made by backrefs on the other models.
        calendar_notes: Mapped[list[CalendarNote]]
        campaigns: Mapped[list[Campaign]]
        content_entries: Mapped[list[ContentEntry]]
        mfa_challenges: Mapped[list[MFAChallenge]]
        stars: Mapped[list[Star]]
        trusted_devices: Mapped[list[TrustedDevice]]

    @property
    def password(self) -> NoReturn:
        raise AttributeError('password is not a readable attribute')

    @password.setter
    def password(self, password: str) -> None:
        self.password_hash = generate_password_hash(password, method='scrypt')

    def verify_password(self, password: str) -> bool:
        # A row without a hash has no password to match (werkzeug raises on None).
        return self.password_hash is not None and check_password_hash(self.password_hash, password)

    def generate_confirmation_token(self) -> str:
        s = Serializer(current_app.config['SECRET_KEY'])
        return s.dumps({'confirm': self.id})

    def generate_reset_token(self) -> str:
        s = Serializer(current_app.config['SECRET_KEY'])
        return s.dumps({'reset': self.id})

    @staticmethod
    def reset_password(token: str, new_password: str) -> bool:
        s = Serializer(current_app.config['SECRET_KEY'])
        try:
            data = s.loads(token.encode('utf-8'))
        except Exception:
            return False
        user = db.session.get(User, data["reset"]) if isinstance(data, dict) and data.get("reset") is not None else None
        if user is None:
            return False
        user.password = new_password
        db.session.add(user)
        return True

    @staticmethod
    def confirm_email(token: str) -> Any:
        s = Serializer(current_app.config['SECRET_KEY'])
        try:
            data = s.loads(token, max_age=3600)
            return data.get('confirm')
        except Exception:
            return False

    def __repr__(self) -> str:
        return f'<User {self.username}>'
