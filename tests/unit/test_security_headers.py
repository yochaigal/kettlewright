"""What the site tells every browser about its pages (the Activity's own: test_discord_activity.py)."""

import pytest


@pytest.mark.parametrize('path', ['/', '/login', '/static/src/js/csrf.js', '/no-such-page', '/api/v1/'])
def test_every_answer_carries_the_security_headers(client, path):
    headers = client.get(path).headers
    assert headers['X-Content-Type-Options'] == 'nosniff'
    assert (
        headers['X-Frame-Options'] == 'SAMEORIGIN'
    )  # The map editor and the party panel are frames of the site's own.
    assert headers['Referrer-Policy'] == 'strict-origin-when-cross-origin'


def test_a_route_keeps_its_own(fresh_app):
    @fresh_app.get('/private')
    def private():
        return 'x', 200, {'Referrer-Policy': 'no-referrer'}

    assert fresh_app.test_client().get('/private').headers['Referrer-Policy'] == 'no-referrer'
