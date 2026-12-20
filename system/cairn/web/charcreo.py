# Character creation blueprint

from __future__ import annotations

from collections.abc import Mapping
from flask.typing import ResponseReturnValue
from typing import Any, TYPE_CHECKING
from kettlewright import system
from flask import Blueprint, abort, render_template, url_for, request, make_response
from flask_login import current_user
from app.models import db, Character
import bleach
from app.forms import CharacterForm
from app.lib.data import load_backgrounds, load_bonds, load_images, load_omens, load_traits, sdv
from app.lib.inventory import Inventory, starting_containers
from app.lib.party_utils import add_character_to_party
from app.lib.paths import is_url_image
from app.lib.roll import roll_list, roll_multi_dice
from system.cairn.web.char_utils import (
    DummyCharacter,
    TraitValue,
    find_background_table_option,
    find_bond_by_description,
    get_required_bonds_count,
    random_background,
    random_name,
    random_table_option,
    roll_bond_excluding,
    traits_text,
    translate_paragraphs,
)
from app.lib.url_names import create_unique_url_name
from flask_babel import _
from flask_babel import lazy_gettext as _l
from app.lib.dice_feedback import queue_dice
import urllib.parse
import json

if TYPE_CHECKING:
    from kettlewright.core import Stat


character_create = Blueprint('character_create', __name__)


@character_create.before_request
def campaign_character_options() -> None:
    """Creating a character for a party: its campaign's backgrounds replace or extend the official ones."""
    from app.lib.campaign_backgrounds import party_for_code, use_party_backgrounds

    party = party_for_code(request.values.get('party_code'))
    if party is not None:
        use_party_backgrounds(party)


def rebuild_names(names: list[str]) -> list[tuple[str, Any]]:
    result = [('', _l('Name (d10)...')), ('Custom', _l('** Custom **'))]
    for name in names:
        translated = str(_(name))
        result.append((translated, translated))
    return result


def rebuild_all_names() -> list[tuple[str, Any]]:
    backgrounds = load_backgrounds()
    result = [('', _l('Name (d10)...')), ('Custom', _l('** Custom **'))]
    for bkg in backgrounds:
        for name in backgrounds[bkg]['names']:
            translated = str(_(name))
            result.append((translated, translated))
    return result


def get_background(form: CharacterForm) -> dict[str, Any] | None:
    bkgs = load_backgrounds()
    if form.background.data and form.background.data != '' and form.background.data != 'Custom':
        return bkgs[form.background.data]
    return None


def update_name_choices(form: CharacterForm) -> None:
    background = get_background(form)
    if background != None:
        form.name.choices = rebuild_names(background['names'])
    else:
        form.name.choices = rebuild_all_names()


def update_bonds_required_count(custom_fields: dict[str, Any], form: Any) -> None:
    table1_option = custom_fields.get('background_table1_select', '')
    background_name = form.background.data if form.background.data else ''
    custom_fields['bonds_required_count'] = get_required_bonds_count(background_name, table1_option)


def clear_second_bond_if_needed(custom_fields: dict[str, Any], form: Any) -> bool:
    """Clear second bond if only one bond is required. Returns True if bond was cleared."""
    update_bonds_required_count(custom_fields, form)
    bonds_required = custom_fields['bonds_required_count']

    if bonds_required == 1 and custom_fields.get('bonds_selected_2'):
        second_bond = find_bond_by_description(custom_fields['bonds_selected_2'])
        if second_bond:
            if 'gold' in second_bond:
                current_bonus = int(custom_fields.get('bonus_gold_bond', 0))
                custom_fields['bonus_gold_bond'] = str(max(0, current_bonus - second_bond['gold']))
            if 'items' in second_bond:
                current_items = json.loads(custom_fields.get('bond_items', '[]'))
                for item in second_bond['items']:
                    if item in current_items:
                        current_items.remove(item)
                custom_fields['bond_items'] = json.dumps(current_items)
        custom_fields['bonds_selected_2'] = ''
        form.bonds.process_data(custom_fields['bonds_selected'] or '')
        return True

    return False


def update_bond_display(custom_fields: dict[str, Any], form: CharacterForm) -> None:
    bonds_text = custom_fields['bonds_selected'] or ''
    if custom_fields.get('bonds_required_count', 1) == 2 and custom_fields['bonds_selected_2']:
        bonds_text += ('\n\n' + custom_fields['bonds_selected_2']) if bonds_text else custom_fields['bonds_selected_2']
    form.bonds.process_data(bonds_text)


def roll_second_bond_if_needed(custom_fields: dict[str, Any]) -> None:
    """Roll a second bond if required and not already selected."""
    bonds_required = custom_fields.get('bonds_required_count', 1)

    if bonds_required == 2 and (not custom_fields.get('bonds_selected_2') or custom_fields['bonds_selected_2'] == ''):
        # Roll a second bond, excluding the first one
        excluded_bonds = [custom_fields['bonds_selected']]
        b2 = roll_bond_excluding(excluded_bonds)
        if b2:
            custom_fields['bonds_selected_2'] = b2['description']
            # Add gold and items from second bond
            update_gold(custom_fields, 'bonus_gold_bond_2', sdv(b2, 'gold', 0))
            if b2.get('items'):
                custom_fields['bond_items_2'] = json.dumps(b2['items'])
            else:
                custom_fields['bond_items_2'] = '[]'


def get_custom_fields(data: Mapping[str, Any]) -> dict[str, Any]:
    result = {}
    names = [
        "background_table1_select",
        "background_table2_select",
        "age",
        "bonds_selected",
        "bonds_selected_2",
        "bonds_required_count",
        "omens_selected",
        "containers",
        "armor",
        "gold",
        "bonus_gold_t1",
        "bonus_gold_t2",
        "bonus_gold_bond",
        "bonus_gold_bond_2",
        "items",
        "bond_items",
        "bond_items_2",
        "t1_items",
        "t2_items",
        "bkg_items",
        "selected-portrait",
        "Physique",
        "Skin",
        "Hair",
        "Face",
        "Speech",
        "Clothing",
        "Virtue",
        "Vice",
        "portrait_src",
        "custom_image",
    ]
    for n in names:
        if n in data:
            result[n] = data[n]
        else:
            result[n] = None
    # Keep optional item lists valid when rendered into hidden form fields.
    # Older forms may submit the literal "None" produced by Jinja.
    for n in ("bond_items", "bond_items_2", "t1_items", "t2_items", "bkg_items"):
        if result[n] in (None, '', 'None'):
            result[n] = '[]'
    return result


# Fill all needed data from request
def process_form_data(data: Mapping[str, Any]) -> tuple[CharacterForm, dict[str, Any], dict[str, Any] | None]:
    form = CharacterForm(formdata=data)
    custom_fields = get_custom_fields(data)
    background = get_background(form)
    if background != None:
        form.custom_background.process_data("")
        form.name.choices = rebuild_names(background['names'])
    else:
        form.name.choices = rebuild_all_names()
    custom_fields['background'] = background
    custom_fields['traits'] = load_traits()
    custom_fields['bonds'] = load_bonds()
    custom_fields['omens'] = load_omens()
    custom_fields['bonds_selected'] = data.get('bonds_select', '')
    custom_fields['bonds_selected_2'] = data.get('bonds_select_2', '')
    custom_fields['omens_selected'] = data.get('omens_select', '')
    update_bonds_required_count(custom_fields, form)

    character = DummyCharacter()
    if custom_fields['items'] != None and custom_fields['items'] != '':
        character.items = custom_fields['items']
    if custom_fields['containers'] != None and custom_fields['containers'] != '':
        character.containers = custom_fields['containers']
    inventory = Inventory(character)
    inventory.decorate()
    custom_fields['inventory'] = inventory
    return form, custom_fields, background


def process_dict_data(data: Mapping[str, Any]) -> tuple[CharacterForm, dict[str, Any], dict[str, Any] | None]:
    form = CharacterForm(data=data)
    custom_fields = get_custom_fields(data)
    background = get_background(form)
    if background != None:
        form.custom_background.process_data("")
        form.name.choices = rebuild_names(background['names'])
    else:
        form.name.choices = rebuild_all_names()
    custom_fields['background'] = background
    custom_fields['traits'] = load_traits()
    custom_fields['bonds'] = load_bonds()
    custom_fields['omens'] = load_omens()
    custom_fields['bonds_selected'] = data.get('bonds_select', '')
    custom_fields['bonds_selected_2'] = data.get('bonds_select_2', '')
    custom_fields['omens_selected'] = data.get('omens_select', '')
    update_bonds_required_count(custom_fields, form)

    character = DummyCharacter()
    if custom_fields['items'] != None and custom_fields['items'] != '':
        character.items = custom_fields['items']
    if custom_fields['containers'] != None and custom_fields['containers'] != '':
        character.containers = custom_fields['containers']
    inventory = Inventory(character)
    inventory.decorate()
    custom_fields['inventory'] = inventory
    return form, custom_fields, background


# update items in inventory
def update_items(custom_fields: dict[str, Any]) -> None:
    if custom_fields['inventory']:
        custom_fields['inventory'].remove_items(0)
    for cat in ["bond_items", "bond_items_2", "t1_items", "t2_items", "bkg_items"]:
        if custom_fields.get(cat):
            bitems = json.loads(custom_fields[cat])
            for it in bitems:
                if "tags" not in it:
                    it['tags'] = []
                custom_fields['inventory'].create_item(
                    sdv(it, 'name'),
                    ",".join(sdv(it, 'tags', [])),
                    sdv(it, 'uses'),
                    sdv(it, 'charges'),
                    sdv(it, 'max_charges'),
                    0,
                    sdv(it, 'description'),
                )
    custom_fields['items'] = json.dumps(custom_fields['inventory'].get_items_for_container(0, False))
    update_containers(custom_fields)


def update_containers(custom_fields: dict[str, Any]) -> None:
    """Rebuild creation containers from the background and both table answers."""
    inventory = custom_fields.get('inventory')
    if not inventory:
        return
    background = custom_fields.get('background')
    specs = list(sdv(background, 'starting_containers', [])) if background else []
    for index in (1, 2):
        option = (
            find_background_table_option(
                background, f'table{index}', custom_fields.get(f'background_table{index}_select')
            )
            if background
            else None
        )
        specs.extend(sdv(option, 'containers', []) if option else [])
    items = [it for it in json.loads(inventory.character.items or '[]') if 'carrying' not in it]
    containers = system().inventory.default_containers() + starting_containers(specs, items)
    inventory.character.items = json.dumps(items)
    inventory.character.containers = json.dumps(containers)
    inventory.parse(inventory.character)
    inventory.select(0)
    inventory.decorate()
    custom_fields['items'] = inventory.character.items
    custom_fields['containers'] = inventory.character.containers
    custom_fields['armor'] = inventory.compute_armor()


# update additional gold
def update_gold(custom_fields: dict[str, Any], field: str, gold: Any) -> int:
    if not gold or gold == "":
        custom_fields[field] = 0
        return 0
    custom_fields[field] = gold
    return gold


# Route: edit new character portrait
@character_create.route('/charcreo/portrait', methods=['GET'])
def charedit_inplace_portrait() -> ResponseReturnValue:
    portrait_src = request.args.get('src')
    images = load_images(include_categories=True)
    custom_image = request.args.get("custom_image")
    custom_fields: dict[str, Any] = {}
    custom_fields['portrait_src'] = portrait_src
    custom_fields['custom_image'] = custom_image
    portrait_src = urllib.parse.quote_plus(portrait_src or "")
    return render_template(
        'partial/charcreo/portrait.html',
        images=images,
        portrait_src=portrait_src,
        custom_image=custom_image,
        custom_fields=custom_fields,
    )


# Route: edit new character portrait - cancel
@character_create.route('/charcreo/portrait/cancel', methods=['GET'])
def charcreo_portrait_cancel() -> ResponseReturnValue:
    ps = request.args.get("src")

    if ps is None or ps == "":
        portrait_src = "default-portrait.webp"
    else:
        portrait_src = ps

    custom_image = request.args.get("custom_image")
    if custom_image is None or custom_image == "":
        custom_image = "false"

    custom_fields: dict[str, Any] = {}
    custom_fields['portrait_src'] = portrait_src
    custom_fields['custom_image'] = custom_image

    return render_template(
        'partial/charcreo/portrait_img.html',
        portrait_src=portrait_src,
        custom_image=custom_image,
        custom_fields=custom_fields,
    )


# Route: edit new character portrait - save
@character_create.route('/charcreo/portrait/save', methods=['POST'])
def charcreo_portrait_save() -> ResponseReturnValue:
    data = request.form
    custom_url = data['custom-url']
    selected_portrait = data['selected-portrait']
    portrait_src = "default-portrait.webp"
    custom_image = "false"
    if custom_url != None and custom_url != "":
        if not is_url_image(custom_url):
            print("Bad image url!!!", custom_url)
        else:
            portrait_src = custom_url
            custom_image = "true"
    elif selected_portrait != "" and selected_portrait != None:
        from app.lib.portraits import validate_portrait_reference

        try:
            validate_portrait_reference(selected_portrait, False)
        except ValueError:
            from flask import abort

            abort(400)
        portrait_src = selected_portrait
        custom_image = "false"
    if custom_image == "true":
        portrait_src = urllib.parse.quote_plus(portrait_src)
    custom_fields: dict[str, Any] = {}
    custom_fields['portrait_src'] = portrait_src
    custom_fields['custom_image'] = custom_image
    return render_template(
        'partial/charcreo/portrait_img.html',
        portrait_src=portrait_src,
        custom_image=custom_image,
        custom_fields=custom_fields,
    )


# route: select background
@character_create.route('/charcreo/select-background', methods=['POST'])
def charcreo_select_background() -> ResponseReturnValue:
    form, custom_fields, background = process_form_data(request.form)
    custom_fields["background_table1_select"] = None
    custom_fields["background_table2_select"] = None
    custom_fields['t1_items'] = '[]'
    custom_fields['t2_items'] = '[]'
    if background != None:
        form.name.process_data('')
        custom_fields['bkg_items'] = json.dumps(sdv(background, 'starting_gear', []))
        update_items(custom_fields)
        clear_second_bond_if_needed(custom_fields, form)
    else:
        update_items(custom_fields)
    render = render_template('partial/charcreo/fields.html', form=form, custom_fields=custom_fields)
    response = make_response(render)
    response.headers['HX-Trigger-After-Settle'] = "background-changed"
    return response


# route: roll background
@character_create.route('/charcreo/roll-background', methods=['POST'])
def charcreo_roll_background() -> ResponseReturnValue:
    form, custom_fields, background = process_form_data(request.form)
    key, background = random_background()
    form.background.process_data(key)
    form.custom_background.process_data("")
    form.name.choices = rebuild_names(background['names'])
    form.name.process_data('')
    custom_fields['background'] = background
    custom_fields['bkg_items'] = json.dumps(sdv(background, 'starting_gear', []))
    custom_fields["background_table1_select"] = None
    custom_fields["background_table2_select"] = None
    custom_fields['t1_items'] = '[]'
    custom_fields['t2_items'] = '[]'
    update_items(custom_fields)

    clear_second_bond_if_needed(custom_fields, form)

    render = render_template('partial/charcreo/fields.html', form=form, custom_fields=custom_fields)
    response = make_response(render)
    response.headers['HX-Trigger-After-Settle'] = "background-changed"
    return response


# route: select name
@character_create.route('/charcreo/select-name', methods=['POST'])
def charcreo_select_name() -> ResponseReturnValue:
    form, custom_fields, _ = process_form_data(request.form)
    return render_template('partial/charcreo/fields.html', form=form, custom_fields=custom_fields)


# route: roll name
@character_create.route('/charcreo/roll-name', methods=['POST'])
def charcreo_roll_name() -> ResponseReturnValue:
    form, custom_fields, _ = process_form_data(request.form)
    lst = form.name.choices[2:]
    name, _ = roll_list(lst)
    form.name.process_data(name)
    return render_template('partial/charcreo/fields.html', form=form, custom_fields=custom_fields)


# route: select background table
@character_create.route('/charcreo/bkg-table-select/<num>', methods=['POST'])
def charcreo_bkg_table_select(num: str) -> ResponseReturnValue:
    form, custom_fields, background = process_form_data(request.form)
    opt = None
    gfield = None
    match num:
        case "1":
            opt = find_background_table_option(background, 'table1', custom_fields['background_table1_select'])
            gfield = 'bonus_gold_t1'
            custom_fields['t1_items'] = json.dumps(sdv(opt, 'items', []))
        case "2":
            opt = find_background_table_option(background, 'table2', custom_fields['background_table2_select'])
            gfield = 'bonus_gold_t2'
            custom_fields['t2_items'] = json.dumps(sdv(opt, 'items', []))
    if opt:
        update_items(custom_fields)
        if gfield:
            update_gold(custom_fields, gfield, sdv(opt, 'bonus_gold', 0))

    if num == "1":
        clear_second_bond_if_needed(custom_fields, form)

    render = render_template('partial/charcreo/fields.html', form=form, custom_fields=custom_fields)
    response = make_response(render)
    response.headers['HX-Trigger-After-Settle'] = "background-changed"
    return response


# route: roll background table
@character_create.route('/charcreo/bkg-table-roll/<nr>', methods=['POST'])
def charcreo_bkg_table_roll(nr: str) -> ResponseReturnValue:
    form, custom_fields, background = process_form_data(request.form)
    if background is None:
        abort(400)
    if nr == "1":
        lst = background['table1']['options']
        field = "background_table1_select"
        gfield = 'bonus_gold_t1'
    else:
        lst = background['table2']['options']
        field = "background_table2_select"
        gfield = 'bonus_gold_t2'
    opt = roll_list(lst)
    if nr == "1":
        custom_fields['t1_items'] = json.dumps(sdv(opt, 'items', []))
    else:
        custom_fields['t2_items'] = json.dumps(sdv(opt, 'items', []))
    custom_fields[field] = opt['description']
    update_items(custom_fields)
    update_gold(custom_fields, gfield, sdv(opt, 'bonus_gold', 0))

    if nr == "1":
        clear_second_bond_if_needed(custom_fields, form)

    render = render_template('partial/charcreo/fields.html', form=form, custom_fields=custom_fields)
    response = make_response(render)
    response.headers['HX-Trigger-After-Settle'] = "background-changed"
    return response


def queued_roll(faces: int, count: int) -> int:
    """Roll count dice and show them as 3D dice after the htmx swap (app/lib/dice_feedback.py)."""
    values, total = roll_multi_dice(faces, count)
    queue_dice(values, faces)
    return total


# route: roll attribute
def _creation_stats(attributes_only: bool = False) -> dict[str, Stat]:
    """The stats a new character rolls, by their short name in the form: 'str' -> the STR stat (kettlewright)."""
    stats = system().attributes if attributes_only else system().sheet_stats
    return {stat.abbr.lower(): stat for stat in stats}


@character_create.route('/charcreo/attr-roll/<atype>', methods=['POST'])
def charcreo_attr_roll(atype: str) -> ResponseReturnValue:
    form, custom_fields, _ = process_form_data(request.form)
    stat = _creation_stats().get(atype)
    if stat and stat.roll:
        count, faces = stat.roll
        field = getattr(form, stat.key + '_max')
        field.data = queued_roll(faces, count)
        field.raw_data = None  # A numeric field keeps its submitted text unless this is cleared.
    return render_template('partial/charcreo/attrs.html', form=form, custom_fields=custom_fields)


# route: swap attributes
@character_create.route('/charcreo/attr-swap', methods=['POST'])
def charcreo_swap_attr() -> ResponseReturnValue:
    """Swap two attributes once (not HP), as Cairn allows when creating a character."""
    data = request.form
    form, custom_fields, _ = process_form_data(data)
    attributes = _creation_stats(attributes_only=True)
    first, second = attributes.get(data['swap_attribute_1']), attributes.get(data['swap_attribute_2'])
    if first and second and first is not second:
        one, other = getattr(form, first.key + '_max'), getattr(form, second.key + '_max')
        one.data, other.data = other.data, one.data
        one.raw_data = other.raw_data = None
    return render_template('partial/charcreo/attrs.html', form=form, custom_fields=custom_fields)


# route: select trait
@character_create.route('/charcreo/trait-select/<ttype>', methods=['POST'])
def charcreo_trait_select(ttype: str) -> ResponseReturnValue:
    form, custom_fields, _ = process_form_data(request.form)
    names = ["Physique", "Skin", "Hair", "Face", "Speech", "Clothing", "Virtue", "Vice"]
    tts = []
    for n in names:
        tts.append(TraitValue(n, custom_fields[n]))
    form.traits.process_data(traits_text(custom_fields['age'], tts))
    return render_template('partial/charcreo/traits.html', form=form, custom_fields=custom_fields)


# route: roll traits
@character_create.route('/charcreo/trait-roll', methods=['POST'])
def charcreo_trait_roll() -> ResponseReturnValue:
    form, custom_fields, _ = process_form_data(request.form)
    names = ["Physique", "Skin", "Hair", "Face", "Speech", "Clothing", "Virtue", "Vice"]
    tts = []
    for n in names:
        custom_fields[n] = roll_list(custom_fields['traits'][n])
        tts.append(TraitValue(n, custom_fields[n]))
    form.traits.process_data(traits_text(custom_fields['age'], tts))
    return render_template('partial/charcreo/traits.html', form=form, custom_fields=custom_fields)


# route: age roll
@character_create.route('/charcreo/age-roll', methods=['POST'])
def charcreo_age_roll() -> ResponseReturnValue:
    form, custom_fields, _ = process_form_data(request.form)
    _, total = roll_multi_dice(20, 2)
    custom_fields['age'] = total + 10
    return render_template('partial/charcreo/abo.html', form=form, custom_fields=custom_fields)


# route: select bond or omen
@character_create.route('/charcreo/bonds-omen-select/<tp>', methods=['POST'])
@character_create.route('/charcreo/bonds-omen-select/<tp>/<bond_num>', methods=['POST'])
def charcreo_bonds_select(tp: str, bond_num: str = '1') -> ResponseReturnValue:
    form, custom_fields, background = process_form_data(request.form)
    if tp == 'b':
        if bond_num == '1':
            bond = find_bond_by_description(custom_fields['bonds_selected'])
            if bond:
                update_gold(custom_fields, 'bonus_gold_bond', sdv(bond, 'gold', 0))
                custom_fields['bond_items'] = json.dumps(sdv(bond, 'items', []))
            else:
                custom_fields['bond_items'] = '[]'
        elif bond_num == '2':
            bond = find_bond_by_description(custom_fields['bonds_selected_2'])
            if bond:
                update_gold(custom_fields, 'bonus_gold_bond_2', sdv(bond, 'gold', 0))
                custom_fields['bond_items_2'] = json.dumps(sdv(bond, 'items', []))
            else:
                custom_fields['bond_items_2'] = '[]'
        update_items(custom_fields)
    form.omens.process_data(custom_fields['omens_selected'])

    update_bond_display(custom_fields, form)

    render = render_template('partial/charcreo/abo_oob.html', form=form, custom_fields=custom_fields)
    response = make_response(render)
    response.headers['HX-Trigger-After-Settle'] = "bond-changed"
    return response


# route: bond roll
@character_create.route('/charcreo/bond-roll', methods=['POST'])
@character_create.route('/charcreo/bond-roll/<bond_num>', methods=['POST'])
def charcreo_bond_roll(bond_num: str = '1') -> ResponseReturnValue:
    form, custom_fields, background = process_form_data(request.form)

    # Collect already selected bonds to avoid duplicates
    excluded_bonds = []
    if custom_fields.get('bonds_selected'):
        excluded_bonds.append(custom_fields['bonds_selected'])
    if custom_fields.get('bonds_selected_2'):
        excluded_bonds.append(custom_fields['bonds_selected_2'])

    # Roll a bond that's not already selected
    b = roll_bond_excluding(excluded_bonds)

    if bond_num == '2':
        custom_fields['bonds_selected_2'] = b['description']
        update_gold(custom_fields, 'bonus_gold_bond_2', sdv(b, 'gold', 0))
        if b.get('items'):
            custom_fields['bond_items_2'] = json.dumps(b['items'])
        else:
            custom_fields['bond_items_2'] = '[]'
    else:
        custom_fields['bonds_selected'] = b['description']
        update_gold(custom_fields, 'bonus_gold_bond', sdv(b, 'gold', 0))
        if b.get('items'):
            custom_fields['bond_items'] = json.dumps(b['items'])
        else:
            custom_fields['bond_items'] = '[]'

    update_bond_display(custom_fields, form)
    custom_fields['bond_items'] = json.dumps(sdv(b, 'items', []))
    update_items(custom_fields)
    render = render_template('partial/charcreo/abo_oob.html', form=form, custom_fields=custom_fields)
    response = make_response(render)
    response.headers['HX-Trigger-After-Settle'] = "bond-changed"
    return response


# route: omen roll
@character_create.route('/charcreo/omen-roll', methods=['POST'])
def charcreo_omen_roll() -> ResponseReturnValue:
    form, custom_fields, _ = process_form_data(request.form)
    o = roll_list(load_omens())
    custom_fields['omens_selected'] = o
    form.omens.process_data(custom_fields['omens_selected'])
    return render_template('partial/charcreo/abo.html', form=form, custom_fields=custom_fields)


# route: gold roll
@character_create.route('/charcreo/gold-roll', methods=['POST'])
def charcreo_gold_roll() -> ResponseReturnValue:
    form, custom_fields, _ = process_form_data(request.form)
    total = queued_roll(6, 3)
    custom_fields['gold'] = total
    return render_template('partial/charcreo/items.html', form=form, custom_fields=custom_fields)


# route: refresh items
@character_create.route('/charcreo/refresh-items', methods=['POST'])
def charcreo_refresh_items() -> ResponseReturnValue:
    form, custom_fields, _ = process_form_data(request.form)
    return render_template('partial/charcreo/items.html', form=form, custom_fields=custom_fields)


# route: refresh ABO (Age/Bonds/Omens) section
@character_create.route('/charcreo/refresh-abo', methods=['POST'])
def charcreo_refresh_abo() -> ResponseReturnValue:
    form, custom_fields, background = process_form_data(request.form)

    bond_changed = clear_second_bond_if_needed(custom_fields, form)

    update_bond_display(custom_fields, form)

    response = make_response(render_template('partial/charcreo/abo_oob.html', form=form, custom_fields=custom_fields))

    # Trigger item refresh if bonds were changed
    if bond_changed:
        response.headers['HX-Trigger-After-Settle'] = "bond-changed"

    return response


# route: roll all character data
@character_create.route('/charcreo/roll-all', methods=['GET'])
def charcreo_roll_all() -> ResponseReturnValue:
    # roll values
    data: dict[str, Any] = {'party_code': request.args.get('party_code', '')}
    key, background = random_background()
    name = random_name(background)
    data['bkg_items'] = json.dumps(sdv(background, 'starting_gear', []))
    data['background'] = key
    data['name'] = name
    t1 = random_table_option(background, 'table1')
    t2 = random_table_option(background, 'table2')
    data['t1_items'] = json.dumps(sdv(t1, 'items', []))
    data['t2_items'] = json.dumps(sdv(t2, 'items', []))
    data['background_table1_select'] = sdv(t1, 'description')
    data['background_table2_select'] = sdv(t2, 'description')
    bond = roll_list(load_bonds())
    data['bonds_select'] = bond['description']
    data['bond_items'] = json.dumps(sdv(bond, 'items', []))
    omen = roll_list(load_omens())
    data['omens_select'] = omen
    update_gold(data, 'bonus_gold_bond', sdv(bond, 'gold', 0))
    update_gold(data, "bonus_gold_t1", sdv(t1, 'bonus_gold', 0))
    update_gold(data, "bonus_gold_t2", sdv(t2, 'bonus_gold', 0))
    _, total = roll_multi_dice(6, 3)
    data['gold'] = total
    _, total = roll_multi_dice(20, 2)
    data['age'] = total + 10

    # prepare form
    form, custom_fields, _chosen = process_dict_data(data)
    update_items(custom_fields)
    tnames = ["Physique", "Skin", "Hair", "Face", "Speech", "Clothing", "Virtue", "Vice"]
    tts = []
    for n in tnames:
        custom_fields[n] = roll_list(custom_fields['traits'][n])
        tts.append(TraitValue(n, custom_fields[n]))
    form.traits.process_data(traits_text(custom_fields['age'], tts))
    # The attributes, then HP, with the system's creation dice (kettlewright): 3d6 and 1d6 in Cairn.
    for stat in system().sheet_stats:
        assert stat.roll is not None  # Every stat of Cairn's has creation dice.
        count, faces = stat.roll
        _, total = roll_multi_dice(faces, count)
        field = getattr(form, stat.key + '_max')
        field.data = total
        field.raw_data = None
    image = roll_list(load_images())
    custom_fields['portrait_src'] = image
    custom_fields['custom_image'] = 'false'
    form.omens.process_data(custom_fields['omens_selected'])

    update_bonds_required_count(custom_fields, form)
    roll_second_bond_if_needed(custom_fields)
    update_bond_display(custom_fields, form)

    render = render_template(
        'partial/charcreo/body.html',
        form=form,
        custom_fields=custom_fields,
        portrait_src=custom_fields['portrait_src'],
        custom_image=custom_fields['custom_image'],
    )
    response = make_response(render)
    return response


form_attr = {"str": "strength_max", "dex": "dexterity_max", "wil": "willpower_max", "hp": "hp_max"}

DEFAULT_PORTRAIT = urllib.parse.quote_plus("/static/images/portraits/default-portrait.webp")


# route: roll remaining character data
@character_create.route('/charcreo/roll-remaining', methods=['POST'])
def charcreo_roll_remaining() -> ResponseReturnValue:
    form, custom_fields, background = process_form_data(request.form)
    if not custom_fields['background']:
        key, background = random_background()
        custom_fields['background'] = background
        custom_fields['background_table1_select'] = None
        custom_fields['background_table2_select'] = None
        custom_fields['bkg_items'] = json.dumps(sdv(background, 'starting_gear', []))
        update_items(custom_fields)
        form.background.process_data(key)
        form.custom_background.process_data("")
        form.name.choices = rebuild_names(background['names'])
    assert background is not None  # The form's, or the one rolled above.
    if not form.name.data or form.name.data == '':
        form.name.process_data(random_name(background))
    if not custom_fields['background_table1_select']:
        lst = background['table1']['options']
        opt = roll_list(lst)
        custom_fields['t1_items'] = json.dumps(sdv(opt, 'items', []))
        custom_fields['background_table1_select'] = opt['description']
        update_items(custom_fields)
        update_gold(custom_fields, 'bonus_gold_t1', sdv(opt, 'bonus_gold', 0))
    if not custom_fields['background_table2_select']:
        lst = background['table2']['options']
        opt = roll_list(lst)
        custom_fields['t2_items'] = json.dumps(sdv(opt, 'items', []))
        custom_fields['background_table2_select'] = opt['description']
        update_items(custom_fields)
        update_gold(custom_fields, 'bonus_gold_t2', sdv(opt, 'bonus_gold', 0))
    update_containers(custom_fields)
    for atype in ['str', 'dex', 'wil', 'hp']:
        if not form[form_attr[atype]].data or form[form_attr[atype]].data == '':
            match atype:
                case "str":
                    _, total = roll_multi_dice(6, 3)
                    form.strength_max.data = total
                    form.strength_max.raw_data = None
                case "dex":
                    _, total = roll_multi_dice(6, 3)
                    form.dexterity_max.data = total
                    form.dexterity_max.raw_data = None
                case "wil":
                    _, total = roll_multi_dice(6, 3)
                    form.willpower_max.data = total
                    form.willpower_max.raw_data = None
                case "hp":
                    _, total = roll_multi_dice(6, 1)
                    form.hp_max.data = total
                    form.hp_max.raw_data = None
    names = ["Physique", "Skin", "Hair", "Face", "Speech", "Clothing", "Virtue", "Vice"]
    tts = []
    for n in names:
        if not custom_fields[n] or custom_fields[n] == '' or custom_fields[n] == '___':
            custom_fields[n] = roll_list(custom_fields['traits'][n])
        tts.append(TraitValue(n, custom_fields[n]))
    form.traits.process_data(traits_text(custom_fields['age'], tts))
    if not custom_fields['age'] or custom_fields['age'] == '':
        _, total = roll_multi_dice(20, 2)
        custom_fields['age'] = total + 10
    if not custom_fields['bonds_selected'] or custom_fields['bonds_selected'] == '':
        b = roll_list(load_bonds())
        custom_fields['bonds_selected'] = b['description']
        update_gold(custom_fields, 'bonus_gold_bond', sdv(b, 'gold', 0))
        custom_fields['bond_items'] = json.dumps(sdv(b, 'items', []))

    # Handle second bond rolling for both cases
    update_bonds_required_count(custom_fields, form)
    roll_second_bond_if_needed(custom_fields)
    update_bond_display(custom_fields, form)
    if not custom_fields['omens_selected'] or custom_fields['omens_selected'] == '':
        o = roll_list(load_omens())
        custom_fields['omens_selected'] = o
        form.omens.process_data(custom_fields['omens_selected'])
    if not custom_fields['gold'] or custom_fields['gold'] == '0':
        _, total = roll_multi_dice(6, 3)
        custom_fields['gold'] = total
    if (
        not custom_fields['portrait_src']
        or custom_fields['portrait_src'] == ''
        or custom_fields['portrait_src'] == DEFAULT_PORTRAIT
    ):
        image = roll_list(load_images())
        custom_fields['portrait_src'] = image
        custom_fields['custom_image'] = 'false'
    render = render_template(
        'partial/charcreo/body.html',
        form=form,
        custom_fields=custom_fields,
        portrait_src=custom_fields['portrait_src'],
        custom_image=custom_fields['custom_image'],
    )
    response = make_response(render)
    return response


def check_char_sanity(form: CharacterForm) -> tuple[bool, list[str] | None]:
    errors = []
    if not form.background.data:
        errors.append('<li>Required background selection</li>')
    if form.name.data == None or form.name.data == '':
        errors.append('<li>Required character name</li>')
    if not form.strength_max.data:
        errors.append('<li>Required STR attribute</li>')
    if not form.dexterity_max.data:
        errors.append('<li>Required DEX attribute</li>')
    if not form.willpower_max.data:
        errors.append('<li>Required WIL attribute</li>')
    if not form.hp_max.data:
        errors.append('<li>Required HP attribute</li>')

    if len(errors) > 0:
        return False, errors
    return True, None


# Route: save character
# Note: values are translated here, because we need to put text in character fields
@character_create.route('/charcreo/save', methods=['POST'])
def charcreo_save() -> ResponseReturnValue:
    form, custom_fields, background = process_form_data(request.form)
    form.custom_background.data = bleach.clean(form.custom_background.data)
    form.custom_name.data = bleach.clean(form.custom_name.data)

    # create url_name
    if form.name.data == 'Custom':
        url_name = create_unique_url_name(form.custom_name.data)
        form.name.data = form.custom_name.data
    else:
        url_name = create_unique_url_name(form.name.data or '')

    if form.background.data == 'Custom':
        form.background.data = form.custom_background.data

    sane, errors = check_char_sanity(form)
    if not sane:
        return render_template('partial/modal/save_char_error.html', error="<ul>" + "".join(errors or []) + "</ul>")

    # add character to db

    custom_image = custom_fields['custom_image'] == 'true'
    containers = custom_fields['containers']
    if containers == "":
        # fallback, Main container always exists
        containers = json.dumps(system().inventory.default_containers())

    description = sdv(background, 'background_description', '') if background else ''
    description = _(description) if description else ''
    background_answers = {}
    for index in (1, 2):
        answer = custom_fields.get(f'background_table{index}_select') or ''
        question = background.get(f'table{index}', {}).get('question', '') if background else ''
        background_answers[f'background_table{index}_question'] = _(question) if question else ''
        background_answers[f'background_table{index}_answer'] = _(answer) if answer else ''

    # Update traits text
    names = ["Physique", "Skin", "Hair", "Face", "Speech", "Clothing", "Virtue", "Vice"]
    tts = []
    for n in names:
        tts.append(TraitValue(n, custom_fields[n]))
    traits = traits_text(custom_fields['age'], tts)

    new_character = Character(
        name=form.name.data,
        owner_username=current_user.username,
        background=form.background.data,
        owner=current_user.id,
        url_name=url_name,
        custom_background=form.custom_background.data,
        custom_name=form.custom_name.data,
        items=form.items.data,
        containers=containers,
        strength_max=form.strength_max.data,
        dexterity_max=form.dexterity_max.data,
        willpower_max=form.willpower_max.data,
        hp_max=form.hp_max.data,
        strength=form.strength_max.data,
        dexterity=form.dexterity_max.data,
        armor=form.armor.data,
        scars="",
        willpower=form.willpower_max.data,
        hp=form.hp_max.data,
        deprived=False,
        description=description,
        traits=traits,
        notes="",
        **background_answers,
        gold=form.gold.data,
        bonds=translate_paragraphs(form.bonds.data),
        omens=translate_paragraphs(form.omens.data),
        custom_image=custom_image,
        image_url=custom_fields['portrait_src'],
    )
    from app.lib.companions import starting_pets

    options = (
        [
            find_background_table_option(
                background, f'table{index}', custom_fields.get(f'background_table{index}_select')
            )
            for index in (1, 2)
        ]
        if background
        else []
    )
    new_character.pets.extend(starting_pets(new_character, options))
    db.session.add(new_character)
    # Created for a party (its join code): the character joins it.
    from app.lib.campaign_backgrounds import party_for_code

    party = party_for_code(request.form.get('party_code'))
    if party is not None:
        db.session.flush()
        new_character.party_id = party.id
        new_character.party_code = party.join_code
        add_character_to_party(new_character)
    # An Outrider's mount carries for it: the container its background gives is the mount's (#537). After the party:
    # linking saves the character.
    from app.lib.mounts import link_mounts

    link_mounts(new_character)
    db.session.commit()
    response = make_response("Redirecting")
    response.headers["HX-Redirect"] = url_for('main.character', username=current_user.username, url_name=url_name)
    return response


# Route: save character error cancel
@character_create.route('/charcreo/save/error', methods=['GET'])
def charcreo_save_error_cancel() -> str:
    return ""


def creation_page() -> str:
    """The 2e creation page (/new_character/): a new character, or one for the party whose code is given."""
    form = CharacterForm()
    portrait_src = "default-portrait.webp"
    ps = request.args.get("src")
    if ps != None and ps != "":
        portrait_src = ps
    custom_image = request.args.get("custom_image")
    # Created for a party: its campaign's backgrounds, and the character joins it on save.
    from app.lib.campaign_backgrounds import party_for_code, use_party_backgrounds

    code = (request.args.get('party') or '').strip()
    party = party_for_code(code)
    if party is not None:
        use_party_backgrounds(party)
        form = CharacterForm()
        form.party_code.data = party.join_code
    custom_fields: dict[str, Any] = {}
    custom_fields['background'] = None
    custom_fields['traits'] = load_traits()
    custom_fields['bonds'] = load_bonds()
    custom_fields['omens'] = load_omens()
    custom_fields['gold'] = 0
    custom_fields['bonus_gold_t1'] = 0
    custom_fields['bonus_gold_t2'] = 0
    custom_fields['bonus_gold_bond'] = 0
    custom_fields['armor'] = 0
    character = DummyCharacter()
    custom_fields['inventory'] = Inventory(character)
    custom_fields['inventory'].decorate()
    custom_fields['items'] = '[]'
    custom_fields['bond_items'] = '[]'
    custom_fields['armor'] = '0'
    custom_fields['portrait_src'] = portrait_src
    custom_fields['custom_image'] = 'false'

    return render_template(
        'main/character_create.html',
        portrait_src=portrait_src,
        custom_image=custom_image,
        form=form,
        custom_fields=custom_fields,
        party=party,
        party_code_error=bool(code) and party is None,
    )
