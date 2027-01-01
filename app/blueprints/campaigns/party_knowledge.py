"""What a party knows: its backgrounds, notes, materials and wiki."""

from __future__ import annotations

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


from app.models import (
    db,
    ContentEntry,
    PartyPresentation,
    PointcrawlMap,
)
from app.lib.campaigns import (
    check_version,
    known_entries,
    map_projection,
    notify_parties,
    party_access,
    text_value,
    content_value,
)
from app.lib.content_types import PARTY_NOTE

from .common import (
    campaigns,
)
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from app.models.party import Party
    from werkzeug.wrappers import Response as WerkzeugResponse

# ----- Character options: the backgrounds a party's characters choose from (set on the party page) -----


@campaigns.route('/party/<int:party_id>/backgrounds', methods=['POST'])
def party_backgrounds(party_id: int) -> ResponseReturnValue:
    """The Warden offers the official backgrounds to this party, or not, for Second Edition and for Barebones
    characters (its campaign's modules' ones always)."""
    from app.lib.campaign_backgrounds import (
        custom_backgrounds,
        has_custom_options,
        party_backgrounds as offered,
        party_barebones_backgrounds,
    )

    party = party_access(party_id, editing=True)
    party.official_backgrounds = request.form.get('official') == '1'
    party.official_barebones = request.form.get('barebones') == '1'
    db.session.commit()
    if request.accept_mimetypes.best == 'application/json':
        # Saved in place from the party page: what its players now choose from.
        none = not custom_backgrounds(party.campaign)
        return jsonify(
            offered=sorted(offered(party)),
            customized=has_custom_options(party),
            fallback=not party.official_backgrounds and none,
            barebones_offered=len(party_barebones_backgrounds(party)),
            barebones_fallback=not party.official_barebones and none,
        )
    return redirect(
        url_for('party.party_view', ownername=party.owner_username, party_url=party.party_url) + '#backgrounds'
    )


def back_to_party(party: Party) -> WerkzeugResponse:
    """Party notes live in the party wiki (#440): back there after a change."""
    return redirect(url_for('campaigns.party_wiki', party_id=party.id))


# ----- Party notes: written in the party wiki, for that party only -----
# Stored as an article of type PARTY_NOTE, unfiled, with one published party
# version holding the same text. Campaigns never lists them (see article()).


def party_note(party: Party, entry_id: int) -> tuple[ContentEntry, PartyPresentation]:
    """A note of this party, kept by its Warden (who owns it) and given to it. Members may edit it."""
    entry = db.get_or_404(ContentEntry, entry_id)
    presentation = PartyPresentation.query.filter_by(entry_id=entry.id, party_id=party.id).first()
    if entry.category != PARTY_NOTE or presentation is None or entry.owner_id != party.owner:
        abort(404)
    return entry, presentation


def may_delete_note(party: Party, entry: ContentEntry) -> bool:
    """The Warden deletes any party note; a player, the notes they wrote (#651)."""
    return current_user.id in (party.owner, entry.created_by)


@campaigns.route('/party/<int:party_id>/notes', methods=['POST'])
def add_party_note(party_id: int) -> ResponseReturnValue:
    """Any member adds a note (#651): what they found or heard, for the whole party. It belongs to the Warden, like a
    pin's note; a player's says who wrote it."""
    party = party_access(party_id)
    title = text_value(request.form.get('title'), 200, True)
    body = content_value(request.form.get('body', ''))
    entry = ContentEntry(
        owner_id=party.owner,
        created_by=None if current_user.id == party.owner else current_user.id,
        category=PARTY_NOTE,
        title=title,
        body=body,
    )
    entry.presentations.append(PartyPresentation(party=party, title=title, body=body))
    db.session.add(entry)
    db.session.commit()
    notify_parties([party.id])
    return back_to_party(party)


@campaigns.route('/party/<int:party_id>/notes/<int:entry_id>/edit', methods=['GET', 'POST'])
def edit_party_note(party_id: int, entry_id: int) -> ResponseReturnValue:
    """Party notes are the party's shared notes: every member can edit them (deleting stays with the Warden)."""
    from flask import g
    from app.lib.material_images import image_references

    party = party_access(party_id)
    entry, presentation = party_note(party, entry_id)
    if request.method == 'POST':
        check_version(entry, request.form.get('version'))
        g.kept_local_images = image_references(entry.body)
        entry.title = presentation.title = text_value(request.form.get('title'), 200, True)
        entry.body = presentation.body = content_value(request.form.get('body', ''))
        if request.form.get('drawing'):  # Sent only when the sketch changed.
            entry.drawing = note_drawing(request.form['drawing'], entry.drawing)
        db.session.commit()
        notify_parties([party.id])
        return back_to_party(party)
    return render_template(
        'campaigns/party_note.html', party=party, entry=entry, can_delete=may_delete_note(party, entry)
    )


def note_drawing(text: str, stored: dict[str, Any] | None) -> dict[str, Any] | None:
    """A party note's sketch from the editor, validated like a map's drawing. None when it is empty. stored: the one it
    had."""
    import json
    from app.lib.map_drawing import validate_drawing

    try:
        drawing = validate_drawing(json.loads(text), stored_files=(stored or {}).get('files'))
    except (ValueError, TypeError):
        abort(400, 'Invalid drawing.')
    return drawing if drawing.get('elements') else None


@campaigns.route('/party/<int:party_id>/materials/<int:entry_id>/version', methods=['GET', 'POST'])
def edit_party_version(party_id: int, entry_id: int) -> ResponseReturnValue:
    """There are no party versions any more: a party reads the original. Its old address opens the article."""
    party_access(party_id, editing=True)
    return redirect(url_for('campaigns.party_entry', party_id=party_id, entry_id=entry_id))


@campaigns.route('/party/<int:party_id>/notes/<int:entry_id>/delete', methods=['POST'])
def delete_party_note(party_id: int, entry_id: int) -> ResponseReturnValue:
    party = party_access(party_id)
    entry, _presentation = party_note(party, entry_id)
    if not may_delete_note(party, entry):
        abort(403)
    db.session.delete(entry)
    db.session.commit()
    notify_parties([party.id])
    flash(_('Party note deleted.'), 'success')
    return back_to_party(party)


@campaigns.route('/party/<int:party_id>/materials/')
def party_materials(party_id: int) -> ResponseReturnValue:
    """The party's old Wiki tab: everything it held is in the party wiki now (#440)."""
    party_access(party_id)
    return redirect(url_for('campaigns.party_wiki', party_id=party_id))


@campaigns.route('/party/<int:party_id>/wiki/')
def party_wiki(party_id: int) -> ResponseReturnValue:
    """Everything the party knows, read as a wiki: party notes, then revealed articles by type.
    The Warden also adds party notes here and sees the campaigns behind it."""
    from app.lib.campaign_wiki import party_context

    party = party_access(party_id)
    return render_template(
        'campaigns/wiki.html',
        graph=None,
        pointcrawl=None,
        editing=False,
        embedded=True,
        nested_maps=[],
        locations=[],
        **party_context(party, owner_view=party.owner == current_user.id, owner_id=current_user.id),
    )


@campaigns.route('/party/<int:party_id>/wiki/access')
def party_wiki_access(party_id: int) -> ResponseReturnValue:
    """Whether the reader still may read the party's wiki, for its open pages (campaign_live.js): much cheaper than
    the page itself."""
    party_access(party_id)
    return '', 204, {'Cache-Control': 'no-store'}


@campaigns.route('/party/<int:party_id>/materials/data')
def party_materials_data(party_id: int) -> ResponseReturnValue:
    party_access(party_id)
    return jsonify(
        entries=[
            entry
            for entry in known_entries(party_id).values()
            if entry['category'] != 'path' or not db.session.get_one(ContentEntry, entry['id']).map_edges
        ]
    )


@campaigns.route('/party/<int:party_id>/materials/<int:entry_id>')
def party_entry(party_id: int, entry_id: int) -> ResponseReturnValue:
    """A revealed article, read as a wiki page built only from what the party was shown."""
    from app.lib.campaign_wiki import party_context

    party = party_access(party_id)
    known = known_entries(party.id)
    shown = known.get(entry_id)
    if shown is not None and shown['map_only']:
        # A map is opened on the party map page (its fog and pins), never as an article.
        return redirect(url_for('campaigns.party_map_view', party_id=party.id, map_id=shown['map_id']))
    context = party_context(party, entry_id, owner_view=party.owner == current_user.id, known=known)
    if context is None:
        abort(404)
    entry = context['entry']
    map_url = (
        url_for('campaigns.party_map_view', party_id=party.id, map_id=entry['map_id']) if entry['map_id'] else None
    )
    # A party note's sketch, below its text (read only here; drawn in the note's editor).
    sketch = db.session.get_one(ContentEntry, entry_id).drawing if entry['category'] == PARTY_NOTE else None
    return render_template('campaigns/wiki.html', graph=None, map_url=map_url, sketch=sketch, **context)


@campaigns.route('/party/<int:party_id>/materials/<int:entry_id>/preview')
def party_entry_preview(party_id: int, entry_id: int) -> ResponseReturnValue:
    party_access(party_id)
    known = known_entries(party_id)
    entry = known.get(entry_id)
    if entry is None:
        abort(404)
    return render_template(
        'campaigns/preview.html',
        entry=entry,
        graph=map_projection(db.get_or_404(PointcrawlMap, entry['map_id']), party_id, known)
        if entry['map_id']
        else None,
        references=entry.get('references', {}),
        article_url=url_for('campaigns.party_entry', party_id=party_id, entry_id=entry_id),
    )
