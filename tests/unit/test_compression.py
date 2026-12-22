"""Gzip for text responses (app/compression.py)."""

import gzip

from itsdangerous import TimestampSigner

GZIP = {'Accept-Encoding': 'gzip, deflate, br'}


def test_pages_and_json_are_gzipped_for_browsers_that_accept_it(client, monkeypatch):
    # The page's CSRF token is signed with the time, to the second: the same time for both, so the pages are the same.
    monkeypatch.setattr(TimestampSigner, 'get_timestamp', lambda self: 1_700_000_000)
    plain = client.get('/guide/')
    assert plain.status_code == 200 and 'Content-Encoding' not in plain.headers
    packed = client.get('/guide/', headers=GZIP)
    assert packed.headers['Content-Encoding'] == 'gzip'
    assert 'Accept-Encoding' in packed.headers['Vary']
    assert int(packed.headers['Content-Length']) < len(plain.data)
    assert gzip.decompress(packed.data) == plain.data
    api = client.get('/api/v1/monsters', headers=GZIP)
    assert api.headers['Content-Encoding'] == 'gzip'
    assert gzip.decompress(api.data) == client.get('/api/v1/monsters').data


def test_static_text_files_are_gzipped_once_and_still_revalidate(client):
    path = '/static/src/js/monster-picker.js'
    plain = client.get(path)
    plain_body = plain.data
    plain.close()
    packed = client.get(path, headers=GZIP)
    assert packed.headers['Content-Encoding'] == 'gzip'
    assert gzip.decompress(packed.data) == plain_body
    etag = packed.headers['ETag']
    assert etag.startswith('W/')
    packed.close()
    again = client.get(path, headers={**GZIP, 'If-None-Match': etag})
    assert again.status_code == 304
    again.close()


def test_images_ranges_and_errors_are_left_alone(client):
    image = client.get('/static/images/portraits/beast/beast1.png', headers=GZIP)
    assert image.status_code == 200 and 'Content-Encoding' not in image.headers
    image.close()
    part = client.get('/static/src/js/monster-picker.js', headers={**GZIP, 'Range': 'bytes=0-99'})
    assert part.status_code == 206 and 'Content-Encoding' not in part.headers and len(part.data) == 100
    part.close()
    missing = client.get('/no-such-page/', headers=GZIP)
    assert missing.status_code == 404 and 'Content-Encoding' not in missing.headers
