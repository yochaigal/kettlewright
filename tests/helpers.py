"""Small helpers shared by the tests."""

import copy
import html
import json
import re


def login(client, user_id, fresh=True):
    """Make `client` act as `user_id` (Flask-Login's session keys); fresh skips re-authentication prompts."""
    with client.session_transaction() as session:
        session['_user_id'] = str(user_id)
        session['_fresh'] = fresh
    return client


def clients_for(app, user_ids):
    """One logged-in test client per user id, e.g. clients_for(app, [1, 2])[2].get(...)."""
    return {user_id: login(app.test_client(), user_id) for user_id in user_ids}


def party_page(client, url):
    """The party page as it is once each of its tabs has been opened: every section but Characters comes then."""

    def section(place):
        response = client.get(html.unescape(place[1]))
        assert response.status_code == 200, place[1]
        return response.get_data(as_text=True)

    response = client.get(url)
    assert response.status_code == 200
    place = r'<div class="party-section-place"[^>]* data-section="([^"]+)"[^>]*></div>'
    return re.sub(place, section, response.get_data(as_text=True))


def cards_in(response):
    """The cards (app/lib/live_card.py) that the answer to a change brings, by character: {1: {'gold': 3, ...}}."""
    return {card['id']: card for card in json.loads(response.headers['HX-Trigger'])['character-cards']}


class SharedDict(dict):
    """A game system's table as the tests read it: whoever changes it finds out (everyone reads the same one)."""

    def _refuse(self, *args, **kwargs):
        raise TypeError("A shared table: Content.load() gives a copy to change.")

    __setitem__ = __delitem__ = __ior__ = update = setdefault = pop = popitem = clear = _refuse

    def __deepcopy__(self, memo):
        return {key: copy.deepcopy(value, memo) for key, value in self.items()}


class SharedList(list):
    _refuse = SharedDict._refuse
    __setitem__ = __delitem__ = __iadd__ = __imul__ = _refuse
    append = extend = insert = pop = remove = clear = sort = reverse = _refuse

    def __deepcopy__(self, memo):
        return [copy.deepcopy(value, memo) for value in self]


def shared(value):
    """This table, and everything in it, as something nobody can change."""
    if isinstance(value, dict):
        return SharedDict((key, shared(item)) for key, item in value.items())
    return SharedList(map(shared, value)) if isinstance(value, list) else value
