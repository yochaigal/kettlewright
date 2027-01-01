"""The pictures of maps, whiteboards and party notes' drawings are files, and a drawing says where each is (drawing_files.py)."""

import base64
import hashlib
import importlib.util
import io
import json
import os
import re
import time
import zipfile
from copy import deepcopy
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from PIL import Image
from sqlalchemy import create_engine, text

from app.lib import drawing_files, map_drawing
from app.lib.drawing_files import DAY, remove_unused
from app.models import ContentEntry, Party, PartyMap, PointcrawlMap, User, db
from test_campaign_import import archive, upload
from test_campaigns import create_entry, create_map, login, module_url, setup

BOARD = '/party/1/shared-map/scene'
NOT_ONE = '/drawing-images/' + '0' * 64 + '.png'


def picture(color='red', format='PNG'):
    image = io.BytesIO()
    Image.new('RGB', (2, 2), color).save(image, format=format)
    return image.getvalue()


def address(content):
    return f'/drawing-images/{hashlib.sha256(content).hexdigest()}.png'


def whole(content):
    return 'data:image/png;base64,' + base64.b64encode(content).decode()


def drawing(url):
    """A drawing with one picture, whose file says it is at this address, or has it written in."""
    return {
        'elements': [{'id': 'photo', 'type': 'image', 'fileId': 'file', 'x': 0, 'y': 0}],
        'files': {'file': {'id': 'file', 'mimeType': 'image/png', 'dataURL': url}},
    }


@pytest.fixture
def pictures(app, tmp_path):
    folder = tmp_path / 'pictures'
    app.config['DRAWING_IMAGE_FOLDER'] = str(folder)
    return folder


def kept(folder):
    return sorted(path.name for path in folder.iterdir()) if folder.exists() else []


def draw(client, map_id, url):
    graph = client.get(f'/maps/{map_id}/data').json
    graph['drawing'] = drawing(url)
    return client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)})


def test_a_picture_is_kept_once_whatever_shows_it(setup, pictures):
    app, client = setup
    red = picture()
    for title in ('One', 'Other'):
        saved = draw(client, create_map(client, title=title)[0], whole(red))
        assert saved.json['drawing']['files']['file'] == {
            'id': 'file',
            'created': 0,
            'mimeType': 'image/png',
            'dataURL': address(red),
            'size': len(red),
        }
    assert client.post(BOARD, json={'version': 0, 'drawing': drawing(whole(red))}).status_code == 200
    client.post('/party/1/notes', data={'title': 'Sketch', 'body': ''})
    with app.app_context():
        [note] = ContentEntry.query.filter_by(title='Sketch').all()
        editor, version = f'/party/1/notes/{note.id}/edit', note.version
    note = {'title': 'Sketch', 'body': '', 'version': version, 'drawing': json.dumps(drawing(whole(red)))}
    assert client.post(editor, data=note).status_code == 302
    assert [address(red)] == ['/drawing-images/' + name for name in kept(pictures)]
    with app.app_context():
        rows = [row.drawing for model in (PointcrawlMap, PartyMap, ContentEntry) for row in model.query.all()]
        shown = [row['files']['file']['dataURL'] for row in rows if row and row['files']]
        assert shown == [address(red)] * 4


def test_a_picture_can_be_named_by_its_address(setup, pictures):
    _, client = setup
    red = picture()
    draw(client, create_map(client, title='One')[0], whole(red))
    other = create_map(client, title='Other')[0]
    assert draw(client, other, address(red)).json['drawing']['files']['file']['size'] == len(red)
    for url, reason in (
        (NOT_ONE, 'Missing drawing image.'),
        ('/drawing-images/../portraits/' + address(red)[16:], 'Use PNG, JPEG, WebP or GIF images.'),
        ('https://example.com' + address(red), 'Use PNG, JPEG, WebP or GIF images.'),
        (None, 'Use PNG, JPEG, WebP or GIF images.'),
    ):
        refused = draw(client, other, url)
        assert refused.status_code == 400 and reason in refused.get_data(as_text=True), url


def test_a_picture_has_to_be_what_it_says_it_is(setup, pictures):
    _, client = setup
    map_id, red = create_map(client)[0], picture()
    for kind in ('image/jpeg', 'image/svg+xml', None, ['image/png']):
        graph = client.get(f'/maps/{map_id}/data').json
        graph['drawing'] = drawing(whole(red).replace('image/png', str(kind)))
        graph['drawing']['files']['file']['mimeType'] = kind
        assert client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)}).status_code == 400, kind
    assert kept(pictures) == []


def test_a_drawing_whose_picture_was_lost_can_still_be_saved(setup, pictures):
    app, client = setup
    map_id = create_map(client)[0]
    draw(client, map_id, whole(picture()))
    (pictures / kept(pictures)[0]).unlink()
    graph = client.get(f'/maps/{map_id}/data').json
    graph['drawing']['elements'].append({'id': 'box', 'type': 'rectangle', 'x': 0, 'y': 0, 'width': 9, 'height': 9})
    assert client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)}).status_code == 200
    # An archive leaves it out, with what showed it: nobody could add that map.
    with zipfile.ZipFile(io.BytesIO(client.get(module_url(app, 1, 'export')).data)) as exported:
        [map_file] = [exported.read(name).decode() for name in exported.namelist() if name.startswith('maps/')]
    assert '"box"' in map_file and '"photo"' not in map_file and 'drawing-images' not in map_file


def test_a_kept_picture_counts_towards_a_drawing_s_size(setup, pictures, monkeypatch):
    _, client = setup
    map_id, red = create_map(client)[0], picture()
    draw(client, map_id, whole(red))
    size = len(json.dumps(client.get(f'/maps/{map_id}/data').json['drawing'])) + len(red) * 4 // 3
    for limit, answer in ((size, 200), (size - 1, 400)):
        monkeypatch.setattr(map_drawing, 'MAX_DRAWING_BYTES', limit)
        graph = client.get(f'/maps/{map_id}/data').json
        assert client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)}).status_code == answer


def test_the_board_says_where_the_pictures_it_was_sent_are(setup, pictures):
    _, client = setup
    red = picture()
    sent = client.post(BOARD, json={'version': 0, 'drawing': drawing(whole(red))}).json
    assert sent['version'] == 1 and sent['files']['file']['dataURL'] == address(red)
    assert client.get(BOARD).json['drawing']['files'] == sent['files']
    moved = deepcopy(drawing(address(red)))
    moved['elements'][0]['x'] = 90
    assert client.post(BOARD, json={'version': 1, 'drawing': moved}).json == {'version': 2}


def test_an_archive_has_the_pictures_themselves(setup, pictures):
    app, client = setup
    red = picture()
    draw(client, create_map(client)[0], whole(red))
    exported = client.get(module_url(app, 1, 'export')).data
    with zipfile.ZipFile(io.BytesIO(exported)) as files:
        [map_file] = [files.read(name).decode() for name in files.namelist() if name.startswith('maps/')]
    assert whole(red) in map_file and 'drawing-images' not in map_file and '"size"' not in map_file
    (pictures / kept(pictures)[0]).unlink()  # Another server hasn't got it.
    page = upload(client, exported).get_data(as_text=True)
    token = re.search(r'name="preview_id" value="([a-f0-9]+)"', page)[1]
    data = {'preview_id': token, 'target_campaign': 1}
    assert client.post('/materials/import-archive', data=data).status_code == 302
    assert client.get(address(red)).data == red


def test_checking_an_adventure_s_files_keeps_none_of_its_pictures(setup, pictures):
    app, client = setup
    draw(client, create_map(client)[0], whole(picture()))
    exported = client.get(module_url(app, 1, 'export')).data
    (pictures / kept(pictures)[0]).unlink()
    checked = client.post('/adventures/check', data={'archive': (io.BytesIO(exported), 'module.zip')})
    assert checked.status_code == 200 and 'Maps: 1' in checked.get_data(as_text=True)
    assert kept(pictures) == []


def test_a_picture_that_nothing_shows_is_removed_after_a_month(setup, pictures):
    app, client = setup
    map_id, other = create_map(client, title='One')[0], create_map(client, title='Other')[0]
    red, blue = picture('red'), picture('blue')
    draw(client, map_id, whole(red))
    draw(client, other, whole(blue))
    draw(client, map_id, address(blue))  # The red one is taken out.

    def month_later(days):
        """As if this many days had passed since the last time it looked."""
        record = pictures.with_name('pictures-unused.json')
        for path in [record, *pictures.iterdir()]:
            os.utime(path, (path.stat().st_atime, path.stat().st_mtime - days * DAY))
        since = {name: first - days * DAY for name, first in json.loads(record.read_text()).items()}
        date = record.stat()
        record.write_text(json.dumps(since))
        os.utime(record, (date.st_atime, date.st_mtime))
        with app.app_context():
            remove_unused()
        return kept(pictures)

    both = sorted([address(red)[16:], address(blue)[16:]])
    assert month_later(6) == both  # Too soon to look again.
    assert month_later(2) == both  # Nothing shows the red one: a month from now.
    assert month_later(29) == both
    assert month_later(8) == [address(blue)[16:]]
    assert client.get(address(blue)).status_code == 200 and client.get(address(red)).status_code == 404


def test_a_picture_shown_again_within_the_month_stays(setup, pictures):
    app, client = setup
    map_id, red = create_map(client)[0], picture()
    draw(client, map_id, whole(red))
    record = pictures.with_name('pictures-unused.json')
    graph = client.get(f'/maps/{map_id}/data').json
    graph['drawing'] = {'elements': [], 'files': {}}
    client.post(f'/maps/{map_id}/data', data={'graph': json.dumps(graph)})
    long_ago = time.time() - 40 * DAY
    record.write_text(json.dumps({address(red)[16:]: long_ago}))
    os.utime(record, (long_ago, long_ago))
    draw(client, map_id, address(red))  # Undo brings it back.
    with app.app_context():
        remove_unused()
    assert kept(pictures) == [address(red)[16:]] and json.loads(record.read_text()) == {}


def test_deleting_an_account_removes_the_pictures_only_it_showed(setup, pictures):
    app, client = setup
    own, shared = picture('red'), picture('blue')
    with app.app_context():
        user = db.session.get(User, 1)
        user.email, user.password = 'leaving@example.invalid', 'correct horse'
        db.session.commit()
    draw(client, create_map(client, title='One')[0], whole(own))
    draw(client, create_map(client, title='Other')[0], whole(shared))
    with app.app_context():  # Another account's party has the second one on its board.
        db.session.add(PartyMap(party_id=3, drawing=drawing(address(shared))))
        db.session.commit()
    assert client.post('/delete_account', data={'password': 'correct horse'}).status_code == 302
    with app.app_context():
        assert db.session.get(User, 1) is None and PointcrawlMap.query.count() == 0
        assert db.session.get(Party, 3) is not None
    assert kept(pictures) == [address(shared)[16:]]


def test_a_picture_needs_no_session_and_is_kept_by_browsers(setup, pictures):
    app, client = setup
    red = picture()
    draw(client, create_map(client)[0], whole(red))
    visitor = app.test_client()
    whole_one = visitor.get(address(red))
    assert whole_one.data == red and whole_one.content_type == 'image/png'
    assert whole_one.headers['Cache-Control'] == 'public, max-age=31536000, immutable'
    assert whole_one.headers['X-Content-Type-Options'] == 'nosniff'
    assert 'Vary' not in whole_one.headers and 'Set-Cookie' not in whole_one.headers
    etag = {'If-None-Match': whole_one.headers['ETag']}
    assert visitor.get(address(red), headers=etag).status_code == 304
    part = visitor.get(address(red), headers={'Range': 'bytes=0-9'})  # Flask's.
    assert part.status_code == 206 and part.data == red[:10]
    for other in (NOT_ONE, '/drawing-images/', '/drawing-images/.' + address(red)[16:], '/drawing-images/..%2Fa.png'):
        assert visitor.get(other).status_code == 404, other


@pytest.fixture
def migration():
    path = Path('migrations/versions/675a05_drawing_pictures.py')
    spec = importlib.util.spec_from_file_location('drawing_pictures', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_migration_takes_the_pictures_out_of_the_drawings_and_puts_them_back(app_context, pictures, migration):
    red, blue = picture('red'), picture('blue')
    unread = drawing('data:image/png;base64,not!')
    before = {
        'pointcrawl_maps': {1: drawing(whole(red)), 2: {'elements': [], 'files': {}}, 3: None, 4: unread},
        'party_maps': {7: drawing(whole(red)) | {'appState': {'viewBackgroundColor': '#ffffff'}}},
        'content_entries': {5: None, 6: drawing(whole(blue))},
        'campaign_imports': {'ab': {'rows': [{'map': None}, {'map': {'drawing': drawing(whole(blue))}}], 'errors': []}},
    }
    keys = {'party_maps': 'party_id'}
    column = {'campaign_imports': 'payload'}
    engine = create_engine('sqlite:///:memory:')
    with engine.begin() as connection:
        for name, rows in before.items():
            connection.execute(
                text(f'CREATE TABLE {name} ({keys.get(name, "id")}, {column.get(name, "drawing")} JSON)')
            )
            for key, value in rows.items():
                written = None if value is None else json.dumps(value)
                connection.execute(text(f'INSERT INTO {name} VALUES (:key, :value)'), {'key': key, 'value': written})

        def rows():
            return {
                name: {
                    key: value and json.loads(value)
                    for key, value in connection.execute(text(f'SELECT * FROM {name} ORDER BY 1'))
                }
                for name in before
            }

        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            after = rows()
            file = after['pointcrawl_maps'][1]['files']['file']
            assert file == {'id': 'file', 'mimeType': 'image/png', 'dataURL': address(red), 'size': len(red)}
            assert after['party_maps'][7]['files']['file'] == file
            assert after['party_maps'][7]['appState'] == {'viewBackgroundColor': '#ffffff'}
            assert after['content_entries'][6]['files']['file']['dataURL'] == address(blue)
            staged = after['campaign_imports']['ab']['rows'][1]['map']['drawing']
            assert staged['files']['file']['dataURL'] == address(blue)
            assert after['pointcrawl_maps'][4] == unread
            assert {name: (pictures / name).read_bytes() for name in kept(pictures)} == {
                address(red)[16:]: red,
                address(blue)[16:]: blue,
            }
            migration.downgrade()
            assert rows() == before
