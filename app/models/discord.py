"""Discord identities and per-channel game context; no OAuth tokens are stored."""

from __future__ import annotations

from sqlalchemy.orm import Mapped, mapped_column

from .globals import Model, db


class DiscordAccount(Model):
    __tablename__ = 'discord_accounts'
    user_id: Mapped[int] = mapped_column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    discord_id: Mapped[str] = mapped_column(db.String(20), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(db.String(100), nullable=False)


class DiscordChannel(Model):
    __tablename__ = 'discord_channels'
    guild_id: Mapped[str] = mapped_column(db.String(20), primary_key=True)
    channel_id: Mapped[str] = mapped_column(db.String(20), primary_key=True)
    party_id: Mapped[int] = mapped_column(db.Integer, db.ForeignKey('parties.id', ondelete='CASCADE'), nullable=False)
    linked_by: Mapped[int] = mapped_column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    # The party's rolls and procedures from the website post here too (#607): /warden feed.
    feed: Mapped[bool] = mapped_column(db.Boolean, nullable=False, default=False, server_default=db.false())


class DiscordSelection(Model):
    __tablename__ = 'discord_selections'
    user_id: Mapped[int] = mapped_column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    guild_id: Mapped[str] = mapped_column(db.String(20), primary_key=True)
    channel_id: Mapped[str] = mapped_column(db.String(20), primary_key=True)
    character_id: Mapped[int] = mapped_column(
        db.Integer, db.ForeignKey('characters.id', ondelete='CASCADE'), nullable=False
    )


class DiscordInteraction(Model):
    __tablename__ = 'discord_interactions'
    id: Mapped[str] = mapped_column(db.String(20), primary_key=True)
    discord_id: Mapped[str] = mapped_column(db.String(20), nullable=False)
    created_at: Mapped[int] = mapped_column(db.Integer, nullable=False, index=True)
    response: Mapped[str] = mapped_column(db.Text, nullable=False)
