"""Spending and collecting gold (#638), so the party's roll history says who paid what, and what for.

Spend: a character pays from their own gold (sheet). Collect: the Warden takes the same amount from each of the
members they pick (party page). Both go to the roll history; a payment that someone can't afford changes nothing.
"""

from __future__ import annotations

from flask_babel import _
from kettlewright import system

from app.lib.party_utils import fit_roll
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.models import Character

REASON_LIMIT = 100  # What it was for: short, so the history line stays one line.
AMOUNT_LIMIT = 9999  # The sheet's own limit for gold.


class GoldError(ValueError):
    """Why a payment wasn't made, in the user's words."""


def amount_text(amount: int) -> str:
    """'2 Gold': the number and the game system's currency (kettlewright)."""
    return f'{amount} {_(system().currency)}'


def parse_amount(value: str | None) -> int:
    try:
        amount = int(value or '')
    except ValueError:
        raise GoldError(_('Enter an amount of at least 1.')) from None
    if not 1 <= amount <= AMOUNT_LIMIT:
        raise GoldError(_('Enter an amount between 1 and %(maximum)s.', maximum=AMOUNT_LIMIT))
    return amount


def parse_reason(value: str | None) -> str:
    return ' '.join((value or '').split())[:REASON_LIMIT]


def spend(character: Character, amount: int, reason: str) -> str:
    """Take amount from the character's gold; returns the history line. Raises GoldError if they lack it."""
    gold = character.gold or 0
    if amount > gold:
        raise GoldError(_('%(name)s has only %(amount)s.', name=character.name, amount=amount_text(gold)))
    character.gold = gold - amount
    if reason:
        return fit_roll(_('Spent %(amount)s on %(reason)s', amount=amount_text(amount), reason=reason))
    return fit_roll(_('Spent %(amount)s', amount=amount_text(amount)))


def collect(characters: list[Character], amount: int, reason: str) -> str:
    """Take amount from each character's gold, all or none; returns the history line.

    Raises GoldError naming everyone who can't pay, so the Warden can change the amount or leave them out."""
    if not characters:
        raise GoldError(_('Choose at least one character.'))
    short = [character.name for character in characters if (character.gold or 0) < amount]
    if short:
        raise GoldError(
            _('Not enough to pay %(amount)s: %(names)s.', amount=amount_text(amount), names=', '.join(short))
        )
    for character in characters:
        character.gold = (character.gold or 0) - amount
    names = ', '.join(character.name for character in characters)
    values = {'amount': amount_text(amount), 'names': names, 'reason': reason}
    if len(characters) == 1:
        text = (
            _('Collected %(amount)s from %(names)s for %(reason)s', **values)
            if reason
            else _('Collected %(amount)s from %(names)s', **values)
        )
    else:
        values['total'] = amount_text(amount * len(characters))
        text = (
            _('Collected %(amount)s each from %(names)s (%(total)s) for %(reason)s', **values)
            if reason
            else _('Collected %(amount)s each from %(names)s (%(total)s)', **values)
        )
    return fit_roll(text)
