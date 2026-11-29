from kettlewright import system
from flask import abort, jsonify, request
from flask_babel import _
from flask_wtf import FlaskForm

from app.models import db


def out_of_bounds(lowest, highest):
    if lowest == 0:
        return _('Enter a value between 0 and %(maximum)s.', maximum=highest)
    return _('Enter a value between %(minimum)s and %(maximum)s.', minimum=lowest, maximum=highest)


def save_current_stat(character):
    """Save one current stat after the caller has checked edit permission.

    character is a Character or Companion: its game system (kettlewright, #487) says which stats there are, and
    get_stat/set_stat keep each in its column or, for a stat without one, in its system_stats."""
    if not FlaskForm().validate_on_submit():
        abort(400)
    field = request.form.get('stat')
    if field not in system().stat_keys:
        abort(400)
    try:
        value = int(request.form['value'])
    except (KeyError, TypeError, ValueError):
        abort(400)
    # Within the stat's bounds (kettlewright): its maximum on the sheet, or -3..+3 for a Mörk Borg ability.
    lowest, highest = system().stat_bounds(field, character.get_stat(field + '_max', 0) or 0)
    if not lowest <= value <= highest:
        return jsonify(error=out_of_bounds(lowest, highest)), 400
    character.set_stat(field, value)
    character.apply_thresholds()  # A stat that reaches a condition (Mörk Borg's Broken at 0 HP) switches it on.
    db.session.commit()
    return '', 204


def save_character_stat(character):
    """Sheet controls; the caller checks owner/Warden edit permission."""
    rules = system()
    field = request.form.get('stat')
    if field in rules.stat_keys:
        return save_current_stat(character)
    if not FlaskForm().validate_on_submit():
        abort(400)
    maxima = tuple(stat.key + '_max' for stat in rules.stats if stat.has_max)
    conditions = rules.condition_keys
    if field not in (*maxima, *conditions, 'gold'):
        abort(400)
    try:
        value = int(request.form['value'])
    except (KeyError, TypeError, ValueError):
        abort(400)
    lowest = rules.stat(field.removesuffix('_max')).minimum if field in maxima else 0
    maximum = 1 if field in conditions else 9999 if field == 'gold' else rules.stat(field.removesuffix('_max')).maximum
    if not lowest <= value <= maximum:
        return jsonify(error=out_of_bounds(lowest, maximum)), 400
    character.set_stat(field, bool(value) if field in conditions else value)
    if field in maxima:
        current = field.removesuffix('_max')
        character.set_stat(current, min(character.get_stat(current, 0) or 0, value))  # The current stays within it.
        character.apply_thresholds()
    db.session.commit()
    return '', 204
