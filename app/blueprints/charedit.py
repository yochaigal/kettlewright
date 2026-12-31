from __future__ import annotations

from flask.typing import ResponseReturnValue
from kettlewright import system
# Character inline editor blueprint

from flask import (
    Blueprint,
    render_template,
    redirect,
    url_for,
    request,
    flash,
    make_response,
    abort,
    send_from_directory,
)
from flask_login import login_required, current_user
from flask_wtf import FlaskForm
from app.models import db, User, Character, Party
from app.lib.system_forms import condition_fields, stat_fields, with_system_stats
import json
import uuid
from app.forms import CharacterEditForm
from app.lib.data import get_char_data, load_images, load_market, load_omens, safeint
from app.lib.inventory import Inventory
from app.lib.market import Market
from app.lib.party_utils import add_character_to_party, remove_character_from_party
from app.lib.paths import character_portrait_link, is_url_image
from app.lib.roll import roll_list
from app.main import sanitize_data
from app.models.character import BACKGROUND_FIELDS
from app.lib.quick_stats import save_character_stat
from app.lib.character_permissions import can_edit_character
from app.lib.scars import apply_scar, delete_scar, scar_effects, take_scar
from app.models import PartyRoll
from app.lib.companions import save_item_to_companion, finish_companion_transfers, can_transfer_from
from unidecode import unidecode
from flask_babel import _
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable
    from werkzeug.wrappers import Response as WerkzeugResponse


character_edit = Blueprint('character_edit', __name__)


@character_edit.app_context_processor
def inventory_permissions() -> dict[str, Callable[..., Any]]:
    return dict(can_edit_inventory=can_transfer_from)


@character_edit.context_processor
def character_editor_context() -> dict[str, bool]:
    # HTMX fragments need the same ownership and edit context as the full page.
    username = (request.view_args or {}).get('username')
    url_name = (request.view_args or {}).get('url_name')
    character = get_char_data(username, url_name)[1] if username and url_name else None
    return dict(
        is_owner=current_user.is_authenticated and current_user.username == username,
        can_edit_sheet=can_edit_character(character) if character is not None else False,
        inventory_full_edit=request.values.get('inventory_context') == 'character',
    )


@character_edit.before_request
def protect_inventory_editor() -> None:
    endpoint = (request.endpoint or '').rsplit('.', 1)[-1]
    editing = endpoint.startswith('charedit_inplace_inventory') or (
        endpoint == 'charedit_inventory_select_container' and request.args.get('mode') == 'edit'
    )
    if editing:
        view_args = request.view_args or {}
        _, character = get_char_data(view_args['username'], view_args['url_name'])
        if not can_transfer_from(character):
            abort(403)
        if request.method == 'POST' and not FlaskForm().validate_on_submit():
            abort(400)


@character_edit.after_request
def refresh_inventory_stats(response: WerkzeugResponse) -> WerkzeugResponse:
    # Container capacity and item uses can change armor or available HP too.
    if (
        (request.endpoint or '').rsplit('.', 1)[-1].startswith('charedit_inplace_inventory')
        and request.method == 'POST'
        and response.status_code == 200
        and 'HX-Retarget' not in response.headers
    ):
        response.headers.setdefault('HX-Trigger', 'refresh-stats')
    return response


# Prepare some party data for template
def prepare_party_data(party_id: int | None) -> tuple[Party | None, str | None]:
    party = Party.query.filter_by(id=party_id).first()
    if party:
        owner_username = db.session.get_one(User, party.owner).username
        party_url = f'users/{owner_username}/parties/{party.party_url}/'
    else:
        party_url = None
    return party, party_url


# Each inline editor writes only its own fields, preserving other sheet changes.
INLINE_SECTIONS = {
    'name': ('name',),
    **{field: (field,) for field in ('traits', 'description', 'bonds', 'omens', 'scars', 'notes')},
    'background': BACKGROUND_FIELDS,
    'party': ('party_code',),
}


@character_edit.route('/charedit/<username>/<url_name>/section/<section>', methods=['GET', 'POST'])
@login_required
def character_section(username: str, url_name: str, section: str) -> ResponseReturnValue:
    user, character = get_char_data(username, url_name)
    if not can_edit_character(character) or (section == 'party' and character.owner != current_user.id):
        abort(403)
    if section not in INLINE_SECTIONS:
        abort(404)
    fields = INLINE_SECTIONS[section]
    form = with_system_stats(CharacterEditForm)(obj=character)
    editing = request.args.get('view') != '1'
    errors = []
    if request.method == 'POST':
        if not FlaskForm().validate_on_submit():
            abort(400)
        editing = True
        for field in fields:
            if not form[field].validate(form):
                errors.extend(form[field].errors)
        if section == 'party' and not errors:
            if request.form.get('leave_party') == '1':
                remove_character_from_party(character)
            else:
                code = (form.party_code.data or '').strip()
                party = Party.query.filter_by(join_code=code).first() if code else None
                if not party:
                    errors.append(_('Invalid party code: %(code)s', code=code))
                else:
                    if character.party_id != party.id:
                        remove_character_from_party(character)
                    character.party_id = party.id
                    character.party_code = code
                    add_character_to_party(character)
        if not errors:
            if section != 'party':
                for field in fields:
                    setattr(character, field, sanitize_data(form[field].data))
            db.session.commit()
            editing = False
    response = section_response(
        character,
        username,
        url_name,
        section,
        editing,
        form=form,
        errors=errors,
        party_button_oob=section == 'party' and request.method == 'POST' and not errors,
    )
    if request.method == 'POST' and not errors:
        response.headers['HX-Trigger'] = json.dumps(
            {'character-section-saved': {'section': section, 'partyId': character.party_id}}
        )
    return response


def section_response(
    character: Character,
    username: str,
    url_name: str,
    section: str,
    editing: bool = False,
    form: CharacterEditForm | None = None,
    errors: tuple[Any, ...] | list[str] = (),
    party_button_oob: bool = False,
) -> WerkzeugResponse:
    """A sheet section (partial/charview/inline_section.html), being edited or read."""
    party, party_url = prepare_party_data(character.party_id)
    response = make_response(
        render_template(
            'partial/charview/inline_section.html',
            section=section,
            editing=editing,
            fields=INLINE_SECTIONS[section],
            form=form or with_system_stats(CharacterEditForm)(obj=character),
            errors=list(errors),
            character=character,
            username=username,
            url_name=url_name,
            is_owner=character.owner == current_user.id,
            stat_form=FlaskForm(),
            party=party,
            party_url=party_url,
            party_button_oob=party_button_oob,
        )
    )
    response.headers['Cache-Control'] = 'no-store'
    return response


def _scar_request(username: str, url_name: str) -> Character:
    user, character = get_char_data(username, url_name)
    if not can_edit_character(character):
        abort(403)
    if not FlaskForm().validate_on_submit():
        abort(400)
    return character


def _scar_response(
    character: Character, username: str, url_name: str, title: str, lines: list[str]
) -> WerkzeugResponse:
    """The Scars card again; the sheet says what was done, like a save roll."""
    response = section_response(character, username, url_name, 'scars')
    response.headers['HX-Trigger'] = json.dumps(
        {'refresh-stats': True, 'scar-notice': {'title': title, 'lines': lines}}
    )
    return response


# Route: take a scar (#553): the one the damage gave, picked in the Scars card's dialog. It waits there, pending, for
# the player to apply its effect when the scar says so (after a rest...); a condition it gives right away is set now.
@character_edit.route('/charedit/<username>/<url_name>/scars/take', methods=['POST'])
@login_required
def scar_take(username: str, url_name: str) -> ResponseReturnValue:
    character = _scar_request(username, url_name)
    name = request.form.get('scar', '')
    done = take_scar(character, name)
    if done is None:
        abort(400)
    db.session.commit()
    return _scar_response(character, username, url_name, _(name), done)


# Route: apply a pending scar's effect (#553): its sub-table, save and dice are rolled and the stat changes.
@character_edit.route('/charedit/<username>/<url_name>/scars/<effect_id>/apply', methods=['POST'])
@login_required
def scar_apply(username: str, url_name: str, effect_id: str) -> ResponseReturnValue:
    character = _scar_request(username, url_name)
    name = next((e['scar'] for e in scar_effects(character) if e['id'] == effect_id), '')
    summary = apply_scar(character, effect_id)
    if summary is None:
        abort(404)
    party = db.session.get(Party, character.party_id) if character.party_id else None
    if party is not None:  # The party sees it in its roll history, like a roll.
        db.session.add(
            PartyRoll(party_id=party.id, character_name=character.name, result=f"{_(name)}: {' '.join(summary)}"[:500])
        )
    db.session.commit()
    if party is not None:
        from app.socket_events import notify_roll_history_changed

        notify_roll_history_changed(party)
    return _scar_response(character, username, url_name, _(name), summary)


# Route: delete a scar (picked by mistake): it leaves the card, and its text leaves the Scars text unless edited since.
# What its effect changed stays: this undoes the pick, not the rolls.
@character_edit.route('/charedit/<username>/<url_name>/scars/<effect_id>/delete', methods=['POST'])
@login_required
def scar_delete(username: str, url_name: str, effect_id: str) -> ResponseReturnValue:
    character = _scar_request(username, url_name)
    name = next((e['scar'] for e in scar_effects(character) if e['id'] == effect_id), '')
    text_removed = delete_scar(character, effect_id)
    if text_removed is None:
        abort(404)
    db.session.commit()
    return _scar_response(
        character,
        username,
        url_name,
        _(name),
        [
            _('Deleted. Your stats stay as they are.'),
            _('Its text was removed from your Scars.')
            if text_removed
            else _('Its text was edited, so it stays in your Scars.'),
        ],
    )


# The old full-page editor is retired: the sheet edits every field in place. Its address opens the sheet.
@character_edit.route('/charedit/<username>/<url_name>')
def charedit_show(username: str, url_name: str) -> ResponseReturnValue:
    get_char_data(username, url_name)  # 404 for a character that doesn't exist, as before.
    return redirect(sheet_url(username, url_name))


def sheet_url(username: str, url_name: str) -> str:
    return url_for('main.character', username=username, url_name=url_name)


# Route: character page save
@character_edit.route('/charedit/<username>/<url_name>/save', methods=['POST'])
@login_required
def charedit_save(username: str, url_name: str) -> ResponseReturnValue:
    user, character = get_char_data(username, url_name)
    if character.owner != current_user.id:
        abort(403)
    form = with_system_stats(CharacterEditForm)(obj=character)
    if not FlaskForm().validate_on_submit():  # The page's CSRF token: another site can't post here.
        abort(400)
    # The game system (kettlewright, #487): its stats and conditions; set_stat keeps a stat without a
    # column in system_stats.
    stats = stat_fields() + condition_fields()
    fields_to_update = ['gold', 'description', 'name', 'omens', 'scars', 'traits', 'bonds', 'notes']
    fields_to_update.extend(BACKGROUND_FIELDS)
    for field in stats:
        character.set_stat(field, sanitize_data(getattr(form, field).data))
    character.apply_thresholds()  # The system's conditions the new stats reach (kettlewright).
    for field in fields_to_update:
        setattr(character, field, sanitize_data(getattr(form, field).data))
    party_code = form.party_code.data
    if party_code is None:
        pass  # The page no longer sends a join code (the party has its own section): keep the party as it is.
    elif party_code != "":
        party = Party.query.filter_by(join_code=party_code.strip()).first()
        if party:
            # One party at a time (#610): leave the old party's member list before joining the new one.
            if character.party_id != party.id:
                remove_character_from_party(character)
            character.party_id = party.id
            add_character_to_party(character)
            character.party_code = party_code
        else:
            flash("Invalid party code: " + party_code)
    else:
        character.party_code = ""
    character.armor = str(character.armorValue())  # update armor
    # Backward compatibility: update item ids
    items = json.loads(character.items or '[]')
    result = []
    for it in items:
        if isinstance(it["id"], int):
            it["id"] = uuid.uuid4().hex
        result.append(it)
    character.items = json.dumps(result)
    finish_companion_transfers(character)
    db.session.commit()

    response = make_response("Redirecting")
    response.headers["HX-Redirect"] = "/users/" + username + "/characters/" + url_name

    return response


# Route: character page cancel
@character_edit.route('/charedit/<username>/<url_name>/cancel', methods=['POST'])
def charedit_cancel(username: str, url_name: str) -> ResponseReturnValue:
    user, character = get_char_data(username, url_name)
    if not current_user.is_authenticated or character.owner != current_user.id:
        abort(403)
    if not FlaskForm().validate_on_submit():
        abort(400)
    data = request.form
    from app.lib.ground_items import ground_revision

    ground_changed = ground_revision(data.get('old_containers')) != ground_revision(character.containers)
    changed = False
    # restore some data
    if data['old_items'] != None and not ground_changed:
        restored_items = json.loads(data['old_items'])
        finish_companion_transfers(character, restored_items)
        character.items = json.dumps(restored_items)
        character.armor = str(character.armorValue())  # update armor
        changed = True
    if data['old_gold'] != None:
        character.gold = safeint(data['old_gold'])
        changed = True
    if data['old_containers'] != None and not ground_changed:
        character.containers = data['old_containers']
        changed = True
    if changed:
        db.session.commit()
    inventory = Inventory(character)
    inventory.remove_items_from_party(json.loads(character.items or '[]'))

    response = make_response("Redirecting")
    response.headers["HX-Redirect"] = "/users/" + username + "/characters/" + url_name
    return response


# ----- PARTY ----


# Route: leave current character party
@character_edit.route('/charedit/leave-party/<username>/<url_name>', methods=['POST'])
@login_required
def charedit_leave_party(username: str, url_name: str) -> ResponseReturnValue:
    user, character = get_char_data(username, url_name)
    if character.owner != current_user.id:
        abort(403)
    if not FlaskForm().validate_on_submit():
        abort(400)
    remove_character_from_party(character)
    db.session.commit()
    response = make_response("Redirect")
    response.headers["HX-Redirect"] = sheet_url(username, url_name)
    return response


# ----- SCARS ----


# ----- PORTRAIT -----


# Route: edit character portrait
@character_edit.route('/charedit/inplace-portrait/<username>/<url_name>', methods=['GET'])
@login_required
def charedit_inplace_portrait(username: str, url_name: str) -> ResponseReturnValue:
    user, character = get_char_data(username, url_name)
    if not can_edit_character(character):
        abort(403)
    images = load_images(include_categories=True)
    return render_template(
        'partial/charedit/portrait.html',
        user=user,
        character=character,
        username=username,
        url_name=url_name,
        images=images,
        portrait_form=FlaskForm(),
    )


# Route: edit character portrait - cancel
@character_edit.route('/charedit/inplace-portrait/<username>/<url_name>/cancel', methods=['GET'])
def charedit_inplace_portrait_cancel(username: str, url_name: str) -> ResponseReturnValue:
    user, character = get_char_data(username, url_name)
    response = make_response("Redirecting")
    response.headers["HX-Redirect"] = sheet_url(username, url_name)
    if request.values.get('sheet_context') == 'inline':
        return render_template(
            'partial/charview/portrait.html',
            character=character,
            username=username,
            url_name=url_name,
            is_owner=current_user.is_authenticated and current_user.id == character.owner,
            portrait_src=character_portrait_link(character),
        )
    return response


# Route: edit character portrait - save
@character_edit.route('/charedit/inplace-portrait/<username>/<url_name>/save', methods=['POST'])
@login_required
def charedit_inplace_portrait_save(username: str, url_name: str) -> ResponseReturnValue:
    user, character = get_char_data(username, url_name)
    if not can_edit_character(character):
        abort(403)
    if request.content_length and request.content_length > 3 * 1024 * 1024:
        return render_template(
            'partial/charedit/portrait.html',
            user=user,
            character=character,
            username=username,
            url_name=url_name,
            images=load_images(include_categories=True),
            portrait_form=FlaskForm(formdata=None),
            error=_('Choose an image smaller than 2 MB.'),
        )
    form = FlaskForm()
    if not form.validate_on_submit():
        abort(400)
    from app.lib.portraits import save_portrait, delete_unreferenced_portrait

    previous_portrait = character.image_url
    upload = request.files.get('portrait-file')
    if upload and upload.filename:
        try:
            portrait_url = save_portrait(upload)
        except ValueError as error:
            return render_template(
                'partial/charedit/portrait.html',
                user=user,
                character=character,
                username=username,
                url_name=url_name,
                images=load_images(include_categories=True),
                portrait_form=form,
                error=_(str(error)),
            )
        character.image_url = portrait_url
        character.custom_image = True
        db.session.commit()
        delete_unreferenced_portrait(previous_portrait)
        response = make_response('Redirecting')
        response.headers['HX-Redirect'] = sheet_url(username, url_name)
        if request.values.get('sheet_context') == 'inline':
            return render_template(
                'partial/charview/portrait.html',
                character=character,
                username=username,
                url_name=url_name,
                is_owner=True,
                portrait_src=character_portrait_link(character),
            )
        return response
    data = request.form
    custom_url = data['custom-url']
    selected_portrait = data['selected-portrait']
    if custom_url != None and custom_url != "":
        if not is_url_image(custom_url):
            print("Bad image url!!!", custom_url)
        else:
            character.image_url = custom_url
            character.custom_image = True
            db.session.commit()
    elif selected_portrait != "" and selected_portrait != None:
        character.image_url = selected_portrait
        character.custom_image = False
        db.session.commit()
    delete_unreferenced_portrait(previous_portrait)
    response = make_response("Redirecting")
    response.headers["HX-Redirect"] = sheet_url(username, url_name)
    if request.values.get('sheet_context') == 'inline':
        return render_template(
            'partial/charview/portrait.html',
            character=character,
            username=username,
            url_name=url_name,
            is_owner=True,
            portrait_src=character_portrait_link(character),
        )
    return response


# ----- EXPORT -----

EXPORT_FORMATS = {
    'json': ('json', 'application/json'),
    'md': ('md', 'text/markdown; charset=utf-8'),
    'txt': ('txt', 'text/plain; charset=utf-8'),
}


# Route: export character as JSON (default), Markdown (?format=md) or plain text (?format=txt)
@character_edit.route('/charedit/export/<username>/<url_name>', methods=['GET'])
def charedit_export(username: str, url_name: str) -> ResponseReturnValue:
    user, character = get_char_data(username, url_name)
    export_format = request.args.get('format', 'json')
    if export_format not in EXPORT_FORMATS:
        abort(404)
    extension, content_type = EXPORT_FORMATS[export_format]
    if export_format == 'json':
        body = character.toJSON()
    else:
        from app.lib.character_markdown import character_text

        body = character_text(character, markdown=export_format == 'md')
    response = make_response(body)
    response.headers.set('Content-Type', content_type)
    response.headers.set(
        'Content-Disposition',
        'attachment',
        filename=unidecode(user.username or '') + '_' + unidecode(character.name) + '.' + extension,
    )
    return response


# Route: rest
@character_edit.route('/charedit/rest/<username>/<url_name>', methods=['POST'])
@login_required
def charedit_rest(username: str, url_name: str) -> ResponseReturnValue:
    user, character = get_char_data(username, url_name)
    if not can_edit_character(character):
        abort(403)
    if not FlaskForm().validate_on_submit():  # It changes the sheet: a POST with the page's CSRF token.
        abort(400)
    # The game system's rest (kettlewright): all HP in Cairn; a roll, cleared conditions, restored lists elsewhere.
    change = character.take_rest()
    db.session.commit()
    response = make_response(
        render_template(
            'partial/charview/stats.html',
            user=user,
            character=character,
            username=username,
            url_name=url_name,
            is_owner=current_user.id == character.owner,
            stat_form=FlaskForm(),
        )
    )
    if change['healed']:
        heal = system().rest.heal
        assert heal is not None  # Dice are rolled only for a rest that heals by dice.
        response.headers['HX-Trigger'] = json.dumps(
            {
                'refresh-lists': True,
                'scar-notice': {
                    'title': _('Rest'),
                    'lines': [
                        _(
                            'Rolled %(dice)s: %(values)s. HP is now %(hp)s.',
                            dice=f"{len(change['healed']) if len(change['healed']) > 1 else ''}d{heal[1]}",
                            values=' + '.join(map(str, change['healed'])),
                            hp=change['hp'],
                        )
                    ],
                },
            }
        )
    else:
        response.headers['HX-Trigger'] = json.dumps({'refresh-lists': True})
    return response


# The sheet's lists (kettlewright: the system's SheetList: spells, talents): add, remove, spend a use, a check.
def _lists_response(character: Character, username: str, url_name: str) -> WerkzeugResponse:
    response = make_response(
        render_template(
            'partial/charview/sheet_lists.html',
            character=character,
            username=username,
            url_name=url_name,
            can_edit_sheet=can_edit_character(character),
            is_owner=current_user.is_authenticated and current_user.id == character.owner,
            stat_form=FlaskForm(),
        )
    )
    response.headers['Cache-Control'] = 'no-store'
    return response


def _list_request(username: str, url_name: str) -> Character:
    user, character = get_char_data(username, url_name)
    if not can_edit_character(character):
        abort(403)
    if request.method == 'POST' and not FlaskForm().validate_on_submit():
        abort(400)
    return character


@character_edit.route('/charedit/<username>/<url_name>/lists', methods=['GET'])
def sheet_lists(username: str, url_name: str) -> ResponseReturnValue:
    user, character = get_char_data(username, url_name)
    return _lists_response(character, username, url_name)


@character_edit.route('/charedit/<username>/<url_name>/lists/<list_key>/add', methods=['POST'])
@login_required
def sheet_list_add(username: str, url_name: str, list_key: str) -> ResponseReturnValue:
    from app.lib.sheet_lists import add_entry

    character = _list_request(username, url_name)
    if add_entry(character, list_key, request.form) is None:
        abort(400)
    db.session.commit()
    return _lists_response(character, username, url_name)


@character_edit.route('/charedit/<username>/<url_name>/lists/<list_key>/<entry_id>/<action>', methods=['POST'])
@login_required
def sheet_list_entry(username: str, url_name: str, list_key: str, entry_id: str, action: str) -> ResponseReturnValue:
    from app.lib import sheet_lists

    character = _list_request(username, url_name)
    if action == 'delete':
        done = sheet_lists.remove_entry(character, list_key, entry_id)
    elif action == 'uses':
        done = sheet_lists.change_uses(character, list_key, entry_id, -1 if request.form.get('step') == '-1' else 1)
    elif action == 'lost':
        done = sheet_lists.set_lost(character, list_key, entry_id, request.form.get('lost') == '1')
    else:
        abort(404)
    if not done:
        abort(404)
    db.session.commit()
    return _lists_response(character, username, url_name)


@character_edit.route('/charedit/<username>/<url_name>/lists/<list_key>/<entry_id>/check', methods=['POST'])
@login_required
def sheet_list_check(username: str, url_name: str, list_key: str, entry_id: str) -> ResponseReturnValue:
    """Use an entry with a check (a spell): a roll like a save, into the party's roll history; a failure may lose it."""
    from flask import jsonify
    from app.lib import sheet_lists
    from app.lib.character_rolls import character_party, publish_roll, roll_for_party

    user, character = get_char_data(username, url_name)
    if character.owner != current_user.id:
        abort(403)
    if not FlaskForm().validate_on_submit():
        abort(400)
    found = sheet_lists.check(character, list_key, entry_id, request.form.get('target'))
    if found is None:
        abort(404)
    stat, target, entry = found
    party = character_party(character)
    rolled = roll_for_party(
        character.name,
        f'd{system().save_die}',
        party,
        save=(stat, character.get_stat(stat), target),
        label=entry['name'],
    )
    sheet_lists.after_check(character, list_key, entry_id, rolled['save']['success'])
    db.session.commit()
    publish_roll(party, character.name, rolled['result'])
    rolled['entry'] = entry['name']
    response = jsonify(rolled)
    response.headers['Cache-Control'] = 'no-store'
    return response


# Route: level up (kettlewright: the system's Advancement), when XP has reached the next level.
@character_edit.route('/charedit/<username>/<url_name>/level-up', methods=['POST'])
@login_required
def character_level_up(username: str, url_name: str) -> ResponseReturnValue:
    user, character = get_char_data(username, url_name)
    if not can_edit_character(character):
        abort(403)
    if not FlaskForm().validate_on_submit():
        abort(400)
    rules = system()
    values = {stat.key: character.get_stat(stat.key) for stat in rules.stats}
    values.update({stat.key + '_max': character.get_stat(stat.key + '_max') for stat in rules.stats if stat.has_max})
    if not rules.can_level_up(values):
        abort(400)
    import random

    changes, roll = rules.level_up(values, character.choices(), random.SystemRandom())
    assert rules.advancement is not None  # level_up raises for a system without levels.
    for field, value in changes.items():
        character.set_stat(field, value)
    db.session.commit()
    lines = [_('Level %(level)s.', level=changes[rules.advancement.level])]
    if roll:
        lines.append(_('Rolled d%(die)s: %(rolled)s. Max HP +%(gain)s.', **roll))
    response = make_response(
        render_template(
            'partial/charview/stats.html',
            character=character,
            username=username,
            url_name=url_name,
            is_owner=current_user.id == character.owner,
            stat_form=FlaskForm(),
        )
    )
    response.headers['HX-Trigger'] = json.dumps({'scar-notice': {'title': _('Level up'), 'lines': lines}})
    return response


@character_edit.route('/charedit/<username>/<url_name>/stats', methods=['GET'])
def character_stats(username: str, url_name: str) -> ResponseReturnValue:
    user = User.query.filter_by(username=username).first_or_404()
    character = Character.query.filter_by(owner=user.id, url_name=url_name).first_or_404()
    is_owner = current_user.is_authenticated and current_user.id == character.owner
    response = make_response(
        render_template(
            'partial/charview/stats.html',
            character=character,
            username=username,
            url_name=url_name,
            is_owner=is_owner,
            stat_form=FlaskForm(),
        )
    )
    response.headers['Cache-Control'] = 'no-store'
    return response


@character_edit.route('/charedit/<username>/<url_name>/stat', methods=['POST'])
@login_required
def character_stat_save(username: str, url_name: str) -> ResponseReturnValue:
    user = User.query.filter_by(username=username).first_or_404()
    character = Character.query.filter_by(owner=user.id, url_name=url_name).first_or_404()
    if not can_edit_character(character):
        abort(403)
    return save_character_stat(character)


# Route: spend gold (#638): an amount and what it was for, from the Spend dialog on the sheet's Gold card. It goes to
# the party's roll history, so everyone can see who paid for what.
@character_edit.route('/charedit/<username>/<url_name>/spend', methods=['GET', 'POST'])
@login_required
def character_spend(username: str, url_name: str) -> ResponseReturnValue:
    from app.lib.character_rolls import character_party
    from app.lib.gold import GoldError, amount_text, parse_amount, parse_reason, spend
    from app.socket_events import notify_roll_history_changed

    user = User.query.filter_by(username=username).first_or_404()
    character = Character.query.filter_by(owner=user.id, url_name=url_name).first_or_404()
    if not can_edit_character(character):
        abort(403)
    error = None
    if request.method == 'POST':
        if not FlaskForm().validate_on_submit():
            abort(400)
        try:
            reason = parse_reason(request.form.get('reason'))
            result = spend(character, parse_amount(request.form.get('amount')), reason)
        except GoldError as problem:  # Nothing was taken.
            error = str(problem)
        else:
            party = character_party(character)
            if party is not None:
                db.session.add(PartyRoll(party_id=party.id, character_name=character.name, result=result))
            db.session.commit()
            if party is not None:
                notify_roll_history_changed(party)
            response = make_response('')
            response.headers['HX-Trigger'] = json.dumps(
                {'refresh-stats': True, 'refresh-inventory': True, 'kw-dialog-done': {'message': result}}
            )
            return response
    response = make_response(
        render_template(
            'partial/charview/gold_spend.html',
            character=character,
            have=amount_text(character.gold or 0),
            username=username,
            url_name=url_name,
            error=error,
            values=request.form,
        )
    )
    response.headers['Cache-Control'] = 'no-store'
    return response


@character_edit.route('/charedit/<username>/<url_name>/roll', methods=['POST'])
@login_required
def character_roll(username: str, url_name: str) -> ResponseReturnValue:
    """Dice and saves from the sheet. Plain HTTP, so rolling never depends on the live socket connecting;
    the party still hears about it over the socket (publish_roll)."""
    from flask import jsonify
    from app.lib.character_rolls import roll_character, publish_roll

    user = User.query.filter_by(username=username).first_or_404()
    character = Character.query.filter_by(owner=user.id, url_name=url_name).first_or_404()
    if character.owner != current_user.id:
        abort(403)
    if not FlaskForm().validate_on_submit():
        abort(400)
    try:
        result, party = roll_character(
            current_user.id,
            character,
            request.form.get('dice'),
            save=request.form.get('save') or None,
            label=request.form.get('label'),
            target=request.form.get('target'),
            attack=request.form.get('attack') or None,
        )
    except ValueError as error:
        response = jsonify(error=str(error))
        response.status_code = 400
    else:
        db.session.commit()
        publish_roll(party, character.name, result['result'])
        response = jsonify(result)
    response.headers['Cache-Control'] = 'no-store'
    return response


# Route: roll omens on omen edit
@character_edit.route('/charedit/omen-roll/<username>/<url_name>', methods=['POST'])
def charedit_omen_roll(username: str, url_name: str) -> ResponseReturnValue:
    user, character = get_char_data(username, url_name)
    omens = load_omens()
    data = request.form
    result = roll_list(omens)
    if data["omens"] != "":
        result = data["omens"] + "\n \n" + _(result)
    else:
        result = _(result)
    response = make_response(result)
    response.headers["HX-Trigger-After-Settle"] = 'omen-roll'
    return response


# --- INVENTORY ---


# Route: select inventory container
@character_edit.route('/charedit/inventory-select-container/<username>/<url_name>/<container_id>', methods=['GET'])
def charedit_inventory_select_container(username: str, url_name: str, container_id: str) -> ResponseReturnValue:
    user, character = get_char_data(username, url_name)
    inventory = Inventory(character)
    inventory.select(int(container_id))
    inventory.decorate()
    tpl = 'partial/charview/inventory.html'
    mode = request.args.get('mode')
    if mode != None and mode == "edit":
        tpl = 'partial/charedit/inventory.html'
    return render_template(
        tpl, user=user, character=character, username=username, url_name=url_name, inventory=inventory
    )


# Route: edit inventory in-place
@character_edit.route('/charedit/inplace-inventory/<username>/<url_name>/<container_id>', methods=['GET'])
def charedit_inplace_inventory(username: str, url_name: str, container_id: str) -> ResponseReturnValue:
    user, character = get_char_data(username, url_name)
    inventory = Inventory(character)
    if container_id != "None":
        inventory.select(int(container_id))
    inventory.decorate()
    return render_template(
        'partial/charedit/inventory.html',
        user=user,
        character=character,
        username=username,
        url_name=url_name,
        inventory=inventory,
    )


# Route: close inventory editor
@character_edit.route('/charedit/inplace-inventory/<username>/<url_name>/<container_id>/close', methods=['GET'])
def charedit_inplace_inventory_close(username: str, url_name: str, container_id: str) -> ResponseReturnValue:
    user, character = get_char_data(username, url_name)
    inventory = Inventory(character)
    inventory.select(int(container_id))
    inventory.decorate()
    return render_template(
        'partial/charview/inventory.html',
        user=user,
        character=character,
        username=username,
        url_name=url_name,
        inventory=inventory,
    )


@character_edit.route('/charedit/inplace-inventory/<username>/<url_name>/move', methods=['POST'])
def charedit_inplace_inventory_move(username: str, url_name: str) -> ResponseReturnValue:
    _, character = get_char_data(username, url_name)
    inventory = Inventory(character)
    if 'container' in request.form:
        # Dropped on a container tab or a carried container: keep showing the source.
        inventory.move_to_container(request.form.get('item_id', ''), request.form['container'])
        inventory.decorate()
        return render_template(
            'partial/charview/inventory_slots.html',
            character=character,
            username=username,
            url_name=url_name,
            inventory=inventory,
        )
    try:
        slot = int(request.form['slot'])
    except (KeyError, ValueError):
        abort(400)
    inventory.place_item(request.form.get('item_id', ''), slot)
    inventory.decorate()
    return render_template(
        'partial/charview/inventory_slots.html',
        character=character,
        username=username,
        url_name=url_name,
        inventory=inventory,
    )


# Route: remove inventory item
@character_edit.route(
    '/charedit/inplace-inventory/<username>/<url_name>/<container_id>/item-delete/<item_id>', methods=['POST']
)
def charedit_inplace_inventory_delete_item(
    username: str, url_name: str, container_id: str, item_id: str
) -> ResponseReturnValue:
    user, character = get_char_data(username, url_name)
    inventory = Inventory(character)
    inventory.delete_item(container_id, item_id)
    inventory.select(int(container_id))
    inventory.decorate()
    render = render_template(
        'partial/charedit/inventory.html',
        user=user,
        character=character,
        username=username,
        url_name=url_name,
        inventory=inventory,
    )
    response = make_response(render)
    response.headers["HX-Trigger"] = "refresh-stats"
    return response


# Route: add fatigue inventory item
@character_edit.route('/charedit/inplace-inventory/<username>/<url_name>/<container_id>/fatigue', methods=['POST'])
def charedit_inplace_inventory_add_fatigue(username: str, url_name: str, container_id: str) -> ResponseReturnValue:
    user, character = get_char_data(username, url_name)
    inventory = Inventory(character)
    inventory.add_fatigue(container_id)
    inventory.select(int(container_id))
    inventory.decorate()
    render = render_template(
        'partial/charedit/inventory.html',
        user=user,
        character=character,
        username=username,
        url_name=url_name,
        inventory=inventory,
    )
    response = make_response(render)
    response.headers["HX-Trigger"] = "refresh-stats"
    return response


# Route: edit container dialog
@character_edit.route(
    '/charedit/inplace-inventory/<username>/<url_name>/container-edit/<container_id>', methods=['GET']
)
def charedit_inplace_inventory_container_edit(username: str, url_name: str, container_id: str) -> ResponseReturnValue:
    user, character = get_char_data(username, url_name)
    inventory = Inventory(character)
    inventory.decorate()
    mode = request.args.get('mode')
    if mode == None or mode == "":
        mode = "edit"
    if mode == "edit":
        container = inventory.get_container(container_id)
    else:
        container = None
    return render_template(
        'partial/modal/edit_container.html',
        user=user,
        character=character,
        username=username,
        url_name=url_name,
        inventory=inventory,
        container=container,
        mode=mode,
    )


# Route: edit container dialog save
@character_edit.route(
    '/charedit/inplace-inventory/<username>/<url_name>/container-edit/<container_id>/save', methods=['POST']
)
def charedit_inplace_inventory_container_edit_save(
    username: str, url_name: str, container_id: str
) -> ResponseReturnValue:
    user, character = get_char_data(username, url_name)
    inventory = Inventory(character)
    data = request.form
    if data["mode"] == "edit":
        inventory.update_container(container_id, data["name"], data["slots"], data["carried_by"], data["load"])
        inventory.select(int(container_id))
    else:
        id = inventory.add_container(data["name"], data["slots"], data["carried_by"], data["load"])
        inventory.select(id)
    inventory.decorate()
    return render_template(
        'partial/charedit/inventory.html',
        user=user,
        character=character,
        username=username,
        url_name=url_name,
        inventory=inventory,
    )


# Route: delete container
@character_edit.route(
    '/charedit/inplace-inventory/<username>/<url_name>/container-edit/<container_id>/delete', methods=['POST']
)
def charedit_inplace_inventory_container_delete(username: str, url_name: str, container_id: str) -> ResponseReturnValue:
    user, character = get_char_data(username, url_name)
    inventory = Inventory(character)
    data = request.form
    inventory.delete_container(container_id, data["delete-items"])
    inventory.select(0)
    inventory.decorate()
    return render_template(
        'partial/charedit/inventory.html',
        user=user,
        character=character,
        username=username,
        url_name=url_name,
        inventory=inventory,
    )


# Route: set a carried container down or pick it back up
@character_edit.route(
    '/charedit/inplace-inventory/<username>/<url_name>/container-edit/<int:container_id>/set-down', methods=['POST']
)
def charedit_inplace_inventory_container_set_down(
    username: str, url_name: str, container_id: int
) -> ResponseReturnValue:
    user, character = get_char_data(username, url_name)
    inventory = Inventory(character)
    if not inventory.get_container(container_id):
        abort(404)
    inventory.set_container_down(container_id, request.form.get('down') == '1')
    shown = request.form.get('container', '')
    inventory.select(int(shown) if shown.isdigit() and inventory.get_container(shown) else container_id)
    inventory.decorate()
    return render_template(
        'partial/charedit/inventory.html',
        user=user,
        character=character,
        username=username,
        url_name=url_name,
        inventory=inventory,
    )


# Route: delete everything in a container
@character_edit.route(
    '/charedit/inplace-inventory/<username>/<url_name>/container-edit/<int:container_id>/clear', methods=['POST']
)
def charedit_inplace_inventory_container_clear(username: str, url_name: str, container_id: int) -> ResponseReturnValue:
    user, character = get_char_data(username, url_name)
    inventory = Inventory(character)
    if not inventory.get_container(container_id):
        abort(404)
    inventory.clear_container(container_id)
    inventory.select(container_id)
    inventory.decorate()
    return render_template(
        'partial/charedit/inventory.html',
        user=user,
        character=character,
        username=username,
        url_name=url_name,
        inventory=inventory,
    )


# Route: edit item dialog
@character_edit.route('/charedit/inplace-inventory/<username>/<url_name>/item-edit/<item_id>', methods=['GET'])
def charedit_inplace_inventory_item_edit(username: str, url_name: str, item_id: str) -> ResponseReturnValue:
    user, character = get_char_data(username, url_name)
    inventory = Inventory(character)
    if request.args.get('container', '').isdigit():
        inventory.select(int(request.args['container']))
    inventory.decorate()
    mode = request.args.get('mode')
    if mode == None or mode == "":
        mode = "edit"
    if mode == "edit":
        item = inventory.get_item(item_id)
    else:
        item = None
    return render_template(
        'partial/modal/edit_item.html',
        user=user,
        character=character,
        username=username,
        url_name=url_name,
        inventory=inventory,
        item=item,
        mode=mode,
        library=Market().buy([it["name"] for it in load_market()]),
        party_containers=[c for c in json.loads(party.containers or '[]') if not c.get('on_the_ground')]
        if (party := db.session.get(Party, character.party_id)) and character.id in json.loads(party.members or '[]')
        else [],
    )


# Route: edit item save
@character_edit.route('/charedit/inplace-inventory/<username>/<url_name>/item-edit/<item_id>/save', methods=['POST'])
def charedit_inplace_inventory_item_edit_save(username: str, url_name: str, item_id: str) -> ResponseReturnValue:
    user, character = get_char_data(username, url_name)
    inventory = Inventory(character)
    data = request.form
    mode = request.args.get('mode')
    if mode == None or mode == "":
        mode = "edit"
    destination = data["edit_item_container"]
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
    elif destination.startswith('party:'):
        if not can_transfer_from(character):
            abort(403)
        if mode != 'edit':
            abort(400)
        source = inventory.get_item(item_id)
        if source is None:
            abort(404)
        try:
            party_container = int(destination.removeprefix('party:'))
        except ValueError:
            abort(400)
        from werkzeug.exceptions import HTTPException

        try:
            # Persist the edits and transfer together; a rejected destination
            # must leave both inventories unchanged.
            inventory.update_item(
                item_id,
                data["edit_item_name"],
                data["edit_item_tags"],
                data["edit_item_uses"],
                data["edit_item_charges"],
                data["edit_item_max_charges"],
                source['location'],
                data["edit_item_description"],
                armor_active=data.get("edit_item_armor_active") == "on",
                commit=False,
            )
            inventory.move_item_to_party(item_id, party_container)
        except HTTPException as error:
            db.session.rollback()
            response = make_response(render_template('partial/inventory_error.html', message=error.description))
            response.headers['HX-Retarget'] = '#add-edit-item-modal-error-text'
            return response
        inventory.select(source['location'])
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
        if item is None:
            abort(404)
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
            commit=False,
            source=Market().find_item_by_label(data["edit_item_name"]),
        )
        if item is None:
            response = make_response(
                render_template('partial/inventory_error.html', message=_('The item does not fit in this container.'))
            )
            response.headers['HX-Retarget'] = '#add-edit-item-modal-error-text'
            return response
        inventory.select(int(item["location"]))
        requested_slot = data.get('edit_item_slot', '')
        if requested_slot.isdigit() and str(item['location']) == data.get('slot_container'):
            from app.lib.inventory_slots import item_size

            size = item_size(item)
            if size:
                last_slot = int(inventory.selected_container['slots']) - size
                from werkzeug.exceptions import HTTPException

                try:
                    inventory.place_item(item['id'], min(int(requested_slot), last_slot), commit=False)
                except HTTPException as error:
                    db.session.rollback()
                    response = make_response(render_template('partial/inventory_error.html', message=error.description))
                    response.headers['HX-Retarget'] = '#add-edit-item-modal-error-text'
                    return response
        db.session.commit()
    inventory.decorate()
    render = render_template(
        'partial/charedit/inventory.html',
        user=user,
        character=character,
        username=username,
        url_name=url_name,
        inventory=inventory,
    )
    response = make_response(render)
    response.headers["HX-Trigger"] = "refresh-stats"
    return response


@character_edit.route('/charedit/inplace-inventory/<username>/<url_name>/item-edit/<item_id>/uses', methods=['POST'])
def charedit_inplace_inventory_item_uses(username: str, url_name: str, item_id: str) -> ResponseReturnValue:
    _, character = get_char_data(username, url_name)
    items = json.loads(character.items or '[]')
    item = next((item for item in items if str(item['id']) == item_id), None)
    if item is None:
        abort(404)
    if 'uses' not in item.get('tags', []):
        abort(400)
    maximum = max(1, item.get('max_uses', item.get('uses', 0)), item.get('uses', 0))
    try:
        uses = int(request.form['uses'])
    except (KeyError, ValueError):
        abort(400)
    if not 0 <= uses <= maximum:
        abort(400)
    item['uses'], item['max_uses'] = uses, maximum
    character.items = json.dumps(items)
    db.session.commit()
    inventory = Inventory(character)
    inventory.select(item['location'])
    inventory.decorate()
    return render_template(
        'partial/charview/inventory_slots.html',
        character=character,
        username=username,
        url_name=url_name,
        inventory=inventory,
    )


# Route: change some amount property in item
@character_edit.route('/charedit/inplace-inventory/<username>/<url_name>/item-edit/<item_id>/amount', methods=['POST'])
def charedit_inplace_inventory_item_edit_amount(username: str, url_name: str, item_id: str) -> ResponseReturnValue:
    user, character = get_char_data(username, url_name)
    inventory = Inventory(character)
    prop = request.args.get('property', '')
    action = request.args.get('action', '')
    item = inventory.change_amount(item_id, action, prop)
    if item and "location" in item:
        inventory.select(item["location"])
    inventory.decorate()
    return render_template(
        'partial/charedit/inventory.html',
        user=user,
        character=character,
        username=username,
        url_name=url_name,
        inventory=inventory,
    )


# Route: move item to party storage
@character_edit.route('/charedit/inplace-inventory/<username>/<url_name>/item-edit/<item_id>/party', methods=['POST'])
@login_required
def charedit_inplace_inventory_item_edit_party(username: str, url_name: str, item_id: str) -> ResponseReturnValue:
    user, character = get_char_data(username, url_name)
    if not can_transfer_from(character):
        abort(403)
    inventory = Inventory(character)
    source = inventory.get_item(item_id)
    if source is None:
        abort(404)
    source_container = source['location']
    try:
        destination = int(request.form.get('party_container', '0'))
    except ValueError:
        abort(400)
    from werkzeug.exceptions import HTTPException

    try:
        inventory.move_item_to_party(item_id, destination)
    except HTTPException as error:
        response = make_response(render_template('partial/inventory_error.html', message=error.description))
        response.headers['HX-Retarget'] = '#add-edit-item-modal-error-text'
        return response
    inventory.select(source_container)
    inventory.decorate()
    response = make_response(
        render_template(
            'partial/charedit/inventory.html',
            user=user,
            character=character,
            username=username,
            url_name=url_name,
            inventory=inventory,
        )
    )
    response.headers['HX-Trigger'] = 'refresh-stats'
    return response


@character_edit.get('/portraits/<filename>')
def uploaded_portrait(filename: str) -> ResponseReturnValue:
    import re
    from app.lib.portraits import portrait_directory

    if not re.fullmatch(r'[0-9a-f]{64}\.webp', filename):
        abort(404)
    response = send_from_directory(portrait_directory(), filename, mimetype='image/webp', max_age=31536000)
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response
