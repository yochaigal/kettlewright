"""Explicit rollout audiences; these checks never replace resource permissions."""

from __future__ import annotations

import os
import re

from flask import abort, current_app
from flask_login import current_user
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from flask import Flask


def init_feature_access(app: Flask) -> None:
    app.config['LOCAL_FEATURE_ACCESS'] = os.environ.get('LOCAL_FEATURE_ACCESS', '').lower() in {'1', 'true'}
    for key in ('FEATURE_TEST_USER_IDS', 'FEATURE_TEST_PARTY_IDS'):
        values = re.split(r'[,\s]+', ('' if app.config['LOCAL_FEATURE_ACCESS'] else os.environ.get(key, '')).strip())
        if any(value and (not re.fullmatch(r'[0-9]+', value) or int(value) < 1) for value in values):
            raise ValueError(f'{key} must contain positive integer IDs separated by commas or whitespace.')
        app.config[key] = frozenset(int(value) for value in values if value)
    app.jinja_env.globals.update(
        user_features_enabled=user_features_enabled,
        party_features_enabled=party_features_enabled,
    )


def user_features_enabled() -> bool:
    return current_user.is_authenticated and (
        current_app.config.get('LOCAL_FEATURE_ACCESS', False)
        or current_user.id in current_app.config.get('FEATURE_TEST_USER_IDS', ())
    )


def party_features_enabled(party_id: int) -> bool:
    return current_app.config.get('LOCAL_FEATURE_ACCESS', False) or party_id in current_app.config.get(
        'FEATURE_TEST_PARTY_IDS', ()
    )


def require_party_features(party_id: int) -> None:
    if not party_features_enabled(party_id):
        abort(404)
