"""Unique URL names for the signed-in user's characters."""

from __future__ import annotations

import re

from flask_login import current_user
from slugify import slugify

from app.models import Character


def create_unique_url_name(name: str) -> str:
    # Ensure the base name is properly slugified
    url_name = slugify(name)

    # Check if the base name already ends with a number pattern like "-1"
    match = re.search(r'-(\d+)$', url_name)
    if match:
        base_url_name = url_name.rsplit('-', 1)[0]
        counter = int(match.group(1)) + 1
    else:
        base_url_name = url_name
        counter = 1

    # Ensure uniqueness of the url_name
    while Character.query.filter_by(owner=current_user.id, url_name=url_name).first():
        url_name = f"{base_url_name}-{counter}"
        counter += 1

    return url_name
