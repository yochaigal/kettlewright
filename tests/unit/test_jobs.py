"""#465: West Marches jobs on a campaign's job board. The Warden writes and posts them; a player takes one for their
party (or the Warden assigns it); taking it shows the party its quest-giver and destination; done, its pay goes to the
party's Stash. Modules bring jobs as type: Jobs files."""

import io
import json
import zipfile

import pytest

from app.lib.jobs import JobError, jobs_from_markdown, parse_job_text
from app.models import Campaign, Character, ContentEntry, Job, Module, Party, PartyPresentation, PartyRoll, User, db
from tests.helpers import login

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
    }
    # Other labels, plain titles, no fields at all.
    other = jobs_from_markdown(
        '### A\n- **Reward**: a horse\n- **Contact**: Reeve Trellis\n- **Location**: [[Deadmill|the mill]]\n\n### B\nJust go.'
    )
    assert (
        other['A']['pay'] == 'a horse'
        and other['A']['giver'] == 'Reeve Trellis'
        and other['A']['destination'] == 'Deadmill'
    )
    assert other['B'] == {'pay': '', 'giver': '', 'destination': '', 'travel': '', 'details': 'Just go.'}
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
    # A link to no article is refused.
    refused = client.post('/campaigns/1/job', data={'action': 'save', 'text': JOB.replace('Deadmill', 'Nowhere')})
    assert 'no article titled &#34;Nowhere&#34;' in refused.get_data(
        as_text=True
    ) or 'no article titled "Nowhere"' in refused.get_data(as_text=True)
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


def test_a_party_takes_a_posted_job_and_its_pay_goes_to_the_stash(board):
    app = board
    warden = login(app.test_client(), 1)
    ada, brann, stranger = (login(app.test_client(), user) for user in (2, 3, 4))
    job_id = new_job(app, warden)
    # A draft is the Warden's alone.
    assert 'Clear the Old Mill' not in ada.get('/users/user1/parties/party1/').get_data(as_text=True)
    assert 'Clear the Old Mill' in warden.get('/campaigns/1/').get_data(as_text=True)
    assert act(warden, job_id, 'post').status_code == 302
    page = ada.get('/users/user1/parties/party1/').get_data(as_text=True)
    assert 'id="jobs-tab"' in page and 'Clear the Old Mill' in page and f'/party/1/jobs/{job_id}/take' in page
    # Someone outside the party can't take it for them; Ada takes it for hers.
    assert stranger.post(f'/party/1/jobs/{job_id}/take').status_code == 403
    assert ada.post(f'/party/1/jobs/{job_id}/take').status_code == 302
    with app.app_context():
        job = db.session.get(Job, job_id)
        assert (job.status, job.party_id) == ('taken', 1)
        # Its quest-giver and destination are shown to the party.
        assert {row.entry_id for row in PartyPresentation.query.filter_by(party_id=1)} == {1, 2}
        assert PartyPresentation.query.filter_by(party_id=2).count() == 0
    assert history(app, 1) == ['Job taken: Clear the Old Mill · 200 gp']
    # The other party sees who has it, and can't take it.
    other = brann.get('/users/user1/parties/party2/').get_data(as_text=True)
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
    assert 'Done by Party 2' in ada.get('/users/user1/parties/party1/').get_data(as_text=True)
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
        # A job whose article isn't in the module: a warning, and left out unless the campaign has it.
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
    lobby = warden.get('/campaigns/1/').get_data(as_text=True)
    assert 'id="jobs"' in lobby and lobby.count('class="job-card is-draft"') == 2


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
