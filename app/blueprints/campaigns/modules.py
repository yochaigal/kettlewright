"""A campaign's modules: adding, viewing, exporting, and their backgrounds, items and monsters."""

from __future__ import annotations

from typing import Any
from flask.typing import ResponseReturnValue
from flask import (
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    url_for,
    send_file,
)
from flask_babel import _
from flask_login import current_user

import json

from app.models import (
    db,
    Campaign,
    ContentEntry,
    Module,
    PartyPresentation,
)
from app.lib.modules import MODULES, add_module
from app.lib.campaigns import (
    check_version,
    integer,
    notify_parties,
    owned,
    party_access,
    text_value,
    content_value,
    material_hierarchy,
    material_deletion_plan,
    delete_material_plan,
    set_world_map,
    world_map,
)
from app.lib.campaigns import (
    article_entries,
)

from .common import (
    campaign_module,
    campaigns,
    create_map_entry,
    library_entries,
    maps_showing,
    module_page,
    revealed_version,
)

# ----- Modules: what a campaign is built from -----


@campaigns.route('/campaigns/<int:campaign_id>/marketplace/<slug>', methods=['POST'])
def add_marketplace_module(campaign_id: int, slug: str) -> ResponseReturnValue:
    """Modules Marketplace: add a bundled module (articles, maps, backgrounds) to this campaign."""

    campaign = owned(Campaign, campaign_id)
    if slug not in MODULES:
        abort(404)
    title = MODULES[slug]['title']
    try:
        module = add_module(campaign, slug)
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Module %s failed for user %s', slug, current_user.id)
        flash(_('Could not add %(title)s. Please try again.', title=title), 'error')
        return redirect(url_for('campaigns.lobby', campaign_id=campaign_id))
    flash(_('%(title)s was added to %(campaign)s.', title=title, campaign=campaign.name), 'success')
    return redirect(module_page(module))


@campaigns.route('/campaigns/<int:campaign_id>/modules', methods=['POST'])
def new_module(campaign_id: int) -> ResponseReturnValue:
    """A new module: empty, or with a random realm, dungeon or forest (generated in the browser)."""
    from app.lib.modules import create_module

    campaign = owned(Campaign, campaign_id)
    module = create_module(campaign, text_value(request.form.get('name'), 200, True))
    kind = request.form.get('kind', '')
    kind = kind if kind in ('realm', 'dungeon', 'forest') else 'realm'
    if request.form.get('start') != 'random':
        db.session.commit()
        return redirect(module_page(module))
    if request.form.get('draft'):
        # The browser generated the draft: save the module and its map together.
        db.session.flush()
        pointcrawl = create_map_entry(
            campaign,
            kind,
            request.form.get('title') or module.title,
            request.form.get('body', ''),
            request.form.get('draft'),
            module=module,
        )
        if world_map(campaign) is None:  # A generated setting is the World Map of a campaign without one (#488).
            set_world_map(campaign, pointcrawl)
        db.session.commit()
        return redirect(module_page(module))
    db.session.commit()

    # Fallback when the browser could not generate: the map page, with only bounded, known options.
    def percent(name: str, default: int) -> int:
        value = request.form.get(name, '')
        return int(value) if value.isdigit() and int(value) <= 100 else default

    options: dict[str, Any] = {
        'random': 1,
        'world': 1,
        'children': '1' if request.form.get('generate_children') else '0',
        'forest': percent('forest_chance', 50),
        'forest_pois': percent('dungeon_chance', 25),
    }
    if request.form.get('poi_count', '') in ('3', '6', '8', '12', '20'):
        options['pois'] = request.form['poi_count']
    return redirect(url_for('campaigns.new_map', campaign_id=campaign.id, module_id=module.id, kind=kind, **options))


@campaigns.route('/campaigns/<int:campaign_id>/modules/<int:module_id>/', methods=['GET', 'POST'])
def module_view(campaign_id: int, module_id: int) -> ResponseReturnValue:
    """A module: its articles, notes, maps, backgrounds and items. POST saves its settings (name, description)."""

    campaign, module = campaign_module(campaign_id, module_id)
    if request.method == 'POST':
        check_version(module, request.form.get('version'))
        module.title = text_value(request.form.get('name'), 200, True)
        if 'description' in request.form:
            module.description = content_value(request.form['description'])
        module.version += 1
        db.session.commit()
        return redirect(module_page(module))
    entries = library_entries().filter_by(module_id=module.id).order_by(ContentEntry.id).all()
    backgrounds = module.backgrounds or {}
    from app.lib.module_items import destinations, item_details, sorted_items
    from app.lib.module_monsters import module_monsters, sorted_monsters

    # Maps are listed on their own: region maps first, then the maps entered from their points.
    maps = sorted(
        (entry for entry in entries if entry.pointcrawl),
        key=lambda entry: (bool(maps_showing(entry)), entry.title.casefold(), entry.id),
    )
    return render_template(
        'campaigns/module.html',
        campaign=campaign,
        module=module,
        hierarchy=material_hierarchy(article_entries(entries)),
        article_count=len(article_entries(entries)),
        maps=[(entry, maps_showing(entry)) for entry in maps],
        backgrounds=backgrounds,
        items=[(name, item, item_details(item, localized=True)) for name, item in sorted_items(module)],
        send_choices=destinations(campaign) if module.items else [],
        # Monsters (#567): each with its key in a party's Add monsters.
        monsters=[
            (name, monster, key) for (name, monster), key in zip(sorted_monsters(module), module_monsters(module))
        ],
        parties=sorted(campaign.parties, key=lambda party: ((party.name or '').casefold(), party.id)),
    )


# Where the campaign's Contents (its lobby) opens a new part's editor, in the module the Warden chose.
NEW_PART: dict[str, tuple[str, dict[str, Any]]] = {
    'job': ('campaigns.job_editor', {}),
    'map': ('campaigns.new_map', {}),
    'item': ('campaigns.module_item', {'next': 'campaign'}),
    'monster': ('campaigns.module_monster', {'next': 'campaign'}),
    'background': ('campaigns.module_background', {'next': 'campaign'}),
}


@campaigns.route('/campaigns/<int:campaign_id>/new/<kind>')
def new_part(campaign_id: int, kind: str) -> ResponseReturnValue:
    """New job, map, item, monster or background from the campaign's Contents: its editor, in the chosen module."""
    if kind not in NEW_PART:
        abort(404)
    if not request.args.get('module_id', '').isdigit():
        abort(400, 'Choose an adventure.')
    campaign, module = campaign_module(campaign_id, int(request.args['module_id']))
    endpoint, extra = NEW_PART[kind]
    if kind in ('job', 'map'):  # Their editors take the module as a choice of their own.
        return redirect(url_for(endpoint, campaign_id=campaign.id if kind == 'job' else None, module_id=module.id))
    return redirect(url_for(endpoint, campaign_id=campaign.id, module_id=module.id, **extra))


@campaigns.route('/campaigns/<int:campaign_id>/modules/<int:module_id>/export')
def module_export(campaign_id: int, module_id: int) -> ResponseReturnValue:
    from slugify import slugify
    from app.lib.campaign_export import export_module

    campaign, module = campaign_module(campaign_id, module_id)
    return send_file(
        export_module(module),
        mimetype='application/zip',
        as_attachment=True,
        download_name=f'{slugify(module.title) or "module"}.zip',
    )


@campaigns.route('/campaigns/<int:campaign_id>/modules/<int:module_id>/delete', methods=['POST'])
def delete_module(campaign_id: int, module_id: int) -> ResponseReturnValue:
    """Delete a module with its articles, maps and backgrounds. What parties were shown goes too."""
    campaign, module = campaign_module(campaign_id, module_id)
    check_version(module, request.form.get('version'))
    title = module.title
    entries = list(module.entries)
    if entries:  # Deletes them (with their maps and what parties were shown), commits and tells the parties.
        delete_material_plan(*material_deletion_plan(entries, current_user.id, campaign.id))
    db.session.delete(module)
    db.session.commit()
    flash(_('%(title)s was removed from %(campaign)s.', title=title, campaign=campaign.name), 'success')
    return redirect(url_for('campaigns.lobby', campaign_id=campaign.id))


def part_back(value: str | None) -> str:
    """Where a part's editor was opened from: 'wiki' (the module's wiki), 'campaign' (the campaign's Contents) or
    'module' (the module's page, the default)."""
    return value if value in ('wiki', 'campaign') else 'module'


def part_back_url(module: Module, back: str, kind: str) -> str:
    """Back to a part's list: kind is its section ('items', 'monsters', 'backgrounds'), on the module's page, its
    wiki's home or the campaign's Contents tab of that name."""
    if back == 'wiki':
        return (
            url_for('campaigns.module_wiki', campaign_id=module.campaign_id, module_id=module.id) + f'#wiki-home-{kind}'
        )
    if back == 'campaign':
        return url_for('campaigns.lobby', campaign_id=module.campaign_id) + f'#{kind}'
    return module_page(module) + f'#{kind}'


@campaigns.route('/campaigns/<int:campaign_id>/modules/<int:module_id>/background', methods=['GET', 'POST'])
def module_background(campaign_id: int, module_id: int) -> ResponseReturnValue:
    """Write a background (Markdown), edit one (?name=), or remove one. Files are added with Add files (import)."""
    from app.lib.campaign_backgrounds import (
        BackgroundError,
        add_backgrounds,
        background_markdown,
        parse_background_text,
        remove_background,
        background_template,
    )

    campaign, module = campaign_module(campaign_id, module_id)
    name = request.values.get('name', '')
    current = (module.backgrounds or {}).get(name) if name else None
    back = 'campaign' if request.values.get('next') == 'campaign' else 'module'
    back_url = part_back_url(module, back, 'backgrounds')
    if name and current is None:
        abort(404)
    error, text = None, None
    if request.method == 'POST':
        check_version(module, request.form.get('version'))
        action = request.form.get('action')
        try:
            if action == 'remove':
                remove_background(module, name)
            elif action == 'save':
                text = text_value(request.form.get('text'), 200000, True)
                found = parse_background_text(text, name or 'background')
                if name and name not in found:
                    remove_background(module, name)  # Renamed.
                add_backgrounds(module, found)
            else:
                abort(400)
        except BackgroundError as exc:
            error = str(exc)
        if error is None:
            module.version += 1
            db.session.commit()
            return redirect(back_url)
        db.session.rollback()
        if action != 'save':
            flash(error, 'error')
            return redirect(back_url)
    if text is None:
        text = background_markdown(name, current, localized=True) if current is not None else background_template()
    return render_template(
        'campaigns/background.html',
        campaign=campaign,
        module=module,
        name=name,
        text=text,
        error=error,
        back=back,
        back_url=back_url,
    )


@campaigns.route('/campaigns/<int:campaign_id>/modules/<int:module_id>/item', methods=['GET', 'POST'])
def module_item(campaign_id: int, module_id: int) -> ResponseReturnValue:
    """Write an item (Markdown), edit one (?name=), or remove one (#476). Files are added with Add files (import)."""
    from app.lib.module_items import ItemError, add_items, item_markdown, item_template, parse_item_text, remove_item

    campaign, module = campaign_module(campaign_id, module_id)
    name = request.values.get('name', '')
    current = (module.items or {}).get(name) if name else None
    # Back where it was opened: the module's page, its wiki's Items (next=wiki) or the campaign's Contents.
    back = part_back(request.values.get('next'))
    back_url = part_back_url(module, back, 'items')
    if name and current is None:
        abort(404)
    error, text = None, None
    if request.method == 'POST':
        check_version(module, request.form.get('version'))
        action = request.form.get('action')
        try:
            if action == 'remove':
                remove_item(module, name)
            elif action == 'save':
                text = text_value(request.form.get('text'), 20000, True)
                new_name, item = parse_item_text(text)
                if new_name != name and new_name in (module.items or {}):
                    raise ItemError(f'This adventure already has an item named "{new_name}".')
                if name and new_name != name:
                    remove_item(module, name)  # Renamed.
                add_items(module, {new_name: item})
            else:
                abort(400)
        except ItemError as exc:
            error = str(exc)
        if error is None:
            module.version += 1
            db.session.commit()
            return redirect(back_url)
        db.session.rollback()
        if action != 'save':
            flash(error, 'error')
            return redirect(back_url)
    if text is None:
        text = item_markdown(current, localized=True) if current is not None else item_template()
    return render_template(
        'campaigns/item.html',
        campaign=campaign,
        module=module,
        name=name,
        text=text,
        error=error,
        back=back,
        back_url=back_url,
    )


@campaigns.route('/campaigns/<int:campaign_id>/modules/<int:module_id>/monster', methods=['GET', 'POST'])
def module_monster(campaign_id: int, module_id: int) -> ResponseReturnValue:
    """Write a monster (Markdown), edit one (?name=), or remove one (#567), as items are. Files are added with Add
    files (import)."""
    from app.lib.module_monsters import (
        MonsterError,
        add_monsters,
        monster_markdown,
        monster_template,
        parse_monster_text,
        remove_monster,
    )

    campaign, module = campaign_module(campaign_id, module_id)
    name = request.values.get('name', '')
    current = (module.monsters or {}).get(name) if name else None
    # Back where it was opened: the module's page, its wiki's Monsters (next=wiki) or the campaign's Contents.
    back = part_back(request.values.get('next'))
    back_url = part_back_url(module, back, 'monsters')
    if name and current is None:
        abort(404)
    error, text = None, None
    if request.method == 'POST':
        check_version(module, request.form.get('version'))
        action = request.form.get('action')
        try:
            if action == 'remove':
                remove_monster(module, name)
            elif action == 'save':
                text = text_value(request.form.get('text'), 20000, True)
                new_name, monster = parse_monster_text(text)
                if new_name != name and new_name in (module.monsters or {}):
                    raise MonsterError(f'This adventure already has a monster named "{new_name}".')
                if current and current.get('source'):
                    monster['source'] = current['source']  # Still the article it came from.
                if name and new_name != name:
                    remove_monster(module, name)  # Renamed.
                add_monsters(module, {new_name: monster})
            else:
                abort(400)
        except MonsterError as exc:
            error = str(exc)
        if error is None:
            module.version += 1
            db.session.commit()
            return redirect(back_url)
        db.session.rollback()
        if action != 'save':
            flash(error, 'error')
            return redirect(back_url)
    if text is None:
        text = monster_markdown(name, current) if current is not None else monster_template()
    return render_template(
        'campaigns/monster.html',
        campaign=campaign,
        module=module,
        name=name,
        text=text,
        error=error,
        back=back,
        back_url=back_url,
    )


@campaigns.route('/campaigns/<int:campaign_id>/modules/<int:module_id>/item/send', methods=['GET', 'POST'])
def send_module_item(campaign_id: int, module_id: int) -> ResponseReturnValue:
    """Send a copy of a module item (#476) to a party: into its storage or a character's inventory.
    The module keeps its item."""
    from app.lib.module_items import destination, destinations, item_markdown, send_item

    campaign, module = campaign_module(campaign_id, module_id)
    name = request.values.get('name', '')
    item = (module.items or {}).get(name)
    if item is None:
        abort(404)
    back = part_back(request.values.get('next'))
    if request.method == 'POST':
        target = destination(campaign, request.form.get('to'))
        if target is None:
            abort(400, 'Choose a container of one of this campaign\'s parties.')
        party, holder, container_id = target
        if party.owner != current_user.id:
            abort(403)
        if back == 'wiki':
            from app.lib.module_items import item_anchor

            back_url = (
                url_for('campaigns.module_wiki', campaign_id=campaign.id, module_id=module.id) + '#' + item_anchor(name)
            )
        else:
            back_url = part_back_url(module, back, 'items')
        if send_item(item, holder, container_id) is None:
            db.session.rollback()
            flash(
                _(
                    'There is no room for %(item)s in %(container)s. Make room, or choose another container.',
                    item=name,
                    container=next(
                        (c['name'] for c in json.loads(holder.containers or '[]') if c['id'] == container_id), ''
                    ),
                ),
                'error',
            )
            return redirect(back_url)
        db.session.commit()
        notify_parties([party.id])
        flash(_('A copy of %(item)s is now with %(holder)s.', item=name, holder=holder.name), 'success')
        return redirect(back_url)
    return render_template(
        'campaigns/item_send.html',
        campaign=campaign,
        module=module,
        name=name,
        text=item_markdown(item, localized=True),
        choices=destinations(campaign),
        back=back,
    )


@campaigns.route('/campaigns/<int:campaign_id>/modules/<int:module_id>/reveal', methods=['POST'])
def reveal_module(campaign_id: int, module_id: int) -> ResponseReturnValue:
    """Reveal a whole module to one of the campaign's parties: every titled article and map it holds.
    The party reads the originals, as with any reveal."""
    campaign, module = campaign_module(campaign_id, module_id)
    party = party_access(integer(request.form.get('party_id')), editing=True)
    if party.campaign_id != campaign.id:
        abort(403)
    entries = [entry for entry in module.entries if entry.title.strip()]
    rows = {
        row.entry_id: row
        for row in PartyPresentation.query.filter(
            PartyPresentation.party_id == party.id, PartyPresentation.entry_id.in_([e.id for e in entries])
        )
    }
    for entry in entries:
        row = rows.get(entry.id)
        if row is None:
            row = PartyPresentation(entry=entry, party=party)
            db.session.add(row)
        row.title, row.body, row.path_type = revealed_version(entry)
        row.references, row.published = dict(entry.references or {}), True
    db.session.commit()
    notify_parties([party.id])
    flash(
        _(
            'Revealed %(count)s articles of %(module)s to %(party)s.',
            count=len(entries),
            module=module.title,
            party=party.name,
        ),
        'success',
    )
    return redirect(url_for('campaigns.module_wiki', campaign_id=campaign.id, module_id=module.id))
