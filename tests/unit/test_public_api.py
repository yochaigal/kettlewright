"""Public read-only API for the Tools (#137)."""

import json
import random
from pathlib import Path

import pytest

from app.lib.tool_tables import ROLLS, load_tables, roll
from app.models import Character, User, db


@pytest.fixture
def client(app_with_babel):
    return app_with_babel.test_client()


def test_index_lists_every_endpoint(client):
    response = client.get('/api/v1/')
    assert response.status_code == 200 and response.is_json
    endpoints = response.json['endpoints']
    assert set(endpoints['rolls']) == set(ROLLS)
    for url in [
        endpoints['backgrounds'],
        endpoints['random_character'],
        endpoints['monsters'],
        endpoints['tables'],
        *(r['url'] for r in endpoints['rolls'].values()),
    ]:
        assert client.get(url).status_code == 200, url


def test_random_character_for_a_background(client):
    character = client.get('/api/v1/characters/random?background=mountebank').json
    assert character['background'] == 'Mountebank'
    assert isinstance(character['items'], list) and isinstance(character['containers'], list)
    assert any(c['name'] == 'Cart' for c in character['containers'])
    assert character['image_url'].startswith('http')
    assert 3 <= character['strength'] <= 18


def test_random_barebones_character(client):
    packages = client.get('/api/v1/backgrounds').json['barebones_packages']
    assert client.get('/api/v1/characters/random?background=barebones').status_code == 200
    assert client.get(f'/api/v1/characters/random?background=barebones:{packages[0]}').status_code == 200


@pytest.mark.parametrize('background', ['Nope', 'barebones:Nope'])
def test_unknown_background_is_a_json_404(client, background):
    response = client.get(f'/api/v1/characters/random?background={background}')
    assert response.status_code == 404 and response.json['status'] == 404
    assert 'Nope' in response.json['error']


def test_backgrounds_match_the_character_generator(client):
    from app.lib.data import load_backgrounds

    with client.application.test_request_context('/'):
        names = list(load_backgrounds())
    assert [b['name'] for b in client.get('/api/v1/backgrounds').json['backgrounds']] == names


def test_monsters(client):
    monsters = client.get('/api/v1/monsters').json['monsters']
    acolyte = next(m for m in monsters if m['key'] == 'acolyte')
    assert client.get('/api/v1/monsters/acolyte').json == acolyte
    assert acolyte['name'] == 'Acolyte' and acolyte['image_url'].startswith('http')
    assert client.get('/api/v1/monsters/nope').status_code == 404


@pytest.mark.parametrize('table', list(ROLLS))
def test_every_table_rolls(client, table):
    result = client.get(f'/api/v1/roll/{table}').json
    extra = {'map'} if table == 'hex-map' else set()
    assert set(result) == {'title', 'category', 'fields'} | extra and result['fields']


def test_rolls_match_the_tools_tables(app_with_babel):
    with app_with_babel.test_request_context('/'):
        data = load_tables()
    rng = random.Random(4)
    assert roll('relic', rng=rng, data=data)['fields'] in data['Relics']
    assert roll('dungeon-events', rng=rng, data=data)['fields'] in data['Dungeon Events']
    assert roll('reaction', rng=rng, data=data)['fields']['Reaction'] in data['Reaction Roll']
    weather = roll('weather', {'season': 'winter'}, rng=rng, data=data)['fields']
    assert weather['Season'] == 'Winter' and weather['Type'] in data['Weather']['Types']['Winter']


class BrowserDice:
    """The seeded dice of tests/js/hex_generator.test.mjs."""

    def __init__(self, seed):
        self.seed = seed

    def random(self):
        self.seed = (self.seed * 1664525 + 1013904223) % 2**32
        return self.seed / 2**32


def test_hex_maps_are_the_ones_the_tools_page_draws(app_with_babel):
    """The browser's generator and the server's roll the same maps from the same dice (tests/hex_map.json, written by
    tests/js/hex_generator.test.mjs)."""
    maps = json.loads((Path(__file__).parents[1] / 'hex_map.json').read_text())
    with app_with_babel.test_request_context('/'):
        data = load_tables()
        for expected in maps:
            params = {key: str(expected['map'][key]) for key in ('orientation', 'cols', 'rows')}
            rolled = roll('hex-map', params, rng=BrowserDice(expected['seed']), data=data)
            points = rolled['map'].pop('points')
            assert rolled.pop('map') == expected['map']
            assert rolled == expected['roll']
            for point, text in zip(points, rolled['fields']['POIs'], strict=True):
                assert text.startswith(f'{point["number"]} · {point["hex"]} · {point["name"]}. ')
                assert text.endswith(point['description'])


def test_worldbuilding_rolls_are_the_ones_the_tools_page_makes(app_with_babel):
    """As for hex maps, with tests/worldbuilding.json, written by tests/js/content_generators.test.mjs."""
    rolls = json.loads((Path(__file__).parents[1] / 'worldbuilding.json').read_text())
    assert {expected['table'] for expected in rolls} == {'realm', 'dungeon', 'forest', 'faction', 'npc'}
    with app_with_babel.test_request_context('/'):
        data = load_tables()
        for expected in rolls:
            rolled = roll(expected['table'], rng=BrowserDice(expected['seed']), data=data)
            assert rolled == expected['roll'], (expected['table'], expected['seed'])
            assert list(rolled['fields']) == list(expected['roll']['fields'])  # In the order the page shows them.


def test_a_hex_map_of_any_size_puts_its_points_on_land(client):
    for query, size in [('', 120), ('?cols=6&rows=6', 36), ('?cols=40&rows=40&orientation=pointy', 1600)]:
        for _ in range(3):
            drawn = client.get(f'/api/v1/roll/hex-map{query}').json['map']
            assert len(drawn['hexes']) == drawn['cols'] * drawn['rows'] == size
            assert [point['heart'] for point in drawn['points']] == [True] + [False] * (len(drawn['points']) - 1)
            assert all(drawn['hexes'][point['hex']]['terrain'] != 'water' for point in drawn['points'])
            assert all(
                set(point) == {'number', 'hex', 'name', 'kind', 'heart', 'description'} for point in drawn['points']
            )


def test_a_hex_map_of_nothing_but_water_has_its_points_on_islands():
    from app.lib.hex_generator import lay_out
    from app.lib.hexes import default_grid

    reef = {'difficulty': 'Tough', 'landmark': 'Algae Falls', 'terrain': 'water'}
    for seed in range(1, 16):
        cells, _landmarks, places = lay_out(default_grid(), [reef], 3, BrowserDice(seed))
        assert len(set(places)) == 3
        assert {place for place, cell in cells.items() if cell['terrain'] == 'plains'} == set(places)


@pytest.mark.parametrize('query', ['cols=5', 'cols=41', 'rows=lots', 'rows=-8', 'orientation=round'])
def test_a_hex_map_refuses_a_bad_grid(client, query):
    response = client.get(f'/api/v1/roll/hex-map?{query}')
    assert response.status_code == 400 and query.split('=')[1] in response.json['error']


def test_a_translated_hex_map_keeps_its_terrains(client):
    """The terrain's name is translated, but the hexes are painted from its English source."""
    from flask_babel import Babel
    from app import get_locale
    from app.lib.worldbuilding import AGENTS

    Babel(client.application, locale_selector=get_locale)
    rolled = {}
    for lang in ('en', 'es'):
        with client.application.test_request_context(f'/?lang={lang}'):
            data = load_tables()
            rolled[lang] = [roll('hex-map', rng=BrowserDice(seed), data=data) for seed in range(1, 6)]
            # The agents aren't in the tables: their names are translated apart.
            faction = roll('faction', rng=BrowserDice(1), data=data)['fields']['Agent']
            assert (faction in AGENTS) == (lang == 'en')
    assert data['Realm']['Topography']['TerrainKeys']['Bosques'] == 'Forests'
    for english, spanish in zip(rolled['en'], rolled['es'], strict=True):
        terrains = [[cell['terrain'] for cell in result['map']['hexes'].values()] for result in (english, spanish)]
        assert terrains[0] == terrains[1] and spanish['fields'] != english['fields']


def test_bad_parameters_and_unknown_paths_are_json(client):
    response = client.get('/api/v1/roll/weather?season=Monsoon')
    assert response.status_code == 400 and 'Monsoon' in response.json['error']
    for path in ['/api/v1/roll/nope', '/api/v1/nope', '/api/v1/a/b']:
        response = client.get(path)
        assert response.status_code == 404 and response.is_json, path


def test_any_origin_may_call_the_api(client):
    response = client.get('/api/v1/roll/reaction', headers={'Origin': 'https://example.org'})
    assert response.headers['Access-Control-Allow-Origin'] in ('*', 'https://example.org')


def test_lang_translates_without_changing_the_site_language(client):
    from flask_babel import Babel
    from app import get_locale

    Babel(client.application, locale_selector=get_locale)
    english = client.get('/api/v1/tables').json['Reaction Roll']
    response = client.get('/api/v1/tables?lang=ru')
    assert response.json['Reaction Roll'] != english
    assert 'kw_lang' not in response.headers.get('Set-Cookie', '')
    assert client.get('/api/v1/tables').json['Reaction Roll'] == english


def test_older_character_endpoint_still_works(client):
    with client.application.app_context():
        db.session.add(User(id=1, username='owner'))
        db.session.add(
            Character(
                owner=1,
                owner_username='owner',
                name='Ambrose',
                url_name='ambrose',
                background='Mountebank',
                items='[]',
                containers='[]',
            )
        )
        db.session.commit()
    response = client.get('/api/users/owner/characters/ambrose/')
    assert response.status_code == 200 and response.json['name'] == 'Ambrose'
    assert client.get('/api/users/owner/characters/nobody/').status_code == 404
