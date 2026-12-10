"""Character sheet edits belong to its owner and its current party's Warden."""

from __future__ import annotations

from flask_login import current_user

from app.lib.character_rolls import character_party
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.models.character import Character


def can_edit_character(character: Character) -> bool:
    if not current_user.is_authenticated:
        return False
    if character.owner == current_user.id:
        return True
    party = character_party(character)
    return party is not None and party.owner == current_user.id
