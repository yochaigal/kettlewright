"""The party's shared whiteboard (the board): its scene, tokens, fog, sources, sheets and rolls."""

from __future__ import annotations

from flask.typing import ResponseReturnValue
import json
import re

from flask import (
    abort,
    current_app,
    make_response,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_babel import _
from flask_login import current_user, login_required
from flask_wtf import FlaskForm

from app.lib.party_utils import (
    party_characters,
)
from app.models import Character, Party, PartyMap, PartyRoll, db
from app.socket_events import party_recipient_ids
from kettlewright import system

from .common import (
    board_json,
    board_party,
    party,
)
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from app.models.campaign import PointcrawlMap
    from app.models.companion import Companion
    from werkzeug.wrappers import Response as WerkzeugResponse


def _board_data() -> dict[str, Any]:
    from app.lib.map_drawing import MAX_DRAWING_BYTES

    request.max_content_length = MAX_DRAWING_BYTES + 65536
    if not FlaskForm().validate_on_submit():
        # Tell the page to renew its token (#399): it stays open for whole sessions, longer than a token lasts.
        abort(_board_error('csrf', 'The CSRF token is missing or has expired.'))
    data = request.get_json()
    if not isinstance(data, dict):
        abort(400)
    return data


def _board_error(reason: str, message: str) -> WerkzeugResponse:
    """A 400 the whiteboard can act on: renew its token, undo a refused change, or say what to fix (#386)."""
    response = board_json({'reason': reason, 'message': message})
    response.status_code = 400
    return response


def _board_conflict(reason: str = 'changed') -> WerkzeugResponse:
    response = board_json({'reason': reason})
    response.status_code = 409
    return response


def _board_write(target: Party, row: PartyMap | None, conditions: dict[str, int], values: dict[Any, Any]) -> bool:
    from sqlalchemy.exc import IntegrityError

    from app.lib.whiteboard import board_state, board_update

    previous = board_state(row)
    try:
        if row is None:
            db.session.add(PartyMap(party_id=target.id, **{**board_state(None), **values}))
        elif not PartyMap.query.filter_by(party_id=target.id, **conditions).update(values, synchronize_session=False):
            db.session.rollback()
            return False
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return False
    # Expire the earlier read before publishing versions after the atomic update.
    db.session.expire_all()
    saved = db.session.get_one(PartyMap, target.id)
    from flask import current_app

    from app import socketio

    state = board_state(saved)
    event = {
        'party_id': target.id,
        'version': saved.version,
        'generation': saved.generation,
        'fog_version': saved.fog_version,
        'update': board_update(previous, state),
    }
    for user_id in party_recipient_ids(target):
        try:
            socketio.emit('shared_map_changed', event, room=f'user_{user_id}')
        except Exception:
            current_app.logger.exception('Unable to publish whiteboard update')
    return True


@party.route('/party/<int:party_id>/shared-map')
@login_required
def shared_map(party_id: int) -> ResponseReturnValue:
    return shared_map_page(party_id)


def shared_map_page(party_id: int, activity_token: str | None = None) -> WerkzeugResponse:
    """The whiteboard page, on the site or (with a token) inside a Discord Activity (#423)."""
    from flask_wtf.csrf import generate_csrf

    target = board_party(party_id)
    response = make_response(
        render_template(
            'main/shared_map.html',
            party=target,
            editing=True,
            warden=current_user.id == target.owner,
            players_dungeon=target.players_draw_dungeon,
            # Load map is off until there are maps worth loading (#438); WHITEBOARD_LOAD_MAP turns it back on.
            can_load_maps=current_user.id == target.owner and current_app.config.get('WHITEBOARD_LOAD_MAP', False),
            csrf_token=generate_csrf(),
            roll_form=FlaskForm(),
            activity_token=activity_token,
            has_sheets=bool(_sheet_characters(target)),
        )
    )
    response.headers['Cache-Control'] = 'no-store'
    return response


@party.route('/party/<int:party_id>/shared-map/scene', methods=['GET', 'POST'])
@login_required
def shared_map_scene(party_id: int) -> ResponseReturnValue:
    from flask_wtf.csrf import generate_csrf
    from werkzeug.exceptions import BadRequest

    from app.lib.whiteboard import board_state, drawing_value, integer

    target = board_party(party_id)
    if request.method == 'GET':
        # Each poll hands the page a fresh token, so saves, fog, rolls and the laser
        # keep working however long the board stays open (#386, #399, #400).
        csrf = {'X-CSRF-Token': generate_csrf()}
        if request.args:
            # Check small revision columns before loading the embedded image JSON.
            revision = (
                db.session.query(PartyMap.version, PartyMap.generation, PartyMap.fog_version)
                .filter_by(party_id=party_id)
                .first()
            )
            values = revision if revision else (0, 1, 0)
            if all(
                request.args.get(key, type=int) == value
                for key, value in zip(('version', 'generation', 'fog_version'), values)
            ):
                return board_json(('', 204, csrf))
        return board_json((board_state(db.session.get(PartyMap, party_id)), 200, csrf))
    saved = db.session.get(PartyMap, party_id)
    state = board_state(saved)
    data = _board_data()
    version, generation = integer(data, 'version'), integer(data, 'generation', 1)
    if generation != state['generation']:
        return _board_conflict('replaced')
    if version != state['version']:
        return _board_conflict()
    if 'drawing' not in data:
        abort(400)
    try:
        drawing = drawing_value(
            data['drawing'], stored_files=state['drawing']['files'], reuse_files=data.get('reuse_files')
        )
    except BadRequest as error:
        return _board_error('invalid', error.description or '')
    if current_user.id != target.owner:
        from app.lib.whiteboard import protect_locked_elements

        try:
            protect_locked_elements(state['drawing'], drawing, dungeon=target.players_draw_dungeon)
        except BadRequest as error:
            # The player's page puts the board back as it was (#437).
            return _board_error('protected', error.description or '')
    if not _board_write(
        target, saved, {'version': version, 'generation': generation}, {'drawing': drawing, 'version': version + 1}
    ):
        return _board_conflict()
    return board_json({'version': version + 1})


@party.route('/party/<int:party_id>/shared-map/tokens')
@login_required
def shared_map_tokens(party_id: int) -> ResponseReturnValue:
    from urllib.parse import urlsplit

    from app.lib.companions import can_manage

    target = board_party(party_id)
    warden = current_user.id == target.owner
    tokens: list[dict[str, Any]] = []

    def companion_token(companion: Companion, parent: str) -> dict[str, str | None]:
        return {
            'id': f'companion:{companion.id}',
            'name': companion.name,
            'portrait': companion.portrait_src if companion.image_url or companion.kind == 'monster' else None,
            'kind': companion.kind,
            'parent': parent,
        }

    for character in party_characters(target):
        if not warden and character.owner != current_user.id:
            continue
        portrait = (
            character.image_url
            if character.custom_image
            else url_for('static', filename='images/portraits/' + (character.image_url or 'default-portrait.webp'))
        )
        # No server-side fetching of user-controlled URLs.
        try:
            parsed = urlsplit(portrait or '')
            if parsed.scheme not in ('', 'http', 'https') or parsed.username or parsed.password:
                portrait = None
        except ValueError:
            portrait = None
        tokens.append({'id': character.id, 'name': character.name, 'portrait': portrait})
        tokens.extend(companion_token(pet, character.name) for pet in character.pets)
    for hireling in target.hirelings:
        if not warden and not can_manage(hireling):
            continue
        tokens.append(companion_token(hireling, target.name))
        tokens.extend(companion_token(pet, hireling.name) for pet in hireling.pets)
    if warden:
        tokens.extend(companion_token(monster, target.name) for monster in target.monsters)
    return board_json({'tokens': tokens})


@party.get('/party/<int:party_id>/shared-map/portraits')
@login_required
def shared_map_portraits(party_id: int) -> ResponseReturnValue:
    """Current artwork for linked tokens, without exposing private monster sheets."""
    return board_json({'portraits': _board_portraits(board_party(party_id))})


def _board_portraits(target: Party) -> list[dict[str, str | None]]:
    import re
    from urllib.parse import urlsplit

    from app.lib.whiteboard import board_state

    warden = target.owner == current_user.id
    placed = set()
    for element in board_state(db.session.get(PartyMap, target.id))['drawing']['elements']:
        match = re.match(r'^actor-(companion-)?(\d+)-', element['id'])
        if match:
            placed.add(('companion:' if match[1] else '') + match[2])
    portraits = []

    def add(actor: Character | Companion, kind: str = 'character') -> None:
        key = str(actor.id) if kind == 'character' else f'companion:{actor.id}'
        if key not in placed:
            return
        if kind == 'character':
            portrait = (
                actor.image_url
                if actor.custom_image
                else url_for('static', filename='images/portraits/' + (actor.image_url or 'default-portrait.webp'))
            )
        else:
            portrait = actor.portrait_src if actor.image_url or kind == 'monster' else None
        try:
            parsed = urlsplit(portrait or '')
            if parsed.scheme not in ('', 'http', 'https') or parsed.username or parsed.password:
                portrait = None
        except ValueError:
            portrait = None
        # A placed monster's artwork is already shared, but its private name/stats are not.
        name = '' if kind == 'monster' and not warden and not actor.shared else actor.name
        portraits.append(dict(id=key, name=name, kind=kind, portrait=portrait))

    for character in party_characters(target):
        add(character)
        for pet in character.pets:
            add(pet, pet.kind)
    for hireling in target.hirelings:
        add(hireling, hireling.kind)
        for pet in hireling.pets:
            add(pet, pet.kind)
    for monster in target.monsters:
        add(monster, monster.kind)
    return portraits


@party.get('/party/<int:party_id>/shared-map/stats')
@login_required
def shared_map_stats(party_id: int) -> ResponseReturnValue:
    """Viewer-specific live stats; never put private sheets into the shared scene."""
    return board_json({'actors': _board_stats(board_party(party_id))})


def _board_stats(target: Party) -> list[dict[str, Any]]:
    warden = current_user.id == target.owner
    actors = []

    def add(actor: Character | Companion, kind: str = 'character') -> None:
        if kind == 'monster' and not warden and not actor.shared:
            return
        stats = {
            field: [actor.get_stat(field), actor.get_stat(field + '_max')]
            for field in system().stat_keys
            if actor.get_stat(field) is not None
        }
        if kind == 'character' and 'hp' in stats:
            stats['hp'] = actor.hpValue()
        if not stats:
            return
        data = {
            'id': str(actor.id) if kind == 'character' else f'companion:{actor.id}',
            'name': actor.name,
            'kind': kind,
            'stats': stats,
            'armor': actor.armorValue(),
        }
        if kind != 'character':
            data['attack'] = actor.attack
        if kind == 'monster':
            data['shared'] = actor.shared
        actors.append(data)

    for character in party_characters(target):
        add(character)
        for pet in character.pets:
            add(pet, pet.kind)
    for hireling in target.hirelings:
        add(hireling, hireling.kind)
        for pet in hireling.pets:
            add(pet, pet.kind)
    for monster in target.monsters:
        add(monster, monster.kind)
    return actors


@party.route('/party/<int:party_id>/shared-map/monsters/<int:companion_id>/visibility', methods=['GET', 'POST'])
@login_required
def shared_map_monster_visibility(party_id: int, companion_id: int) -> ResponseReturnValue:
    from app.models import Companion

    target = board_party(party_id, owner=True)
    c = db.get_or_404(Companion, companion_id)
    if c.kind != 'monster' or c.party_id != target.id:
        abort(404)
    if request.method == 'POST':
        data = _board_data()
        shared, notes = data.get('shared'), data.get('public_notes', c.public_notes)
        if type(shared) is not bool or not isinstance(notes, str) or len(notes) > 10000:
            abort(400)
        c.shared, c.public_notes = shared, notes
        db.session.commit()
        from flask import current_app

        from app import socketio

        for user_id in party_recipient_ids(target):
            try:
                socketio.emit('party_actors_changed', {'party_id': target.id}, room=f'user_{user_id}')
            except Exception:
                current_app.logger.exception('Unable to publish monster visibility change')
    return board_json({'id': c.id, 'name': c.name, 'shared': c.shared, 'public_notes': c.public_notes})


@party.get('/party/<int:party_id>/shared-map/actors/<int:companion_id>')
@login_required
def shared_map_actor(party_id: int, companion_id: int) -> ResponseReturnValue:
    from app.models import Companion

    target = board_party(party_id)
    c = db.get_or_404(Companion, companion_id)
    ids = {companion.id for parent in party_characters(target) for companion in parent.pets}
    ids.update(companion.id for companion in target.party_companions)
    ids.update(pet.id for hireling in target.hirelings for pet in hireling.pets)
    if c.id not in ids:
        abort(403)
    if c.kind == 'monster' and current_user.id != target.owner:
        if not c.shared:
            response = make_response(render_template('main/monster_public.html', c=None), 403)
            response.headers['Cache-Control'] = 'no-store'
            return response
        response = make_response(render_template('main/monster_public.html', c=c))
        response.headers['Cache-Control'] = 'no-store'
        return response
    return redirect(url_for('companions.sheet', companion_id=c.id))


@party.get('/party/<int:party_id>/shared-map/characters/<int:character_id>')
@login_required
def shared_map_character(party_id: int, character_id: int) -> ResponseReturnValue:
    target = board_party(party_id)
    character = next((c for c in party_characters(target) if c.id == character_id), None)
    if character is None:
        abort(403)
    return redirect(url_for('main.character', username=character.owner_username, url_name=character.url_name))


def _sheet_characters(target: Party) -> list[Character]:
    """The characters whose sheets you may change: yours, or every one for the Warden (can_edit_character)."""
    return [c for c in party_characters(target) if current_user.id in (c.owner, target.owner)]


@party.get('/party/<int:party_id>/shared-map/sheets')
@login_required
def shared_map_sheets(party_id: int) -> ResponseReturnValue:
    """Compact sheets of your characters in this party, or the whole party's for its Warden (#423, #682): the Activity
    has no full sheet."""
    from app.lib.compact_sheet import sheet

    target = board_party(party_id)
    return board_json({'characters': [sheet(c) for c in _sheet_characters(target)]})


@party.post('/party/<int:party_id>/shared-map/sheets/<int:character_id>')
@login_required
def shared_map_sheet_action(party_id: int, character_id: int) -> ResponseReturnValue:
    """One change from the compact sheet, by the character's owner or the party's Warden, as on the full sheet."""
    from app.lib.compact_sheet import apply, sheet

    board_party(party_id)
    data = _board_data()
    # Serialize read-modify-write changes within this party, as Discord actions do.
    target = Party.query.filter_by(id=party_id).with_for_update().populate_existing().first()
    if target is None:
        abort(404)
    characters = party_characters(target)
    character = next((c for c in _sheet_characters(target) if c.id == character_id), None)
    if character is None:
        abort(403)
    try:
        apply(character, characters, data)
    except ValueError as error:
        db.session.rollback()
        return _board_error('invalid', str(error))
    db.session.commit()
    return board_json(sheet(character))


@party.get('/party/<int:party_id>/shared-map/roll-actors')
@login_required
def shared_map_roll_actors(party_id: int) -> ResponseReturnValue:
    return board_json({'actors': _board_roll_actors(board_party(party_id))})


def character_weapons(c: Character) -> list[dict[str, str]]:
    """A character's quick damage rolls on the whiteboard (#532): each item it carries in its main inventory that has
    a damage die, as [{'name': 'Sword', 'dice': 'd8'}]. Under a condition that weakens attacks (Panicked in Cairn)
    each rolls the system's weak die instead (a d4), as on its sheet."""
    rules = system()
    weak = rules.attack_die(rules.active_conditions(c))
    weapons = []
    for item in json.loads(c.items or '[]'):
        dice = next(
            (tag.replace(' ', '') for tag in item.get('tags') or [] if re.fullmatch(r'd\d+(?: \+ d\d+)?', str(tag))),
            None,
        )
        if item.get('location') == 0 and dice:
            weapons.append({'name': str(item.get('name') or ''), 'dice': f'd{weak}' if weak else dice})
    return weapons[:6]


def _board_roll_actors(target: Party) -> list[dict[str, Any]]:
    # The roller is also the selected token's panel (#375): its HP, attributes, conditions and sheet.
    # The Warden rolls for their monsters and edits every character; a player edits and rolls for their own.
    def character(c: Character) -> dict[str, Any]:
        return dict(
            id=str(c.id),
            name=c.name,
            kind='character',
            hp=[c.hp or 0, c.hp_max or 0],
            weapons=character_weapons(c),
            attributes={
                field: [c.get_stat(field) or 0, c.get_stat(field + '_max') or 0] for field in system().attribute_keys
            },
            # The conditions a player sets in its game system (Deprived, Panicked in Cairn), on or off.
            conditions={
                condition.key: condition.key in system().active_conditions(c)
                for condition in system().conditions
                if 'out_of_play' not in condition.effects
            },
            statUrl=url_for('party.update_member_stat', party_id=target.id, character_id=c.id),
            sheetUrl=url_for('main.character', username=c.owner_username, url_name=c.url_name)
            if c.owner_username and c.url_name
            else None,
        )

    if target.owner == current_user.id:
        actors = [
            dict(
                id=f'companion:{c.id}',
                name=c.name,
                kind='monster',
                stats={field: c.get_stat(field) for field in system().attribute_keys},
                damage=c.attack_dice,
                hp=[c.hp or 0, c.hp_max or 0],
                statUrl=url_for('companions.stat', companion_id=c.id),
                sheetUrl=url_for('companions.sheet', companion_id=c.id),
            )
            for c in target.monsters
        ]
        actors += [character(c) for c in party_characters(target)]
    else:
        actors = [character(c) for c in party_characters(target) if c.owner == current_user.id]
    return actors


@party.get('/party/<int:party_id>/shared-map/actors')
@login_required
def shared_map_actors(party_id: int) -> ResponseReturnValue:
    target = board_party(party_id)
    return board_json(
        {'stats': _board_stats(target), 'portraits': _board_portraits(target), 'rollActors': _board_roll_actors(target)}
    )


@party.post('/party/<int:party_id>/shared-map/roll')
@login_required
def shared_map_roll(party_id: int) -> ResponseReturnValue:
    import secrets

    from app.lib.character_rolls import parse_dice, publish_roll
    from app.models import Companion

    target = db.get_or_404(Party, party_id)
    if current_user.id not in party_recipient_ids(target):
        abort(403)
    if not FlaskForm().validate_on_submit():
        abort(400)
    c: Character | Companion | None = None  # Who rolls: a character, a monster, or the Warden (None).
    character_id = request.form.get('character_id')
    if character_id and request.form.get('companion_id'):
        abort(400)
    if character_id:
        character = db.get_or_404(Character, request.form.get('character_id', type=int))
        c = character
        # Its player, or the party's Warden rolling its quick rolls on the whiteboard (#543).
        if (
            current_user.id not in (character.owner, target.owner)
            or character.party_id != target.id
            or character.id not in json.loads(target.members or '[]')
        ):
            abort(403)
    if request.form.get('companion_id'):
        monster = db.get_or_404(Companion, request.form.get('companion_id', type=int))
        c = monster
        if monster.kind != 'monster' or monster.party_id != target.id or target.owner != current_user.id:
            abort(403)
    public = bool(character_id) or request.form.get('public_roll') == 'on'
    try:
        sides = parse_dice(request.form.get('dice'))
    except ValueError as error:
        return board_json({'error': str(error)}), 400
    save = request.form.get('save')
    rules = system()
    if save and (c is None or save not in rules.save_keys or sides != [rules.save_die] or c.get_stat(save) is None):
        abort(400)
    values = [secrets.randbelow(side) + 1 for side in sides]
    result = f'{", ".join(map(str, values))} ({"+".join(f"d{side}" for side in sides)})'
    if save:
        from app.lib.character_rolls import describe_save

        assert c is not None  # A save needs a roller (checked above).
        result = describe_save(result, save, c.get_stat(save), values[0])
    name = c.name if c else _('Warden') if current_user.id == target.owner else current_user.username
    db.session.add(
        PartyRoll(
            party_id=target.id, character_name=name, result=result, private_user_id=None if public else current_user.id
        )
    )
    db.session.commit()
    # A private roll still refreshes the roller's own history, as Warden rolls do (#399).
    publish_roll(target, name, result, None if public else current_user.id)
    return board_json({'result': result, 'values': values, 'sides': sides})


@party.route('/party/<int:party_id>/shared-map/sources')
@login_required
def shared_map_sources(party_id: int) -> ResponseReturnValue:
    board_party(party_id, owner=True)
    from app.models import ContentEntry, PointcrawlMap

    maps = PointcrawlMap.query.join(ContentEntry).filter(ContentEntry.owner_id == current_user.id).all()
    return board_json(
        {
            'maps': [
                {
                    'id': item.id,
                    'title': item.entry.title,
                    'campaign': item.entry.campaign.name if item.entry.campaign else None,
                    'campaign_id': item.entry.campaign_id,
                }
                for item in maps
            ]
        }
    )


def _board_source(source_id: int) -> PointcrawlMap:
    from app.models import PointcrawlMap

    item = db.get_or_404(PointcrawlMap, source_id)
    if item.entry.owner_id != current_user.id:
        abort(403)
    return item


@party.route('/party/<int:party_id>/shared-map/sources/<int:source_id>')
@login_required
def shared_map_preview(party_id: int, source_id: int) -> ResponseReturnValue:
    board_party(party_id, owner=True)
    from app.lib.whiteboard import source_snapshot

    item = _board_source(source_id)
    drawing, digest = source_snapshot(item)
    return board_json({'source_id': item.id, 'title': item.entry.title, 'drawing': drawing, 'digest': digest})


@party.route('/party/<int:party_id>/shared-map/import', methods=['POST'])
@login_required
def shared_map_import(party_id: int) -> ResponseReturnValue:
    from app.lib.whiteboard import board_state, empty_fog, integer, source_snapshot

    target = board_party(party_id, owner=True)
    data = _board_data()
    saved = db.session.get(PartyMap, party_id)
    state = board_state(saved)
    conditions = {key: integer(data, key) for key in ('generation', 'version', 'fog_version')}
    if any(state[key] != value for key, value in conditions.items()):
        return _board_conflict('changed')
    source = _board_source(integer(data, 'source_id'))
    drawing, digest = source_snapshot(source)
    if data.get('digest') != digest:
        return _board_conflict('source_changed')
    if type(data.get('cover')) is not bool:
        abort(400)
    fog = empty_fog()
    fog['enabled'] = data['cover']
    values = {
        'drawing': drawing,
        'version': state['version'] + 1,
        'generation': state['generation'] + 1,
        'fog': fog,
        'fog_version': state['fog_version'] + 1,
    }
    if not _board_write(target, saved, conditions, values):
        return _board_conflict()
    return board_json(board_state(db.session.get(PartyMap, party_id)))


@party.post('/party/<int:party_id>/shared-map/dungeon-drawing')
@login_required
def shared_map_dungeon_drawing(party_id: int) -> ResponseReturnValue:
    """The Warden lets players draw the dungeon on the whiteboard, or not (#547). Players' open boards follow at once."""
    target = board_party(party_id, owner=True)
    allowed = _board_data().get('allowed')
    if not isinstance(allowed, bool):
        return _board_error('invalid', 'Invalid allowed.')
    target.players_draw_dungeon = allowed
    db.session.commit()
    from app import socketio

    for user_id in party_recipient_ids(target):
        try:
            socketio.emit('board_dungeon_drawing', {'party_id': target.id, 'allowed': allowed}, room=f'user_{user_id}')
        except Exception:
            current_app.logger.exception('Unable to publish dungeon drawing')
    return board_json({'allowed': allowed})


@party.route('/party/<int:party_id>/shared-map/fog', methods=['POST'])
@login_required
def shared_map_fog(party_id: int) -> ResponseReturnValue:
    from app.lib.whiteboard import board_state, fog_operation, integer

    target = board_party(party_id, owner=True)
    data = _board_data()
    saved = db.session.get(PartyMap, party_id)
    state = board_state(saved)
    generation, version = integer(data, 'generation'), integer(data, 'fog_version')
    if generation != state['generation']:
        return _board_conflict('replaced')
    operation = data.get('operation')
    # Retries of an acknowledged operation are harmless even with an old version.
    if isinstance(operation, dict) and operation.get('id') in state['fog']['applied']:
        return board_json({'fog': state['fog'], 'fog_version': state['fog_version'], 'generation': generation})
    if version != state['fog_version']:
        return _board_conflict()
    fog, _ = fog_operation(state['fog'], operation)
    if not _board_write(
        target, saved, {'generation': generation, 'fog_version': version}, {'fog': fog, 'fog_version': version + 1}
    ):
        return _board_conflict()
    return board_json({'fog': fog, 'fog_version': version + 1, 'generation': generation})
