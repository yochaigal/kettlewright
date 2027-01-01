from __future__ import annotations

from flask.typing import ResponseReturnValue
from kettlewright import system as _system
from flask import (
    current_app,
    Blueprint,
    render_template,
    redirect,
    url_for,
    jsonify,
    flash,
    request,
    make_response,
    send_file,
    send_from_directory,
    abort,
)
from flask_login import login_required, current_user
from app.lib.token_form import TokenForm, blank_inputs
from .models import User, Character, Party
from .models.character import EDITIONS, EDITION_SECOND
from . import db
from .forms import CharacterJSONForm
from app.lib.data import (
    get_char_data,
    sanitize_data,
    sanitized_json,
    load_version,
    load_backgrounds,
)
from app.lib.inventory import Inventory
from app.lib.paths import character_portrait_link
import json
from flask_htmx import HTMX
from flask_babel import _
from app.lib.url_names import create_unique_url_name
from app.lib.character_permissions import can_edit_character
from app.lib.party_utils import remove_character_from_party
from app.static_cache import static_url
import datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from werkzeug.wrappers import Response as WerkzeugResponse


main = Blueprint('main', __name__)
# flask-htmx annotates a Flask app, but it only adds a context processor, which a blueprint has too.
htmx = HTMX(main)  # ty: ignore[invalid-argument-type]


@main.route('/')
def index() -> ResponseReturnValue:
    # Discord opens an Activity at "/" with its launch parameters (#423). Shown here, not
    # redirected: Discord's proxy follows redirects itself, so the page stays at "/" anyway.
    if request.args.get('frame_id') and request.args.get('instance_id'):
        from app.blueprints.activity import launch

        return launch()
    if current_user.is_authenticated:
        return redirect(url_for('main.characters', username=current_user.username))
    # Public, so visitors (and Google's sign-in review) can see what Kettlewright is without signing in.
    return render_template('main/home.html')


@main.route('/profile')
@login_required
def profile() -> ResponseReturnValue:
    return render_template('main/profile.html', username=current_user.username)


@main.route('/users/<username>')
@login_required
def user(username: str) -> ResponseReturnValue:
    if username == current_user.username:
        return render_template('main/profile.html', username=current_user.username)
    User.query.filter_by(username=username).first_or_404()
    return redirect(url_for('main.index'))


@main.route('/about')
def about() -> ResponseReturnValue:
    version = load_version()
    return render_template('main/about.html', version=version)


# Linked from sign-up, the About and Discord pages, and Discord's app settings (#455).
@main.route('/terms')
def terms() -> ResponseReturnValue:
    return render_template('main/terms.html')


@main.route('/privacy')
def privacy() -> ResponseReturnValue:
    return render_template('main/privacy.html')


@main.route('/drawing-images/<name>')
def drawing_image(name: str) -> ResponseReturnValue:
    """A picture of a map, a whiteboard or a note's drawing. Few requests get here: app/static_first.py answers first."""
    from app.lib.drawing_files import ADDRESS, picture_folder

    if not ADDRESS.fullmatch(request.path):
        abort(404)
    return send_from_directory(picture_folder(), name, max_age=31536000)


@main.route('/users/<username>/characters/')
@login_required
def characters(username: str) -> ResponseReturnValue:
    if username == current_user.username:
        return render_characters_page()
    User.query.filter_by(username=username).first_or_404()
    return redirect(url_for('main.index'))


def render_characters_page(
    import_open: bool = False,
    form: CharacterJSONForm | None = None,
    error: str | None = None,
    selected: str = '',
    kind: str | None = None,
) -> str:
    """The current user's Characters page, with its Import dialog (open, with what went wrong, after a failed import)."""
    from app.lib.companions import import_destinations

    characters_sorted = sorted(
        Character.query.filter_by(owner=current_user.id).all(),
        key=lambda x: (x.created_at is not None, x.created_at or 0, x.id),
        reverse=True,
    )
    for character in characters_sorted:
        if character.custom_image == False and character.image_url != None:
            character.portrait_src = static_url('images/portraits/' + character.image_url)
        else:
            character.portrait_src = character.image_url
    return render_template(
        'main/characters.html',
        username=current_user.username,
        characters=characters_sorted,
        import_form=form or TokenForm(blank_inputs(CharacterJSONForm)),
        import_open=import_open,
        import_error=error,
        selected=selected,
        import_kind=kind,
        pet_destinations=import_destinations('pet'),
        hireling_destinations=import_destinations('hireling'),
    )


def render_import_page(
    form: CharacterJSONForm | None = None, error: str | None = None, selected: str = '', kind: str | None = None
) -> str:
    """The Characters page with its Import dialog open: where an import starts, and where it comes back to on error."""
    return render_characters_page(import_open=True, form=form, error=error, selected=selected, kind=kind)


def column_stat_fields() -> list[str]:
    """The system's stat fields (and their maxima) that a character keeps in a column: Cairn's."""
    from app.models import Character

    fields = [field for stat in _system().stats for field in (stat.key, stat.key + '_max')]
    return [field for field in fields if field in Character.__table__.columns]


def import_system_stats(character: Character, form: CharacterJSONForm) -> str | None:
    """An imported character's stats and conditions that the game system keeps without a column (kettlewright).
    An error message for a file of another game system (the instance plays one) or values that aren't numbers."""
    rules = _system()
    if form.game_system.data and form.game_system.data != rules.key:
        return _(
            'This character plays another game system (%(system)s) than this site (%(here)s).',
            system=form.game_system.data,
            here=rules.name,
        )
    invalid = _('Invalid character stats or inventory in JSON file.')
    try:
        extra = json.loads(form.system_stats.data or '{}')
    except ValueError:
        return invalid
    if not isinstance(extra, dict):
        return invalid
    for stat in rules.stats:
        for field in (stat.key, stat.key + '_max'):
            if field in extra and not character.has_column(field):
                # Within the stat's bounds: a modifier may go below 0.
                if type(extra[field]) is not int or not min(0, stat.minimum) <= extra[field] <= 9999:
                    return invalid
                character.set_stat(field, extra[field])
    for key in rules.condition_keys:
        if key in extra and not character.has_column(key):
            character.set_stat(key, extra[key] is True)
    # The creation choices (only the system's valid ones) and the sheet's lists (only its lists, sane entries).
    try:
        choices = json.loads(form.system_choices.data or '{}') if hasattr(form, 'system_choices') else {}
        lists = json.loads(form.sheet_lists.data or '{}') if hasattr(form, 'sheet_lists') else {}
    except ValueError:
        return invalid
    if not isinstance(choices, dict) or not isinstance(lists, dict):
        return invalid
    character.set_choices(choices)
    from app.lib.sheet_lists import clean_lists

    character.save_lists(clean_lists(lists))
    return None


@main.route('/new_from_json/', methods=['GET', 'POST'])
@login_required
def new_from_json() -> ResponseReturnValue:

    form = CharacterJSONForm()
    if current_user.is_authenticated:
        if form.validate_on_submit():
            from app.lib.character_json import normalize_inventory
            from app.lib.companions import import_pet

            try:
                items, containers = normalize_inventory(form.items.data, form.containers.data)
                pets_data = json.loads(form.pets.data or '[]')
                if not isinstance(pets_data, list) or len(pets_data) > 100:
                    raise ValueError('Invalid pets')
                pets = [import_pet(pet) for pet in pets_data]
                # The system's stats the form carries in fields of their own (kettlewright: Cairn's columns), and gold.
                column_stats = [field for field in (*column_stat_fields(), 'gold') if hasattr(form, field)]
                for field in column_stats:
                    getattr(form, field).data = int(getattr(form, field).data or 0)
            except (ValueError, TypeError, KeyError):
                flash(_('Invalid character stats or inventory in JSON file.'))
                return render_import_page(form=form), 400

            # create url_name
            if form.name.data == 'Custom':
                url_name = create_unique_url_name(form.custom_name.data)
            else:
                url_name = create_unique_url_name(form.name.data)

            # add character to db
            character = Character(
                name=sanitize_data(form.name.data),
                background=sanitize_data(form.background.data),
                url_name=url_name,
                owner_username=current_user.username,
                owner=current_user.id,
                gold=sanitize_data(form.gold.data or 0),
                description=sanitize_data(form.description.data or ''),
                notes=sanitize_data(form.notes.data or ''),
                bonds=sanitize_data(form.bonds.data or ''),
                omens=sanitize_data(form.omens.data or ''),
                scars=sanitize_data(form.scars.data or ''),
                image_url=sanitize_data(form.image_url.data or ''),
                custom_image=string_to_bool(sanitize_data(form.custom_image.data or False)),
                items=sanitized_json(items),
                containers=sanitized_json(containers),
                custom_name=sanitize_data(form.custom_name.data),
                custom_background=sanitize_data(form.custom_background.data),
                traits=sanitize_data(form.traits.data or ''),  # New field
                armor=sanitize_data(form.armor.data or ''),  # New field
                edition=form.edition.data if form.edition.data in EDITIONS else EDITION_SECOND,
            )

            from app.models.character import BACKGROUND_FIELDS

            for field in BACKGROUND_FIELDS:
                setattr(character, field, sanitize_data(getattr(form, field).data))
            # The system's stats and conditions with a field of their own; the others come in system_stats.
            for field in column_stats:
                if field != 'gold':
                    character.set_stat(field, sanitize_data(getattr(form, field).data or 0))
            for key in _system().condition_keys:
                if hasattr(form, key) and character.has_column(key):
                    character.set_stat(key, string_to_bool(getattr(form, key).data or False))
            error = import_system_stats(character, form)
            if error:
                flash(error)
                return render_import_page(form=form), 400
            character.pets.extend(pets)
            character.armor = str(character.armorValue())
            db.session.add(character)
            # Its mounts carry for it again (#537): a link in the file names the other site's pet, so it is made anew.
            from app.lib.mounts import link_mounts

            character.containers = json.dumps(
                [
                    {key: value for key, value in container.items() if key != 'mount'}
                    for container in json.loads(character.containers or '[]')
                ]
            )
            link_mounts(character)
            db.session.commit()

            return redirect(url_for('main.character', username=current_user.username, url_name=url_name))

        else:
            # The fields only: what is wrong with them can quote what the player wrote.
            current_app.logger.info('Character import refused: %s', ', '.join(map(str, form.errors)))
    else:
        return redirect(url_for('main.index'))
    return render_import_page(form=form)


# Read a Markdown character sheet into the JSON export shape. The import page
# then submits it through new_from_json like any JSON file, with the same checks.
@main.post('/new_from_json/markdown')
@login_required
def parse_markdown_character() -> ResponseReturnValue:
    from app.lib.character_markdown import parse_character, MAX_MARKDOWN

    request.max_content_length = MAX_MARKDOWN * 4 + 64 * 1024
    if not TokenForm().validate_on_submit():
        return jsonify(error='Invalid CSRF token.'), 400
    try:
        return jsonify(parse_character(request.form.get('markdown', '')))
    except ValueError as error:
        return jsonify(error=str(error)), 400


def string_to_bool(value: bool | str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.lower() in ('true', 't', 'yes', 'y', '1')
    return bool(value)


@main.route('/new_character/', methods=['GET', 'POST'])
def new_character() -> ResponseReturnValue:
    if not current_user.is_authenticated:
        return make_response("Unauthorized")
    # Creation is the game system's (kettlewright): Cairn's 2e pages, in system/cairn/web.
    from kettlewright.web import plugin

    return plugin().creation_page('2e')


@main.route('/new_character/barebones/', methods=['GET'])
@login_required
def new_barebones_character() -> ResponseReturnValue:
    from kettlewright.web import plugin

    if not _system().has('barebones'):  # A second way to create a character: Cairn's (kettlewright).
        abort(404)
    return plugin().creation_page('barebones')


@main.route('/users/<username>/characters/<url_name>/')
def character(username: str, url_name: str) -> ResponseReturnValue:
    user, character = get_char_data(username, url_name)

    party = db.session.get(Party, character.party_id) if character.party_id else None

    is_owner = False
    if current_user.is_authenticated:
        is_owner = current_user.id == user.id

    if party:
        party_name = party.name
        owner_username = db.session.get_one(User, party.owner).username
        party_url = f'users/{owner_username}/parties/{party.party_url}/'
        party_description = party.description
    else:
        party_name = None
        party_url = None
        party_description = None

    portrait_src = character_portrait_link(character)
    items_json = json.dumps(character.items)
    inventory = Inventory(character)
    inventory.select(0)
    inventory.decorate()
    return render_template(
        'main/character_view.html',
        character=character,
        items_json=items_json,
        containers_json=json.dumps(character.containers),
        username=username,
        url_name=url_name,
        party=party,
        party_url=party_url,
        party_name=party_name,
        party_description=party_description,
        base_url=current_app.config['BASE_URL'],
        is_owner=is_owner,
        can_edit_sheet=can_edit_character(character),
        portrait_src=portrait_src,
        inventory=inventory,
        stat_form=TokenForm(),
    )


@main.route('/users/<username>/characters/<url_name>/print/')
def print_character(username: str, url_name: str) -> ResponseReturnValue:
    user, character = get_char_data(username, url_name)
    party = db.session.get(Party, character.party_id) if character.party_id else None
    inventory = Inventory(character)
    return render_template(
        'main/character_print.html',
        character=character,
        items_json=json.dumps(character.items),
        containers_json=json.dumps(character.containers),
        party=party,
        inventory=inventory,
    )


@main.get('/users/<username>/characters/<url_name>/print/landscape.pdf')
def print_character_landscape(username: str, url_name: str) -> ResponseReturnValue:
    return _print_character_pdf(username, url_name, 'landscape')


@main.get('/users/<username>/characters/<url_name>/print/portrait.pdf')
def print_character_portrait(username: str, url_name: str) -> ResponseReturnValue:
    return _print_character_pdf(username, url_name, 'portrait')


def _print_character_pdf(username: str, url_name: str, orientation: str) -> WerkzeugResponse:
    from kettlewright.web import plugin

    user, character = get_char_data(username, url_name)
    party = db.session.get(Party, character.party_id) if character.party_id else None
    export_attributes = request.args.get('export_attributes', '1') != '0'
    # Barebones characters always get the Barebones sheet, whichever orientation link was used.
    paper = 'barebones-a4' if character.is_barebones else f'{orientation}-a4'
    # The game system draws the sheet (kettlewright): Cairn's PDF sheets.
    sheet = plugin().character_sheet(character, party, orientation, export_attributes=export_attributes)
    if sheet is None:  # A system without a PDF sheet of its own (kettlewright).
        abort(404)
    response = send_file(
        sheet.draw(), mimetype='application/pdf', download_name=f'{character.url_name}-{paper}.pdf', as_attachment=False
    )
    response.headers['Cache-Control'] = 'private, no-store'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response


@main.route('/delete-character/<int:character_id>/', methods=['POST'])
@login_required
def delete(character_id: int) -> ResponseReturnValue:
    character = db.get_or_404(Character, character_id)
    # A POST with the page's CSRF token: a link or another site's form can't delete a character.
    if not TokenForm().validate_on_submit():
        abort(400)

    if character.owner != current_user.id:
        flash('You do not have permission to delete this character.', 'error')
        return redirect(url_for('main.characters', username=current_user.username))

    remove_character_from_party(character)
    db.session.delete(character)
    db.session.commit()

    # flash('Character deleted successfully.', 'success')
    response = make_response("Redirecting")
    response.headers["HX-Redirect"] = url_for('main.characters', username=current_user.username)
    return response


@main.route('/users/<username>/parties/', methods=['GET', 'POST'])
@login_required
def parties(username: str) -> ResponseReturnValue:
    """The old Parties page: the Campaigns page's Parties view, every party at once."""
    return redirect(url_for('campaigns.index', view='parties'))


@main.route('/users/<ownername>/parties/<party_url>/tools/', methods=['POST', 'GET'])
@login_required
def party_tools(ownername: str, party_url: str) -> ResponseReturnValue:
    party_id = Party.query.filter_by(owner_username=ownername, party_url=party_url).first_or_404().id
    return render_template(
        'main/party_tools.html', username=current_user.username, user_id=current_user.id, party_id=party_id
    )


@main.route('/delete-party/<int:party_id>/', methods=['POST'])
@login_required
def delete_party(party_id: int) -> ResponseReturnValue:
    from flask_wtf.csrf import validate_csrf
    from wtforms import ValidationError
    from app.lib.campaign_parties import delete_party as remove_party

    party = db.get_or_404(Party, party_id)
    if party.owner != current_user.id:
        return redirect(url_for('campaigns.index'))
    try:
        validate_csrf(request.form.get('csrf_token'))
    except ValidationError:
        abort(400)
    campaign_id = party.campaign_id
    remove_party(party)
    db.session.commit()
    return redirect(url_for('campaigns.lobby', campaign_id=campaign_id) if campaign_id else url_for('campaigns.index'))


@main.route('/tools/', methods=['GET'])
def tools() -> ResponseReturnValue:
    from app.lib.tool_tables import load_tables

    events_data = load_tables()
    backgrounds = load_backgrounds()
    from kettlewright.web import plugin

    gear_packages = plugin().gear_packages  # The system's (kettlewright): Cairn's Barebones packages.
    warden_parties = (
        Party.query.filter_by(owner=current_user.id).order_by(Party.name, Party.id).all()
        if current_user.is_authenticated
        else []
    )
    from app.lib.monsters import localized_monster_catalog
    from app.models import Campaign

    generator_campaigns = (
        Campaign.query.filter_by(owner_id=current_user.id).order_by(Campaign.name, Campaign.id).all()
        if current_user.is_authenticated
        else []
    )
    return render_template(
        'main/tools.html',
        events_data=json.dumps(events_data),
        pcgen_value="",
        backgrounds=backgrounds,
        barebones_packages=gear_packages(),
        warden_parties=warden_parties,
        monster_templates=localized_monster_catalog(),
        generator_campaigns=generator_campaigns,
        roll_form=TokenForm(),
    )


@main.route('/tools/map/', methods=['GET'])
def tools_map() -> ResponseReturnValue:
    """A Tools result (realm, dungeon or forest) shown as a complete map, before saving anything. Open to
    everyone; signed-in Wardens save it to a module from here. The result comes from the Tools page in the
    browser (localStorage), so there is nothing to look up here."""
    return render_template('main/tools_map.html')


@main.route('/tools/map/tables', methods=['GET'])
def tools_map_tables() -> ResponseReturnValue:
    """The tables a Tools map is drawn from (public, like the Tools page itself)."""
    from app.lib.generator_tables import generator_tables

    return jsonify(generator_tables(maps_only=True))


@main.route('/reload-page')
def reload_page() -> ResponseReturnValue:
    from app.blueprints.auth import safe_next

    response = make_response("Redirecting")
    # Pages of this site only.
    response.headers["HX-Redirect"] = safe_next(request.args.get("link")) or url_for('main.index')
    return response


# I18N support


@main.route('/select-language')
def select_language() -> ResponseReturnValue:
    from urllib.parse import urlsplit

    from app import SUPPORTED_LOCALES
    from app.blueprints.auth import safe_next

    response = make_response("Setting language")
    lang = request.args.get('lang')
    if lang in SUPPORTED_LOCALES:
        expire_date = datetime.datetime.now()
        expire_date = expire_date + datetime.timedelta(days=180)
        response.set_cookie("kw_lang", lang, expires=expire_date)
    # Back to the page it was chosen on. Some browsers and extensions don't say which: then the home page.
    try:
        page = urlsplit(request.headers.get('Referer', ''))._replace(scheme='', netloc='', fragment='').geturl()
    except ValueError:
        page = None
    response.headers["HX-Redirect"] = safe_next(page) or url_for('main.index')
    return response
