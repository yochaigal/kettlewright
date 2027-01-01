"""Player-owned dropping and pickup through the shared party ground container."""

from __future__ import annotations

from flask.typing import ResponseReturnValue
from app.lib.inventory import FATIGUE_NAME
from flask import Blueprint, abort, make_response, render_template, request
from flask_login import current_user, login_required
from app.lib.token_form import TokenForm
from werkzeug.exceptions import HTTPException

from app.lib.character_rolls import character_party
from app.lib.ground_items import (
    change_ground_amount,
    drop_container,
    drop_item,
    edit_ground_item,
    ground_container,
    ground_items,
    owned_members,
    pickup_item,
    remove_ground_item,
)
from app.lib.inventory import Inventory
from app.models import Character, Party, User, db
from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from werkzeug.wrappers import Response as WerkzeugResponse

ground = Blueprint('ground', __name__)


def render_ground(party: Party, error: str | None = None) -> WerkzeugResponse:
    characters = owned_members(party, current_user.id)
    if not characters and party.owner != current_user.id:
        abort(403)
    template = 'partial/partyview/ground.html' if request.headers.get('HX-Request') else 'main/ground.html'
    inventory = Inventory(party)
    inventory.decorate()
    response = make_response(
        render_template(
            template,
            party=party,
            ground_items=ground_items(party),
            characters=characters,
            inventory=inventory,
            form=TokenForm(),
            error=error,
            is_warden=party.owner == current_user.id,
        )
    )
    response.headers['Cache-Control'] = 'no-store'
    return response


def warden_action(party_id: int, action: Callable[[Party], object]) -> WerkzeugResponse:
    """Run one of the Warden's ground changes in its own transaction, then show the ground again."""
    if not TokenForm().validate_on_submit():
        abort(400)
    party = db.get_or_404(Party, party_id)
    if party.owner != current_user.id:
        abort(403)
    error = None
    try:
        with db.session.begin_nested():
            action(party)
        db.session.commit()
    except HTTPException as exc:
        db.session.rollback()
        error = exc.description
    return render_ground(db.get_or_404(Party, party_id), error)


@ground.get('/party/<int:party_id>/ground')
@login_required
def view(party_id: int) -> ResponseReturnValue:
    return render_ground(db.get_or_404(Party, party_id))


@ground.post('/party/<int:party_id>/ground/<item_id>/pickup')
@login_required
def pickup(party_id: int, item_id: str) -> ResponseReturnValue:
    if not TokenForm().validate_on_submit():
        abort(400)
    party = db.get_or_404(Party, party_id)
    characters = owned_members(party, current_user.id)
    character = next((c for c in characters if str(c.id) == request.form.get('character')), None)
    if character is None:
        abort(403)
    error = None
    try:
        with db.session.begin_nested():
            pickup_item(character.id, current_user.id, party.id, item_id)
        db.session.commit()
    except HTTPException as exc:
        error = exc.description
    return render_ground(party, error)


@ground.route('/characters/<int:character_id>/drop/<kind>/<object_id>', methods=['GET', 'POST'])
@login_required
def drop(character_id: int, kind: str, object_id: str) -> ResponseReturnValue:
    character = db.get_or_404(Character, character_id)
    if character.owner != current_user.id:
        abort(403)
    party = character_party(character)
    if party is None:
        abort(400, description='Your character must belong to a party to drop items.')
    inventory = Inventory(character)
    if kind == 'item':
        entry = inventory.get_item(object_id)
    elif kind == 'container' and object_id.isdecimal():
        entry = inventory.get_container(int(object_id))
        if int(object_id) == 0:
            abort(400, description='The main inventory cannot be dropped.')
    else:
        abort(404)
    if entry is None:
        abort(404)
    if kind == 'item' and ('carrying' in entry or entry['name'] == FATIGUE_NAME):
        abort(400, description='Fatigue and carrying markers cannot be dropped.')
    error = None
    if request.method == 'POST':
        if not TokenForm().validate_on_submit():
            abort(400)
        try:
            with db.session.begin_nested():
                action = drop_item if kind == 'item' else drop_container
                action(character.id, current_user.id, party.id, object_id, request.form.get('place'))
            db.session.commit()
        except HTTPException as exc:
            error = exc.description
        else:
            inventory = Inventory(character)
            inventory.select(entry['location'] if kind == 'item' else 0)
            inventory.decorate()
            owner = db.session.get_one(User, character.owner)
            response = make_response(
                render_template(
                    'partial/charedit/inventory.html',
                    user=owner,
                    character=character,
                    username=owner.username,
                    url_name=character.url_name,
                    inventory=inventory,
                    is_owner=True,
                )
            )
            response.headers['HX-Trigger'] = 'refresh-stats'
            return response
    response = make_response(
        render_template(
            'partial/modal/drop.html',
            character=character,
            entry=entry,
            kind=kind,
            object_id=object_id,
            form=TokenForm(),
            error=error,
        )
    )
    if error:
        response.headers['HX-Retarget'] = '#modal-anchor'
    response.headers['Cache-Control'] = 'no-store'
    return response


@ground.route('/party/<int:party_id>/ground/<item_id>/edit', methods=['GET', 'POST'])
@login_required
def edit(party_id: int, item_id: str) -> ResponseReturnValue:
    """The Warden edits an item on the ground as in storage, and can put it in a storage container (#637)."""
    party = db.get_or_404(Party, party_id)
    if party.owner != current_user.id:
        abort(403)
    if request.method == 'POST':
        if not TokenForm().validate_on_submit():
            abort(400)
        try:
            with db.session.begin_nested():
                edit_ground_item(current_user.id, party.id, item_id, request.form)
            db.session.commit()
        except HTTPException as exc:
            db.session.rollback()
            response = make_response(render_template('partial/inventory_error.html', message=exc.description))
            response.headers['HX-Retarget'] = '#add-edit-item-modal-error-text'
            return response
        return render_ground(db.get_or_404(Party, party_id))
    item = next((i for i in ground_items(party) if str(i['id']) == str(item_id)), None)
    if item is None:
        return render_ground(party, 'This item is no longer on the ground.')
    inventory = Inventory(party)
    inventory.setItemsWithRolls(False)
    inventory.decorate()
    ground_spot = ground_container(party)
    if ground_spot is not None:
        inventory.select(ground_spot['id'])
    template = (
        'partial/modal/edit_ground_container.html'
        if item.get('ground_bundle')
        else 'partial/modal/edit_item_party.html'
    )
    response = make_response(
        render_template(template, party=party, inventory=inventory, item=item, mode='edit', ground=True, characters=[])
    )
    response.headers['HX-Trigger-After-Settle'] = 'item-edit'
    response.headers['Cache-Control'] = 'no-store'
    return response


@ground.post('/party/<int:party_id>/ground/<item_id>/amount')
@login_required
def amount(party_id: int, item_id: str) -> ResponseReturnValue:
    prop, action = request.args.get('property', ''), request.args.get('action', '')
    return warden_action(party_id, lambda p: change_ground_amount(current_user.id, p.id, item_id, action, prop))


@ground.post('/party/<int:party_id>/ground/<item_id>/delete')
@login_required
def delete(party_id: int, item_id: str) -> ResponseReturnValue:
    return warden_action(party_id, lambda p: remove_ground_item(current_user.id, p.id, item_id))
