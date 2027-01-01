from __future__ import annotations

from flask import current_app
from sqlalchemy import bindparam, select
from app.models import db, User, Character, Party
import json
from typing import Any


# Party utils
def load_party_members(party: Party) -> list[int]:
    return json.loads(party.members) if party.members else []


def save_party_members(party: Party, party_members: list[int]) -> None:
    party.members = json.dumps(party_members)


def load_party_subowners(party: Party) -> list[int | None]:
    return json.loads(party.subowners) if party.subowners else []


def save_party_subowners(party: Party, party_subowners: list[int | None]) -> None:
    party.subowners = json.dumps(party_subowners)


def get_user_characters_in_party(party_members: list[Any], user_id: int | None) -> list[Any]:
    owned = db.session.query(Character.id).filter(Character.id.in_(party_members), Character.owner == user_id)
    return [character_id for (character_id,) in owned]


# Add character to party (assuming party_id in charater is already set)
def add_character_to_party(character: Character) -> None:
    if character == None or character.party_id == None:
        return
    party = Party.query.filter_by(id=character.party_id).first()
    if party == None:
        current_app.logger.warning(
            'Character %s is in party %s, which does not exist', character.id, character.party_id
        )
        return
    party_members = load_party_members(party)
    if character.id not in party_members:
        party_members.append(character.id)
        save_party_members(party, party_members)
    # Add user to subowners
    party_subowners = load_party_subowners(party)
    if character.owner not in party_subowners:
        party_subowners.append(character.owner)
        save_party_subowners(party, party_subowners)


# Remove character from current party
def remove_character_from_party(character: Character) -> None:
    if character.party_id == None:
        return
    party = Party.query.filter_by(id=character.party_id).first()
    if party == None:
        current_app.logger.warning(
            'Character %s is in party %s, which does not exist', character.id, character.party_id
        )
        return
    party_members = load_party_members(party)
    party_subowners = load_party_subowners(party)
    if character.id in party_members:
        party_members.remove(character.id)
        save_party_members(party, party_members)
    # Check if the user has other characters in the party before removing from subowners
    user_characters = get_user_characters_in_party(party_members, character.owner)
    if not user_characters and character.owner in party_subowners:
        party_subowners.remove(character.owner)
        save_party_subowners(party, party_subowners)
    character.party_id = None
    character.party_code = ""


# Questions of every page of a party, written once: writing one took longer than answering it.
PARTY = (
    select(Party)
    .join(User, User.id == Party.owner)
    .where(User.username == bindparam('ownername'), Party.party_url == bindparam('party_url'))
    .limit(1)
)


def get_party_by_owner(ownername: str, party_url: str) -> Party | None:
    return db.session.scalar(PARTY, {'ownername': ownername, 'party_url': party_url})


def get_party_by_id(party_id: str) -> Party | None:
    party = Party.query.filter_by(id=party_id).first()
    return party


MEMBERS = select(Character).where(
    Character.id.in_(bindparam('members', expanding=True)), Character.party_id == bindparam('party_id')
)


def party_characters(target_party: Party) -> list[Character]:
    members = json.loads(target_party.members) if target_party.members and target_party.members.strip() else []
    found = db.session.scalars(MEMBERS, {'members': members, 'party_id': target_party.id})
    by_id = {character.id: character for character in found}
    return [by_id[member_id] for member_id in members if member_id in by_id]


ROLL_RESULT_LIMIT = 500  # PartyRoll.result column size


def fit_roll(result: str) -> str:
    return result if len(result) <= ROLL_RESULT_LIMIT else result[: ROLL_RESULT_LIMIT - 1] + '…'
