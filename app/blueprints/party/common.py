"""The party blueprint and helpers its route modules share."""

from __future__ import annotations

from flask import (
    Blueprint,
    abort,
    make_response,
)
from flask_login import current_user

from app.models import Party, db
from app.socket_events import party_recipient_ids
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from werkzeug.wrappers import Response as WerkzeugResponse


party = Blueprint('party', __name__)


def board_party(party_id: int, owner: bool = False) -> Party:
    target = db.get_or_404(Party, party_id)
    if current_user.id not in party_recipient_ids(target) or owner and current_user.id != target.owner:
        abort(403)
    return target


def board_json(data: dict[str, Any] | tuple[Any, int, dict[str, str]]) -> WerkzeugResponse:
    response = make_response(data)
    response.headers['Cache-Control'] = 'no-store'
    return response


def is_party_warden(party: Party) -> bool:
    """Only the Warden changes the party itself: its name, description and storage containers."""
    return party is not None and current_user.is_authenticated and party.owner == current_user.id


def watch_view(target: Party) -> dict[str, str]:
    from app.lib import calendar

    key = calendar.watch(target)
    return {'key': key, 'name': calendar.watch_name(key), 'icon': calendar.WATCH_ICONS[key]}
