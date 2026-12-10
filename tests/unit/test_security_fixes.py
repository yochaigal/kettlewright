"""Security fixes: a character can't be deleted or rested from a link or another site's form, the old save route
checks the CSRF token, and an item's name can't put HTML on the public print page."""
import json
import re
from contextlib import contextmanager

import pytest

from app.models import Character, User, db
from tests.helpers import login

HOSTILE = '<img src=x onerror=alert(1)>'


@pytest.fixture
def hero(app_with_babel):
    app = app_with_babel
    with app.app_context():
        db.session.add(User(id=1, username='owner', email='owner@example.com'))
        db.session.add(Character(
            id=1, owner=1, owner_username='owner', name='Hero', url_name='hero', background='Test',
            strength=10, strength_max=10, dexterity=10, dexterity_max=10, willpower=10, willpower_max=10,
            hp=1, hp_max=5, gold=0,
            items=json.dumps([{'id': 'a1', 'name': 'Rope ' + HOSTILE, 'tags': ['bulky', HOSTILE], 'location': 0}]),
            containers='[{"id": 0, "name": "Main", "slots": 10}]'))
        db.session.commit()
    return app, login(app.test_client(), 1)


@contextmanager
def csrf_on(app):
    app.config['WTF_CSRF_ENABLED'] = True
    try:
        yield
    finally:
        app.config['WTF_CSRF_ENABLED'] = False


def token_of(client):
    """The CSRF token the character page gives its buttons (hx-vals)."""
    html = client.get('/users/owner/characters/hero/').get_data(as_text=True)
    return re.search(r'"csrf_token": "([^"]+)"', html).group(1)


def character(app):
    with app.app_context():
        return db.session.get(Character, 1)


def test_a_link_cannot_delete_a_character(hero):
    app, client = hero
    assert client.get('/delete-character/1/').status_code == 405
    with csrf_on(app):
        assert client.post('/delete-character/1/').status_code == 400   # Another site's form has no token.
        assert character(app) is not None
        assert client.post('/delete-character/1/', data={'csrf_token': token_of(client)}).status_code == 200
    assert character(app) is None


def test_the_delete_buttons_post_with_the_token(hero):
    app, client = hero
    for path in ('/users/owner/characters/', '/users/owner/characters/hero/'):
        html = client.get(path).get_data(as_text=True)
        button = html[html.index('/delete-character/1/') - 40:html.index('/delete-character/1/') + 120]
        assert 'hx-post="/delete-character/1/"' in button and 'csrf_token' in button and 'hx-get' not in button


def test_rest_changes_the_sheet_only_on_a_post_with_the_token(hero):
    app, client = hero
    assert client.get('/charedit/rest/owner/hero').status_code == 405
    with csrf_on(app):
        assert client.post('/charedit/rest/owner/hero').status_code == 400
        assert character(app).hp == 1
        assert client.post('/charedit/rest/owner/hero', data={'csrf_token': token_of(client)}).status_code == 200
    assert character(app).hp == 5
    html = client.get('/users/owner/characters/hero/').get_data(as_text=True)
    assert 'hx-post="/charedit/rest/owner/hero"' in html and 'hx-get="/charedit/rest/' not in html


@pytest.mark.parametrize('action', ['save', 'cancel'])
def test_the_old_save_and_cancel_routes_check_the_token(hero, action):
    app, client = hero
    with csrf_on(app):
        forged = client.post(f'/charedit/owner/hero/{action}', data={'name': 'Renamed', 'old_items': '[]',
                                                                      'old_gold': '99', 'old_containers': '[]'})
        assert forged.status_code == 400
    assert character(app).name == 'Hero' and character(app).gold == 0


def test_an_item_name_cannot_put_html_on_the_public_print_page(hero):
    app, _ = hero
    html = app.test_client().get('/users/owner/characters/hero/print/').get_data(as_text=True)  # No login.
    assert 'Rope' in html and '<i>bulky</i>' in html
    assert '<img' not in html.split('character-print-inventories', 1)[1]
