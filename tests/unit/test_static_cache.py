"""Versioned static URLs (app/static_cache.py)."""

import re

from flask import render_template_string


def test_templates_version_static_files_but_not_js_modules_or_folders(app):
    with app.test_request_context():
        html = render_template_string(
            "{{ url_for('static', filename='images/portraits/beast/beast1.png') }} "
            "{{ url_for('static', filename='src/js/monsters.js') }} "
            "{{ url_for('static', filename='images/portraits/') }} "
            "{{ url_for('static', filename='no/such/file.png') }}"
        )
    image, module, folder, missing = html.split()
    assert re.fullmatch(r'/static/images/portraits/beast/beast1\.png\?v=[0-9a-f]{10}', image)
    assert module == '/static/src/js/monsters.js'
    assert folder == '/static/images/portraits/'
    assert missing == '/static/no/such/file.png'


def test_only_the_current_version_is_cached_for_long(app, client):
    with app.test_request_context():
        url = render_template_string("{{ url_for('static', filename='images/portraits/beast/beast1.png') }}")
    current = client.get(url)
    assert current.status_code == 200 and current.headers['Cache-Control'] == 'public, max-age=31536000, immutable'
    current.close()
    for other in (
        '/static/images/portraits/beast/beast1.png',
        '/static/images/portraits/beast/beast1.png?v=0000000000',
    ):
        response = client.get(other)
        assert response.status_code == 200 and 'max-age=31536000' not in response.headers.get('Cache-Control', '')
        response.close()
    module = client.get('/static/src/js/monsters.js?v=anything')
    assert 'max-age=31536000' not in module.headers.get('Cache-Control', '')
    module.close()
