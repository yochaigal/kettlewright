from __future__ import annotations

from flask.typing import ResponseReturnValue
from kettlewright import system
from flask_login import login_required
from flask import Blueprint, render_template, request, make_response, abort
from app.lib.data import get_char_data
from app.lib.inventory import Inventory
from app.lib.market import Market
from app.lib.token_form import TokenForm
from app.models import db, Character, Party
import json
from flask_babel import _
from app.lib.companions import can_transfer_from
from typing import Any

marketplace = Blueprint('marketplace', __name__)


@marketplace.before_request
def a_system_with_a_marketplace() -> None:
    """The Marketplace is a feature of the game system (kettlewright): Cairn's price list. Without it, no such page."""
    if not system().has('marketplace'):
        abort(404)


# Route: show marketplace dialog for a user and character
@marketplace.route('/marketplace/<username>/<url_name>/<container_id>', methods=['GET'])
@login_required
def marketplace_show(username: str, url_name: str, container_id: str) -> ResponseReturnValue:
    user, character = get_char_data(username, url_name)
    if not can_transfer_from(character):
        abort(403)
    market = Market()
    inventory = Inventory(character)
    container = inventory.get_container(container_id)
    if container is None:
        abort(404)
    capacity = int(container["slots"]) - int(inventory.container_slots(container))
    cats = request.args.get("categories")
    if cats != None and cats != "":
        market.set_categories(cats.split(","))
    else:
        market.set_categories([])
    filter = request.args.get("filter")
    if filter != None and filter != "":
        market.set_filter(filter)
    else:
        market.set_filter("")
    return render_template(
        'partial/modal/marketplace.html',
        user=user,
        character=character,
        username=username,
        url_name=url_name,
        market=market,
        container=container,
        capacity=capacity,
    )


# Route: buy items
@marketplace.route('/marketplace/<username>/<url_name>/<container_id>/buy', methods=['POST'])
@login_required
def marketplace_buy(username: str, url_name: str, container_id: str) -> ResponseReturnValue:
    user, character = get_char_data(username, url_name)
    if not can_transfer_from(character):
        abort(403)
    if not TokenForm().validate_on_submit():
        abort(400)
    market = Market()
    inventory = Inventory(character)
    data = request.form
    if data["current-gold"] != None and data["current-gold"] != "":
        character.gold = int(data["current-gold"])
        db.session.commit()
    if data["current-cart"] != None and len(data["current-cart"]) > 0:
        items = market.buy(json.loads(data["current-cart"]))
        for it in items:
            inventory.create_item(
                it["name"],
                ",".join(it["tags"]),
                it["uses"],
                it["charges"],
                it["max_charges"],
                container_id,
                it["description"],
            )
    inventory.select(0)
    inventory.decorate()
    response = make_response("Redirect")
    response.headers["HX-Redirect"] = "/users/" + username + "/characters/" + url_name + "/"
    return response


# Route: cancel buying
@marketplace.route('/marketplace/<username>/<url_name>/cancel', methods=['GET'])
def marketplace_cancel(username: str, url_name: str) -> ResponseReturnValue:
    response = make_response("Redirect")
    response.headers["HX-Redirect"] = "/users/" + username + "/characters/" + url_name + "/"
    return response


def get_shared_market_inventory(party_id: int, container_id: int) -> tuple[Party, Inventory, dict[str, Any]]:
    from flask import abort
    from flask_login import current_user

    party = db.session.get(Party, party_id)
    if party is None:
        abort(404)
    members = json.loads(party.members or '[]')
    member = Character.query.filter(
        Character.id.in_(members), Character.party_id == party.id, Character.owner == current_user.id
    ).first()
    if party.owner != current_user.id and member is None:
        abort(403)
    inventory = Inventory(party)
    container = inventory.get_container(container_id)
    if container is None:
        abort(404)
    return party, inventory, container


@marketplace.route('/marketplace/party/<int:party_id>/<int:container_id>', methods=['GET', 'POST'])
@login_required
def marketplace_party(party_id: int, container_id: int) -> ResponseReturnValue:
    import uuid

    party, inventory, container = get_shared_market_inventory(party_id, container_id)
    market = Market()
    message = None
    error = None
    if request.method == 'POST':
        name = request.form.get('item', '')
        catalog_item = market.find_item_by_name(name)
        if catalog_item is None:
            error = _('Item not found in the marketplace.')
        else:
            item = market.buy([name])[0]
            slots = system().inventory.item_size(item)  # The game system's sizes (#487).
            if inventory.container_slots(container) + slots > int(container['slots']):
                error = _('Not enough space in this container.')
            else:
                item.update(id=uuid.uuid4().hex, location=container_id)
                party.items = json.dumps(json.loads(party.items or '[]') + [item])
                db.session.commit()
                inventory = Inventory(party)
                container = inventory.get_container(container_id) or container
                message = _('%(item)s added.', item=_(name))
    search = request.values.get('filter', '').strip()
    items = [item for item in market.get_market_items() if search.casefold() in item['name'].casefold()]
    return render_template(
        'partial/modal/marketplace_party.html',
        party=party,
        container=container,
        items=items,
        search=search,
        message=message,
        error=error,
        capacity=int(container['slots']) - inventory.container_slots(container),
    )
