"""A form with nothing but the CSRF token, which is what most of the app's forms are.

FlaskForm() is one too, but builds a whole WTForms form, and a widget for each time a page writes the token. This is
the part of it that the templates (hidden_tag, csrf_token) and the routes (validate_on_submit) use."""

from __future__ import annotations

from collections.abc import Iterator
from functools import cache
from typing import TYPE_CHECKING, Any

from flask import current_app, g, request
from flask_wtf.csrf import generate_csrf
from markupsafe import Markup, escape

if TYPE_CHECKING:
    from flask_wtf import FlaskForm


class TokenInput:
    """{{ form.csrf_token }}, or {{ form.csrf_token(id='…') }} where a page has several."""

    def __call__(self, id: str = 'csrf_token') -> Markup:
        return Markup(f'<input id="{escape(id)}" name="csrf_token" type="hidden" value="{self.current_token}">')

    __html__ = __str__ = __call__

    @property
    def current_token(self) -> str:
        return generate_csrf()


class TokenForm:
    errors: dict[str, list[str]] = {}

    def __init__(self, blank: str = '') -> None:
        self.blank = blank  # Other hidden inputs, for a script to fill in (blank_inputs).
        if current_app.config['WTF_CSRF_ENABLED']:
            self.csrf_token = TokenInput()

    def __iter__(self) -> Iterator[Any]:
        return iter(())  # The fields, for a template that looks for their errors.

    def hidden_tag(self) -> Markup:
        return Markup(self.blank) + getattr(self, 'csrf_token', '')

    def validate_on_submit(self) -> bool:
        """Whether something was sent, from a page of the site: CSRFProtect has checked its token (app/extensions.py)."""
        return request.method in ('POST', 'PUT', 'PATCH', 'DELETE') and (
            'csrf_valid' in g or not current_app.config['WTF_CSRF_ENABLED']
        )


@cache
def blank_inputs(form: type[FlaskForm]) -> str:
    """The hidden inputs of a form that nobody has filled in, which are the same for everybody."""
    from wtforms.widgets import HiddenInput

    fields = form(formdata=None, meta={'csrf': False})
    return ''.join(f'{field()}\n' for field in fields if isinstance(field.widget, HiddenInput))
