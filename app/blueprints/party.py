from flask import (
    Blueprint,
    render_template,
    redirect,
    url_for,
    request,
    flash,
    session,
    make_response,
    Response,
    abort,
    current_app,
)
from flask_login import login_required, current_user
import uuid
from app.forms import PartyEditForm
from app.lib.data import load_market, sanitize_data
from app.lib.inventory import Inventory
from app.lib.market import Market
from app.lib.party_utils import get_party_by_id, get_party_by_owner, remove_character_from_party
from app.models import db, User, Character, Party, PartyRoll, PartyMap
from app.socket_events import party_recipient_ids, notify_roll_history_changed
from app.lib.quick_stats import save_character_stat, save_current_stat
from kettlewright import system
from app.lib.companions import save_item_to_companion, finish_companion_transfers, can_transfer_from
from flask_wtf import FlaskForm
import json
import re
from flask_babel import _
from app.lib.dice_feedback import queue_dice

party = Blueprint('party', __name__)


def _board_party(party_id, owner=False):
    target = db.get_or_404(Party, party_id)
    if current_user.id not in party_recipient_ids(target) or owner and current_user.id != target.owner:
        abort(403)
    return target


def _board_data():
    from app.lib.map_drawing import MAX_DRAWING_BYTES

    request.max_content_length = MAX_DRAWING_BYTES + 65536
    if not FlaskForm().validate_on_submit():
        # Tell the page to renew its token (#399): it stays open for whole sessions, longer than a token lasts.
        abort(_board_error('csrf', 'The CSRF token is missing or has expired.'))
    data = request.get_json()
    if not isinstance(data, dict):
        abort(400)
    return data


def _board_json(data):
    response = make_response(data)
    response.headers['Cache-Control'] = 'no-store'
    return response


def _board_error(reason, message):
    """A 400 the whiteboard can act on: renew its token, undo a refused change, or say what to fix (#386)."""
    response = _board_json({'reason': reason, 'message': message})
    response.status_code = 400
    return response


def _board_conflict(reason='changed'):
    response = _board_json({'reason': reason})
    response.status_code = 409
    return response


def _board_write(target, row, conditions, values):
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
    saved = db.session.get(PartyMap, target.id)
    from app import socketio
    from flask import current_app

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
def shared_map(party_id):
    return shared_map_page(party_id)


def shared_map_page(party_id, activity_token=None):
    """The whiteboard page, on the site or (with a token) inside a Discord Activity (#423)."""
    from flask_wtf.csrf import generate_csrf

    target = _board_party(party_id)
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
            has_character=any(c.owner == current_user.id for c in party_characters(target)),
        )
    )
    response.headers['Cache-Control'] = 'no-store'
    return response


@party.route('/party/<int:party_id>/shared-map/scene', methods=['GET', 'POST'])
@login_required
def shared_map_scene(party_id):
    from flask_wtf.csrf import generate_csrf
    from werkzeug.exceptions import BadRequest
    from app.lib.whiteboard import board_state, drawing_value, integer

    target = _board_party(party_id)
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
                return _board_json(('', 204, csrf))
        return _board_json((board_state(db.session.get(PartyMap, party_id)), 200, csrf))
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
        return _board_error('invalid', error.description)
    if current_user.id != target.owner:
        from app.lib.whiteboard import protect_locked_elements

        try:
            protect_locked_elements(state['drawing'], drawing, dungeon=target.players_draw_dungeon)
        except BadRequest as error:
            # The player's page puts the board back as it was (#437).
            return _board_error('protected', error.description)
    if not _board_write(
        target, saved, {'version': version, 'generation': generation}, {'drawing': drawing, 'version': version + 1}
    ):
        return _board_conflict()
    return _board_json({'version': version + 1})


@party.route('/party/<int:party_id>/shared-map/tokens')
@login_required
def shared_map_tokens(party_id):
    from urllib.parse import urlsplit
    from app.lib.companions import can_manage

    target = _board_party(party_id)
    warden = current_user.id == target.owner
    tokens = []

    def companion_token(companion, parent):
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
    return _board_json({'tokens': tokens})


@party.get('/party/<int:party_id>/shared-map/portraits')
@login_required
def shared_map_portraits(party_id):
    """Current artwork for linked tokens, without exposing private monster sheets."""
    return _board_json({'portraits': _board_portraits(_board_party(party_id))})


def _board_portraits(target):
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

    def add(actor, kind='character'):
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
def shared_map_stats(party_id):
    """Viewer-specific live stats; never put private sheets into the shared scene."""
    return _board_json({'actors': _board_stats(_board_party(party_id))})


def _board_stats(target):
    warden = current_user.id == target.owner
    actors = []

    def add(actor, kind='character'):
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
def shared_map_monster_visibility(party_id, companion_id):
    from app.models import Companion

    target = _board_party(party_id, owner=True)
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
        from app import socketio
        from flask import current_app

        for user_id in party_recipient_ids(target):
            try:
                socketio.emit('party_actors_changed', {'party_id': target.id}, room=f'user_{user_id}')
            except Exception:
                current_app.logger.exception('Unable to publish monster visibility change')
    return _board_json({'id': c.id, 'name': c.name, 'shared': c.shared, 'public_notes': c.public_notes})


@party.get('/party/<int:party_id>/shared-map/actors/<int:companion_id>')
@login_required
def shared_map_actor(party_id, companion_id):
    from app.models import Companion

    target = _board_party(party_id)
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
def shared_map_character(party_id, character_id):
    target = _board_party(party_id)
    character = next((c for c in party_characters(target) if c.id == character_id), None)
    if character is None:
        abort(403)
    return redirect(url_for('main.character', username=character.owner_username, url_name=character.url_name))


@party.get('/party/<int:party_id>/shared-map/sheets')
@login_required
def shared_map_sheets(party_id):
    """Compact sheets of your own characters in this party (#423): the Activity has no full sheet."""
    from app.lib.compact_sheet import sheet

    target = _board_party(party_id)
    return _board_json({'characters': [sheet(c) for c in party_characters(target) if c.owner == current_user.id]})


@party.post('/party/<int:party_id>/shared-map/sheets/<int:character_id>')
@login_required
def shared_map_sheet_action(party_id, character_id):
    """One change from the compact sheet, by the character's owner, as with the Discord /pc actions."""
    from app.lib.compact_sheet import apply, sheet

    _board_party(party_id)
    data = _board_data()
    # Serialize read-modify-write changes within this party, as Discord actions do.
    target = Party.query.filter_by(id=party_id).with_for_update().populate_existing().first()
    characters = party_characters(target)
    character = next((c for c in characters if c.id == character_id and c.owner == current_user.id), None)
    if character is None:
        abort(403)
    try:
        apply(character, characters, data)
    except ValueError as error:
        db.session.rollback()
        return _board_error('invalid', str(error))
    db.session.commit()
    return _board_json(sheet(character))


@party.get('/party/<int:party_id>/shared-map/roll-actors')
@login_required
def shared_map_roll_actors(party_id):
    return _board_json({'actors': _board_roll_actors(_board_party(party_id))})


def character_weapons(c):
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


def _board_roll_actors(target):
    # The roller is also the selected token's panel (#375): its HP, attributes, conditions and sheet.
    # The Warden rolls for their monsters and edits every character; a player edits and rolls for their own.
    def character(c):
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
def shared_map_actors(party_id):
    target = _board_party(party_id)
    return _board_json(
        {'stats': _board_stats(target), 'portraits': _board_portraits(target), 'rollActors': _board_roll_actors(target)}
    )


@party.post('/party/<int:party_id>/shared-map/roll')
@login_required
def shared_map_roll(party_id):
    from app.lib.character_rolls import parse_dice, publish_roll
    from app.models import Companion
    import secrets

    target = db.get_or_404(Party, party_id)
    if current_user.id not in party_recipient_ids(target):
        abort(403)
    if not FlaskForm().validate_on_submit():
        abort(400)
    c = None
    character_id = request.form.get('character_id')
    if character_id and request.form.get('companion_id'):
        abort(400)
    if character_id:
        c = db.get_or_404(Character, request.form.get('character_id', type=int))
        # Its player, or the party's Warden rolling its quick rolls on the whiteboard (#543).
        if (
            current_user.id not in (c.owner, target.owner)
            or c.party_id != target.id
            or c.id not in json.loads(target.members or '[]')
        ):
            abort(403)
    if request.form.get('companion_id'):
        c = db.get_or_404(Companion, request.form.get('companion_id', type=int))
        if c.kind != 'monster' or c.party_id != target.id or target.owner != current_user.id:
            abort(403)
    public = bool(character_id) or request.form.get('public_roll') == 'on'
    try:
        sides = parse_dice(request.form.get('dice'))
    except ValueError as error:
        return _board_json({'error': str(error)}), 400
    save = request.form.get('save')
    rules = system()
    if save and (c is None or save not in rules.save_keys or sides != [rules.save_die] or c.get_stat(save) is None):
        abort(400)
    values = [secrets.randbelow(side) + 1 for side in sides]
    result = f'{", ".join(map(str, values))} ({"+".join(f"d{side}" for side in sides)})'
    if save:
        from app.lib.character_rolls import describe_save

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
    return _board_json({'result': result, 'values': values, 'sides': sides})


@party.route('/party/<int:party_id>/shared-map/sources')
@login_required
def shared_map_sources(party_id):
    _board_party(party_id, owner=True)
    from app.models import ContentEntry, PointcrawlMap

    maps = PointcrawlMap.query.join(ContentEntry).filter(ContentEntry.owner_id == current_user.id).all()
    return _board_json(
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


def _board_source(source_id):
    from app.models import PointcrawlMap

    item = db.get_or_404(PointcrawlMap, source_id)
    if item.entry.owner_id != current_user.id:
        abort(403)
    return item


@party.route('/party/<int:party_id>/shared-map/sources/<int:source_id>')
@login_required
def shared_map_preview(party_id, source_id):
    _board_party(party_id, owner=True)
    from app.lib.whiteboard import source_snapshot

    item = _board_source(source_id)
    drawing, digest = source_snapshot(item)
    return _board_json({'source_id': item.id, 'title': item.entry.title, 'drawing': drawing, 'digest': digest})


@party.route('/party/<int:party_id>/shared-map/import', methods=['POST'])
@login_required
def shared_map_import(party_id):
    from app.lib.whiteboard import board_state, source_snapshot, empty_fog, integer

    target = _board_party(party_id, owner=True)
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
    return _board_json(board_state(db.session.get(PartyMap, party_id)))


@party.post('/party/<int:party_id>/shared-map/dungeon-drawing')
@login_required
def shared_map_dungeon_drawing(party_id):
    """The Warden lets players draw the dungeon on the whiteboard, or not (#547). Players' open boards follow at once."""
    target = _board_party(party_id, owner=True)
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
    return _board_json({'allowed': allowed})


@party.route('/party/<int:party_id>/shared-map/fog', methods=['POST'])
@login_required
def shared_map_fog(party_id):
    from app.lib.whiteboard import board_state, fog_operation, integer

    target = _board_party(party_id, owner=True)
    data = _board_data()
    saved = db.session.get(PartyMap, party_id)
    state = board_state(saved)
    generation, version = integer(data, 'generation'), integer(data, 'fog_version')
    if generation != state['generation']:
        return _board_conflict('replaced')
    operation = data.get('operation')
    # Retries of an acknowledged operation are harmless even with an old version.
    if isinstance(operation, dict) and operation.get('id') in state['fog']['applied']:
        return _board_json({'fog': state['fog'], 'fog_version': state['fog_version'], 'generation': generation})
    if version != state['fog_version']:
        return _board_conflict()
    fog, _ = fog_operation(state['fog'], operation)
    if not _board_write(
        target, saved, {'generation': generation, 'fog_version': version}, {'fog': fog, 'fog_version': version + 1}
    ):
        return _board_conflict()
    return _board_json({'fog': fog, 'fog_version': version + 1, 'generation': generation})


def party_characters(target_party):
    members = json.loads(target_party.members) if target_party.members and target_party.members.strip() else []
    by_id = {
        character.id: character
        for character in Character.query.filter(Character.id.in_(members), Character.party_id == target_party.id).all()
    }
    return [by_id[member_id] for member_id in members if member_id in by_id]


def connected_owners(target_party, characters):
    """For the Warden only (#424): players with Kettlewright open, plus the Warden.

    None for everyone else, so players never see each other's presence.
    """
    if not current_user.is_authenticated or current_user.id != target_party.owner:
        return None
    from app.lib.presence import online_user_ids

    return online_user_ids({character.owner for character in characters}) | {target_party.owner}


@party.route('/party/<int:party_id>/members', methods=['GET'])
@login_required
def members(party_id):
    target_party = db.get_or_404(Party, party_id)
    characters = party_characters(target_party)
    response = make_response(
        render_template(
            'partial/partyview/members.html',
            party=target_party,
            characters=characters,
            online=connected_owners(target_party, characters),
            stat_form=FlaskForm(),
        )
    )
    response.headers['Cache-Control'] = 'no-store'
    return response


@party.route('/party/<int:party_id>/members/<int:character_id>/stat', methods=['POST'])
@login_required
def update_member_stat(party_id, character_id):
    target_party = db.get_or_404(Party, party_id)
    character = db.get_or_404(Character, character_id)
    if character.party_id != target_party.id or character.id not in json.loads(target_party.members or '[]'):
        abort(404)
    if current_user.id not in (target_party.owner, character.owner):
        abort(403)
    # The whiteboard's token panel (#375) also sets conditions a player sets (Deprived and Panicked in Cairn), but
    # not one that puts a character out of play (Dead).
    rules = system()
    if request.form.get('stat') in [
        key for key in rules.condition_keys if key not in rules.conditions_with('out_of_play')
    ]:
        return save_character_stat(character)
    return save_current_stat(character)


def get_party_data(ownername, party_url):
    owner = User.query.filter_by(username=ownername).first_or_404()
    party = Party.query.filter_by(owner=owner.id, party_url=party_url).first_or_404()
    join_code = None
    is_owner = False
    is_subowner = False
    if current_user.is_authenticated:
        if party.owner == current_user.id:
            join_code = party.join_code
            is_owner = True
    subowners_list = json.loads(party.subowners) if party.subowners and party.subowners.strip() else []

    if current_user.is_authenticated:
        is_subowner = current_user.id in subowners_list
    characters = party_characters(party)
    for character in characters:
        character.portrait_src = (
            character.image_url
            if character.custom_image
            else url_for('static', filename='images/portraits/' + (character.image_url or 'default-portrait.webp'))
        )

    inventory = Inventory(party)
    inventory.select(0)
    inventory.setItemsWithRolls(False)
    inventory.decorate()

    return party_url, characters, join_code, is_owner, is_subowner, ownername, inventory, party


# Route: view party page
@party.route('/users/<ownername>/parties/<party_url>/', methods=['GET'])
def party_view(ownername, party_url):
    if not current_user.is_authenticated:
        return redirect(url_for('main.index'))
    party_url, characters, join_code, is_owner, is_subowner, ownername, inventory, party = get_party_data(
        ownername, party_url
    )
    from app.lib.monsters import localized_monster_catalog
    from app.lib.module_monsters import campaign_monsters
    from app.lib.jobs import board
    from app.lib.campaigns import known_entries
    from app.lib.campaign_backgrounds import background_panel
    from app.models import Star

    can_view_rolls = current_user.id in party_recipient_ids(party)
    # Party notes and revealed articles are read in the party wiki (#440); the page only links to it.
    campaign_enabled = can_view_rolls
    response = make_response(
        render_template(
            'main/party_view.html',
            party_url=party_url,
            characters=characters,
            join_code=join_code,
            is_owner=is_owner,
            is_subowner=is_subowner,
            party_id=party.id,
            ownername=ownername,
            inventory=inventory,
            party=party,
            can_view_rolls=can_view_rolls,
            roll_form=FlaskForm(),
            stat_form=FlaskForm(),
            templates=localized_monster_catalog(party.monster_art) if is_owner else {},
            form=FlaskForm(),
            module_monsters=campaign_monsters(party.campaign, party.monster_art) if is_owner else [],
            # The campaign's job board (#465), for everyone in the party; None outside a campaign.
            jobs=board(party.campaign, party) if can_view_rolls and party.campaign else None,
            known_ids=set(known_entries(party.id)) if can_view_rolls and party.campaign else set(),
            campaign_enabled=campaign_enabled,
            rolls=PartyRoll.latest(party.id, current_user.id) if can_view_rolls else [],
            online=connected_owners(party, characters),
            wilderness_mounts=wilderness_mounts(party, characters),
            # The party's watch and its hex maps for Travel (#604).
            party_watch=watch_view(party),
            travel_maps=travel_choices(party) if is_owner and system().has('wilderness') else [],
            backgrounds=background_panel(party) if is_owner and campaign_enabled else None,
            # A bookmark (#476) for anyone in the party; None hides the star.
            starred=Star.query.filter_by(user_id=current_user.id, kind='party', target_id=party.id).first() is not None
            if can_view_rolls
            else None,
        )
    )
    response.headers['Cache-Control'] = 'no-store'
    return response


@party.post('/warden/roll')
@login_required
def warden_roll():
    from app.lib.warden_rolls import roll_warden
    from app.lib.character_rolls import publish_roll

    if not FlaskForm().validate_on_submit():
        abort(400)
    raw_party = request.form.get('party_id')
    target = None
    if raw_party:
        try:
            party_id = int(raw_party)
        except ValueError:
            abort(400)
        target = db.get_or_404(Party, party_id)
    public = request.form.get('public_roll') == 'on'
    try:
        result = roll_warden(current_user, target, request.form.get('kind'), request.form.get('dice'), public=public)
    except PermissionError:
        abort(403)
    except ValueError as error:
        return _board_json({'error': str(error)}), 400
    db.session.commit()
    publish_roll(target, _('Warden'), result['result'], None if public else current_user.id)
    return _board_json(result)


@party.route('/party/<int:party_id>/roll-history', methods=['GET'])
@login_required
def roll_history(party_id):
    target_party = db.get_or_404(Party, party_id)
    if current_user.id not in party_recipient_ids(target_party):
        abort(403)
    response = make_response(
        render_template(
            'partial/partyview/roll_history_entries.html',
            party=target_party,
            rolls=PartyRoll.latest(party_id, current_user.id),
        )
    )
    response.headers['Cache-Control'] = 'no-store'
    return response


@party.route('/party/<int:party_id>/roll-history/clear', methods=['POST'])
@login_required
def clear_roll_history(party_id):
    target_party = db.get_or_404(Party, party_id)
    if target_party.owner != current_user.id:
        abort(403)
    if not FlaskForm().validate_on_submit():
        abort(400)
    PartyRoll.query.filter_by(party_id=party_id).delete(synchronize_session=False)
    db.session.commit()
    notify_roll_history_changed(target_party)
    return '', 204


# Route: redirect to character view
@party.route('/party/show-user/<username>/<url_name>', methods=['GET'])
def party_show_user(username, url_name):
    response = make_response("Redirect")
    response.headers["HX-Redirect"] = "/users/" + username + "/characters/" + url_name + "/"
    return response


# Route: edit party
@party.route('/party/edit/<ownername>/<party_url>', methods=['GET'])
@login_required
def party_edit(ownername, party_url):
    party_url, characters, join_code, is_owner, is_subowner, ownername, inventory, party = get_party_data(
        ownername, party_url
    )
    if not is_party_warden(party):
        abort(403)
    form = PartyEditForm(obj=party)
    from app.models import Campaign

    campaigns = Campaign.query.filter_by(owner_id=current_user.id).order_by(Campaign.name, Campaign.id).all()
    from app.lib.calendar import calendar

    system_calendar = calendar()
    render = render_template(
        'main/party_edit.html',
        party_url=party_url,
        characters=characters,
        join_code=join_code,
        is_owner=is_owner,
        is_subowner=is_subowner,
        ownername=ownername,
        inventory=inventory,
        party=party,
        form=form,
        campaigns=campaigns,
        calendar_name=system_calendar.get('name') if system_calendar else None,
    )
    response = make_response(render)
    response.headers["HX-Trigger-After-Settle"] = "party-edit"
    return response


# Route: edit party cancel
@party.route('/party/edit/<ownername>/<party_url>/cancel', methods=['GET', 'POST'])
def party_edit_cancel(ownername, party_url):
    party_url, characters, join_code, is_owner, is_subowner, ownername, inventory, party = get_party_data(
        ownername, party_url
    )
    if not can_transfer_from(party):
        abort(403)
    data = request.form
    from app.lib.ground_items import preserve_ground

    restored_items, restored_containers = preserve_ground(
        party, json.loads(data.get('old_items') or '[]'), json.loads(data.get('old_containers') or '[]')
    )
    changed = False
    # restore some data
    if data['old_items'] != None:
        finish_companion_transfers(party, restored_items)
        party.items = json.dumps(restored_items)
        changed = True
    if data['old_containers'] != None:
        party.containers = json.dumps(restored_containers)
        changed = True
    if changed:
        db.session.commit()
    inventory.remove_items_from_characters(json.loads(party.items))
    response = make_response("Redirect")
    response.headers["HX-Redirect"] = "/users/" + ownername + "/parties/" + party_url + "/"
    return response


# Route: edit party save
@party.route('/party/edit/<ownername>/<party_url>/save', methods=['POST'])
@login_required
def party_edit_save(ownername, party_url):
    fields_to_update = ['name', 'description']
    party = get_party_by_owner(ownername, party_url)
    if party is None:
        abort(404)
    if not is_party_warden(party):
        abort(403)
    form = PartyEditForm(obj=party)
    for field in fields_to_update:
        setattr(party, field, sanitize_data(getattr(form, field).data))
    if 'image' in request.form:  # Its picture (#476).
        from app.lib.material_images import image_value

        party.image = image_value(request.form['image'])
    # Move the party to another of the Warden's campaigns, or out of any (#483); it keeps what it was shown.
    if 'campaign_id' in request.form:
        campaign_id = request.form['campaign_id']
        if campaign_id:
            from app.models import Campaign

            campaign = db.session.get(Campaign, int(campaign_id)) if campaign_id.isdigit() else None
            if campaign is None or campaign.owner_id != current_user.id:
                abort(400)
            party.campaign = campaign
        else:
            party.campaign = None
    # Which calendar the party page shows (#147): the game system's, a day count, or none.
    if 'calendar_style' in request.form:
        from app.lib.calendar import STYLES

        if request.form['calendar_style'] not in STYLES:
            abort(400)
        party.calendar_style = request.form['calendar_style']
    # Backward compatibility: update item ids
    items = json.loads(party.items)
    result = []
    for it in items:
        if isinstance(it["id"], int):
            it["id"] = uuid.uuid4().hex
        result.append(it)
    party.items = json.dumps(result)
    finish_companion_transfers(party)
    db.session.commit()
    response = make_response("Redirect")
    response.headers["HX-Redirect"] = "/users/" + ownername + "/parties/" + party_url + "/"
    return response


# Route: remove character from party
@party.route('/party/remove-char/<character_id>/<ownername>/<party_url>', methods=['POST'])
@login_required
def party_remove_char(character_id, ownername, party_url):
    target_party = get_party_by_owner(ownername, party_url)
    if target_party is None:
        abort(404)
    if target_party.owner != current_user.id:
        abort(403)
    character = Character.query.filter_by(id=character_id).first()
    if character is None or character.party_id != target_party.id:
        abort(404)
    remove_character_from_party(character)
    db.session.commit()
    response = make_response("")
    response.headers["HX-Redirect"] = "/party/edit/" + ownername + "/" + party_url
    return response


# Route: delete party
@party.route('/party/delete/<party_id>', methods=['POST'])
@login_required
def party_delete(party_id):
    """Delete a party: its characters are kept and leave it. Back to its campaign."""
    party = get_party_by_id(party_id)
    if party is None:
        abort(404)
    if party.owner != current_user.id:
        abort(403)
    from app.lib.campaign_parties import delete_party

    campaign_id = party.campaign_id
    delete_party(party)
    db.session.commit()
    response = make_response("redirect")
    response.headers["HX-Redirect"] = (
        url_for('campaigns.lobby', campaign_id=campaign_id) if campaign_id else url_for('campaigns.index')
    )
    return response


def is_party_warden(party):
    """Only the Warden changes the party itself: its name, description and storage containers."""
    return party is not None and current_user.is_authenticated and party.owner == current_user.id


def can_edit_storage(party):
    """The Warden and the party's players (co-owners) manage the items in shared storage."""
    if party is None or not current_user.is_authenticated:
        return False
    try:
        subowners = json.loads(party.subowners or '[]')
    except ValueError:
        subowners = []
    return party.owner == current_user.id or current_user.id in subowners


def storage_party(party_id, write=True):
    party = get_party_by_id(party_id)
    if party is None:
        abort(404)
    if write and not can_edit_storage(party):
        abort(403)
    return party


def container_party(party_id):
    """Adding, renaming, resizing or removing storage containers is the Warden's call."""
    party = storage_party(party_id)
    if not is_party_warden(party):
        abort(403)
    return party


# --- PARTY INVENTORY ---


# Route: edit inventory
@party.route('/party/inventory/<party_id>/<container_id>', methods=['GET'])
@login_required
def party_inventory_edit(party_id, container_id):
    party = storage_party(party_id)
    inventory = Inventory(party)
    if container_id != "None":
        inventory.select(int(container_id))
    inventory.setItemsWithRolls(False)
    inventory.decorate()
    return render_template('partial/partyedit/inventory.html', party=party, inventory=inventory)


# Route: edit container dialog
@party.route('/party/inventory/<party_id>/container-edit/<container_id>', methods=['GET'])
@login_required
def party_inventory_container_edit(party_id, container_id):
    party = container_party(party_id)
    inventory = Inventory(party)
    inventory.setItemsWithRolls(False)
    inventory.decorate()
    mode = request.args.get('mode')
    if mode == None or mode == "":
        mode = "edit"
    if mode == "edit":
        container = inventory.get_container(container_id)
    else:
        container = None
    render = render_template(
        'partial/modal/edit_container_party.html', party=party, inventory=inventory, container=container, mode=mode
    )
    response = make_response(render)
    response.headers['HX-Trigger-After-Settle'] = "container-edit"
    return response


# Route: edit container dialog save
@party.route('/party/inventory/<party_id>/container-edit/<container_id>/save', methods=['POST'])
@login_required
def party_inventory_container_edit_save(party_id, container_id):
    party = container_party(party_id)
    inventory = Inventory(party)
    data = request.form
    slots = 1
    if "slots" in data and data["slots"] != "":
        slots = data["slots"]
    if data["mode"] == "edit":
        inventory.update_container(container_id, data["name"], slots, data["carried_by"], data["load"])
        inventory.select(int(container_id))
        container = inventory.get_container(container_id)
    else:
        id = inventory.add_container(data["name"], slots, data["carried_by"], data["load"])
        inventory.select(id)
        container = inventory.get_container(id)
    inventory.decorate()
    return render_template('partial/partyedit/inventory.html', party=party, inventory=inventory)


# Route: select inventory container
@party.route('/party/inventory-select-container/<party_id>/<container_id>', methods=['GET'])
@login_required
def party_inventory_select_container(party_id, container_id):
    party = storage_party(party_id, write=False)
    inventory = Inventory(party)
    inventory.select(int(container_id))
    if inventory.selected_container.get('on_the_ground'):
        return redirect(url_for('ground.view', party_id=party.id))
    inventory.setItemsWithRolls(False)
    inventory.decorate()
    # Editors get the editable fragment on both the party page and Edit party.
    tpl = 'partial/partyedit/inventory.html' if can_edit_storage(party) else 'partial/partyview/inventory.html'
    return render_template(tpl, party=party, inventory=inventory)


# Route: delete container
@party.route('/party/inventory/<party_id>/container-edit/<container_id>/delete', methods=['POST'])
@login_required
def party_inventory_container_delete(party_id, container_id):
    party = container_party(party_id)
    inventory = Inventory(party)
    data = request.form
    inventory.delete_container(container_id, data["delete-items"])
    inventory.select(0)
    inventory.setItemsWithRolls(False)
    inventory.decorate()
    return render_template('partial/partyedit/inventory.html', party=party, inventory=inventory)


# Route: edit item dialog
@party.route('/party/inventory/<party_id>/item-edit/<item_id>', methods=['GET'])
@login_required
def party_inventory_item_edit(party_id, item_id):
    party = storage_party(party_id)
    inventory = Inventory(party)
    inventory.setItemsWithRolls(False)
    inventory.decorate()
    characters = []
    mode = request.args.get('mode')
    if mode == None or mode == "":
        mode = "edit"
    if mode == "edit":
        item = inventory.get_item(item_id)
        members_list = json.loads(party.members) if party.members and party.members.strip() else []
        for member_id in members_list:
            character = Character.query.filter_by(id=member_id).first()
            if character:
                characters.append(character)
    else:
        item = None
    render = render_template(
        'partial/modal/edit_item_party.html',
        characters=characters,
        party=party,
        inventory=inventory,
        item=item,
        mode=mode,
        library=Market().buy([it["name"] for it in load_market()]),
    )
    response = make_response(render)
    response.headers['HX-Trigger-After-Settle'] = "item-edit"
    return response


# Route: edit item save
@party.route('/party/inventory/<party_id>/item-edit/<item_id>/save', methods=['POST'])
@login_required
def party_inventory_item_edit_save(party_id, item_id):
    party = storage_party(party_id)
    inventory = Inventory(party)
    inventory.setItemsWithRolls(False)
    data = request.form
    mode = request.args.get('mode')
    if mode == None or mode == "":
        mode = "edit"
    if data["edit_item_container"].startswith('companion:'):
        if mode != 'edit':
            abort(400)
        from werkzeug.exceptions import HTTPException

        try:
            save_item_to_companion(inventory, item_id, data["edit_item_container"])
        except HTTPException as error:
            db.session.rollback()
            response = make_response(render_template('partial/inventory_error.html', message=error.description))
            response.headers['HX-Retarget'] = '#add-edit-item-modal-error-text'
            return response
    elif mode == "edit":
        item = inventory.update_item(
            item_id,
            data["edit_item_name"],
            data["edit_item_tags"],
            data["edit_item_uses"],
            data["edit_item_charges"],
            data["edit_item_max_charges"],
            data["edit_item_container"],
            data["edit_item_description"],
            armor_active=data.get("edit_item_armor_active") == "on",
        )
        inventory.select(int(item["location"]))
    else:
        item = inventory.create_item(
            data["edit_item_name"],
            data["edit_item_tags"],
            data["edit_item_uses"],
            data["edit_item_charges"],
            data["edit_item_max_charges"],
            data["edit_item_container"],
            data["edit_item_description"],
            armor_active=data.get("edit_item_armor_active") == "on",
            source=Market().find_item_by_label(data["edit_item_name"]),
        )
        inventory.select(int(item["location"]))
    inventory.decorate()
    render = render_template('partial/partyedit/inventory.html', party=party, inventory=inventory)
    response = make_response(render)
    return response


# Route: remove inventory item
@party.route('/party/inventory/<party_id>/<container_id>/item-delete/<item_id>', methods=['GET'])
@login_required
def party_inventory_delete_item(party_id, container_id, item_id):
    party = storage_party(party_id)
    inventory = Inventory(party)
    inventory.delete_item(container_id, item_id)
    inventory.select(int(container_id))
    inventory.setItemsWithRolls(False)
    inventory.decorate()
    render = render_template('partial/partyedit/inventory.html', party=party, inventory=inventory)
    response = make_response(render)
    return response


# Route: change some amount property in item
@party.route('/party/inventory/<party_id>/item-edit/<item_id>/amount', methods=['GET'])
@login_required
def party_inventory_item_edit_amount(party_id, item_id):
    party = storage_party(party_id)
    inventory = Inventory(party)
    prop = request.args.get('property')
    action = request.args.get('action')
    item = inventory.change_amount(item_id, action, prop)
    inventory.select(item["location"])
    inventory.setItemsWithRolls(False)
    inventory.decorate()
    return render_template('partial/partyedit/inventory.html', party=party, inventory=inventory)


# Route: transfer item dialog
@party.route('/party/inventory/<party_id>/item-transfer/<container_id>/<item_id>', methods=['GET'])
@login_required
def party_inventory_item_transfer(party_id, container_id, item_id):
    party = storage_party(party_id)
    inventory = Inventory(party)
    inventory.setItemsWithRolls(False)
    inventory.decorate()
    item = inventory.get_item(item_id)
    members_list = json.loads(party.members) if party.members and party.members.strip() else []
    characters = []
    for member_id in members_list:
        character = Character.query.filter_by(id=member_id).first()
        if character:
            characters.append(character)
    return render_template(
        'partial/modal/transfer_item.html',
        characters=characters,
        party=party,
        inventory=inventory,
        item=item,
        container_id=container_id,
    )


# Route: transfer item dialog accept
@party.route('/party/inventory/<party_id>/item-transfer/<container_id>/<item_id>/transfer', methods=['POST'])
@login_required
def party_inventory_item_transfer_accept(party_id, container_id, item_id):
    party = storage_party(party_id)
    data = request.form
    inventory = Inventory(party)
    if data['member'] and data['member'] != "":
        item = inventory.move_item_to_user(item_id, int(data['member']))
        inventory.select(int(container_id))
    inventory.setItemsWithRolls(False)
    inventory.decorate()
    return render_template('partial/partyedit/inventory.html', party=party, inventory=inventory)


def wilderness_mounts(target_party, characters):
    return [
        pet
        for parent in [*characters, *target_party.hirelings]
        for pet in parent.pets
        if any(int(c.get('slots', 0)) > 0 for c in json.loads(pet.containers or '[]'))
    ]


ROLL_RESULT_LIMIT = 500  # PartyRoll.result column size


def fit_roll(result):
    return result if len(result) <= ROLL_RESULT_LIMIT else result[: ROLL_RESULT_LIMIT - 1] + '…'


def name_list(names, shown=4):
    """Readable list of names that stays short in roll history."""
    if len(names) <= shown:
        return ', '.join(names)
    return _('%(names)s and %(count)s more', names=', '.join(names[:shown]), count=len(names) - shown)


def wilderness_summary(action, participants, form, target, characters):
    """Apply one wilderness action and describe it for everyone in roll history (#305, #306)."""
    from app.lib.wilderness import supply, make_camp, travel

    who = name_list([c.name for c in participants])
    if action == 'supply':
        try:
            bonus = int(form.get('bonus', '0'))
        except ValueError:
            abort(400)
        if not 0 <= bonus <= 4:
            abort(400)
        sides, amount = supply(target, participants, bonus)
        if bonus:
            return _(
                'Supply by %(who)s (+%(bonus)s die steps): d%(sides)s → %(amount)s Rations (3 uses each), added to party storage.',
                who=who,
                bonus=bonus,
                sides=sides,
                amount=amount,
            )
        return _(
            'Supply by %(who)s: d%(sides)s → %(amount)s Rations (3 uses each), added to party storage.',
            who=who,
            sides=sides,
            amount=amount,
        )
    if action == 'camp':
        allowed_mounts = {str(c.id): c for c in wilderness_mounts(target, characters)}
        mount_ids = form.getlist('mounts')
        if len(set(mount_ids)) != len(mount_ids) or any(i not in allowed_mounts for i in mount_ids):
            abort(400)
        report = make_camp(
            target,
            participants,
            [allowed_mounts[i] for i in mount_ids],
            resolve_deprivation=form.get('resolve_deprivation') == 'on',
        )
        parts = [_('Make Camp: %(who)s rested.', who=who)]
        if report['mounts']:
            parts.append(_('Mounts fed: %(names)s.', names=name_list(report['mounts'])))
        parts.append(
            _(
                'Ration uses: %(packs)s from their own packs, %(storage)s from party storage.',
                packs=report['from_packs'],
                storage=report['from_storage'],
            )
        )
        if report['fatigue_removed']:
            parts.append(_('Fatigue removed: %(names)s.', names=name_list(report['fatigue_removed'])))
        if report['still_deprived']:  # The system's words (kettlewright): still Deprived in Cairn.
            parts.append(_(system().words('camp_blocked'), names=name_list(report['still_deprived'])))
        # A night camped: the party's calendar quietly moves to the next day (#147); the party page shows it.
        from app.lib.calendar import advance

        advance(target, camped=True)
        return ' '.join(parts)
    if action == 'travel':
        # Travel spends the party's watch (#604): the history says which comes next, or that a new day began.
        from app.lib.calendar import next_watch

        if form.get('destination'):
            result = map_travel_summary(target, form.get('destination'), form, who)
        else:
            result = path_travel_summary(form.get('path', ''), who)
        return f'{result} {next_watch(target)}'
    if action == 'explore':
        return _('Explore by %(who)s: searched the area for hidden features.', who=who)
    abort(400)


def path_travel_summary(path, who):
    """Travel without a map: the path's chance of getting lost (Cairn 2e)."""
    from app.lib.wilderness import travel

    labels = {'road': _('Road'), 'trail': _('Trail'), 'wilderness': _('Wilderness')}
    if path not in labels:
        abort(400)
    roll, lost = travel(path)
    if roll is not None:
        queue_dice([roll], 6)
    if roll is None:
        return _('Travel by %(path)s (%(who)s): no risk of getting lost.', path=labels[path], who=who)
    if lost:
        return _(
            'Travel by %(path)s (%(who)s): rolled %(roll)s on d6 and got lost. Recovering may take another action.',
            path=labels[path],
            who=who,
            roll=roll,
        )
    return _(
        'Travel by %(path)s (%(who)s): rolled %(roll)s on d6 and stayed on course.',
        path=labels[path],
        who=who,
        roll=roll,
    )


def travel_choices(target):
    """The party's maps for the Travel dialog (#604): where it is, where it's headed, and where it can go. A hex map
    offers its named hexes; a pointcrawl, drawn or image map the points the party was shown."""
    from app.blueprints.campaigns import revealed_maps
    from app.lib import hexes, journeys
    from app.lib.campaigns import map_projection

    choices = []
    for pointcrawl, row in revealed_maps(target.id):
        if pointcrawl.kind not in ('hex', *journeys.KINDS):
            continue
        travel = row.travel or {}
        choice = {
            'id': pointcrawl.id,
            'title': row.title,
            'hex': pointcrawl.kind == 'hex',
            'goal': travel.get('goal'),
            'url': url_for('campaigns.party_map_view', party_id=target.id, map_id=pointcrawl.id),
        }
        if pointcrawl.kind == 'hex':
            grid = pointcrawl.hex_grid or hexes.default_grid()

            def label(key, grid=grid):
                name = grid['cells'].get(key, {}).get('name')
                return f'{hexes.hex_label(key)} · {name}' if name else hexes.hex_label(key)

            named = sorted(
                (key for key, cell in grid['cells'].items() if cell.get('name') and key != travel.get('hex')),
                key=lambda key: hexes.parse_key(key)[::-1],
            )
            choice.update(
                at=label(travel['hex']) if travel.get('hex') else None,
                goal_label=label(travel['goal']) if travel.get('goal') else None,
                places=[(key, _('Hex %(hex)s', hex=label(key))) for key in named],
            )
        else:
            points = {node['id']: node['title'] for node in map_projection(pointcrawl, target.id)['nodes']}
            goal = travel.get('goal')
            choice.update(
                at=points.get(travel.get('node')) if travel.get('node') is not None else None,
                goal_label=points.get(goal, '?') if goal is not None else None,
                journey=travel.get('journey'),
                places=[(node_id, title) for node_id, title in points.items() if node_id != travel.get('node')],
            )
        choices.append(choice)
    return choices


def map_travel_summary(target, destination, form, who):
    """One watch of travel on one of the party's maps (#604). destination is 'map id' (its marked destination) or
    'map id:place': a hex ('c,r') of a hex map, with the hexcrawl rules, or a point (its id) of another map, with the
    Player's Guide rules."""
    from app.lib import hexes, journeys
    from app.lib.calendar import watch
    from app.lib.campaigns import map_projection
    from app.models import PointcrawlMap, PartyPresentation

    map_id, _sep, place = destination.partition(':')
    if not map_id.isdigit():
        abort(400)
    pointcrawl = db.session.get(PointcrawlMap, int(map_id))
    row = (
        PartyPresentation.query.filter_by(entry_id=pointcrawl.entry_id, party_id=target.id, published=True).first()
        if pointcrawl is not None and pointcrawl.kind in ('hex', *journeys.KINDS)
        else None
    )
    if row is None:
        abort(400)
    night = watch(target) == 'night'
    if pointcrawl.kind == 'hex':
        return hex_travel_summary(target, pointcrawl, row, place, form.get('difficulty', ''), night, who)
    points = {node['id']: node['title'] for node in map_projection(pointcrawl, target.id)['nodes']}
    travel = row.travel
    if place:
        if not place.isdigit() or int(place) not in points:
            abort(400)
        travel = journeys.set_goal(travel, int(place))
    try:
        vast = int(form.get('vast', '0'))
    except ValueError:
        abort(400)
    travel, report = journeys.travel_watch(
        travel,
        path=form.get('path', ''),
        distance=form.get('distance', ''),
        terrain=form.get('terrain', ''),
        vast=vast,
        by=acting_name(),
    )
    row.travel = travel
    flag_map_change()
    if report['roll'] is not None:
        queue_dice([report['roll']], 6)
    paths = {'road': _('Road'), 'trail': _('Trail'), 'wilderness': _('Wilderness')}
    goal = points.get(report['goal'], '?')
    parts = [
        _(
            'Travel by %(path)s toward %(place)s on %(map)s (%(who)s).',
            path=paths[report['path']],
            place=goal,
            map=row.title,
            who=who,
        )
    ]
    if report['roll'] is None:
        parts.append(_('No risk of getting lost.'))
    elif report['lost']:
        parts.append(_('Rolled %(roll)s on d6 and got lost: no progress this watch.', roll=report['roll']))
    else:
        parts.append(_('Rolled %(roll)s on d6 and stayed on course.', roll=report['roll']))
    if report['arrived']:
        parts.append(_('Reached %(place)s.', place=goal))
    else:
        parts.append(_('Journey: %(done)s of %(watches)s watches.', done=report['done'], watches=report['watches']))
    return ' '.join(parts)


def acting_name():
    """Who acted, for a travel log: the signed-in user, or the Warden acting from Discord (#607)."""
    from flask import g

    return g.get('acting_name') or current_user.username


def flag_map_change():
    from flask import g

    g.notify_party_maps = True  # Its map pages move the marker once this is saved.


def hex_travel_summary(target, pointcrawl, row, goal, difficulty, night, who):
    """One watch of travel on a hex map (#604), with the hexcrawl rules: the party heads for a hex."""
    from app.lib import hexes
    from app.lib.whiteboard import empty_fog

    if difficulty not in ('', *hexes.DIFFICULTIES):
        abort(400)
    grid = pointcrawl.hex_grid or hexes.default_grid()
    travel = row.travel
    if goal:
        travel = hexes.set_goal(grid, travel, goal)
    fog = row.fog or empty_fog()
    travel, new_fog, report = hexes.hex_travel(
        grid, travel, fog, difficulty=difficulty or None, night=night, by=acting_name()
    )
    row.travel = travel
    if new_fog is not fog:
        row.fog, row.fog_version = new_fog, row.fog_version + 1
    flag_map_change()
    if report['roll'] is not None:
        queue_dice([d for d in (report['roll'], report['face']) if d is not None], 6)

    def label(key):
        name = grid['cells'].get(key, {}).get('name')
        return f'{hexes.hex_label(key)} · {name}' if name else hexes.hex_label(key)

    levels = {'easy': _('Easy'), 'tough': _('Tough'), 'perilous': _('Perilous')}
    parts = [
        _(
            'Travel toward hex %(hex)s on %(map)s (%(who)s): %(difficulty)s.',
            hex=label(report['goal']),
            map=row.title,
            who=who,
            difficulty=levels[report['difficulty']],
        )
    ]
    if report['night']:
        parts.append(_('At night, one step harder.'))
    directions = {
        'N': _('north'),
        'NE': _('northeast'),
        'E': _('east'),
        'SE': _('southeast'),
        'S': _('south'),
        'SW': _('southwest'),
        'W': _('west'),
        'NW': _('northwest'),
    }
    if report['roll'] is None:
        parts.append(_('No risk of getting lost.'))
    elif report['lost'] and report['entered']:
        parts.append(
            _(
                'Rolled %(roll)s on d6 and got lost: wandered %(direction)s into hex %(hex)s.',
                roll=report['roll'],
                direction=directions[hexes.direction_name(grid, report['face'])],
                hex=label(report['entered'][0]),
            )
        )
    elif report['lost']:
        parts.append(
            _('Rolled %(roll)s on d6 and got lost, but the edge of the map turned the party back.', roll=report['roll'])
        )
    else:
        parts.append(_('Rolled %(roll)s on d6 and stayed on course.', roll=report['roll']))
    if not report['lost']:
        if report['arrived']:
            parts.append(_('Reached hex %(hex)s.', hex=label(report['goal'])))
        elif report['partial']:
            parts.append(_('Halfway to hex %(hex)s; another watch reaches it.', hex=label(report['next'])))
        else:
            parts.append(_('Entered %(hexes)s.', hexes=name_list([label(key) for key in report['entered']])))
    return ' '.join(parts)


def wilderness_event_label(roll, event):
    return _('Wilderness event (d6: %(roll)s): %(event)s', roll=roll, event=event)


def dungeon_event_label(roll, event):
    return _('Dungeon event (d6: %(roll)s): %(event)s', roll=roll, event=event)


def event_rolls(roll_event, label, night=False):
    """Roll once on an events table (twice at night) and say what came up, for the roll history. Also used from
    Discord (#607)."""
    results = [roll_event() for _i in range(2 if night else 1)]
    queue_dice([roll for roll, _event in results], 6)
    rolls = [label(roll, event) for roll, event in results]
    return fit_roll(' '.join([_('Night watch, rolled twice:')] + rolls if night else rolls))


def roll_events(party_id, category, roll_event, label, night=False):
    """The Warden rolls once on an events table; the result goes to the shared roll history."""
    target = db.get_or_404(Party, party_id)
    if target.owner != current_user.id:
        abort(403)
    if not FlaskForm().validate_on_submit():
        abort(400)
    result = event_rolls(roll_event, label, night)
    db.session.add(PartyRoll(party_id=target.id, character_name=current_user.username, result=result))
    db.session.commit()
    notify_roll_history_changed(target)
    flash(result, category)
    return redirect(url_for('party.party_view', ownername=target.owner_username, party_url=target.party_url))


def watch_view(target):
    from app.lib import calendar

    key = calendar.watch(target)
    return {'key': key, 'name': calendar.watch_name(key), 'icon': calendar.WATCH_ICONS[key]}


@party.post('/party/<int:party_id>/watch')
@login_required
def party_watch(party_id):
    """The Warden moves the party to its next watch (#604); after the night, a new day. It goes to the roll history."""
    from app.lib import calendar

    procedure_or_404('wilderness')
    target = db.get_or_404(Party, party_id)
    if target.owner != current_user.id:
        abort(403)
    if not FlaskForm().validate_on_submit():
        abort(400)
    result = calendar.next_watch(target)
    db.session.add(PartyRoll(party_id=target.id, character_name=current_user.username, result=fit_roll(result)))
    db.session.commit()
    notify_roll_history_changed(target)
    flash(result, 'wilderness')
    return redirect(
        url_for('party.party_view', ownername=target.owner_username, party_url=target.party_url) + '#procedures'
    )


@party.post('/party/<int:party_id>/calendar')
@login_required
def party_calendar(party_id):
    """The party's day in the game system's calendar (#147), for its Warden: the next day, a date, or a note (where
    the party is). Each goes to the roll history."""
    from app.lib import calendar

    target = db.get_or_404(Party, party_id)
    if target.owner != current_user.id:
        abort(403)
    if not FlaskForm().validate_on_submit():
        abort(400)
    if calendar.mode(target) == 'off':
        abort(404)
    try:
        result = calendar_change(target, request.form.get('action'), request.form)
    except ValueError as reason:  # Reclamation in a year without it (#595): say so, rather than a Bad Request.
        flash(str(reason), 'calendar')
        if request.form.get('back') == 'calendar':
            return redirect(url_for('party.calendar_page', party_id=target.id, day=target.calendar_day))
        return redirect(url_for('party.party_view', ownername=target.owner_username, party_url=target.party_url))
    db.session.add(PartyRoll(party_id=target.id, character_name=current_user.username, result=fit_roll(result)))
    db.session.commit()
    notify_roll_history_changed(target)
    if request.form.get('back') == 'calendar':  # "Make it today" on the calendar page (#581).
        return redirect(url_for('party.calendar_page', party_id=target.id, day=target.calendar_day))
    return redirect(url_for('party.party_view', ownername=target.owner_username, party_url=target.party_url))


def calendar_change(target, action, form):
    """Move the party's day: the next day, a date (a day number, or year, month and day), or a note where the party
    is. Returns the line for the roll history; ValueError (its reason) for a date the calendar doesn't have; 400 for
    anything else. Also used from Discord (#607). The caller commits."""
    from app.lib import calendar

    kind, data = calendar.mode(target), calendar.calendar()
    if action == 'next':
        return _('A new day: %(day)s.', day=calendar.advance(target))
    if action == 'set' and kind == 'days':
        number = str(form.get('number', ''))
        if not number.isdigit() or not 1 <= int(number) <= 999999:
            abort(400)
        target.calendar_day = int(number) - 1
        return _('The date is now %(day)s.', day=calendar.day_count(target.calendar_day))
    if action == 'set':
        try:
            year, month, day = (int(form.get(field, '')) for field in ('year', 'month', 'day'))
        except (TypeError, ValueError):
            abort(400)
        if year > 99999:
            abort(400)
        reason = calendar.not_a_date(data, year, month, day)
        if reason:
            raise ValueError(reason)
        day = calendar.day_number(data, year, month, day)
        if day is None:
            abort(400)
        target.calendar_day = day
        return _('The date is now %(day)s.', day=calendar.day_line(calendar.date(day, data)))
    if action == 'note':
        note = ' '.join(str(form.get('note') or '').split())[:200]
        if not note:
            abort(400)
        return f'{calendar.today(target)}: {note}'
    abort(400)


def _calendar_party(party_id):
    """The calendar page's party (#581), for everyone in it; 404 when its calendar is off."""
    from app.lib import calendar

    target = _board_party(party_id)
    if calendar.mode(target) == 'off':
        abort(404)
    return target


def _number(name, signed=False):
    """A whole number from the query string, or None; signed for a day before the calendar's first (#596)."""
    value = request.args.get(name, '')
    digits = value[1:] if signed and value.startswith('-') else value
    return int(value) if digits.isdigit() and len(digits) < 8 else None


MAX_CALENDAR_DAY = 9_999_999


def _calendar_day(value):
    """A calendar_day from a form, or None: back to the calendar's first year (#596), up to MAX_CALENDAR_DAY."""
    from app.lib import calendar

    digits = value[1:] if value.startswith('-') else value
    if not digits.isdigit() or len(digits) > 8:
        return None
    day = int(value)
    return day if min(calendar.first_day(), 0) <= day <= MAX_CALENDAR_DAY else None


@party.get('/party/<int:party_id>/calendar')
@login_required
def calendar_page(party_id):
    """The party's calendar (#581), a month (or a year) at a time, for its Warden and players: each day's history and
    notes, today and the days to come. ?year=&month= (or ?page= for a day count) picks the month, ?view=year a year,
    ?day= a day (a calendar_day) to read."""
    from app.lib import calendar
    from app.models import CalendarNote

    target = _calendar_party(party_id)
    selected = _number('day', signed=True)
    if selected is not None and not min(calendar.first_day(), 0) <= selected <= MAX_CALENDAR_DAY:
        selected = None
    show = 'year' if request.args.get('view') == 'year' else 'month'
    month = request.args.get('month', '')
    month = int(month) if month.isdigit() and len(month) < 3 else None
    shown = calendar.page(
        target, year=_number('year'), month=month, number=_number('page'), selected=selected, show=show
    )
    if shown is None:
        abort(404)
    cells = shown['cells'] if shown['show'] == 'month' else [c for m in shown['months'] for c in m['cells']]
    first, last = cells[0]['day'], cells[-1]['day']
    if selected is None and shown['show'] == 'month' and first <= shown['today'] <= last:
        selected = shown['today']
    visible = db.or_(PartyRoll.private_user_id.is_(None), PartyRoll.private_user_id == current_user.id)
    in_view = PartyRoll.calendar_day.between(first, last)
    history = dict(
        db.session.query(PartyRoll.calendar_day, db.func.count())
        .filter(PartyRoll.party_id == target.id, visible, in_view)
        .group_by(PartyRoll.calendar_day)
    )
    notes = dict(
        db.session.query(CalendarNote.day, db.func.count())
        .filter(CalendarNote.party_id == target.id, CalendarNote.day.between(first, last))
        .group_by(CalendarNote.day)
    )
    day = None
    if selected is not None:
        day = {
            'day': selected,
            'title': calendar.heading(target, selected),
            'notes': CalendarNote.query.filter_by(party_id=target.id, day=selected).order_by(CalendarNote.id).all(),
            'history': PartyRoll.query.filter(
                PartyRoll.party_id == target.id, visible, PartyRoll.calendar_day == selected
            )
            .order_by(PartyRoll.id)
            .limit(100)
            .all(),
        }
        if calendar.mode(target) == 'system':
            day['when'] = calendar.date(selected)
            day['holidays'] = [
                {
                    'name': calendar.name(h['name']),
                    'when': calendar.name(h['when']),
                    'description': calendar.name(h['description']),
                }
                for h in day['when']['holidays']
            ]
    response = make_response(
        render_template(
            'main/party_calendar.html',
            party=target,
            cal=shown,
            day=day,
            history=history,
            notes=notes,
            is_owner=target.owner == current_user.id,
            form=FlaskForm(),
        )
    )
    response.headers['Cache-Control'] = 'no-store'
    return response


@party.post('/party/<int:party_id>/calendar/notes')
@login_required
def calendar_note_add(party_id):
    """A note on a day of the party's calendar (#581), by anyone in the party."""
    from app.models import CalendarNote

    target = _calendar_party(party_id)
    if not FlaskForm().validate_on_submit():
        abort(400)
    day, text = _calendar_day(request.form.get('day', '')), (request.form.get('text') or '').strip()[:500]
    if day is None or not text:
        abort(400)
    db.session.add(CalendarNote(party_id=target.id, day=day, user_id=current_user.id, text=text))
    db.session.commit()
    return redirect(url_for('party.calendar_page', party_id=target.id, day=day) + '#calendar-day')


@party.post('/party/<int:party_id>/calendar/notes/<int:note_id>/delete')
@login_required
def calendar_note_delete(party_id, note_id):
    """Its writer or the Warden takes a note off the calendar (#581)."""
    from app.models import CalendarNote

    target = _calendar_party(party_id)
    note = db.get_or_404(CalendarNote, note_id)
    if note.party_id != target.id:
        abort(404)
    if current_user.id not in (note.user_id, target.owner):
        abort(403)
    if not FlaskForm().validate_on_submit():
        abort(400)
    day = note.day
    db.session.delete(note)
    db.session.commit()
    return redirect(url_for('party.calendar_page', party_id=target.id, day=day) + '#calendar-day')


def procedure_or_404(feature):
    """The party procedures are features of the game system (kettlewright): Cairn's. Without one, no such action."""
    if not system().has(feature):
        abort(404)


@party.post('/party/<int:party_id>/wilderness/event')
@login_required
def wilderness_event_roll(party_id):
    """Cairn 2e: after everyone acts, the Warden rolls once on Wilderness Events (twice at night)."""
    procedure_or_404('wilderness')
    from app.lib.wilderness import wilderness_event

    return roll_events(
        party_id, 'wilderness', wilderness_event, wilderness_event_label, night=request.form.get('night') == 'on'
    )


@party.post('/party/<int:party_id>/dungeon/event')
@login_required
def dungeon_event_roll(party_id):
    """Cairn 2e: rolled when the party lingers, moves fast or loudly, or enters a new area."""
    procedure_or_404('dungeon_turns')
    from app.lib.wilderness import dungeon_event

    return roll_events(party_id, 'dungeon', dungeon_event, dungeon_event_label)


def dungeon_summary(action, participants, form, target, characters):
    """Apply one dungeon action and describe it for everyone in roll history."""
    from app.lib.wilderness import rest

    who = name_list([c.name for c in participants])
    if action == 'search':
        searched = ' '.join(form.get('target', '').split())[:100]
        if searched:
            return _('Search by %(who)s: %(target)s.', who=who, target=searched)
        return _('Search by %(who)s.', who=who)
    if action == 'rest':
        report = rest(participants)
        parts = [_('Rest by %(who)s.', who=who)]
        if report['restored']:
            parts.append(
                _(
                    'HP restored: %(names)s.',
                    names=name_list(
                        ['%s (%s → %s)' % (name, before, after) for name, before, after in report['restored']]
                    ),
                )
            )
        if report['already_full']:
            parts.append(_('Already at full HP: %(names)s.', names=name_list(report['already_full'])))
        if report['deprived']:  # The system's words (kettlewright): Deprived in Cairn.
            parts.append(_(system().words('rest_blocked'), names=name_list(report['deprived'])))
        return ' '.join(parts)
    abort(400)


def party_action(party_id, category, actions, summarize):
    """Shared checks for wilderness and dungeon actions: Warden only, living members, one submission."""
    target = db.get_or_404(Party, party_id)
    if target.owner != current_user.id:
        abort(403)
    if not FlaskForm().validate_on_submit():
        abort(400)
    characters = party_characters(target)
    selected = request.form.getlist('participants')
    # Characters still in play (not Dead in Cairn: kettlewright's out-of-play conditions).
    by_id = {str(c.id): c for c in characters if not system().has_effect(system().active_conditions(c), 'out_of_play')}
    if not selected:
        flash(_('You need to select a PC first'), category)
        return redirect(url_for('party.party_view', ownername=target.owner_username, party_url=target.party_url))
    if len(set(selected)) != len(selected) or any(i not in by_id for i in selected):
        abort(400)
    participants = [by_id[i] for i in selected]
    action = request.form.get('action')
    if action not in actions:
        abort(400)
    try:
        # Compare-and-swap prevents a second submission from spending or awarding twice.
        version = int(request.form.get('version', ''))
    except ValueError:
        abort(400)
    changed = Party.query.filter_by(id=target.id, version=version).update(
        {Party.version: Party.version + 1}, synchronize_session=False
    )
    if not changed:
        db.session.rollback()
        flash(_('The party changed. Review its current resources and try again.'), category)
        return redirect(url_for('party.party_view', ownername=target.owner_username, party_url=target.party_url))
    try:
        result = summarize(action, participants, request.form, target, characters)
        db.session.add(PartyRoll(party_id=target.id, character_name=current_user.username, result=fit_roll(result)))
        db.session.commit()
        notify_roll_history_changed(target)  # HP changes reach member lists through the commit hook.
        from flask import g

        if g.pop('notify_party_maps', False):  # Travel moved the party on a hex map (#604).
            from app.lib.campaigns import notify_parties

            notify_parties([target.id])
        flash(result, category)
    except ValueError as error:
        db.session.rollback()
        flash(_(str(error)), category)
    return redirect(url_for('party.party_view', ownername=target.owner_username, party_url=target.party_url))


@party.post('/party/<int:party_id>/dungeon')
@login_required
def dungeon_action(party_id):
    procedure_or_404('dungeon_turns')
    return party_action(party_id, 'dungeon', ('search', 'rest'), dungeon_summary)


@party.post('/party/<int:party_id>/wilderness')
@login_required
def wilderness_action(party_id):
    procedure_or_404('wilderness')
    if request.form.get('action') == 'camp':
        procedure_or_404('make_camp')
    return party_action(party_id, 'wilderness', ('supply', 'camp', 'travel', 'explore'), wilderness_summary)
