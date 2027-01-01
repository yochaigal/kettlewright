"""The Warden's articles beside the whiteboard: list, search, read and reveal them without leaving the board."""

from __future__ import annotations

from flask import abort, request
from flask.typing import ResponseReturnValue
from flask_login import login_required
from app.lib.token_form import TokenForm

from app.lib import board_articles
from app.models import ContentEntry, Party, PartyPresentation, db

from .common import board_json, board_party, party


def _entry(target: Party, entry_id: int) -> ContentEntry:
    """An article of the party's campaign; 404 for anything else (another campaign's, a party note)."""
    entry = db.get_or_404(ContentEntry, entry_id)
    if target.campaign_id is None or entry.campaign_id != target.campaign_id or entry.owner_id != target.owner:
        abort(404)
    return entry


@party.get('/party/<int:party_id>/shared-map/articles')
@login_required
def shared_map_articles(party_id: int) -> ResponseReturnValue:
    """Everything in the campaign, by module; or, with ?q=, what says it."""
    target = board_party(party_id, owner=True)
    query = request.args.get('q', '').strip()[:100]
    if query:
        return board_json({'results': board_articles.search(target, query)})
    return board_json({'sections': board_articles.contents(target)})


@party.get('/party/<int:party_id>/shared-map/articles/<int:entry_id>')
@login_required
def shared_map_article(party_id: int, entry_id: int) -> ResponseReturnValue:
    target = board_party(party_id, owner=True)
    return board_json(board_articles.article(target, _entry(target, entry_id)))


@party.post('/party/<int:party_id>/shared-map/articles/<int:entry_id>/reveal')
@login_required
def shared_map_article_reveal(party_id: int, entry_id: int) -> ResponseReturnValue:
    """Show an article to the party, as Reveal on its page does, or hide it again ({'revealed': false})."""
    from app.lib.campaigns import notify_parties, reveal_entry, reveal_with_map

    target = board_party(party_id, owner=True)
    if not TokenForm().validate_on_submit():
        abort(400)
    entry = _entry(target, entry_id)
    revealed = (request.get_json(silent=True) or {}).get('revealed')
    if not isinstance(revealed, bool):
        abort(400)
    if revealed:
        reveal_entry(entry, target)
        reveal_with_map(entry, target)
    else:
        for row in PartyPresentation.query.filter_by(entry_id=entry.id, party_id=target.id):
            db.session.delete(row)
    db.session.commit()
    notify_parties([target.id])
    return board_json({'id': entry.id, 'revealed': revealed})
