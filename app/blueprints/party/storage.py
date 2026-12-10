"""The party's shared storage: its containers and items, and transfers to characters."""

from __future__ import annotations

from flask_babel import gettext as _
from flask.typing import ResponseReturnValue
import json

from flask import (
    abort,
    make_response,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user, login_required

from app.lib.companions import save_item_to_companion
from app.lib.data import load_market
from app.lib.inventory import Inventory
from app.lib.market import Market
from app.lib.party_utils import (
    get_party_by_id,
)
from app.models import Character, db

from .common import (
    is_party_warden,
    party,
)
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.models.party import Party


def can_edit_storage(party: Party) -> bool:
    """The Warden and the party's players (co-owners) manage the items in shared storage."""
    if party is None or not current_user.is_authenticated:
        return False
    try:
        subowners = json.loads(party.subowners or '[]')
    except ValueError:
        subowners = []
    return party.owner == current_user.id or current_user.id in subowners


def storage_party(party_id: str, write: bool = True) -> Party:
    party = get_party_by_id(party_id)
    if party is None:
        abort(404)
    if write and not can_edit_storage(party):
        abort(403)
    return party


def container_party(party_id: str) -> Party:
    """Adding, renaming, resizing or removing storage containers is the Warden's call."""
    party = storage_party(party_id)
    if not is_party_warden(party):
        abort(403)
    return party


# --- PARTY INVENTORY ---


# Route: edit inventory
@party.route('/party/inventory/<party_id>/<container_id>', methods=['GET'])
@login_required
def party_inventory_edit(party_id: str, container_id: str) -> ResponseReturnValue:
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
def party_inventory_container_edit(party_id: str, container_id: str) -> ResponseReturnValue:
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
def party_inventory_container_edit_save(party_id: str, container_id: str) -> ResponseReturnValue:
    party = container_party(party_id)
    inventory = Inventory(party)
    data = request.form
    slots: int | str = 1
    if "slots" in data and data["slots"] != "":
        slots = data["slots"]
    if data["mode"] == "edit":
        inventory.update_container(container_id, data["name"], slots, data["carried_by"], data["load"])
        inventory.select(int(container_id))
    else:
        id = inventory.add_container(data["name"], slots, data["carried_by"], data["load"])
        inventory.select(id)
    inventory.decorate()
    return render_template('partial/partyedit/inventory.html', party=party, inventory=inventory)


# Route: select inventory container
@party.route('/party/inventory-select-container/<party_id>/<container_id>', methods=['GET'])
@login_required
def party_inventory_select_container(party_id: str, container_id: str) -> ResponseReturnValue:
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
def party_inventory_container_delete(party_id: str, container_id: str) -> ResponseReturnValue:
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
def party_inventory_item_edit(party_id: str, item_id: str) -> ResponseReturnValue:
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
def party_inventory_item_edit_save(party_id: str, item_id: str) -> ResponseReturnValue:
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
            source=Market().find_item_by_label(data["edit_item_name"]),
        )
        if item is None:
            response = make_response(
                render_template('partial/inventory_error.html', message=_('The item does not fit in this container.'))
            )
            response.headers['HX-Retarget'] = '#add-edit-item-modal-error-text'
            return response
        inventory.select(int(item["location"]))
    inventory.decorate()
    render = render_template('partial/partyedit/inventory.html', party=party, inventory=inventory)
    response = make_response(render)
    return response


# Route: remove inventory item
@party.route('/party/inventory/<party_id>/<container_id>/item-delete/<item_id>', methods=['GET'])
@login_required
def party_inventory_delete_item(party_id: str, container_id: str, item_id: str) -> ResponseReturnValue:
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
def party_inventory_item_edit_amount(party_id: str, item_id: str) -> ResponseReturnValue:
    party = storage_party(party_id)
    inventory = Inventory(party)
    prop = request.args.get('property', '')
    action = request.args.get('action', '')
    item = inventory.change_amount(item_id, action, prop)
    if item is None:
        abort(404)
    inventory.select(item["location"])
    inventory.setItemsWithRolls(False)
    inventory.decorate()
    return render_template('partial/partyedit/inventory.html', party=party, inventory=inventory)


# Route: transfer item dialog
@party.route('/party/inventory/<party_id>/item-transfer/<container_id>/<item_id>', methods=['GET'])
@login_required
def party_inventory_item_transfer(party_id: str, container_id: str, item_id: str) -> ResponseReturnValue:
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
def party_inventory_item_transfer_accept(party_id: str, container_id: str, item_id: str) -> ResponseReturnValue:
    party = storage_party(party_id)
    data = request.form
    inventory = Inventory(party)
    if data['member'] and data['member'] != "":
        inventory.move_item_to_user(item_id, int(data['member']))
        inventory.select(int(container_id))
    inventory.setItemsWithRolls(False)
    inventory.decorate()
    return render_template('partial/partyedit/inventory.html', party=party, inventory=inventory)
