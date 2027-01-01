"""The app's own files are answered before Flask (app/static_first.py)."""

import gzip
import os
import re

import pytest
from flask import render_template_string
from werkzeug.test import Client
from werkzeug.wrappers import Response

from app import static_first
from app.static_first import StaticFirst

GZIP = {'Accept-Encoding': 'gzip, deflate, br'}
TEXT = 'body { color: red }\n' * 100
PICTURE = bytes(range(256)) * 20


@pytest.fixture
def files(tmp_path):
    """A folder of files at /static/, in front of an app that answers everything else with a 418."""
    (tmp_path / 'static' / 'more').mkdir(parents=True)
    (tmp_path / 'static' / 'style.css').write_text(TEXT)
    (tmp_path / 'static' / 'more' / 'map.png').write_bytes(PICTURE)
    (tmp_path / 'secret.txt').write_text('Nobody asks for this')
    first = StaticFirst(Response('The app', 418), {'/static/': str(tmp_path / 'static')}, ['https://our.site'])
    return Client(first), first, tmp_path / 'static'


def test_text_goes_compressed_to_browsers_that_accept_it(files):
    client, first, _ = files
    packed = client.get('/static/style.css', headers=GZIP)
    assert packed.status_code == 200 and packed.content_type == 'text/css; charset=utf-8'
    assert packed.headers['Content-Encoding'] == 'gzip' and packed.headers['Vary'] == 'Accept-Encoding'
    assert int(packed.headers['Content-Length']) == len(packed.data) < len(TEXT)
    assert gzip.decompress(packed.data).decode() == TEXT
    kept = first.kept['/static/style.css']
    assert client.get('/static/style.css', headers=GZIP).data is not None and first.kept['/static/style.css'] is kept
    plain = client.get('/static/style.css')
    assert 'Content-Encoding' not in plain.headers and plain.text == TEXT
    assert plain.headers['Vary'] == 'Accept-Encoding'


def test_a_picture_is_read_from_the_disk_each_time(files):
    client, first, _ = files
    picture = client.get('/static/more/map.png', headers=GZIP)
    assert picture.data == PICTURE and picture.content_type == 'image/png'
    assert int(picture.headers['Content-Length']) == len(PICTURE)
    assert 'Content-Encoding' not in picture.headers and 'Vary' not in picture.headers
    assert first.kept['/static/more/map.png'].packed is None
    assert first.size == static_first.RECORD


def test_only_an_address_with_the_file_s_version_is_kept_for_a_year(files):
    client, first, _ = files
    client.get('/static/style.css')
    version = first.kept['/static/style.css'].version
    assert re.fullmatch(r'[0-9a-f]{10}', version)
    kept = {
        query: client.get('/static/style.css' + query).headers['Cache-Control']
        for query in ('', '?v=0000000000', '?v=' + version)
    }
    assert kept == {'': 'no-cache', '?v=0000000000': 'no-cache', '?v=' + version: static_first.YEAR}


def test_the_site_s_own_modules_are_kept_too_though_browsers_say_where_they_are_asked_from(files):
    client, first, _ = files
    client.get('/static/style.css')
    address = '/static/style.css?v=' + first.kept['/static/style.css'].version
    module = client.get(address, headers={**GZIP, 'Origin': 'https://our.site'})
    assert module.status_code == 200 and module.headers['Cache-Control'] == static_first.YEAR
    assert module.headers['Access-Control-Allow-Origin'] == 'https://our.site'
    assert module.headers['Vary'] == 'Accept-Encoding, Origin'
    for origin in ('https://example.com', 'http://our.site', 'null', ''):  # The app says which other sites may.
        assert client.get(address, headers={'Origin': origin}).status_code == 418
    assert 'Access-Control-Allow-Origin' not in client.get(address).headers


def test_a_browser_that_has_the_file_is_not_sent_it_again(files):
    client, _, _ = files
    etag = client.get('/static/style.css', headers=GZIP).headers['ETag']
    assert etag.startswith('W/"')
    for known in (etag, etag.removeprefix('W/'), f'"another", {etag}'):
        again = client.get('/static/style.css', headers={**GZIP, 'If-None-Match': known})
        assert again.status_code == 304 and again.data == b'' and again.headers['ETag'] == etag
    assert client.get('/static/style.css', headers={'If-None-Match': 'W/"another"'}).status_code == 200


def test_head_says_the_size_without_the_file(files):
    client, _, _ = files
    head = client.head('/static/more/map.png')
    assert head.status_code == 200 and head.data == b''
    assert int(head.headers['Content-Length']) == len(PICTURE)


def test_a_file_that_changes_is_read_again(files):
    client, first, folder = files
    before = client.get('/static/style.css', headers=GZIP)
    (folder / 'style.css').write_text(TEXT + 'p {}')
    after = client.get('/static/style.css', headers={**GZIP, 'If-None-Match': before.headers['ETag']})
    assert after.status_code == 200 and gzip.decompress(after.data).decode() == TEXT + 'p {}'


@pytest.mark.parametrize(
    'address',
    [
        '/',
        '/static',
        '/static/',
        '/static/more',
        '/static/no-such-file.css',
        '/static/../secret.txt',
        '/static/more/../../secret.txt',
        '/static/%2e%2e/secret.txt',
        '/static//etc/passwd',
        '/static/style.css%00.png',
    ],
)
def test_anything_else_goes_on_to_the_app(files, address):
    client, first, _ = files
    assert client.get(address).status_code == 418
    assert first.kept == {}


def test_other_kinds_of_requests_go_on_to_the_app(files):
    client, _, _ = files
    assert client.post('/static/style.css').status_code == 418
    assert client.options('/static/style.css').status_code == 418
    assert client.get('/static/style.css', headers={'Range': 'bytes=0-9'}).status_code == 418


def test_what_is_kept_has_a_limit(files, monkeypatch):
    client, first, folder = files
    monkeypatch.setattr(static_first, 'MAX_KEPT', 5000)
    for number in range(20):
        name = f'{number}.txt'
        (folder / name).write_bytes(os.urandom(1000).hex().encode())  # About 1,000 bytes compressed.
        client.get(f'/static/{name}')
        assert first.size <= 5000 and f'/static/{name}' in first.kept
    assert 1 <= len(first.kept) < 5


# ----- In the app -----


def test_every_static_folder_is_answered_first(app):
    folders = app.wsgi_app.folders
    assert set(folders) == {'/static/', '/kettlewright/static/'}  # And a system's own, when it has files.
    assert folders['/static/'] == app.static_folder
    # The Activity's files are the app's too, but it rewrites their imports.
    assert app.test_client().get('/activity/static/src/js/monsters.js').status_code == 200


def test_a_file_needs_no_session_or_account(app, client, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError('Flask was asked')

    monkeypatch.setattr(app, 'full_dispatch_request', refuse)
    for headers in ({}, {'Origin': app.config['BASE_URL']}):
        response = client.get('/static/src/js/monsters.js', headers=headers)
        assert response.status_code == 200 and response.mimetype == 'text/javascript'
        assert 'Set-Cookie' not in response.headers


def test_a_file_says_what_the_pages_say(client):
    page, file, part = (
        client.get('/login'),
        client.get('/static/images/portraits/beast/beast1.png'),
        client.get('/static/images/portraits/beast/beast1.png', headers={'Range': 'bytes=0-9'}),
    )
    for name in ('X-Content-Type-Options', 'Referrer-Policy', 'X-Frame-Options'):
        assert page.headers[name] == file.headers[name] == part.headers[name]
    assert part.status_code == 206 and part.data == file.data[:10]
    assert client.get('/static/no-such-file.css').status_code == 404
    file.close()
    part.close()


def test_the_stylesheets_are_kept_too(app, client):
    with app.test_request_context():
        links = render_template_string("{{ stylesheet('scss_all') }} {{ stylesheet('board_modals') }}").split()
    assert re.fullmatch(r'/static/dist/css/style\.css\?v=[0-9a-f]{10}', links[0])
    assert re.fullmatch(r'/static/dist/css/board-modals\.css\?v=[0-9a-f]{10}', links[1])
    assert f'<link rel="stylesheet" href="{links[0]}" />' in client.get('/login').get_data(as_text=True)
    for link in links:
        assert client.get(link).headers['Cache-Control'] == static_first.YEAR
