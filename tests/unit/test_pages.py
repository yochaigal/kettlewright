"""What every page shares: its own title, the error pages (app/errors.py) and what an empty one says."""

import json
import re

import pytest
from flask import abort

from app import db
from app.models import Character, User
from tests.helpers import login

BROWSER = {'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8'}


@pytest.fixture
def player(app_with_babel):
    with app_with_babel.app_context():
        db.session.add(User(id=1, username='ann', email='ann@example.com', password='x', confirmed=True))
        db.session.add(
            Character(owner=1, owner_username='ann', name='Ada & Vell', url_name='ada', background='Custom', items='[]')
        )
        db.session.commit()
    return app_with_babel


def title(response):
    html = response.get_data(as_text=True)
    return html[html.index('<title>') + 7 : html.index('</title>')]


def test_a_missing_page_keeps_the_top_bar_and_offers_a_way_on(player):
    client = player.test_client()
    page = client.get('/nowhere', headers=BROWSER)
    html = page.get_data(as_text=True)
    assert page.status_code == 404
    assert title(page) == 'Page not found · Kettlewright'
    assert 'id="navbar"' in html
    assert 'href="/login"' in html[html.index('error-page') :]
    login(client, 1)
    html = client.get('/nowhere', headers=BROWSER).get_data(as_text=True)
    assert 'href="/users/ann/characters/"' in html[html.index('error-page') :]


def test_an_error_page_loads_its_modules_once(player):
    """Its import map names each module's version, as on any other page: without it, a module runs twice."""
    html = player.test_client().get('/nowhere', headers=BROWSER).get_data(as_text=True)
    assert '/static/src/js/alpine/index.js?v=' in html[html.index('type="importmap"') : html.index('modulepreload')]


@pytest.mark.parametrize('headers', [{}, {'Accept': '*/*'}, {**BROWSER, 'HX-Request': 'true'}])
def test_scripts_keep_the_plain_answer(player, headers):
    page = player.test_client().get('/nowhere', headers=headers)
    assert page.status_code == 404
    assert 'id="navbar"' not in page.get_data(as_text=True)


def test_the_api_keeps_its_own_errors(player):
    page = player.test_client().get('/api/v1/nowhere', headers=BROWSER)
    assert page.status_code == 404
    assert page.is_json


def test_a_refusal_shows_its_reason_and_a_crash_shows_nothing_of_it(fresh_app):
    def refuse():
        abort(403, 'Only on <Tuesdays>.')

    def crash():
        raise RuntimeError('secret detail')

    fresh_app.add_url_rule('/refuse', view_func=refuse)
    fresh_app.add_url_rule('/crash', view_func=crash)
    fresh_app.config['PROPAGATE_EXCEPTIONS'] = False
    client = fresh_app.test_client()
    page = client.get('/refuse', headers=BROWSER)
    assert page.status_code == 403
    assert 'Only on &lt;Tuesdays&gt;.' in page.get_data(as_text=True)
    page = client.get('/crash', headers=BROWSER)
    assert page.status_code == 500
    assert title(page) == 'Something went wrong · Kettlewright'
    assert 'secret detail' not in page.get_data(as_text=True)


def test_pages_name_themselves_in_the_title(player):
    client = player.test_client()
    assert title(client.get('/')) == 'Kettlewright'
    assert title(client.get('/users/ann/characters/ada/')) == 'Ada &amp; Vell · Kettlewright'
    login(client, 1)
    assert title(client.get('/campaigns/?view=parties')) == 'Parties · Kettlewright'
    assert title(client.get('/campaigns/?view=campaigns')) == 'Campaigns · Kettlewright'


def test_a_player_without_parties_is_told_how_to_join_one(player):
    client = player.test_client()
    login(client, 1)
    html = client.get('/campaigns/?view=parties').get_data(as_text=True)
    html = html[html.index('parties-empty') :]
    assert 'Have a join code from your Warden?' in html
    assert 'href="/new_character/"' in html
    assert 'href="/users/ann/characters/"' in html


def test_every_page_has_one_main_landmark(player):
    client = player.test_client()
    login(client, 1)
    paths = ['/', '/login', '/account', '/account/discord', '/users/ann/characters/ada/', '/campaigns/?view=parties']
    for path in paths:
        page = client.get(path, follow_redirects=True)
        assert (path, page.status_code) == (path, 200)
        assert (path, page.get_data(as_text=True).count('<main')) == (path, 1)


@pytest.mark.parametrize('path', ['/new_character/', '/new_character/barebones/'])
def test_dice_and_fields_say_what_they_are_when_creating_a_character(player, path):
    client = player.test_client()
    login(client, 1)
    html = client.get(path).get_data(as_text=True)
    dice = re.findall(r'<button class="roll button dice-button"[^>]*>', html)
    assert len(dice) >= 7
    names = [re.search(r'aria-label="([^"]+)"', button) for button in dice]
    assert all(names)
    assert 'Roll: Strength' in [name[1] for name in names]
    for tag in re.findall(
        r'<(?:input|select)[^>]* name="(?:strength(?:_max)?|hp(?:_max)?|age|swap_attribute_1)"[^>]*>', html
    ):
        assert 'aria-label="' in tag, tag


def test_the_app_icons_of_the_manifest_exist(client):
    manifest = json.loads(client.get('/static/icons/site.webmanifest').data)
    assert {icon['purpose'] for icon in manifest['icons']} == {'any', 'maskable'}
    for icon in manifest['icons']:
        assert client.get('/static/icons/' + icon['src']).status_code == 200


@pytest.mark.parametrize(
    ('path', 'fields', 'other'),
    [
        ('/login', ['email', 'password'], '/signup'),
        ('/signup', ['email', 'user_name', 'password', 'password2'], '/login'),
        ('/reset', ['email'], None),
    ],
)
def test_sign_in_forms_name_their_fields_and_link_to_each_other(app_with_babel, path, fields, other):
    html = app_with_babel.test_client().get(path).get_data(as_text=True)
    form = html[html.index('auth-card') :]
    for field in fields:
        assert f'<label class="auth-label" for="{field}">' in form
    if other:
        assert f'href="{other}"' in form[: form.index('</form>')]
