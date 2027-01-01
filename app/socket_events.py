import json
from typing import Any, cast

from flask import current_app
from flask_login import current_user
from flask_socketio import emit, join_room
from sqlalchemy import bindparam, event, inspect, select
from sqlalchemy.orm import Session

from app.extensions import LiveSocketIO
from app.models import Character, Companion, Party, db
from app.lib import live_card, revisions
from app.lib.socket_rate_limit import SocketRateLimiter


MEMBER_OWNERS = select(Character.owner).where(
    Character.id.in_(bindparam('members', expanding=True)), Character.party_id == bindparam('party_id')
)


def party_recipient_ids(party: Party) -> set[int | None]:
    """Resolve current membership for every broadcast, including already-open tabs."""
    members = json.loads(party.members or '[]')
    return {party.owner, *db.session.scalars(MEMBER_OWNERS, {'members': members, 'party_id': party.id})}


def notify_roll_history_changed(party: Party) -> None:
    from app import socketio

    socketio.tell(party_recipient_ids(party), 'roll_history_changed', {'party_id': party.id})


def notify_journal_changed(party: Party) -> None:
    """The party's journal changed (#655): everyone in the party refreshes its Journal tab."""
    from app import socketio

    socketio.tell(party_recipient_ids(party), 'journal_changed', {'party_id': party.id})


def record_party_change(
    changes: dict[int, tuple[set[int], bool]], party_id: int | None, characters: set[int], moved: bool
) -> None:
    """Add to what changed in a party: these characters, and whether anyone joined or left."""
    if party_id is not None:
        known, already_moved = changes.get(party_id, (set(), False))
        changes[party_id] = (known | characters, already_moved or moved)


# Observe committed model changes so edits, rest and inventory changes all refresh
# the party view. Register once at module import, not once per Flask app instance.
@event.listens_for(Session, 'after_flush')
def collect_party_changes(session: Session, flush_context: Any) -> None:
    parties = session.info.setdefault('changed_parties', {})
    actor_ids = session.info.setdefault('changed_actor_party_ids', set())
    for obj in session.new | session.dirty | session.deleted:
        if isinstance(obj, Character):
            party_id = inspect(obj).attrs.party_id.history
            moved = obj in session.new or obj in session.deleted or party_id.has_changes()
            for changed in {obj.party_id, *party_id.deleted}:
                record_party_change(parties, changed, {obj.id}, moved)
            session.info.setdefault('changed_owners', set()).add(obj.owner)
            # The card goes with the news when it says all that changed. None: whoever shows the character asks.
            cards = session.info.setdefault('character_cards', {})
            told = not moved and cards.get(obj.id, obj) is not None and live_card.says_all(obj)
            cards[obj.id] = obj if told else None
        elif isinstance(obj, Party) and inspect(obj).attrs.members.history.has_changes():
            record_party_change(parties, obj.id, set(), True)
        elif isinstance(obj, Companion):
            # A monster's, hireling's or pet's HP or name changed (#375): its sheet and the whiteboard's tokens refresh.
            if obj.party_id:
                actor_ids.add(obj.party_id)
            else:
                session.info.setdefault('changed_pets', set()).add((obj.character_id, obj.hireling_id))


@event.listens_for(Session, 'after_flush_postexec')
def resolve_party_changes(session: Session, flush_context: Any) -> None:
    cards = session.info.get('character_cards', {})
    cards.update({key: live_card.card(found) for key, found in cards.items() if isinstance(found, Character)})
    recipients = session.info.setdefault('party_update_recipients', {})
    changes = session.info.setdefault('party_updates', {})
    for party_id, (characters, moved) in session.info.pop('changed_parties', {}).items():
        party = session.get(Party, party_id)
        if party is not None:
            recipients[party_id] = party_recipient_ids(party)
            record_party_change(changes, party_id, characters, moved)
    actors = session.info.setdefault('actor_update_recipients', {})
    actor_ids = session.info.pop('changed_actor_party_ids', set())
    for character_id, hireling_id in session.info.pop('changed_pets', ()):
        parent = session.get(Character, character_id) if character_id else session.get(Companion, hireling_id)
        if parent is not None and parent.party_id:
            actor_ids.add(parent.party_id)
        elif isinstance(parent, Character):
            session.info.setdefault('changed_owners', set()).add(parent.owner)
    for party_id in actor_ids:
        party = session.get(Party, party_id)
        if party is not None:
            actors[party_id] = party_recipient_ids(party)


@event.listens_for(Session, 'after_commit')
def publish_party_changes(session: Session) -> None:
    # Releasing the Discord action savepoint is not the durable outer commit.
    if session.in_nested_transaction():
        return
    from app import socketio

    cards = session.info.pop('character_cards', {})
    live_card.keep(cards)
    changes = session.info.pop('party_updates', {})
    told: set[int | None] = set()
    for party_id, recipients in session.info.pop('party_update_recipients', {}).items():
        # What changed, so an open page asks again only for what it shows: whose sheets, and whether anyone came or
        # went (what a reader may see can depend on that, not on a character's HP).
        characters, moved = changes[party_id]
        update = {'party_id': party_id, 'characters': sorted(characters), 'members': moved}
        brought = [cards.get(character_id) for character_id in update['characters']]
        if brought and not moved and None not in brought:
            update['cards'] = brought  # What they show now, so they needn't ask.
        told |= recipients
        try:
            socketio.tell(recipients, 'party_members_changed', update)
        except Exception:
            # The data is already committed; a temporary transport failure
            # must not turn a successful save into an HTTP error.
            current_app.logger.exception('Unable to publish party update')
    for party_id, recipients in session.info.pop('actor_update_recipients', {}).items():
        told |= recipients
        try:
            socketio.tell(recipients, 'party_actors_changed', {'party_id': party_id})
        except Exception:
            current_app.logger.exception('Unable to publish party update')
    # A character outside a party has nobody to tell, but its owner may have it open somewhere else.
    revisions.bump(session.info.pop('changed_owners', set()) - told)


@event.listens_for(Session, 'after_rollback')
def discard_party_changes(session: Session) -> None:
    session.info.pop('changed_parties', None)
    session.info.pop('changed_owners', None)
    session.info.pop('changed_pets', None)
    session.info.pop('character_cards', None)
    session.info.pop('party_updates', None)
    session.info.pop('party_update_recipients', None)
    session.info.pop('changed_actor_party_ids', None)
    session.info.pop('actor_update_recipients', None)


def register_socket_events(socketio: LiveSocketIO, redis_url: str | None = None) -> None:
    limiter = SocketRateLimiter(redis_url)
    revisions.configure(redis_url)

    def allow_event(event: str) -> bool:
        try:
            allowed = limiter.allow(
                current_user.id,
                event,
                current_app.config.get('SOCKET_EVENT_LIMIT', 20),
                current_app.config.get('SOCKET_EVENT_WINDOW', 10),
            )
        except Exception:
            current_app.logger.exception('Socket rate limiter unavailable')
            return False
        if not allowed:
            emit('rate_limited', {'message': 'Too many events. Please wait a moment.'})
        return allowed

    def mark_present(user_id: int) -> None:
        """Record a heartbeat (#424). Nothing is pushed: the Warden's party page checks again on its own."""
        from app.lib.presence import presence

        try:
            presence().touch(user_id)
        except Exception:
            current_app.logger.exception('Presence unavailable')

    def connected_user() -> int | None:
        """Whose connection this is. It was signed in when it was made, so the account isn't read again."""
        from flask import session

        account = str(session.get('_user_id') or '').partition('.')[0]
        return int(account) if account.isdecimal() else None

    @socketio.on('connect')
    def handle_connect(auth: object = None) -> bool | None:
        if not current_user.is_authenticated and not activity_login(auth):
            return False
        join_room(f'user_{current_user.id}')
        mark_present(current_user.id)
        if isinstance(auth, dict) and 'seen' in auth:  # What the page has got to (live_connection.js).
            now = revisions.current(current_user.id)
            if auth['seen'] != now:
                emit('missed', now)
        return None

    def activity_login(auth: object) -> bool:
        """The whiteboard in a Discord Activity signs its socket in with its token (#423).

        This connection's own session then holds the user, the token's CSRF secret (for the
        laser) and its party; other parties' boards and dice from other pages stay closed to it.
        """
        from flask import session
        from flask_login import login_user
        from app.lib.activity import read
        from app.models import User

        claims = read(auth.get('activity'), 'session') if isinstance(auth, dict) else None
        user = db.session.get(User, claims['u']) if claims else None
        if not claims or user is None:
            return False
        login_user(user)
        session['csrf_token'], session['activity_party'] = claims['c'], claims['p']
        return True

    def activity_party() -> int | None:
        from flask import session

        return session.get('activity_party')

    @socketio.on('presence')
    def handle_presence() -> None:
        # Heartbeats are quiet: over the limit they are simply ignored, never a warning.
        user_id = connected_user()
        if user_id is None:
            return
        try:
            allowed = limiter.allow(user_id, 'presence', 20, 10)
        except Exception:
            return
        if allowed:
            mark_present(user_id)

    @socketio.on('online')
    def handle_online(party_id: object = None) -> list[int] | None:
        """For the Warden's party page (#424): the characters whose players have Kettlewright open."""
        from app.lib.presence import online_user_ids

        user_id = connected_user()
        party = db.session.get(Party, party_id) if type(party_id) is int else None
        if user_id is None or party is None or party.owner != user_id or activity_party() not in (None, party.id):
            return None
        members = db.session.execute(
            select(Character.id, Character.owner).where(
                Character.id.in_(json.loads(party.members or '[]')), Character.party_id == party.id
            )
        ).all()
        online = online_user_ids({owner for _id, owner in members if owner is not None}) | {user_id}
        return [character_id for character_id, owner in members if owner in online]

    @socketio.on('seen')
    def handle_seen(revision: object = None) -> bool | str:
        """A page that is shown again says what it has got to: True when it has missed nothing, else where it goes on."""
        user_id = connected_user()
        now = revisions.current(user_id) if user_id is not None else ''
        return True if now and revision == now else now

    @socketio.on('whiteboard_laser')
    def handle_whiteboard_laser(data: object) -> None:
        import math
        from flask import request
        from flask_wtf.csrf import validate_csrf
        from wtforms.validators import ValidationError
        from app.models import PartyMap

        if not current_user.is_authenticated or not isinstance(data, dict):
            return
        party_id, generation = data.get('party_id'), data.get('generation')
        if type(party_id) is not int or type(generation) is not int:
            return
        if activity_party() not in (None, party_id):
            return
        if current_app.config.get('WTF_CSRF_ENABLED', True):
            try:
                validate_csrf(data.get('csrf_token'))
            except ValidationError:
                return
        pointer, button = data.get('pointer'), data.get('button')
        if button not in ('up', 'down'):
            return
        if pointer is not None and (
            not isinstance(pointer, dict)
            or pointer.get('tool') != 'laser'
            or button not in ('up', 'down')
            or any(
                type(pointer.get(key)) not in (int, float)
                or not math.isfinite(pointer[key])
                or abs(pointer[key]) > 1000000
                for key in ('x', 'y')
            )
        ):
            return
        try:
            if not limiter.allow(current_user.id, 'whiteboard_laser', 40, 1):
                return
        except Exception:
            current_app.logger.exception('Laser rate limiter unavailable')
            return
        target = db.session.get(Party, party_id)
        if target is None:
            return
        recipients = party_recipient_ids(target)
        if current_user.id not in recipients:
            return
        board = db.session.get(PartyMap, party_id)
        if generation != (board.generation if board else 1):
            return
        payload = {
            'party_id': party_id,
            'generation': generation,
            'sender': cast(Any, request).sid,
            'pointer': {key: pointer[key] for key in ('x', 'y', 'tool')} if pointer else None,
            'button': button,
            'username': current_user.username,
        }
        socketio.tell(recipients, 'whiteboard_laser', payload, skip_sid=cast(Any, request).sid)

    @socketio.on('roll_dice')
    def handle_roll_dice(data: object) -> dict[str, Any] | None:
        if not current_user.is_authenticated or not isinstance(data, dict):
            return None
        # The whiteboard rolls over HTTP; an Activity's socket is for the board only.
        if activity_party() is not None:
            return None
        if not allow_event('roll_dice'):
            return None
        is_companion = data.get('companion_id') is not None
        if is_companion and data.get('character_id') is not None:
            return {'error': 'Choose either a character or a companion.'}
        try:
            raw_actor = data.get('companion_id' if is_companion else 'character_id')
            if raw_actor is None:
                return None
            actor_id = int(raw_actor)
            raw_party = data.get('party_id')
            party_id = int(raw_party) if raw_party not in (None, 'None', '') else None
        except (TypeError, ValueError):
            return None
        from app.lib.character_rolls import roll_character, roll_companion, publish_roll

        actor: Character | Companion | None = (
            db.session.get(Companion, actor_id) if is_companion else db.session.get(Character, actor_id)
        )
        try:
            if is_companion:
                companion = actor if isinstance(actor, Companion) else None
                result, party = roll_companion(companion, data.get('dice'), expected_party=party_id)
            else:
                save = data.get('save') if isinstance(data.get('save'), str) else None
                character = actor if isinstance(actor, Character) else None
                result, party = roll_character(
                    current_user.id, character, data.get('dice'), expected_party=party_id, save=save
                )
        except (ValueError, PermissionError) as error:
            return {'error': str(error)}
        assert actor is not None  # The rolls refuse a missing actor.
        db.session.commit()
        publish_roll(party, actor.name, result['result'])
        return result
