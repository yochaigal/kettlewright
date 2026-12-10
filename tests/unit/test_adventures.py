"""#559: the adventure database's public page for creators: what it is, how to write an adventure, free or paid, a
check of the files, and a form whose submissions the team reads."""

import io
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest

from app.models import AdventureSubmission, User, db
from tests.helpers import login

FORM = {
    'title': 'The Drowned Bell',
    'author': 'Ada Writes',
    'contact': 'ada@example.com',
    'description': 'A village, a missing bell and an abbey under the river.',
    'license': 'cc-by-sa',
    'pricing': 'free',
    'link': 'https://example.com/drowned-bell',
    'notes': 'Two maps.',
}


@pytest.fixture
def site(app_with_babel):
    app = app_with_babel
    with app.app_context():
        db.session.add_all(
            [
                User(id=1, username='ada', email='ada@example.com'),
                User(id=2, username='Warden', email='warden@example.com'),
            ]
        )
        db.session.commit()
    return app


def test_anyone_can_read_the_page(site):
    page = site.test_client().get('/adventures/').get_data(as_text=True)
    for section in ('id="how"', 'id="write"', 'id="check-files"', 'id="pricing"', 'id="submit"', 'id="about"'):
        assert section in page
    assert page.count('class="adventures-step-number"') == 8  # Four step cards, four sections.
    assert 'CAS-1: Trouble in Twin Lakes' in page  # What the database lists today.
    assert '/materials/import-example.zip' in page and 'module-format.md' in page
    assert 'itch.io' in page and 'DriveThruRPG' in page  # Paid adventures, sold elsewhere.
    assert 'name="title"' not in page and 'An account lets you check your files' in page  # The form needs an account.
    assert 'name="archive"' not in page


def test_the_page_is_linked_from_the_marketplace_and_about(site):
    assert '/adventures/' in site.test_client().get('/about').get_data(as_text=True)
    lobby = Path('app/templates/campaigns/lobby.html').read_text()
    assert "url_for('adventures.index')" in lobby


def test_a_signed_in_creator_checks_files_without_saving_anything(site):
    client = login(site.test_client(), 1)
    page = client.get('/adventures/').get_data(as_text=True)
    assert 'name="archive"' in page and 'name="title"' in page and 'value="ada@example.com"' in page
    example = client.get('/materials/import-example.zip').data
    checked = client.post(
        '/adventures/check',
        data={'archive': (io.BytesIO(example), 'module-example.zip')},
        headers={'HX-Request': 'true'},
        content_type='multipart/form-data',
    )
    text = checked.get_data(as_text=True)
    assert checked.status_code == 200 and 'reads well' in text and 'Maps: 2' in text and 'Backgrounds: 1' in text
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w') as archive:
        archive.writestr('../escape.md', '# Nope')
    bad = client.post(
        '/adventures/check',
        data={'archive': (io.BytesIO(stream.getvalue()), 'bad.zip')},
        headers={'HX-Request': 'true'},
        content_type='multipart/form-data',
    ).get_data(as_text=True)
    assert 'Fix these before sharing bad.zip' in bad and 'Unsafe archive path' in bad
    wrong = client.post(
        '/adventures/check',
        data={'archive': (io.BytesIO(b'x'), 'notes.pdf')},
        headers={'HX-Request': 'true'},
        content_type='multipart/form-data',
    ).get_data(as_text=True)
    assert 'Unsupported file type' in wrong
    with site.app_context():
        from app.models import CampaignImport

        assert CampaignImport.query.count() == 0  # Nothing staged.
    assert site.test_client().post('/adventures/check').status_code in (302, 401)  # Signed in only.


def test_a_submission_is_kept_and_mailed_to_the_team(site, monkeypatch):
    client = login(site.test_client(), 1)
    monkeypatch.setenv('ADVENTURE_SUBMISSIONS_EMAIL', 'team@example.com')
    site.config['MAIL_SERVER'] = 'smtp.example.com'
    with patch('app.email.send_email') as send:
        sent = client.post('/adventures/submit', data=FORM)
    assert sent.status_code == 302 and sent.headers['Location'].endswith('/adventures/#submit')
    assert send.call_args.args[0] == 'team@example.com' and 'The Drowned Bell' in send.call_args.args[1]
    page = client.get('/adventures/').get_data(as_text=True)
    assert 'Thank you! We will read about The Drowned Bell' in page
    with site.app_context():
        kept = AdventureSubmission.query.one()
        assert (kept.user_id, kept.license, kept.pricing, kept.status) == (1, 'cc-by-sa', 'free', 'new')


def test_a_submission_needs_its_fields_and_has_a_daily_limit(site, monkeypatch):
    monkeypatch.delenv('ADVENTURE_SUBMISSIONS_EMAIL', raising=False)
    client = login(site.test_client(), 1)
    bad = client.post('/adventures/submit', data=dict(FORM, link='not a link', contact='nope', title=''))
    assert bad.status_code == 400
    assert 'Invalid URL' in bad.get_data(as_text=True) or 'URL' in bad.get_data(as_text=True)
    assert client.post('/adventures/submit', data=dict(FORM, license='stolen')).status_code == 400
    for _ in range(5):
        assert client.post('/adventures/submit', data=FORM).status_code == 302
    client.post('/adventures/submit', data=FORM)
    with site.app_context():
        assert AdventureSubmission.query.count() == 5
    assert 'several adventures today' in client.get('/adventures/').get_data(as_text=True)
    assert site.test_client().post('/adventures/submit', data=FORM).status_code in (302, 401)


def test_the_team_reads_submissions(site, monkeypatch):
    monkeypatch.setenv('ADMIN_USERNAMES', ' someone, warden ')
    login(site.test_client(), 1).post('/adventures/submit', data=FORM)
    assert login(site.test_client(), 1).get('/adventures/submissions').status_code == 404  # Not on the team.
    team = login(site.test_client(), 2)
    assert '/adventures/submissions' in team.get('/adventures/').get_data(as_text=True)
    listed = team.get('/adventures/submissions').get_data(as_text=True)
    assert 'The Drowned Bell' in listed and 'mailto:ada@example.com' in listed and 'CC-BY-SA 4.0' in listed
    assert team.post('/adventures/submissions/1/status', data={'status': 'read'}).status_code == 302
    with site.app_context():
        assert db.session.get(AdventureSubmission, 1).status == 'read'
    assert team.post('/adventures/submissions/1/status', data={'status': 'gone'}).status_code == 400
    monkeypatch.setenv('ADMIN_USERNAMES', '')
    assert team.get('/adventures/submissions').status_code == 404


def test_the_migration_adds_the_table():
    text = Path('migrations/versions/559a01_adventure_submissions.py').read_text()
    assert "down_revision = '147a01'" in text and "create_table(\n        'adventure_submissions'" in text
