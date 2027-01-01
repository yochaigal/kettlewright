"""The campaigns page, stars, parties joining campaigns, the lobby, and deleting a campaign."""

from __future__ import annotations

import posixpath

from flask.typing import ResponseReturnValue
from flask import (
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_babel import _
from flask_login import current_user


from typing import Any

from app.models import (
    db,
    Campaign,
    ContentEntry,
    Module,
    Party,
    PartyPresentation,
)
from app.lib.campaigns import (
    campaign_for,
    check_version,
    integer,
    notify_parties,
    owned,
    render_content,
    text_value,
    content_value,
)
from app.lib.article_references import bind_references, headings, tokens, warden_reference_urls
from app.lib.content_types import PARTY_NOTE
from app.lib.material_images import image_value
from app.lib.part_links import part_suggestions

from .common import (
    article,
    campaigns,
    library_entries,
    my_campaigns,
    my_parties,
)
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from werkzeug.wrappers import Response as WerkzeugResponse


@campaigns.route('/materials/reference-catalog')
def reference_catalog() -> ResponseReturnValue:
    campaign = campaign_for(request.args.get('campaign_id'))
    entries = (
        ContentEntry.query.filter_by(owner_id=current_user.id, campaign_id=campaign.id if campaign else None)
        .filter(ContentEntry.category != PARTY_NOTE)
        .order_by(ContentEntry.title, ContentEntry.id)
        .all()
    )
    return jsonify(
        articles=[
            {'id': entry.id, 'title': entry.title, 'path': entry.source_path, 'headings': headings(entry.body)}
            for entry in entries
        ],
        # Its items and monsters (#670), to link as well.
        parts=part_suggestions(
            campaign,
            [entry.title for entry in entries]
            + [posixpath.basename(entry.source_path or '').removesuffix('.md') for entry in entries],
        ),
    )


@campaigns.route('/materials/reference-preview', methods=['POST'])
def reference_preview() -> ResponseReturnValue:
    body = content_value(request.form.get('body', ''))
    campaign = campaign_for(request.form.get('campaign_id'))
    entry_id = request.form.get('entry_id')
    entry = (
        article(integer(entry_id))
        if entry_id
        else ContentEntry(owner_id=current_user.id, campaign_id=campaign.id if campaign else None)
    )
    entries = (
        ContentEntry.query.filter_by(owner_id=current_user.id, campaign_id=campaign.id if campaign else None)
        .filter(ContentEntry.category != PARTY_NOTE)
        .all()
    )
    bindings = bind_references(entry, body, entry.references, entries)
    targets = {item.id: item for item in entries}
    if entry.id:
        # Self-heading links in an unsaved draft use that draft's headings.
        targets[entry.id] = {'body': body, 'reference_key': entry.reference_key}
    refs = warden_reference_urls(body, bindings, targets, campaign, entry.module_id)
    return jsonify(
        html=str(render_content(body, refs)),
        references=refs,
        unresolved=[token for token in tokens(body) if token not in refs],
    )


def campaign_audience(campaign: Campaign | None) -> set[int]:
    """Parties that have been shown at least one of this campaign's articles (no stored connection)."""
    if campaign is None:
        return set()
    return {
        party_id
        for (party_id,) in db.session.query(PartyPresentation.party_id)
        .join(ContentEntry)
        .filter(ContentEntry.campaign_id == campaign.id, PartyPresentation.published.is_(True))
        .distinct()
    }


def new_campaign(name: str | None) -> WerkzeugResponse:
    """A campaign is created with its (empty) party, unless Create a party was unchecked (#501): the Warden
    adds an existing party instead. It opens on its home, ready for modules."""
    from app.lib.campaign_parties import create_campaign

    with_party = 'party_field' not in request.form or request.form.get('create_party') == '1'
    # It plays the default game system (#487); the app doesn't offer a choice.
    campaign = create_campaign(current_user.id, text_value(name, 200, True), with_party=with_party)
    db.session.commit()
    return redirect(url_for('campaigns.lobby', campaign_id=campaign.id))


@campaigns.route('/campaigns/', methods=['GET', 'POST'])
def index() -> ResponseReturnValue:
    if request.method == 'POST':
        return new_campaign(request.form.get('name'))
    from app.lib.campaign_wiki import cover_image
    from app.lib.campaign_parties import parties_view
    from app.lib.stars import starred_cards

    # Campaigns or Parties (Discord feedback): a party-first view for groups that play across campaigns, or solo.
    # Each is a section of the top bar; a plain /campaigns/ is Campaigns.
    view = 'parties' if request.args.get('view') == 'parties' else 'campaigns'
    if view == 'parties':
        # A party without a campaign is added to one from its card (it was an island of the Campaigns view).
        return render_template(
            'campaigns/index.html',
            view=view,
            starred=starred_cards(current_user.id),
            assign_campaigns=Campaign.query.filter_by(owner_id=current_user.id).order_by(Campaign.name).all(),
            **parties_view(current_user.id),
        )
    campaigns_list = my_campaigns()
    entries = library_entries().order_by(ContentEntry.title).all()
    by_campaign = {campaign.id: [e for e in entries if e.campaign_id == campaign.id] for campaign in campaigns_list}
    return render_template(
        'campaigns/index.html',
        view=view,
        campaigns=campaigns_list,
        articles=by_campaign,
        parties={c.id: c.parties for c in campaigns_list},
        covers={
            campaign.id: cover_image(campaign, by_campaign[campaign.id]) is not None for campaign in campaigns_list
        },
        # Removed from their campaign (#483): a campaign's Add existing party brings one back.
        starred=starred_cards(current_user.id),
    )


@campaigns.route('/stars', methods=['POST'])
def star() -> ResponseReturnValue:
    """Star or unstar (#476) a party, module, article, map or background: a bookmark on the Campaigns page."""
    from app.lib.stars import toggle_star

    toggle_star(
        request.form.get('kind', ''),
        integer(request.form.get('target_id')),
        (request.form.get('name') or '')[:200],
        request.form.get('starred', '1') == '1',
    )
    target = request.form.get('next', '')
    # Back where the star was pressed; only to a page of this site.
    if not target.startswith('/') or target.startswith('//') or '\\' in target:
        target = url_for('campaigns.index')
    return redirect(target)


@campaigns.route('/campaigns/create', methods=['POST'])
def create_new() -> ResponseReturnValue:
    """The "New campaign" dialog: a name. Notes and articles are written inside a campaign's modules."""
    if request.form.get('kind', 'campaign') != 'campaign':
        abort(400)
    return new_campaign(request.form.get('name'))


# ----- Parties: created in a campaign (several at once for a West Marches game) -----


@campaigns.route('/campaigns/<int:campaign_id>/parties', methods=['POST'])
def new_party(campaign_id: int) -> ResponseReturnValue:
    """Another party in the campaign: same world, modules and backgrounds; its own roster, storage and board."""
    from app.lib.campaign_parties import create_party, party_page

    campaign = owned(Campaign, campaign_id)
    party = create_party(
        campaign, text_value(request.form.get('name'), 64, True), text_value(request.form.get('description', ''), 2000)
    )
    db.session.commit()
    return redirect(party_page(party))


@campaigns.route('/parties/new', methods=['POST'])
def new_party_anywhere() -> ResponseReturnValue:
    """New party from the Campaigns page's Parties view (Discord feedback): in one of your campaigns, or in none."""
    from app.lib.campaign_parties import create_party, party_page

    campaign = owned(Campaign, integer(request.form.get('campaign_id'))) if request.form.get('campaign_id') else None
    party = create_party(
        campaign,
        text_value(request.form.get('name'), 64, True),
        text_value(request.form.get('description', ''), 2000),
        owner_id=current_user.id,
    )
    db.session.commit()
    return redirect(party_page(party))


@campaigns.route('/campaigns/<int:campaign_id>/parties/add', methods=['POST'])
def add_parties(campaign_id: int) -> ResponseReturnValue:
    """Add existing parties (#483): ones without a campaign, or moved from another of the Warden's campaigns.
    A party plays in one campaign at a time; it keeps its characters, storage and what it was shown."""
    campaign = owned(Campaign, campaign_id)
    ids = {integer(value) for value in request.form.getlist('party_id')}
    parties = Party.query.filter(Party.id.in_(ids), Party.owner == current_user.id).all() if ids else []
    if not parties or len(parties) != len(ids):
        abort(400)
    for party in parties:
        party.campaign = campaign
    db.session.commit()
    flash(
        _('Added %(names)s to %(campaign)s.', names=', '.join(party.name for party in parties), campaign=campaign.name),
        'success',
    )
    return redirect(url_for('campaigns.lobby', campaign_id=campaign.id))


@campaigns.route('/party/<int:party_id>/campaign', methods=['POST'])
def assign_party(party_id: int) -> ResponseReturnValue:
    """From the Campaigns page (#483): add a party without a campaign to one of the Warden's campaigns."""
    party = db.get_or_404(Party, party_id)
    if party.owner != current_user.id:
        abort(404)
    campaign = owned(Campaign, integer(request.form.get('campaign_id')))
    party.campaign = campaign
    db.session.commit()
    flash(_('Added %(names)s to %(campaign)s.', names=party.name, campaign=campaign.name), 'success')
    return redirect(url_for('campaigns.lobby', campaign_id=campaign.id))


@campaigns.route('/campaigns/<int:campaign_id>/parties/<int:party_id>/remove', methods=['POST'])
def remove_party(campaign_id: int, party_id: int) -> ResponseReturnValue:
    """Remove a party from the campaign (#483): it has no campaign until it is added to one again.
    It keeps its characters, storage and what it was shown."""
    campaign = owned(Campaign, campaign_id)
    party = db.get_or_404(Party, party_id)
    if party.owner != current_user.id or party.campaign_id != campaign.id:
        abort(404)
    party.campaign = None
    db.session.commit()
    flash(
        _(
            'Removed %(party)s from %(campaign)s. It is listed under Parties without a campaign.',
            party=party.name,
            campaign=campaign.name,
        ),
        'success',
    )
    return redirect(url_for('campaigns.lobby', campaign_id=campaign.id))


@campaigns.route('/campaigns/<int:campaign_id>/', methods=['GET', 'POST'])
def lobby(campaign_id: int) -> ResponseReturnValue:
    """The campaign lobby, for its Warden: its name, parties and modules. POST renames it.

    No wiki here: a module's card opens it in wiki mode, and Read everything as wiki opens all of it."""
    from app.lib.campaign_wiki import campaign_entries, module_cover
    from app.lib.campaign_parties import party_cards
    from app.lib.modules import marketplace, module_counts

    campaign = owned(Campaign, campaign_id)
    if request.method == 'POST':
        check_version(campaign, request.form.get('version'))
        campaign.name = text_value(request.form.get('name'), 200, True)
        if 'image' in request.form:
            # A cover that can't be used says why (#569); the rest of the settings are still saved.
            from werkzeug.exceptions import BadRequest

            try:
                campaign.image = image_value(request.form['image'])
            except BadRequest as problem:
                flash(_('The cover was not changed: %(reason)s', reason=problem.description), 'error')
        campaign.version += 1
        db.session.commit()
        return redirect(url_for('campaigns.lobby', campaign_id=campaign.id))
    counts: dict[int, int] = {}
    # How much each party was shown from this campaign (parties of other campaigns are listed with it).
    for (party_id,) in (
        db.session.query(PartyPresentation.party_id)
        .join(ContentEntry)
        .filter(ContentEntry.campaign_id == campaign.id, PartyPresentation.published.is_(True))
    ):
        counts[party_id] = counts.get(party_id, 0) + 1
    entries = campaign_entries(campaign)
    # Add existing party (#483): the Warden's parties without a campaign first, then those of their other campaigns.
    others: dict[Campaign | None, list[Party]] = {}
    for party in sorted(
        (party for party in my_parties() if party.campaign_id != campaign.id),
        key=lambda party: (
            party.campaign is not None,
            party.campaign.name.casefold() if party.campaign else '',
            party.campaign_id or 0,
            party.name.casefold(),
        ),
    ):
        others.setdefault(party.campaign, []).append(party)
    from app.lib.jobs import board

    jobs = board(campaign)
    contents = campaign_contents(campaign)
    return render_template(
        'campaigns/lobby.html',
        campaign=campaign,
        article_count=len(entries),
        jobs=jobs,
        job_count=sum(len(column) for column in jobs.values()),
        contents=contents,
        contents_modules=sorted(campaign.modules, key=lambda module: (module.title.casefold(), module.id)),
        contents_parties=sorted(campaign.parties, key=lambda party: ((party.name or '').casefold(), party.id)),
        parties=party_cards(campaign.parties),
        other_parties=others,
        # Parties of other campaigns that were shown something from this one (say, after they moved).
        audience=[
            (party, counts[party.id])
            for party in my_parties()
            if party.id in counts and party.campaign_id != campaign.id
        ],
        modules=[(module, module_counts(module)) for module in campaign.modules],
        module_covers={module.id for module in campaign.modules if module_cover(module, list(module.entries))},
        marketplace=marketplace(campaign),
    )


def campaign_contents(campaign: Campaign) -> dict[str, Any]:
    """The lobby's Contents: every module's maps, items, monsters and backgrounds, each with its module, by name
    (then module). The job board is apart (app.lib.jobs.board)."""
    from app.lib.module_items import destinations, item_details, sorted_items
    from app.lib.module_monsters import module_monsters, sorted_monsters

    from .common import maps_showing, preload_maps_showing

    def order(name: str, module: Module) -> tuple[str, str, int]:
        return (name.casefold(), module.title.casefold(), module.id)

    modules = list(campaign.modules)
    items, monsters, backgrounds = [], [], []
    for module in modules:
        items += [(module, name, item, item_details(item, localized=True)) for name, item in sorted_items(module)]
        monsters += [
            (module, name, monster, key)
            for (name, monster), key in zip(sorted_monsters(module), module_monsters(module))
        ]
        backgrounds += [(module, name, background) for name, background in (module.backgrounds or {}).items()]
    by_id = {module.id: module for module in modules}
    entries = (
        library_entries().filter(ContentEntry.module_id.in_(list(by_id)), ContentEntry.pointcrawl.has()).all()
        if by_id
        else []
    )
    preload_maps_showing(entries)
    # As on a module's page: region maps first, then the maps entered from their points.
    maps = sorted(
        ((by_id[entry.module_id], entry) for entry in entries),
        key=lambda pair: (bool(maps_showing(pair[1])), *order(pair[1].title or '', pair[0]), pair[1].id),
    )
    return {
        'maps': maps,
        'items': sorted(items, key=lambda row: order(row[1], row[0])),
        'monsters': sorted(monsters, key=lambda row: order(row[1], row[0])),
        'backgrounds': sorted(backgrounds, key=lambda row: order(row[1], row[0])),
        'send_choices': destinations(campaign) if items else [],
    }


def lobby_url(campaign_id: int, anchor: str = '') -> str:
    return url_for('campaigns.lobby', campaign_id=campaign_id) + anchor


@campaigns.route('/campaigns/<int:campaign_id>/delete', methods=['POST'])
def delete_campaign(campaign_id: int) -> ResponseReturnValue:
    campaign = owned(Campaign, campaign_id)
    check_version(campaign, request.form.get('version'))
    if request.form.get('confirm') != 'delete':
        return render_template('campaigns/delete_campaign.html', campaign=campaign)
    # Delete owned contents through the ORM so maps, geometry, links and party
    # presentations are removed together. Related materials outside this campaign
    # and the connected parties themselves remain independent.
    audiences: set[int] = set()
    title = campaign.name
    for entry in list(campaign.entries):
        audiences.update(presentation.party_id for presentation in entry.presentations)
        db.session.delete(entry)
    # Its parties stay, without a campaign, when Keep its parties is checked (as Remove party does); otherwise they
    # go with it, and their characters are kept and leave them. A form without the box deletes them, as before.
    from app.lib.campaign_parties import delete_party

    keep_parties = request.form.get('keep_parties') == '1'
    for party in list(campaign.parties):
        if keep_parties:
            party.campaign = None  # Its members see what it was shown of this campaign go.
        else:
            audiences.discard(party.id)
            delete_party(party)
    db.session.delete(campaign)
    db.session.commit()
    notify_parties(audiences)
    flash(_('%(title)s was removed from your campaigns.', title=title), 'success')
    return redirect(url_for('campaigns.index'))
