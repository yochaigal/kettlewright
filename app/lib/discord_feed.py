"""The party's rolls and procedures from the website, posted to its Discord channels that asked for them (#607).

A play-by-post game then sees everything in Discord: a roll made on a character sheet, a Warden's Supply on the
party page, a new day. Private rolls never post. Rolls made with /pc or /warden are already in the channel, so they
don't post twice. Posting happens after the commit, in the background: Discord being slow or down never fails or
slows a save.
"""

from __future__ import annotations

import threading

from flask import current_app, has_app_context
from sqlalchemy import event
from sqlalchemy.orm import Session
from logging import Logger
from typing import Any

API = 'https://discord.com/api/v10'


def message(name: str, result: str) -> str:
    from app.lib.discord_commands import safe_name

    return f'**{safe_name(name)}**: {safe_name(result)}'[:2000]


def feed_channels(party_ids: set[int]) -> dict[int, list[str]]:
    """{party id: [channel ids]} of the channels bound to these parties with the feed on."""
    from app.models import DiscordChannel, Party, db

    channels: dict[int, list[str]] = {}
    for binding in DiscordChannel.query.filter(DiscordChannel.party_id.in_(party_ids), DiscordChannel.feed.is_(True)):
        party = db.session.get(Party, binding.party_id)
        if party is not None and party.owner == binding.linked_by:  # A transferred party must be bound again.
            channels.setdefault(binding.party_id, []).append(binding.channel_id)
    return channels


def post(token: str, channel_id: str, content: str, logger: Logger) -> None:
    import requests

    try:
        response = requests.post(
            f'{API}/channels/{channel_id}/messages',
            timeout=5,
            json={'content': content, 'allowed_mentions': {'parse': []}},
            headers={'Authorization': 'Bot ' + token},
        )
        response.raise_for_status()
    except requests.RequestException:
        logger.warning('Unable to post a roll to a Discord channel')  # No content, channel or token in logs.


@event.listens_for(Session, 'after_flush')
def collect_rolls(session: Session, flush_context: Any) -> None:
    from app.models import PartyRoll

    if session.info.get('discord_interaction'):
        return
    pending = session.info.setdefault('discord_feed_pending', [])
    pending += [
        (roll.party_id, roll.character_name, roll.result)
        for roll in session.new
        if isinstance(roll, PartyRoll) and roll.private_user_id is None
    ]


@event.listens_for(Session, 'after_flush_postexec')
def resolve_rolls(session: Session, flush_context: Any) -> None:
    """Which channels each new roll goes to, while the session can still read (after the commit it can't)."""
    pending = session.info.pop('discord_feed_pending', [])
    if not pending or not has_app_context():
        return
    try:
        if not current_app.config.get('DISCORD_BOT_TOKEN'):
            return
        with session.no_autoflush:
            channels = feed_channels({party_id for party_id, _name, _result in pending})
    except Exception:
        current_app.logger.exception('Unable to find the Discord channels of new rolls')
        return
    posts = session.info.setdefault('discord_feed_posts', [])
    posts += [
        (channel_id, message(name, result))
        for party_id, name, result in pending
        for channel_id in channels.get(party_id, [])
    ]


@event.listens_for(Session, 'after_rollback')
def forget_rolls(session: Session) -> None:
    session.info.pop('discord_feed_pending', None)
    session.info.pop('discord_feed_posts', None)


@event.listens_for(Session, 'after_commit')
def publish_rolls(session: Session) -> None:
    if session.in_nested_transaction():
        return
    posts = session.info.pop('discord_feed_posts', [])
    if not posts or not has_app_context():
        return
    token, logger = current_app.config.get('DISCORD_BOT_TOKEN'), current_app.logger
    for channel_id, content in posts:
        threading.Thread(target=post, args=(token, channel_id, content, logger), daemon=True).start()
