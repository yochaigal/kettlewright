from __future__ import annotations

import secrets
from datetime import datetime
from typing import TYPE_CHECKING, Any, NoReturn

from flask import current_app, g, has_request_context, request
from flask_login import UserMixin
from itsdangerous import BadData, URLSafeTimedSerializer as Serializer
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func
from werkzeug.security import check_password_hash, generate_password_hash

from app.lib import revisions
from app.lib.aside import run_aside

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
    # What the account's sessions and "keep me logged in" cookies carry beside its id (get_id). A new one ends them.
    # NULL, for accounts older than this that haven't changed their password since: the id alone.
    session_key: Mapped[str | None] = mapped_column(db.String(32), nullable=True)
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
        if self.password_hash is not None:
            self.end_sessions()
        self.password_hash = run_aside(generate_password_hash, password, 'scrypt')

    def end_sessions(self) -> None:
        """Log the account out everywhere, once this is saved. The caller logs its own browser in again."""
        self.session_key = secrets.token_hex(8)

    def get_id(self) -> str:
        return f'{self.id}.{self.session_key}' if self.session_key else str(self.id)

    @staticmethod
    def from_session(session_id: str) -> User | None:
        """The account a session or cookie is for (get_id), if it hasn't been ended."""
        user_id = session_id.partition('.')[0]
        # Where a page starts to count what it is told of (base.html), taken before it reads anything. Only for what
        # the browser itself opens, not for what a page's scripts ask for.
        if (
            user_id.isdecimal()
            and has_request_context()
            and request.headers.get('Sec-Fetch-Dest', 'document') in ('document', 'iframe')
        ):
            g.live_revision = revisions.current(int(user_id))
        user = db.session.get(User, int(user_id)) if user_id.isdecimal() else None
        return user if user is not None and user.get_id() == session_id else None

    def verify_password(self, password: str) -> bool:
        # A row without a hash has no password to match (werkzeug raises on None).
        return self.password_hash is not None and run_aside(check_password_hash, self.password_hash, password)

    def generate_confirmation_token(self) -> str:
        s = Serializer(current_app.config['SECRET_KEY'])
        return s.dumps({'confirm': self.id})

    def generate_reset_token(self) -> str:
        from app.lib.mfa import binding

        s = Serializer(current_app.config['SECRET_KEY'])
        return s.dumps({'reset': self.id, 'binding': binding(self)})

    @staticmethod
    def from_reset_token(token: str) -> User | None:
        """The account a reset link is for. It works for an hour and once: it is bound to the password it replaces."""
        from app.lib.mfa import binding

        s = Serializer(current_app.config['SECRET_KEY'])
        try:
            data = s.loads(token, max_age=3600)
        except BadData:
            return None
        if not isinstance(data, dict) or not isinstance(data.get('reset'), int):
            return None
        user = db.session.get(User, data['reset'])
        return user if user is not None and data.get('binding') == binding(user) else None

    @staticmethod
    def reset_password(token: str, new_password: str) -> bool:
        user = User.from_reset_token(token)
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
