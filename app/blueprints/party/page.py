"""The party page: members, rolls, editing, leaving and deleting a party."""

from __future__ import annotations

from flask.typing import ResponseReturnValue
import json
import uuid

from flask import (
    abort,
    make_response,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_babel import _
from flask_login import current_user, login_required
from flask_wtf import FlaskForm

from app.forms import PartyEditForm
from app.lib.companions import can_transfer_from, finish_companion_transfers
from app.lib.data import sanitize_data
from app.lib.inventory import Inventory
from app.lib.party_procedures import (
    wilderness_mounts,
)
from app.lib.party_utils import (
    get_party_by_id,
    get_party_by_owner,
    party_characters,
    remove_character_from_party,
)
from app.lib.quick_stats import save_character_stat, save_current_stat
from app.lib.travel import travel_choices
from app.models import Character, Party, PartyRoll, User, db
from app.socket_events import notify_roll_history_changed, party_recipient_ids
from app.static_cache import static_url
from kettlewright import system
from typing import Any

from .common import (
    board_json,
    is_party_warden,
    party,
    watch_view,
)


def connected_owners(target_party: Party, characters: list[Character]) -> set[int | None] | None:
    """For the Warden only (#424): players with Kettlewright open, plus the Warden.

    None for everyone else, so players never see each other's presence.
    """
    if not current_user.is_authenticated or current_user.id != target_party.owner:
        return None
    from app.lib.presence import online_user_ids

    owners = {character.owner for character in characters if character.owner is not None}
    return online_user_ids(owners) | {target_party.owner}


@party.route('/party/<int:party_id>/members', methods=['GET'])
@login_required
def members(party_id: int) -> ResponseReturnValue:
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
def update_member_stat(party_id: int, character_id: int) -> ResponseReturnValue:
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


@party.route('/party/<int:party_id>/collect', methods=['GET', 'POST'])
@login_required
def collect_gold(party_id: int) -> ResponseReturnValue:
    """The Warden's Collect dialog (#638): the same amount from each member picked, for one reason (upkeep, a
    shared purchase). All pay or none: someone short is named and nothing is taken. It goes to the roll history."""
    from app.lib.gold import GoldError, collect, parse_amount, parse_reason

    target_party = db.get_or_404(Party, party_id)
    if target_party.owner != current_user.id:
        abort(403)
    characters = party_characters(target_party)
    error = None
    if request.method == 'POST':
        if not FlaskForm().validate_on_submit():
            abort(400)
        picked = set(request.form.getlist('character'))
        try:
            payers = [character for character in characters if str(character.id) in picked]
            result = collect(payers, parse_amount(request.form.get('amount')), parse_reason(request.form.get('reason')))
        except GoldError as problem:  # Nothing was taken.
            error = str(problem)
        else:
            db.session.add(PartyRoll(party_id=target_party.id, character_name=current_user.username, result=result))
            db.session.commit()
            notify_roll_history_changed(target_party)
            response = make_response('')
            response.headers['HX-Trigger'] = json.dumps({'kw-dialog-done': {'message': result}})
            return response
    response = make_response(
        render_template(
            'partial/partyview/gold_collect.html',
            party=target_party,
            characters=characters,
            error=error,
            values=request.form,
            picked=request.form.getlist('character') if request.method == 'POST' else None,
        )
    )
    response.headers['Cache-Control'] = 'no-store'
    return response


def get_party_data(
    ownername: str, party_url: str
) -> tuple[str, list[Character], str | None, bool, bool, str, Inventory, Party]:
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
            else static_url('images/portraits/' + (character.image_url or 'default-portrait.webp'))
        )

    inventory = Inventory(party)
    inventory.select(0)
    inventory.setItemsWithRolls(False)
    inventory.decorate()

    return party_url, characters, join_code, is_owner, is_subowner, ownername, inventory, party


def journal_context(target: Party) -> dict[str, Any]:
    """The Journal tab (#655): its entries, its author filter, and its composer's choices (who to write as, which day)."""
    from app.lib import journal

    asked = request.args.get('journal_day', '')
    digits = asked[1:] if asked.startswith('-') else asked
    picked = int(asked) if digits.isdigit() and len(digits) < 8 else None
    return {
        'journal': journal.thread(target, current_user.id),
        'journal_authors': journal.authors(target),
        'journal_voices': journal.voices(target, current_user.id),
        'journal_days': journal.day_choices(target, picked),
        'journal_picked': picked,
    }


# Route: view party page
@party.route('/users/<ownername>/parties/<party_url>/', methods=['GET'])
def party_view(ownername: str, party_url: str) -> ResponseReturnValue:
    if not current_user.is_authenticated:
        return redirect(url_for('main.index'))
    party_url, characters, join_code, is_owner, is_subowner, ownername, inventory, party = get_party_data(
        ownername, party_url
    )
    from app.lib import weather
    from app.lib.campaign_backgrounds import background_panel
    from app.lib.campaigns import known_entries
    from app.lib.jobs import board
    from app.lib.module_monsters import campaign_monsters
    from app.models import Star

    can_view_rolls = current_user.id in party_recipient_ids(party)
    # Party notes and revealed articles are read in the party wiki (#440); the page only links to it.
    campaign_enabled = can_view_rolls
    known = known_entries(party.id) if can_view_rolls and party.campaign else None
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
            form=FlaskForm(),
            # The Add monsters dialog's search label; its monsters load when it opens (companions.monster_choices).
            module_monsters=campaign_monsters(party.campaign, party.monster_art) if is_owner else [],
            # The campaign's job board (#465), for everyone in the party; None outside a campaign.
            jobs=board(party.campaign, party) if can_view_rolls and party.campaign else None,
            known_ids=set(known or ()),
            campaign_enabled=campaign_enabled,
            rolls=PartyRoll.latest(party.id, current_user.id) if can_view_rolls else [],
            online=connected_owners(party, characters),
            wilderness_mounts=wilderness_mounts(party, characters),
            # The party's watch and its hex maps for Travel (#604).
            party_watch=watch_view(party),
            # The Warden's controls for the day's weather, beside the watch.
            weather_panel=weather.panel(party) if is_owner and system().has('wilderness') else None,
            travel_maps=travel_choices(party, known) if is_owner and system().has('wilderness') else [],
            backgrounds=background_panel(party) if is_owner and campaign_enabled else None,
            # A bookmark (#476) for anyone in the party; None hides the star.
            starred=Star.query.filter_by(user_id=current_user.id, kind='party', target_id=party.id).first() is not None
            if can_view_rolls
            else None,
            # The party's journal (#655), for its Warden and players: ?journal_day= (from the calendar) picks a day.
            **(journal_context(party) if can_view_rolls else {}),
        )
    )
    response.headers['Cache-Control'] = 'no-store'
    return response


@party.post('/warden/roll')
@login_required
def warden_roll() -> ResponseReturnValue:
    from app.lib.character_rolls import publish_roll
    from app.lib.warden_rolls import roll_warden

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
        return board_json({'error': str(error)}), 400
    db.session.commit()
    publish_roll(target, _('Warden'), result['result'], None if public else current_user.id)
    return board_json(result)


@party.route('/party/<int:party_id>/roll-history', methods=['GET'])
@login_required
def roll_history(party_id: int) -> ResponseReturnValue:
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
def clear_roll_history(party_id: int) -> ResponseReturnValue:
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
def party_show_user(username: str, url_name: str) -> ResponseReturnValue:
    response = make_response("Redirect")
    response.headers["HX-Redirect"] = "/users/" + username + "/characters/" + url_name + "/"
    return response


# Route: edit party
@party.route('/party/edit/<ownername>/<party_url>', methods=['GET'])
@login_required
def party_edit(ownername: str, party_url: str) -> ResponseReturnValue:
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
def party_edit_cancel(ownername: str, party_url: str) -> ResponseReturnValue:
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
    inventory.remove_items_from_characters(json.loads(party.items or '[]'))
    response = make_response("Redirect")
    response.headers["HX-Redirect"] = "/users/" + ownername + "/parties/" + party_url + "/"
    return response


# Route: edit party save
@party.route('/party/edit/<ownername>/<party_url>/save', methods=['POST'])
@login_required
def party_edit_save(ownername: str, party_url: str) -> ResponseReturnValue:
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
    items = json.loads(party.items or '[]')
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
def party_remove_char(character_id: str, ownername: str, party_url: str) -> ResponseReturnValue:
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
def party_delete(party_id: str) -> ResponseReturnValue:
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
