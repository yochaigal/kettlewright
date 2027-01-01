"""#465: West Marches jobs on a campaign's job board. The Warden writes and posts them; a player takes one for their
party (or the Warden assigns it); taking it shows the party its quest-giver and destination; done, its pay goes to the
party's Stash. Modules bring jobs as type: Jobs files."""

import io
import json
import zipfile

import pytest

from app.lib.jobs import JobError, jobs_from_markdown, parse_job_text
from app.models import Campaign, Character, ContentEntry, Job, Module, Party, PartyPresentation, PartyRoll, User, db
from tests.helpers import login, party_page

JOB = """### Clear the Old Mill
- **Pay**: 200 gp
- **Quest-giver**: [[Reeve Trellis]]
- **Destination**: [[Deadmill]]
- **Travel**: Half a day north.

Something takes the miller's sheep.
"""


@pytest.fixture
def board(app_with_babel):
    """Campaign 1 (Warden: user 1) with a module, two articles and two parties: party 1 (user 2 plays in it) and
    party 2 (user 3). User 4 is in neither."""
    app = app_with_babel
    with app.app_context():
        db.session.add_all([User(id=i, username=f'user{i}') for i in range(1, 5)])
        campaign = Campaign(id=1, owner_id=1, name='Twin Lakes')
        module = Module(id=1, campaign=campaign, title='Trouble')
        db.session.add_all([campaign, module])
        db.session.add_all(
            [
                ContentEntry(
                    id=1,
                    owner_id=1,
                    campaign=campaign,
                    module=module,
                    category='npc',
                    title='Reeve Trellis',
                    body='The reeve.',
                ),
                ContentEntry(
                    id=2,
                    owner_id=1,
                    campaign=campaign,
                    module=module,
                    category='location',
                    title='Deadmill',
                    body='A ruined mill.',
                ),
            ]
        )
        for i in (1, 2):
            db.session.add(
                Party(
                    id=i,
                    owner=1,
                    name=f'Party {i}',
                    campaign_id=1,
                    owner_username='user1',
                    party_url=f'party{i}',
                    members=json.dumps([i]),
                    items='[]',
                    containers='[{"id":0,"name":"Stash","slots":10}]',
                )
            )
        db.session.add_all(
            [
                Character(
                    id=1, owner=2, owner_username='user2', party_id=1, name='Ada', url_name='ada', background='Test'
                ),
                Character(
                    id=2, owner=3, owner_username='user3', party_id=2, name='Brann', url_name='brann', background='Test'
                ),
            ]
        )
        db.session.commit()
    return app


def new_job(app, client, text=JOB):
    assert client.post('/campaigns/1/job', data={'action': 'save', 'text': text}).status_code == 302
    with app.app_context():
        return Job.query.order_by(Job.id.desc()).first().id


def act(client, job_id, action, **data):
    return client.post(f'/campaigns/1/jobs/{job_id}/{action}', data=data)


def history(app, party_id):
    with app.app_context():
        return [roll.result for roll in PartyRoll.query.filter_by(party_id=party_id).order_by(PartyRoll.id)]


def test_a_job_is_markdown_like_items_and_monsters(board):
    title, job = parse_job_text(JOB)
    assert title == 'Clear the Old Mill'
    assert job == {
        'pay': '200 gp',
        'giver': 'Reeve Trellis',
        'destination': 'Deadmill',
        'travel': 'Half a day north.',
        'details': "Something takes the miller's sheep.",
        'links': ['giver', 'destination'],
    }
    # Other labels, plain titles, no fields at all.
    other = jobs_from_markdown(
        '### A\n- **Reward**: a horse\n- **Contact**: Reeve Trellis\n- **Location**: [[Deadmill|the mill]]\n\n### B\nJust go.'
    )
    assert (
        other['A']['pay'] == 'a horse'
        and other['A']['giver'] == 'Reeve Trellis'
        and other['A']['destination'] == 'Deadmill'
        and other['A']['links'] == ['destination']
    )
    assert other['B'] == {'pay': '', 'giver': '', 'destination': '', 'travel': '', 'details': 'Just go.', 'links': []}
    with pytest.raises(JobError, match='### heading'):
        jobs_from_markdown('Intro\n### A')
    with pytest.raises(JobError, match='twice'):
        jobs_from_markdown('### A\n### A')


def test_the_warden_writes_edits_and_removes_jobs(board):
    app = board
    client = login(app.test_client(), 1)
    page = client.get('/campaigns/1/job').get_data(as_text=True)
    assert '### Clear the Old Mill' in page and 'New job' in page
    job_id = new_job(app, client)
    with app.app_context():
        job = db.session.get(Job, job_id)
        assert (job.title, job.pay, job.giver.title, job.destination.title, job.status, job.module_id) == (
            'Clear the Old Mill',
            '200 gp',
            'Reeve Trellis',
            'Deadmill',
            'draft',
            1,
        )
    edit = client.get(f'/campaigns/1/job?id={job_id}').get_data(as_text=True)
    assert '- **Quest-giver**: [[Reeve Trellis]]' in edit
    assert (
        client.post(
            '/campaigns/1/job', data={'action': 'save', 'id': job_id, 'text': JOB.replace('200 gp', '250 gp')}
        ).status_code
        == 302
    )
    with app.app_context():
        assert db.session.get(Job, job_id).pay == '250 gp' and Job.query.count() == 1
    assert client.post('/campaigns/1/job', data={'action': 'remove', 'id': job_id}).status_code == 302
    with app.app_context():
        assert Job.query.count() == 0
    # Only the Warden.
    assert login(app.test_client(), 2).get('/campaigns/1/job').status_code == 403


NAMES = JOB.replace('[[Reeve Trellis]]', 'A frightened farmer').replace('[[Deadmill]]', 'Somewhere north')


def test_a_quest_giver_and_destination_can_be_just_names(board):
    app = board
    warden, ada = login(app.test_client(), 1), login(app.test_client(), 2)
    job_id = new_job(app, warden, NAMES)
    with app.app_context():
        job = db.session.get(Job, job_id)
        assert (job.giver, job.destination) == (None, None)
        assert (job.giver_name, job.destination_name) == ('A frightened farmer', 'Somewhere north')
        assert ContentEntry.query.count() == 2  # No article is made for a name.
    edit = warden.get(f'/campaigns/1/job?id={job_id}').get_data(as_text=True)
    assert '- **Quest-giver**: A frightened farmer\n- **Destination**: Somewhere north' in edit
    act(warden, job_id, 'post')
    for page in ('/campaigns/1/', '/campaigns/1/modules/1/'):
        html = warden.get(page).get_data(as_text=True)
        assert 'A frightened farmer' in html and 'Somewhere north' in html
    html = party_page(ada, '/users/user1/parties/party1/')
    assert 'A frightened farmer' in html and 'Somewhere north' in html
    # Taking it shows the party no article.
    assert ada.post(f'/party/1/jobs/{job_id}/take').status_code == 302
    with app.app_context():
        assert PartyPresentation.query.count() == 0
    # A name that is an article's title links to it, accented capitals in any case included.
    with app.app_context():
        db.session.add(
            ContentEntry(id=3, owner_id=1, campaign_id=1, module_id=1, category='npc', title='Ágata', body='')
        )
        db.session.commit()
    job_id = new_job(app, warden, NAMES.replace('A frightened farmer', 'ágata').replace('Somewhere north', 'deadmill'))
    with app.app_context():
        job = db.session.get(Job, job_id)
        assert (job.giver_id, job.destination_id) == (3, 2)


def test_links_to_no_article_can_make_empty_ones(board):
    app = board
    client = login(app.test_client(), 1)
    text = JOB.replace('Reeve Trellis', 'Ágata').replace('Deadmill', 'Nowhere')
    # Refused, with every missing title, the text as it was and a button to make them.
    refused = client.post('/campaigns/1/job', data={'action': 'save', 'text': text})
    html = refused.get_data(as_text=True)
    assert refused.status_code == 200 and 'name="create_articles"' in html and '[[Nowhere]]' in html
    assert '<strong>Ágata</strong>, <strong>Nowhere</strong>' in html
    with app.app_context():
        assert Job.query.count() == 0 and ContentEntry.query.count() == 2
    data = {'action': 'save', 'text': text, 'create_articles': '1'}
    assert login(app.test_client(), 2).post('/campaigns/1/job', data=data).status_code == 403
    assert client.post('/campaigns/1/job', data=data).status_code == 302
    with app.app_context():
        job = Job.query.one()
        for entry, title, category in ((job.giver, 'Ágata', 'npc'), (job.destination, 'Nowhere', 'pois')):
            assert (entry.title, entry.category, entry.body) == (title, category, '')
            assert (entry.owner_id, entry.campaign_id, entry.module_id) == (1, 1, 1)
        giver_id = job.giver_id
    # One article when both are the same, and none for a title the campaign has.
    both = JOB.replace('Reeve Trellis', 'The Hermitage').replace('Deadmill', 'the hermitage')
    client.post('/campaigns/1/job', data={'action': 'save', 'text': both, 'create_articles': '1'})
    client.post('/campaigns/1/job', data={'action': 'save', 'text': JOB, 'create_articles': '1'})
    with app.app_context():
        assert ContentEntry.query.count() == 5
    # The job keeps its quest-giver's name when the article is deleted.
    with app.app_context():
        db.session.delete(db.session.get(ContentEntry, giver_id))
        db.session.commit()
    assert 'Ágata' in client.get('/campaigns/1/').get_data(as_text=True)


def test_a_party_takes_a_posted_job_and_its_pay_goes_to_the_stash(board):
    app = board
    warden = login(app.test_client(), 1)
    ada, brann, stranger = (login(app.test_client(), user) for user in (2, 3, 4))
    job_id = new_job(app, warden)
    # A draft is the Warden's alone.
    assert 'Clear the Old Mill' not in party_page(ada, '/users/user1/parties/party1/')
    assert 'Clear the Old Mill' in warden.get('/campaigns/1/').get_data(as_text=True)
    assert act(warden, job_id, 'post').status_code == 302
    page = party_page(ada, '/users/user1/parties/party1/')
    assert 'id="jobs-tab"' in page and 'Clear the Old Mill' in page and f'/party/1/jobs/{job_id}/take' in page
    tab = page[page.index('id="jobs-tab"') : page.index('id="roll-history-tab"')]
    assert '<small class="party-tab-count">1</small>' in tab
    # Someone outside the party can't take it for them; Ada takes it for hers.
    assert stranger.post(f'/party/1/jobs/{job_id}/take').status_code == 403
    assert ada.post(f'/party/1/jobs/{job_id}/take').status_code == 302
    page = ada.get('/users/user1/parties/party1/').get_data(as_text=True)
    assert 'party-tab-count' not in page[page.index('id="jobs-tab"') : page.index('id="roll-history-tab"')]
    assert stranger.get('/party/1/section/jobs').status_code == 403
    with app.app_context():
        job = db.session.get(Job, job_id)
        assert (job.status, job.party_id) == ('taken', 1)
        # Its quest-giver and destination are shown to the party.
        assert {row.entry_id for row in PartyPresentation.query.filter_by(party_id=1)} == {1, 2}
        assert PartyPresentation.query.filter_by(party_id=2).count() == 0
    assert history(app, 1) == ['Job taken: Clear the Old Mill · 200 gp']
    # The other party sees who has it, and can't take it.
    other = party_page(brann, '/users/user1/parties/party2/')
    assert 'Taken by Party 1' in other and f'/party/2/jobs/{job_id}/take' not in other
    assert brann.post(f'/party/2/jobs/{job_id}/take', follow_redirects=True).status_code == 200
    with app.app_context():
        assert db.session.get(Job, job_id).party_id == 1
    # Players can't release or finish it; the Warden can.
    assert act(ada, job_id, 'done').status_code == 403
    assert act(warden, job_id, 'release').status_code == 302
    with app.app_context():
        assert (db.session.get(Job, job_id).status, db.session.get(Job, job_id).party_id) == ('posted', None)
    # The Warden assigns it to party 2, which finishes it.
    assert act(warden, job_id, 'assign', party_id=2).status_code == 302
    assert act(warden, job_id, 'done').status_code == 302
    with app.app_context():
        party = db.session.get(Party, 2)
        [pay] = [item for item in json.loads(party.items) if item['name'] == 'Pay: Clear the Old Mill']
        assert pay['location'] == 0 and pay['description'] == '200 gp' and 'petty' in pay['tags']
        assert db.session.get(Job, job_id).status == 'done'
    assert history(app, 2)[-1] == 'Job done: Clear the Old Mill. The pay (200 gp) is in the Stash.'
    assert 'Done by Party 2' in party_page(ada, '/users/user1/parties/party1/')
    # The Warden's board: chips count each group (Open is the default); completed jobs show with their chip.
    board_page = warden.get('/campaigns/1/').get_data(as_text=True)
    assert 'data-job-filter="open" aria-pressed="true">Open <span class="job-filter-count">0</span>' in board_page
    assert (
        'data-job-filter="completed" aria-pressed="false">Completed <span class="job-filter-count">1</span>'
        in board_page
    )
    assert f'id="job-{job_id}" data-job-status="done" hidden' in board_page
    # Reopened, it's on the board again; failed, no pay.
    assert act(warden, job_id, 'reopen').status_code == 302
    assert ada.post(f'/party/1/jobs/{job_id}/take').status_code == 302
    assert act(warden, job_id, 'failed').status_code == 302
    assert history(app, 1)[-1] == 'Job failed: Clear the Old Mill'
    with app.app_context():
        assert not any(item['name'].startswith('Pay:') for item in json.loads(db.session.get(Party, 1).items))


def test_jobs_come_with_a_module_and_go_with_its_export(board):
    from app.lib.campaign_import import preview_archive, preview_files

    app = board
    warden = login(app.test_client(), 1)
    new_job(app, warden)
    archive = zipfile.ZipFile(io.BytesIO(warden.get('/campaigns/1/modules/1/export').data))
    exported = archive.read('jobs/jobs.md').decode()
    assert exported.startswith('---\nlayout: default\ntitle: "Jobs"\ntype: Jobs\n---\n### Clear the Old Mill\n')
    with app.app_context():
        payload = preview_archive(warden.get('/campaigns/1/modules/1/export').data, 1)
        assert payload['errors'] == [] and payload['jobs']['Clear the Old Mill']['giver'] == 'Reeve Trellis'
        # A job whose article isn't in the module: a warning, and just a name unless the campaign has it.
        module = '---\nlayout: default\ntitle: "Bog"\ntype: Module\n---\nA bog.\n'
        jobs = '---\nlayout: default\ntitle: "Missions"\ntype: Jobs\n---\n' + JOB
        staged = preview_files([('module.md', module), ('jobs/missions.md', jobs)])
        assert staged['errors'] == [] and any('Reeve Trellis' in warning for warning in staged['warnings'])
        from app.lib.campaign_import import import_preview

        import_preview(staged, 1, into=db.session.get(Campaign, 1))
        db.session.commit()
        imported = Job.query.join(Module).filter(Module.title == 'Bog').one()
        # The campaign has both articles, so the links hold; an imported job is a draft.
        assert imported.status == 'draft' and imported.giver.title == 'Reeve Trellis' and imported.destination_id == 2
        # Names are no problem; a link to an article nobody has stays a name.
        named = preview_files([('module.md', module), ('jobs/missions.md', jobs.replace(JOB, NAMES))])
        assert named['errors'] == [] and not any('Job "' in warning for warning in named['warnings'])
        lost = jobs.replace('Reeve Trellis', 'Nobody').replace('Bog', 'Fen')
        import_preview(
            preview_files([('module.md', module.replace('Bog', 'Fen')), ('jobs/missions.md', lost)]),
            1,
            into=db.session.get(Campaign, 1),
        )
        db.session.commit()
        kept = Job.query.join(Module).filter(Module.title == 'Fen').one()
        assert (kept.giver, kept.giver_name) == (None, 'Nobody')
    lobby = warden.get('/campaigns/1/').get_data(as_text=True)
    assert 'id="jobs"' in lobby and lobby.count('class="job-card is-draft"') == 3


def test_the_example_module_has_jobs(board):
    from pathlib import Path

    body = Path('app/static/examples/module/jobs/missions.md').read_text(encoding='utf-8').split('---\n', 2)[2]
    assert list(jobs_from_markdown(body)) == ['Raise the Abbey Bell', 'Escort the Pilgrims']


def test_the_migration_adds_and_drops_the_table(tmp_path, monkeypatch):
    from flask_migrate import downgrade, upgrade
    from sqlalchemy import inspect

    monkeypatch.setenv('SQLALCHEMY_DATABASE_URI', 'sqlite:///' + str(tmp_path / 'jobs.sqlite'))
    from app import create_app

    app = create_app()
    with app.app_context():
        upgrade(revision='465a01')
        assert 'jobs' in inspect(db.engine).get_table_names()
        downgrade(revision='567a01')
        assert 'jobs' not in inspect(db.engine).get_table_names()


def test_the_names_migration_fills_them_from_the_articles(tmp_path, monkeypatch):
    from flask_migrate import downgrade, upgrade
    from sqlalchemy import inspect, text

    monkeypatch.setenv('SQLALCHEMY_DATABASE_URI', 'sqlite:///' + str(tmp_path / 'names.sqlite'))
    from app import create_app

    app = create_app()
    with app.app_context():
        upgrade(revision='662a01')
        for statement in (
            "INSERT INTO users (id, username) VALUES (1, 'user1')",
            "INSERT INTO campaigns (id, owner_id, name, version) VALUES (1, 1, 'Twin Lakes', 1)",
            "INSERT INTO modules (id, campaign_id, title, version) VALUES (1, 1, 'Trouble', 1)",
            'INSERT INTO content_entries (id, owner_id, campaign_id, category, title, body, path_type, reference_key, version)'
            " VALUES (7, 1, 1, 'npc', 'Reeve Trellis', '', 'standard', 'k', 1)",
            "INSERT INTO jobs (id, campaign_id, module_id, title, giver_id) VALUES (1, 1, 1, 'Mill', 7)",
        ):
            db.session.execute(text(statement))
        db.session.commit()
        upgrade(revision='667a01')
        row = db.session.execute(text('SELECT giver_id, giver_name, destination_name FROM jobs')).one()
        assert tuple(row) == (7, 'Reeve Trellis', '')
        db.session.rollback()
        downgrade(revision='662a01')
        assert 'giver_name' not in {column['name'] for column in inspect(db.engine).get_columns('jobs')}
        assert db.session.execute(text('SELECT giver_id FROM jobs')).scalar() == 7
