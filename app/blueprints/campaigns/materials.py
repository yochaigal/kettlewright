"""Materials (articles): the library, wiki, editing, moving, deleting, and revealing to parties."""

from __future__ import annotations

from flask.typing import ResponseReturnValue
from flask import (
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)
from itsdangerous import BadSignature, URLSafeTimedSerializer
from flask_babel import _
from flask_login import current_user


from app.models import (
    db,
    Campaign,
    ContentEntry,
    ContentLink,
    PartyPresentation,
)
from app.lib.campaigns import (
    CATEGORIES,
    PATH_TYPES,
    article_map_kind,
    campaign_for,
    check_version,
    entry_audiences,
    integer,
    map_projection,
    map_related_ids,
    notify_parties,
    owned,
    party_access,
    publishable_party,
    save_geometry,
    text_value,
    content_value,
    material_deletion_plan,
    map_deletion_plan,
    delete_material_plan,
    save_article_children,
    set_article_parent,
    POINT_TYPES,
    reveal_with_map,
)
from app.lib.article_references import private_reference_urls
from app.lib.content_types import ARTICLE_MAP_KINDS, PARTY_NOTE
from app.lib.campaigns import (
    map_only,
    reveal_entry,
    ensure_article_map,
    ensure_article_tree_maps,
    article_parent_choices,
    place_new_realm_poi,
)
from app.lib.material_images import image_value

from .common import (
    article,
    available_parties,
    campaign_module,
    campaigns,
    chosen_module,
    entry_redirect,
    library_entries,
    maps_showing,
    module_choices,
    move_to_module,
    my_campaigns,
    reveal_choices,
    revealed_version,
)
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from werkzeug.wrappers import Response as WerkzeugResponse


@campaigns.route('/campaigns/<int:campaign_id>/wiki/')
@campaigns.route('/campaigns/<int:campaign_id>/wiki/<int:entry_id>/')
def wiki(campaign_id: int, entry_id: int | None = None) -> ResponseReturnValue:
    """Read everything in the campaign (all its modules) as a wiki; the article editor stays the place to change it."""
    from app.lib.campaign_wiki import page_context

    campaign = owned(Campaign, campaign_id)
    entry = None
    if entry_id is not None:
        entry = article(entry_id)
        if entry.campaign_id != campaign.id:
            abort(404)
    return render_wiki(page_context(campaign, entry), entry)


@campaigns.route('/campaigns/<int:campaign_id>/modules/<int:module_id>/wiki/')
@campaigns.route('/campaigns/<int:campaign_id>/modules/<int:module_id>/wiki/<int:entry_id>/')
def module_wiki(campaign_id: int, module_id: int, entry_id: int | None = None) -> ResponseReturnValue:
    """Read one module as a wiki: its own articles and maps."""
    from app.lib.campaign_wiki import page_context

    campaign, module = campaign_module(campaign_id, module_id)
    entry = None
    if entry_id is not None:
        entry = article(entry_id)
        if entry.module_id != module.id:
            abort(404)
    context = page_context(campaign, entry, module=module)
    context['module_parties'] = campaign.parties  # Reveal module: to one of the campaign's parties.
    if entry is None and module.items:  # Send an item (#476), in a modal on the home's item cards.
        from app.lib.module_items import destinations

        context['send_choices'] = destinations(campaign)
    return render_wiki(context, entry)


def render_wiki(context: dict[str, Any], entry: ContentEntry | None) -> str:
    if entry is not None:
        context['reveal_parties'] = reveal_choices(entry)
        if entry.pointcrawl:
            # A map's page shows the map (read only); Edit opens the map editor.
            context.update(
                graph=map_projection(entry.pointcrawl),
                pointcrawl=None,
                editing=False,
                party=None,
                embedded=True,
                nested_maps=[],
                locations=[],
                is_map=map_only(entry),
                map_edit_url=url_for('campaigns.map_edit', map_id=entry.pointcrawl.id),
            )
            if map_only(entry):
                context['edit_url'] = context['map_edit_url']
    return render_template('campaigns/wiki.html', **context)


@campaigns.route('/materials/wiki/')
@campaigns.route('/materials/wiki/<int:entry_id>/')
def unfiled_wiki(entry_id: int | None = None) -> ResponseReturnValue:
    """There are no unfiled articles any more: every article is in a module of a campaign."""
    if entry_id is not None:
        return redirect(read_url(article(entry_id)))
    return redirect(url_for('campaigns.index'))


@campaigns.route('/materials/')
def library() -> ResponseReturnValue:
    return redirect(url_for('campaigns.index'))


@campaigns.route('/materials/<int:entry_id>/preview')
def entry_preview(entry_id: int) -> ResponseReturnValue:
    entry = article(entry_id)
    return render_template(
        'campaigns/preview.html',
        entry=entry,
        graph=map_projection(entry.pointcrawl) if entry.pointcrawl else None,
        references=private_reference_urls(entry),
        article_url=url_for('campaigns.edit_entry', entry_id=entry.id),
    )


@campaigns.route('/materials/new', methods=['GET', 'POST'])
def new_entry() -> ResponseReturnValue:
    """A new private article (or note) in a module. Parties see it only once it is revealed to them."""
    # What the form submits wins over the page's URL defaults.
    module = chosen_module(request.form if request.method == 'POST' else request.args)
    if request.method == 'GET' and module is None and not my_campaigns():
        flash(_('Create a campaign first: articles are written in its adventures.'), 'error')
        return redirect(url_for('campaigns.index'))
    if request.method == 'GET' and module is not None and module.id is None:
        db.session.rollback()  # Don't create the campaign's first module just to show the form.
        module = None
    campaign = module.campaign if module is not None else campaign_for(request.args.get('campaign_id'))
    if request.method == 'POST':
        if module is None:
            abort(400, 'Choose an adventure.')
        category = request.form.get('category')
        if category == 'location':
            from app.lib.content_types import legacy_point_type

            category = legacy_point_type(request.form.get('title'))
        if category not in CATEGORIES or category in ('map', 'overview'):
            abort(400)
        title = text_value(request.form.get('title'), 200, True)
        body = content_value(request.form.get('body', ''))
        entry = ContentEntry(
            owner_id=current_user.id,
            campaign=campaign,
            module=module,
            category=category,
            title=title,
            body=body,
            image=image_value(request.form.get('image')),
            is_heart=category == 'settlement' and request.form.get('is_heart') == 'on',
            path_type=request.form.get('path_type', 'standard'),
        )
        if entry.path_type not in PATH_TYPES:
            abort(400)
        db.session.add(entry)
        set_article_parent(entry, request.form.get('parent_id'))
        import json

        try:
            children = json.loads(request.form.get('children', '[]'))
        except (ValueError, TypeError):
            abort(400, 'Invalid article draft.')
        save_article_children(entry, children, body=body)
        ensure_article_tree_maps(entry)
        place_new_realm_poi(entry)
        db.session.commit()
        return entry_redirect(entry)
    initial_category = request.args.get('category')
    if initial_category not in CATEGORIES or initial_category in ('map', 'overview'):
        initial_category = 'custom'
    return render_template(
        'campaigns/entry.html',
        entry=None,
        campaign=campaign,
        module=module,
        initial_title=request.args.get('title', '')[:200],
        initial_category=initial_category,
        module_groups=module_choices(),
        candidates=[],
        selected_links=set(),
        parent_candidates=article_parent_choices(library_entries()),
        selected_parent=request.args.get('parent_id', ''),
    )


@campaigns.route('/materials/<int:entry_id>/edit', methods=['GET', 'POST'])
def edit_entry(entry_id: int) -> ResponseReturnValue:
    entry = article(entry_id)
    if map_only(entry) and entry.pointcrawl and request.method == 'GET':
        return redirect(url_for('campaigns.map_edit', map_id=entry.pointcrawl.id))
    previous_category = entry.category
    previous_parent = entry.parent
    if request.method == 'POST':
        check_version(entry, request.form.get('version'))
        if 'graph' in request.form:
            import json

            try:
                graph = json.loads(request.form['graph'])
            except (ValueError, TypeError):
                abort(400, 'Invalid article drawing.')
            if not entry.pointcrawl or not isinstance(graph, dict):
                abort(400, 'Invalid article drawing.')
            with db.session.no_autoflush:
                save_geometry(entry.pointcrawl, graph)
        entry.title = text_value(request.form.get('title', ''), 200)
        entry.body = content_value(request.form.get('body', ''))
        if 'image' in request.form:
            entry.image = image_value(request.form['image'])
        if entry.category not in ('map', 'path'):
            category = request.form.get('category', entry.category)
            if entry.pointcrawl and category == 'map':
                category = entry.pointcrawl.kind
            if category == 'location':
                from app.lib.content_types import legacy_point_type

                category = legacy_point_type(entry.title)
            if category not in CATEGORIES or category == 'map':
                abort(400)
            if entry.map_nodes and category not in POINT_TYPES:
                abort(400, 'Choose a point of interest type for an article on a map.')
            if entry.pointcrawl and ARTICLE_MAP_KINDS.get(category) != article_map_kind(entry.pointcrawl.kind):
                abort(400, 'Keep the map type for this article.')
            entry.category = category
        if 'category' in request.form:  # A map's page has no Type: it keeps its Heart.
            entry.is_heart = entry.category == 'settlement' and request.form.get('is_heart') == 'on'
        if entry.category == 'path':
            kind = request.form.get('path_type')
            if kind not in PATH_TYPES:
                abort(400)
            entry.path_type = kind
        # Module: chosen in the form; a form that only names the article's own campaign keeps its module.
        if request.form.get('module_id') or request.form.get('campaign_id') not in (None, '', str(entry.campaign_id)):
            target = chosen_module(request.form)
            if target is not None and target is not entry.module:
                move_to_module(entry, target)
        if 'parent_id' in request.form:
            set_article_parent(entry, request.form.get('parent_id'), previous_category=previous_category)
        elif entry.category != previous_category and entry.parent:
            set_article_parent(entry, entry.parent_id, previous_category=previous_category)
        targets = {integer(value) for value in request.form.getlist('links')} - map_related_ids(entry)
        if entry.id in targets:
            abort(400)
        for target_id in targets:
            article(target_id)
        old_links = {link.target_id: link for link in entry.links}
        for target_id in set(old_links) - targets:
            db.session.delete(old_links[target_id])
        for target_id in targets - set(old_links):
            entry.links.append(ContentLink(target_id=target_id))
        ensure_article_map(entry)
        if entry.parent is not previous_parent:
            place_new_realm_poi(entry)
        entry.version += 1
        audiences = entry_audiences(entry)
        db.session.commit()
        notify_parties(audiences)
        return entry_redirect(entry)
    candidates = (
        ContentEntry.query.filter(
            ContentEntry.owner_id == current_user.id,
            ContentEntry.id != entry.id,
            ContentEntry.category.notin_(('path', PARTY_NOTE)),
        )
        .order_by(ContentEntry.id)
        .all()
    )
    automatic_links = map_related_ids(entry)
    selected_links = {link.target_id for link in entry.links}
    candidates.sort(key=lambda item: (item.id not in automatic_links | selected_links, item.id))
    return render_template(
        'campaigns/entry.html',
        entry=entry,
        campaign=entry.campaign,
        party=None,
        module=entry.module,
        parent_entries=[entry.parent] if entry.parent else [],
        on_maps=maps_showing(entry),
        module_groups=module_choices(),
        candidates=candidates,
        selected_links=selected_links,
        automatic_links=automatic_links,
        parent_candidates=article_parent_choices(library_entries(), entry),
        selected_parent=entry.parent_id or '',
    )


@campaigns.route('/materials/<int:entry_id>/delete', methods=['POST'])
def delete_entry(entry_id: int) -> ResponseReturnValue:
    entry = article(entry_id)
    check_version(entry, request.form.get('version'))
    campaign_id = entry.campaign_id
    back_url = materials_url([entry], campaign_id)
    delete_material_plan(*material_deletion_plan([entry], current_user.id, campaign_id))
    return redirect(back_url)


def materials_url(entries: list[ContentEntry], campaign_id: int | None) -> str:
    """Where bulk and single article actions return: their module's page, else the campaign home."""
    modules = {entry.module_id for entry in entries}
    if len(modules) == 1 and None not in modules:
        return url_for('campaigns.module_view', campaign_id=campaign_id, module_id=modules.pop())
    return url_for('campaigns.lobby', campaign_id=campaign_id) if campaign_id else url_for('campaigns.index')


@campaigns.route('/materials/bulk-delete', methods=['POST'])
def bulk_delete() -> ResponseReturnValue:
    signer = URLSafeTimedSerializer(current_app.config['SECRET_KEY'], salt='material-deletion')
    confirmation = request.form.get('deletion_token')
    if confirmation:
        try:
            snapshot = signer.loads(confirmation, max_age=1800)
        except BadSignature:
            abort(409, 'Deletion preview expired or changed. Select the materials again.')
        if snapshot['owner_id'] != current_user.id:
            abort(403)
        campaign_id = snapshot['campaign_id']
        selected_ids = snapshot['selected_ids']
        keep_articles = snapshot.get('keep_articles', False)
    else:
        campaign = campaign_for(request.form.get('campaign_id'))
        campaign_id = campaign.id if campaign else None
        selected_ids = sorted({integer(value) for value in request.form.getlist('entry_ids')})
        keep_articles = request.form.get('keep_articles') == '1'
        if not selected_ids:
            abort(400, 'Select at least one material.')
    if campaign_id:
        owned(Campaign, campaign_id)
    selected = [article(entry_id) for entry_id in selected_ids]
    if not confirmation:
        for entry in selected:
            check_version(entry, request.form.get(f'version_{entry.id}'))
    # Delete a map alone, keeping the articles on it (#613): one map at a time, from its editor.
    keep_map = selected[0].pointcrawl if keep_articles and len(selected) == 1 else None
    if keep_articles and keep_map is None:
        abort(400, 'Choose one map to delete on its own.')
    if keep_map is not None:
        entries, maps = map_deletion_plan(keep_map, current_user.id, campaign_id)
    else:
        entries, maps = material_deletion_plan(selected, current_user.id, campaign_id)
    state = {
        'owner_id': current_user.id,
        'campaign_id': campaign_id,
        'selected_ids': selected_ids,
        'keep_articles': keep_map is not None,
        'entries': {str(key): entry.version for key, entry in entries.items()},
        'maps': {str(key): pointcrawl.version for key, pointcrawl in maps.items()},
    }
    back_url = materials_url(selected, campaign_id)
    if confirmation:
        if snapshot != state:
            abort(409, 'The materials or map contents changed. Review the deletion again.')
        delete_material_plan(entries, maps, drop_maps={keep_map.id} if keep_map is not None else ())
        if keep_map is not None:
            flash(_('The map was deleted. Its articles are kept.'), 'success')
        return redirect(back_url)
    return render_template(
        'campaigns/delete_materials.html',
        entries=sorted(entries.values(), key=lambda entry: (entry.category, entry.id)),
        deletion_token=signer.dumps(state),
        back_url=back_url,
        map_alone=keep_map,
    )


@campaigns.route('/materials/bulk-reveal', methods=['POST'])
def bulk_reveal() -> ResponseReturnValue:
    signer = URLSafeTimedSerializer(current_app.config['SECRET_KEY'], salt='material-reveal')
    confirmation = request.form.get('reveal_token')
    if confirmation:
        try:
            snapshot = signer.loads(confirmation, max_age=1800)
        except BadSignature:
            abort(409, 'Publication preview expired. Select the articles again.')
        if snapshot['owner_id'] != current_user.id:
            abort(403)
        campaign_id = snapshot['campaign_id']
        selected_ids = snapshot['selected_ids']
    else:
        campaign = campaign_for(request.form.get('campaign_id'))
        campaign_id = campaign.id if campaign else None
        selected_ids = sorted({integer(value) for value in request.form.getlist('entry_ids')})
        if not selected_ids:
            abort(400, 'Select at least one article.')
    if campaign_id:
        owned(Campaign, campaign_id)
    entries = [article(entry_id) for entry_id in selected_ids]
    if any(entry.campaign_id != campaign_id for entry in entries):
        abort(400, 'Select articles from this workspace only.')
    if not confirmation:
        for entry in entries:
            check_version(entry, request.form.get(f'version_{entry.id}'))
    parties = available_parties(entries[0])
    presentations = {entry.id: {row.party_id: row for row in entry.presentations} for entry in entries}
    state = {
        'owner_id': current_user.id,
        'campaign_id': campaign_id,
        'selected_ids': selected_ids,
        'entries': {str(entry.id): entry.version for entry in entries},
        'maps': {str(entry.id): entry.pointcrawl.version for entry in entries if entry.pointcrawl},
        'presentations': {
            str(entry.id): {
                str(p.id): presentations[entry.id][p.id].version if p.id in presentations[entry.id] else 0
                for p in parties
            }
            for entry in entries
        },
    }
    back_url = materials_url(entries, campaign_id)
    if confirmation:
        if snapshot != state:
            abort(409, 'The articles or what parties see changed. Review publication again.')
        selected = {integer(value) for value in request.form.getlist('party_ids')}
        if not selected:
            abort(400, 'Choose at least one party.')
        # Several articles: each party reads the originals.
        # Validate every audience and title before creating or changing any version.
        audiences = {party_id: publishable_party(entries[0], party_id) for party_id in selected}
        versions = {entry.id: revealed_version(entry, request.form, 'everything') for entry in entries}
        for entry in entries:
            for party_id, party in audiences.items():
                row = presentations[entry.id].get(party_id)
                if row is None:
                    row = PartyPresentation(entry=entry, party=party)
                    db.session.add(row)
                row.title, row.body, row.path_type = versions[entry.id]
                row.references = dict(entry.references or {})
                row.published = True
        db.session.commit()
        notify_parties(selected)
        flash(_('Revealed %(count)s articles.', count=len(entries)), 'success')
        return redirect(back_url)
    return render_template(
        'campaigns/reveal_materials.html',
        entries=entries,
        parties=parties,
        reveal_token=signer.dumps(state),
        back_url=back_url,
    )


# What a party sees when an article is revealed to it:
REVEAL_MODES = ('everything', 'custom')


def read_url(entry: ContentEntry) -> str:
    return (
        url_for('campaigns.wiki', campaign_id=entry.campaign_id, entry_id=entry.id)
        if entry.campaign_id
        else url_for('campaigns.edit_entry', entry_id=entry.id)
    )


def after_reveal(entry: ContentEntry, party_id: int) -> WerkzeugResponse:
    """Back where the action started: the article (default) or the party wiki ('party' is its old name)."""
    if request.values.get('return_to') in ('wiki', 'party'):
        return redirect(url_for('campaigns.party_wiki', party_id=party_id))
    if request.values.get('return_to') == 'map':  # The party's World Map page (#482).
        return redirect(url_for('campaigns.party_maps', party_id=party_id))
    if request.values.get('return_to') == 'campaign' and entry.campaign_id:
        return redirect(url_for('campaigns.lobby', campaign_id=entry.campaign_id))
    return redirect(read_url(entry))


@campaigns.route('/materials/<int:entry_id>/reveal', methods=['GET', 'POST'])
def reveal(entry_id: int) -> ResponseReturnValue:
    """Reveal one article to one party: it reads the original, and later edits reach it too.

    GET shows the same form as the article page's Reveal popup, as a page (the party tree links here)."""
    entry = article(entry_id)
    if request.method == 'POST':
        party_id = integer(request.form.get('party_ids'))
        party = publishable_party(entry, party_id)
        row = PartyPresentation.query.filter_by(entry_id=entry.id, party_id=party.id).first()
        check_version(row, request.form.get(f'version_{party.id}'))
        reveal_entry(entry, party)
        reveal_with_map(entry, party)  # Its pins marked Reveal with the map (#482).
        count = 0
        if entry.pointcrawl and request.form.get('with_contents') == '1':
            # The whole map at once: every pin on it (and any older path; the maps inside points stay hidden).
            for item in [node.entry for node in entry.pointcrawl.nodes] + [
                edge.entry for edge in entry.pointcrawl.edges
            ]:
                reveal_entry(item, party)
                count += 1
        db.session.commit()
        notify_parties([party.id])
        if count:
            flash(_('Revealed the map and its pins to %(party)s.', party=party.name), 'success')
        else:
            flash(_('Revealed to %(party)s.', party=party.name), 'success')
        return after_reveal(entry, party.id)
    return render_template(
        'campaigns/reveal.html',
        entry=entry,
        reveal_parties=reveal_choices(entry),
        selected=request.args.get('party_id', ''),
        return_to=request.args.get('return_to', ''),
    )


@campaigns.route('/materials/<int:entry_id>/revoke/<int:party_id>', methods=['POST'])
def revoke(entry_id: int, party_id: int) -> ResponseReturnValue:
    """Hide an article from one party: it no longer sees it. Revealing again shows it again."""
    entry = article(entry_id)
    party = party_access(party_id, editing=True)
    row = PartyPresentation.query.filter_by(entry_id=entry.id, party_id=party_id).first_or_404()
    check_version(row, request.form.get('version'))
    db.session.delete(row)
    db.session.commit()
    notify_parties([party_id])
    flash(_('Hidden from %(party)s.', party=party.name), 'success')
    return after_reveal(entry, party_id)
