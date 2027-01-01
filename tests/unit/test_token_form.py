"""Forms with nothing but the CSRF token (app/lib/token_form.py) are, to the pages and the routes, FlaskForm()."""

import pytest
from flask import session
from flask_wtf import FlaskForm

from app.forms import CharacterJSONForm
from app.lib.token_form import TokenForm, blank_inputs
from app.models import User, db
from tests.helpers import login


@pytest.fixture
def checked(app):
    app.config['WTF_CSRF_ENABLED'] = True
    return app


def test_a_page_gets_the_same_input_as_from_flask_wtf(checked):
    with checked.test_request_context():
        ours, theirs = TokenForm(), FlaskForm()
        assert ours.hidden_tag() == theirs.hidden_tag()
        assert ours.csrf_token(id='stat-csrf') == theirs.csrf_token(id='stat-csrf')
        assert ours.csrf_token(id='"><b>') == theirs.csrf_token(id='"><b>')
        assert ours.csrf_token.current_token == theirs.csrf_token.current_token
        write = checked.jinja_env.from_string('{{ form.csrf_token }}').render
        assert write(form=ours) == write(form=theirs)


def test_no_token_is_written_when_the_check_is_off(app):
    with app.test_request_context():
        assert TokenForm().hidden_tag() == ''
        assert not hasattr(TokenForm(), 'csrf_token')


def test_only_what_was_sent_with_the_sites_token_is_valid(checked):
    from app import csrf

    with checked.test_request_context():
        assert not TokenForm().validate_on_submit()  # Nothing was sent.
        token = TokenForm().csrf_token.current_token
        raw = session['csrf_token']
    with checked.test_request_context(method='POST', data={'csrf_token': token}):
        session['csrf_token'] = raw
        assert not TokenForm().validate_on_submit()  # A route that the check leaves out has to check by itself.
        csrf.protect()
        assert TokenForm().validate_on_submit()


def test_the_import_dialog_has_the_inputs_its_script_fills_in(checked):
    with checked.app_context():
        db.session.add(User(id=1, username='player', email='player@test', password='x', confirmed=True))
        db.session.commit()
    client = checked.test_client()
    login(client, 1)
    page = client.get('/users/player/characters/').get_data(as_text=True)
    dialog = page[page.index('id="import-dialog"') :]
    with checked.test_request_context():
        empty = TokenForm(blank_inputs(CharacterJSONForm))
        assert empty.hidden_tag() == CharacterJSONForm().hidden_tag()
    assert blank_inputs(CharacterJSONForm) in dialog[: dialog.index('</dialog>')]
