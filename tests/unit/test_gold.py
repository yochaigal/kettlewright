"""Spend and Collect (#638): gold paid from the sheet or collected by the Warden goes to the roll history."""

import json

import pytest
from app.models import Character, Party, PartyRoll, User, db

CONTAINERS = '[{"id":0,"name":"Main","slots":10}]'
SPEND = '/charedit/user2/hero1/spend'
COLLECT = '/party/1/collect'


@pytest.fixture
def party(app_with_babel):
    """user1 is the Warden of Party; Hero1 (user2, 10 gold) and Hero2 (user3, 4 gold) are in it. Loner (user4, 5
    gold) is in no party."""
    app = app_with_babel
    with app.app_context():
        db.session.add_all(User(id=i, username=f'user{i}') for i in range(1, 5))
        db.session.add(
            Party(
                id=1,
                owner=1,
                owner_username='user1',
                name='Party',
                party_url='party',
                members='[1,2]',
                items='[]',
                containers=CONTAINERS,
            )
        )
        for i, owner, gold, party_id in ((1, 2, 10, 1), (2, 3, 4, 1), (3, 4, 5, None)):
            name = f'Hero{i}' if party_id else 'Loner'
            db.session.add(
                Character(
                    id=i,
                    owner=owner,
                    owner_username=f'user{owner}',
                    name=name,
                    url_name=name.lower(),
                    background='Test',
                    party_id=party_id,
                    items='[]',
                    containers=CONTAINERS,
                    hp=3,
                    hp_max=6,
                    gold=gold,
                )
            )
        db.session.commit()
    clients = {}
    for i in range(1, 5):
        clients[i] = app.test_client()
        with clients[i].session_transaction() as session:
            session['_user_id'] = str(i)
            session['_fresh'] = True
    return app, clients


def gold_and_history(app):
    with app.app_context():
        gold = {c.name: c.gold for c in Character.query.order_by(Character.id)}
        rolls = [(r.character_name, r.result) for r in PartyRoll.query.order_by(PartyRoll.id)]
    return gold, rolls


def test_a_player_spends_gold_and_the_party_sees_what_for(party):
    app, clients = party
    form = clients[2].get(SPEND).get_data(as_text=True)
    assert 'Hero1 has 10 Gold.' in form and 'max="10"' in form
    response = clients[2].post(SPEND, data={'amount': '3', 'reason': '  a night   at the inn '})
    assert response.status_code == 200 and response.get_data(as_text=True) == ''
    trigger = json.loads(response.headers['HX-Trigger'])
    assert trigger['kw-dialog-done'] == {'message': 'Spent 3 Gold on a night at the inn'}
    assert trigger['refresh-stats'] and trigger['refresh-inventory']  # Coins can take a slot.
    gold, rolls = gold_and_history(app)
    assert gold['Hero1'] == 7
    assert rolls == [('Hero1', 'Spent 3 Gold on a night at the inn')]


def test_spending_more_than_you_have_takes_nothing(party):
    app, clients = party
    response = clients[2].post(SPEND, data={'amount': '11', 'reason': 'a horse'})
    html = response.get_data(as_text=True)
    assert response.status_code == 200 and 'HX-Trigger' not in response.headers
    assert 'role="alert">Hero1 has only 10 Gold.<' in html
    assert 'value="11"' in html and 'value="a horse"' in html  # The form keeps what was typed.
    for amount in ('0', '', 'lots', '10000'):
        assert 'role="alert"' in clients[2].post(SPEND, data={'amount': amount}).get_data(as_text=True)
    assert gold_and_history(app) == ({'Hero1': 10, 'Hero2': 4, 'Loner': 5}, [])


def test_spending_without_a_party_or_a_reason(party):
    app, clients = party
    response = clients[4].post('/charedit/user4/loner/spend', data={'amount': '5'})
    assert json.loads(response.headers['HX-Trigger'])['kw-dialog-done'] == {'message': 'Spent 5 Gold'}
    gold, rolls = gold_and_history(app)
    assert gold['Loner'] == 0 and rolls == []


def test_only_the_owner_and_the_warden_can_spend_a_characters_gold(party):
    app, clients = party
    assert clients[1].post(SPEND, data={'amount': '1'}).status_code == 200  # The party's Warden.
    for uid in (3, 4):
        assert clients[uid].get(SPEND).status_code == 403
        assert clients[uid].post(SPEND, data={'amount': '1'}).status_code == 403
    assert app.test_client().post(SPEND, data={'amount': '1'}).status_code in (302, 401)
    assert gold_and_history(app)[0]['Hero1'] == 9


def test_the_sheet_offers_spend_to_whoever_can_edit_it(party):
    app, clients = party
    for uid, shown in ((2, True), (1, True), (3, False)):
        html = clients[uid].get('/users/user2/characters/hero1/').get_data(as_text=True)
        assert ('id="gold-spend-dialog"' in html) is shown
        assert (f'hx-get="{SPEND}"' in html) is shown


def test_the_warden_collects_from_the_members_ticked(party):
    app, clients = party
    form = clients[1].get(COLLECT).get_data(as_text=True)
    assert form.count('name="character"') == 2 and 'Loner' not in form
    assert '4 Gold' in form  # Each member's gold, beside their name.
    response = clients[1].post(COLLECT, data={'character': ['1', '2'], 'amount': '2', 'reason': 'a week of upkeep'})
    message = 'Collected 2 Gold each from Hero1, Hero2 (4 Gold) for a week of upkeep'
    assert json.loads(response.headers['HX-Trigger'])['kw-dialog-done'] == {'message': message}
    gold, rolls = gold_and_history(app)
    assert (gold['Hero1'], gold['Hero2']) == (8, 2)
    assert rolls == [('user1', message)]  # The history shows it as the Warden's.

    clients[1].post(COLLECT, data={'character': ['2'], 'amount': '1'})
    gold, rolls = gold_and_history(app)
    assert (gold['Hero1'], gold['Hero2']) == (8, 1)
    assert rolls[-1] == ('user1', 'Collected 1 Gold from Hero2')


def test_collecting_from_someone_short_takes_nothing_and_names_them(party):
    app, clients = party
    response = clients[1].post(COLLECT, data={'character': ['1', '2'], 'amount': '5', 'reason': 'boat'})
    html = response.get_data(as_text=True)
    assert 'HX-Trigger' not in response.headers
    assert 'role="alert">Not enough to pay 5 Gold: Hero2.<' in html
    assert 'value="5"' in html and 'value="boat"' in html
    html = clients[1].post(COLLECT, data={'amount': '1'}).get_data(as_text=True)
    assert 'Choose at least one character.' in html
    assert html.count('checked') == 0  # What was ticked stays ticked: here, nobody.
    assert gold_and_history(app) == ({'Hero1': 10, 'Hero2': 4, 'Loner': 5}, [])


def test_only_the_warden_collects_and_only_from_members(party):
    app, clients = party
    for uid in (2, 3, 4):
        assert clients[uid].get(COLLECT).status_code == 403
        assert clients[uid].post(COLLECT, data={'character': ['1'], 'amount': '1'}).status_code == 403
    # A character outside the party is never charged, even if its id is sent.
    clients[1].post(COLLECT, data={'character': ['1', '3'], 'amount': '1'})
    gold, rolls = gold_and_history(app)
    assert gold == {'Hero1': 9, 'Hero2': 4, 'Loner': 5}
    assert rolls == [('user1', 'Collected 1 Gold from Hero1')]


def test_the_party_page_offers_collect_to_the_warden_only(party):
    app, clients = party
    for uid, shown in ((1, True), (2, False)):
        html = clients[uid].get('/users/user1/parties/party/').get_data(as_text=True)
        assert ('id="party-collect-button"' in html) is shown
        assert ('id="gold-collect-dialog"' in html) is shown
