# Multipurpose generator blueprint

from __future__ import annotations

from flask.typing import ResponseReturnValue
from flask import Blueprint, render_template, url_for, request, make_response, abort, redirect
from flask_login import login_required, current_user
from app.models import db, Character, Party
import json
from app.lib.inventory import Inventory
from system.cairn.web.char_utils import generate_character
from flask_babel import _
from typing import Any


generator = Blueprint('generator', __name__)
BAREBONES = 'barebones'


def parse_character(data: dict[str, Any]) -> Character:
    c = Character()
    c.armor = str(data['armor'])
    c.background = data['background']
    c.bonds = data['bonds']
    c.containers = json.dumps(data['containers'])
    c.custom_image = False
    c.custom_name = ''
    c.deprived = False
    c.description = data['description']
    c.dexterity = data['dexterity']
    c.dexterity_max = data['dexterity_max']
    c.gold = data['gold']
    c.hp = data['hp']
    c.hp_max = data['hp_max']
    from app.lib.data import load_images

    portrait = data.get('image_url', '')
    c.image_url = portrait if portrait in load_images(include_categories=True) else ''
    c.items = json.dumps(data['items'])
    c.name = data['name']
    c.notes = data['notes']
    from app.models.character import BACKGROUND_FIELDS

    for field in BACKGROUND_FIELDS:
        setattr(c, field, data.get(field, ''))
    c.omens = data['omens']
    c.scars = ''
    c.strength = data['strength']
    c.strength_max = data['strength_max']
    c.traits = data['traits']
    c.willpower = data['willpower']
    c.willpower_max = data['willpower_max']
    from app.models.character import EDITIONS, EDITION_SECOND

    c.edition = str(data['edition']) if data.get('edition') in EDITIONS else EDITION_SECOND
    from app.lib.companions import import_pet

    c.pets.extend(import_pet(pet) for pet in data.get('pets', []))
    return c


# Route: generate random character
@generator.route('/gen/character', methods=['GET'])
def character() -> ResponseReturnValue:
    background = request.args.get('background')
    if background and (background == BAREBONES or background.startswith(BAREBONES + ':')):
        # "barebones" rolls a random Barebones PC; "barebones:Fighter" uses a gear package.
        from system.cairn.web.barebones import generate_character as generate_barebones

        try:
            genchar, json_data = generate_barebones(background.partition(':')[2] or None)
        except ValueError:
            abort(400)
    else:
        genchar, json_data = generate_character(background)
    darkmode = False
    dmode = request.args.get('darkmode')
    if dmode != None and dmode.upper() == 'TRUE':
        darkmode = True

    out = request.args.get('output')
    if out and out == 'json':
        response = make_response(json_data)
        response.headers['Content-Type'] = 'application/json'
        return response

    if request.args.get('view') == 'sheet':
        from random import choice
        from app.lib.data import load_images
        from app.lib.generated_character import sign_snapshot

        snapshot = json.loads(json_data)
        snapshot['image_url'] = choice(
            [name for name in load_images(include_categories=True) if name.startswith('humanoid/')]
        )
        json_data = json.dumps(snapshot)
        preview = parse_character(snapshot)
        inventories = []
        for container in json.loads(preview.containers or '[]'):
            inventory = Inventory(preview)
            inventory.select(container['id'])
            inventory.decorate()
            inventories.append((container['id'], inventory))
        from app.lib.character_markdown import render_character

        render = render_template(
            'partial/tools/pcgen_sheet.html',
            character=preview,
            generated_markdown=render_character(preview.export_data()),
            json_data=json_data,
            inventory=inventories[0][1],
            preview_inventories=inventories,
            generated_preview=True,
            generated_snapshot=sign_snapshot(snapshot),
            generated_character=genchar,
            is_owner=False,
            username='',
            url_name='',
            party=None,
            portrait_src=url_for('static', filename='images/portraits/' + (preview.image_url or '')),
        )
    else:
        render = render_template(
            "partial/tools/pcgen_text.html", character=genchar, json_data=json_data, darkmode=darkmode
        )
    response = make_response(render)
    response.headers["HX-Trigger-After-Settle"] = "show-print"
    return response


# Route: clear pc generator value
@generator.route('/gen/character/clear', methods=['GET'])
def character_clear() -> ResponseReturnValue:
    return render_template('partial/tools/pcgen.html', pcgen_value="")


# Route: print generated character
@generator.route('/gen/character/print', methods=['POST'])
def character_print() -> ResponseReturnValue:
    data = request.form
    if not data or "json_data" not in data or data['json_data'] == None or data['json_data'] == '':
        print('No character data', data)
        return make_response('')
    character = parse_character(json.loads(data['json_data']))
    inventory = Inventory(character)

    render = render_template(
        'main/character_print.html',
        character=character,
        items_json=json.dumps(character.items),
        containers_json=json.dumps(character.containers),
        party=None,
        inventory=inventory,
        from_generator=True,
    )
    response = make_response(render)
    response.headers["HX-Trigger-After-Settle"] = "do-print"
    return response


@generator.post('/gen/character/save/<kind>')
@login_required
def save_character(kind: str) -> ResponseReturnValue:
    from flask_wtf import FlaskForm
    from itsdangerous import BadSignature
    from app.models import Campaign, ContentEntry
    from app.lib.generated_character import read_snapshot, as_party_companion, character_markdown

    request.max_content_length = 256 * 1024
    if kind not in ('party', 'monster', 'npc'):
        abort(404)
    if not FlaskForm().validate_on_submit():
        abort(400, 'Invalid CSRF token.')
    try:
        snapshot = read_snapshot(request.form.get('snapshot', ''))
        target_id = int(request.form.get('target_id', ''))
    except (BadSignature, ValueError, KeyError, TypeError):
        abort(400, 'Invalid or expired character preview. Generate a new character.')
    if kind in ('party', 'monster'):
        companion_kind = request.form.get('companion_kind', 'hireling') if kind == 'party' else 'monster'
        if companion_kind not in ('hireling', 'monster'):
            abort(400, 'Invalid companion type.')
        target = db.get_or_404(Party, target_id)
        if target.owner != current_user.id:
            abort(403)
        try:
            result = as_party_companion(target, snapshot, companion_kind)
        except ValueError as error:
            db.session.rollback()
            abort(400, str(error))
        db.session.add(result)
        db.session.commit()
        return redirect(url_for('companions.sheet', companion_id=result.id))
    campaign = db.get_or_404(Campaign, target_id)
    if campaign.owner_id != current_user.id:
        abort(403)
    from app.lib.campaigns import content_value

    portrait = url_for('static', filename='images/portraits/' + snapshot['image_url'], _external=True)
    body = f"![{_('Portrait')}]({portrait})\n\n" + character_markdown(snapshot)
    entry = ContentEntry(
        owner_id=current_user.id, campaign=campaign, category='npc', title=snapshot['name'], body=content_value(body)
    )
    db.session.add(entry)
    db.session.commit()
    return redirect(url_for('campaigns.edit_entry', entry_id=entry.id))
