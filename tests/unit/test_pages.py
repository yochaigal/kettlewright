"""What every page shares: its own title."""

import pytest

from app import db
from app.models import Character, User
from tests.helpers import login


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


def test_pages_name_themselves_in_the_title(player):
    client = player.test_client()
    assert title(client.get('/')) == 'Kettlewright'
    assert title(client.get('/users/ann/characters/ada/')) == 'Ada &amp; Vell · Kettlewright'
    login(client, 1)
    assert title(client.get('/campaigns/?view=parties')) == 'Parties · Kettlewright'
    assert title(client.get('/campaigns/?view=campaigns')) == 'Campaigns · Kettlewright'
