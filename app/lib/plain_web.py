"""The plain web parts, for a game system without its own (kettlewright, #487).

A system's GameSystem may name a web plug-in (web = 'system.<key>.web': Cairn's creation pages, quick generator and
PDF sheets). A system that doesn't, like a new fork's, gets these instead, so the whole app works from its data alone:

    creation_page('2e')        a plain creation page: a name, a background, the system's stats rolled
                               (GameSystem.new_character), an empty inventory; and the party it's made for
    random_character()         the same, for the public API (/api/v1/characters/random)
    random_name()              None: hirelings are named by their role
    gear_packages(), barebones_data()   none
    character_sheet()          None: no PDF sheet (the export dialog doesn't offer one)

A system outgrows these by writing its own plug-in with the same functions (see system/cairn/web/__init__.py).
"""

from __future__ import annotations

import json
import random

from flask import abort, flash, redirect, render_template, request, url_for
from flask_babel import _
from flask_login import current_user, login_required

from app.lib.token_form import TokenForm
from kettlewright import system
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from flask import Flask

    from app.models.character import Character
    from app.models.party import Party
    from kettlewright.core import GameSystem
    from werkzeug.datastructures import MultiDict
    from werkzeug.wrappers import Response as WerkzeugResponse

NAME_LIMIT = 100
# What these parts don't offer (kettlewright.web.plugin_has): the pages leave them out.
HAS = {'character_sheet': False, 'barebones': False, 'random_name': False}


def init_app(app: Flask) -> None:
    """Nothing to register: the creation page is served by the app's /new_character/ route."""


def _stats_from(form: MultiDict[str, Any], rules: GameSystem) -> dict[str, int] | None:
    """The stats the page sends, within each stat's bounds; None if one is missing or out of bounds."""
    values = {}
    for stat in rules.stats:
        fields = (stat.key, stat.key + '_max') if stat.has_max else (stat.key,)
        for field in fields:
            try:
                value = int(form.get(field, ''))
            except ValueError:
                return None
            if not stat.minimum <= value <= stat.maximum:
                return None
            values[field] = value
        if stat.has_max and values[stat.key] > values[stat.key + '_max']:
            return None
    return values


def new_character(name: str, background: str, stats: dict[str, int], owner: Any = None) -> Character:
    """A character of the instance's system, not yet saved."""
    from app.models import Character

    rules = system()
    character = Character(
        name=name,
        background=background or '',
        custom_background='',
        custom_name='',
        owner=owner.id if owner else None,
        owner_username=owner.username if owner else '',
        gold=0,
        items='[]',
        containers=json.dumps(rules.inventory.default_containers()),
        description='',
        notes='',
        traits='',
        bonds='',
        omens='',
        scars='',
        image_url='default-portrait.webp',
        custom_image=False,
    )
    for field, value in stats.items():
        character.set_stat(field, value)
    for key in rules.condition_keys:
        character.set_stat(key, False)
    return character


@login_required
def creation_page(method: str = '2e') -> str | WerkzeugResponse | tuple[str, int]:
    """GET: the page, with the stats rolled. POST: create the character (in the party whose code is given)."""
    if method != '2e':
        abort(404)
    from app.lib.campaign_backgrounds import party_for_code

    rules = system()
    party = party_for_code(request.values.get('party_code') or request.args.get('party'))
    choices = rules.choices_made(request.values)  # The creation choices made, by their keys (?class=fighter).
    if request.method == 'POST':
        if not TokenForm().validate_on_submit():
            abort(400)
        name = ' '.join((request.form.get('name') or '').split())[:NAME_LIMIT]
        background = ' '.join((request.form.get('background') or '').split())[:NAME_LIMIT]
        stats = _stats_from(request.form, rules)
        if not name or stats is None:
            flash(_('Give the character a name, and stats within their limits.'))
            return render_template(
                'plain/character_create.html',
                stats=stats or roll(rules, choices),
                choices=choices,
                name=name,
                background=background,
                party=party,
                form=TokenForm(),
            ), 400
        from app.lib.url_names import create_unique_url_name
        from app.models import db

        character = new_character(name, background, stats, current_user)
        character.set_choices(choices)
        character.url_name = create_unique_url_name(name)
        db.session.add(character)
        if party is not None:
            from app.lib.party_utils import add_character_to_party

            db.session.flush()
            character.party_id, character.party_code = party.id, party.join_code
            add_character_to_party(character)
        db.session.commit()
        return redirect(url_for('main.character', username=current_user.username, url_name=character.url_name))
    return render_template(
        'plain/character_create.html',
        stats=roll(rules, choices),
        choices=choices,
        name='',
        background='',
        party=party,
        form=TokenForm(),
    )


def roll(rules: GameSystem, choices: dict[str, str] | None = None) -> dict[str, int]:
    """A new character's stats by the system's rules, with the creation choices made if it offers some."""
    return (
        rules.new_character(random.SystemRandom(), choices or {})
        if rules.creation_choices
        else rules.new_character(random.SystemRandom())
    )


def random_character(background: str | None = None) -> tuple[None, str]:
    """(None, the character's JSON) for the public API: the system's stats rolled, no gear."""
    if background:
        raise KeyError(background)
    character = new_character(_('Unnamed'), '', roll(system()))
    return None, json.dumps(character.export_data())


def random_name(background: dict[str, Any] | None = None) -> None:
    return None


def gear_packages() -> dict[Any, Any]:
    return {}


def barebones_data() -> dict[str, Any]:
    return {}


def character_sheet(
    character: Character, party: Party | None, orientation: str, export_attributes: bool = True
) -> None:
    return None
