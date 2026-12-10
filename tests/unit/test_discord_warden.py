"""/warden (#607): the Warden runs the party's procedures from Discord; /kw party says where the party is, /kw jobs
shows the job board; the website's rolls posted to a channel that asked for them. /pc has the character's commands."""

import itertools
import json

import pytest

from app.lib import discord_feed
from app.lib.discord_commands import command_definition, pc_command_definition
from app.lib.discord_warden import command_definition as warden_definition, summary_text
from app.models import (
    Campaign,
    ContentEntry,
    DiscordChannel,
    Job,
    MapPin,
    Module,
    Party,
    PartyPresentation,
    PartyRoll,
    PointcrawlMap,
    db,
)
from tests.unit.test_discord import command, content, game, signed  # noqa: F401 (game is a fixture)

ids = itertools.count(5000)
WARDEN, PLAYER = 103, 101


def warden(game, group, name=None, user=WARDEN, interaction_type=2, focused=None, **options):
    """A /warden command: /warden group name options, or /warden group options for a command without a group."""
    app, key = game
    leaf = [dict(name=k.replace('_', '-'), value=v, type=3, focused=k == focused) for k, v in options.items()]
    first = (
        dict(name=group, type=2, options=[dict(name=name, type=1, options=leaf)])
        if name
        else dict(name=group, type=1, options=leaf)
    )
    payload = dict(
        id=str(next(ids)),
        application_id='900',
        type=interaction_type,
        guild_id='10',
        channel_id='20',
        member=dict(user=dict(id=str(user)), permissions='0'),
        data=dict(name='warden', options=[first]),
    )
    return signed(app, key, payload)


def said(response):
    """The reply as Discord shows it: without the escapes that keep names from becoming markup."""
    return content(response).replace('\\', '')


def rolls(app):
    with app.app_context():
        return [roll.result for roll in PartyRoll.query.filter_by(party_id=1).order_by(PartyRoll.id)]


@pytest.fixture
def campaign(game):
    """The party in a campaign with an article, a hex map it was shown and a posted job."""
    app, _key = game
    with app.app_context():
        db.session.add(Campaign(id=1, owner_id=3, name='Twin Lakes'))
        db.session.add(Module(id=1, campaign_id=1, title='Homebrew'))
        db.session.get(Party, 1).campaign_id = 1
        db.session.add(
            ContentEntry(
                id=1,
                owner_id=3,
                campaign_id=1,
                category='settlement',
                title='Reed Ford',
                body='# Reed Ford\n\nA shallow ford, watched by **herons**.\n\nMore below.',
            )
        )
        hexes = ContentEntry(id=2, owner_id=3, campaign_id=1, category='map', title='The Marsh')
        db.session.add(hexes)
        db.session.add(
            PointcrawlMap(
                id=1,
                entry=hexes,
                kind='hex',
                hex_grid={'orientation': 'flat', 'size': 60, 'cols': 6, 'rows': 6, 'cells': {}},
            )
        )
        db.session.add(PartyPresentation(entry=hexes, party_id=1, title='The Marsh', body='', published=True))
        db.session.add(Job(campaign_id=1, module_id=1, title='Clear the Old Mill', pay='50 gp', status='posted'))
        db.session.commit()
    return game


def test_the_three_commands_fit_discord_limits():
    kw, pc, warden_command = command_definition(), pc_command_definition(), warden_definition()
    assert [o['name'] for o in kw['options']] == ['select', 'party', 'jobs']
    names = [o['name'] for o in pc['options']]
    assert names[:2] == ['sheet', 'roll'] and 'drop' in names and 'drop-container' not in names
    assert {'bind', 'unbind', 'roll'} <= {o['name'] for o in warden_command['options']}
    for command_ in (kw, pc, warden_command):
        assert len(command_['options']) <= 25 and len(command_['description']) <= 100
    assert warden_command['name'] == 'warden'
    for item in warden_command['options']:
        assert len(item['description']) <= 100 and len(item.get('options', [])) <= 25
        for sub in item.get('options', []):
            assert len(sub['description']) <= 100


def test_only_the_wardens_party_warden_can_use_it(game):
    assert 'Only the party’s Warden' in content(warden(game, 'wilderness', 'watch', user=PLAYER))
    assert rolls(game[0]) == []


def test_supply_adds_rations_for_the_party_and_posts_in_the_channel(game):
    with game[0].app_context():
        db.session.get(Party, 1).containers = '[{"id": 0, "name": "Main"}]'
        db.session.commit()
    response = warden(game, 'wilderness', 'supply')
    assert 'flags' not in response.json['data']  # Everyone in the channel sees it.
    assert 'Supply by Bran, Ada, Other' in content(response)
    [result] = rolls(game[0])
    assert result.startswith('Supply by')
    with game[0].app_context():
        assert any(item['name'] == 'Rations' for item in json.loads(db.session.get(Party, 1).items or '[]'))


def test_the_next_watch_and_events_go_to_the_roll_history(game):
    assert 'Afternoon' in content(warden(game, 'wilderness', 'watch'))
    with game[0].app_context():
        assert db.session.get(Party, 1).calendar_watch == 1
    assert 'Dungeon event (d6:' in said(warden(game, 'dungeon', 'event'))
    assert 'Night watch, rolled twice' in said(warden(game, 'wilderness', 'event', night=True))
    assert len(rolls(game[0])) == 3


def test_travel_by_a_path_and_a_rest(game):
    assert 'Travel by Road' in content(warden(game, 'wilderness', 'travel', path='road'))
    assert 'Choose a destination' in content(warden(game, 'wilderness', 'travel'))
    assert 'Rest by' in content(warden(game, 'dungeon', 'rest'))


def test_the_calendar_moves_and_takes_notes(game):
    with game[0].app_context():
        db.session.get(Party, 1).calendar_style = 'days'
        db.session.commit()
    assert 'A new day' in content(warden(game, 'calendar', 'next-day'))
    assert 'Day 12' in content(warden(game, 'calendar', 'set', day=12))
    assert 'Day 12: Met the ferryman' in content(warden(game, 'calendar', 'note', text='Met the ferryman'))
    with game[0].app_context():
        db.session.get(Party, 1).calendar_style = 'off'
        db.session.commit()
    assert 'calendar is off' in content(warden(game, 'calendar', 'next-day'))


def test_a_pin_in_a_hex_of_the_partys_hex_map(campaign):
    app = campaign[0]
    assert 'Choose one of the party’s hex maps' in content(warden(campaign, 'pin', map='99', hex='0101', title='X'))
    assert 'by its number' in content(warden(campaign, 'pin', map='1', hex='0909', title='X'))
    text = content(warden(campaign, 'pin', map='1', hex='0203', title='Heron nests', note='Eggs!', color='blue'))
    assert 'pinned **Heron nests** in hex 0203 of **The Marsh**' in text and '/party/1/map/1/' in text
    with app.app_context():
        pin = MapPin.query.one()
        assert (pin.party_id, pin.color, pin.entry.title, pin.entry.body) == (1, 'blue', 'Heron nests', 'Eggs!')
    choices = warden(campaign, 'pin', interaction_type=4, focused='map', map='Mar', hex='', title='').json['data'][
        'choices'
    ]
    assert choices == [{'name': 'The Marsh', 'value': '1'}]


def test_reveal_shares_the_article_with_the_party(campaign):
    app = campaign[0]
    choices = warden(campaign, 'reveal', interaction_type=4, focused='article', article='reed').json['data']['choices']
    assert choices == [{'name': 'Reed Ford', 'value': '1'}]
    text = content(warden(campaign, 'reveal', article='1'))
    assert 'revealed **Reed Ford**' in text and 'A shallow ford, watched by herons.' in text
    assert '/party/1/materials/1' in text
    with app.app_context():
        assert PartyPresentation.query.filter_by(entry_id=1, party_id=1, published=True).count() == 1
    assert 'Choose an article' in content(warden(campaign, 'reveal', article='999'))


def test_summary_text_is_the_first_paragraph_without_markup():
    assert (
        summary_text('# Title\n\n![x](y.png)\n\nThe [[Mill|old mill]] *burns*. [See](z)\n\nNext')
        == 'The old mill burns. See'
    )
    assert summary_text('word ' * 100).endswith('…')
    assert summary_text('') == ''


def test_party_says_where_it_is_and_jobs_for_everyone_in_the_party(campaign):
    with campaign[0].app_context():
        db.session.get(PartyPresentation, 1).travel = {'hex': '1,2', 'log': []}
        db.session.commit()
    party = content(command(campaign, 'party'))
    assert 'Bran' in party and 'The Marsh: at 0203' in party
    jobs = content(command(campaign, 'jobs'))
    assert 'Clear the Old Mill** — 50 gp' in jobs and '#jobs' in jobs


@pytest.fixture
def posted(game, monkeypatch):
    """Discord messages the website's feed sends, sent at once instead of in the background."""
    sent = []

    class Now:
        def __init__(self, target, args, daemon):
            self.target, self.args = target, args

        def start(self):
            self.target(*self.args)

    monkeypatch.setattr(discord_feed.threading, 'Thread', Now)
    monkeypatch.setattr(discord_feed, 'post', lambda token, channel, text, logger: sent.append((channel, text)))
    game[0].config['DISCORD_BOT_TOKEN'] = 'bot-token'
    return sent


def test_the_feed_posts_the_websites_shared_rolls_only(game, posted):
    app = game[0]
    assert 'cannot post' not in content(warden(game, 'feed', on=True))
    with app.app_context():
        assert db.session.get(DiscordChannel, ('10', '20')).feed is True
        db.session.add(PartyRoll(party_id=1, character_name='Ada', result='d20: 14'))
        db.session.add(PartyRoll(party_id=1, character_name='warden', result='secret', private_user_id=3))
        db.session.add(PartyRoll(party_id=2, character_name='Other', result='d6: 2'))
        db.session.commit()
    assert posted == [('20', '**Ada**: d20: 14')]
    # A roll made from Discord is already in the channel.
    warden(game, 'wilderness', 'watch')
    assert len(posted) == 1
    warden(game, 'feed', on=False)
    with app.app_context():
        db.session.add(PartyRoll(party_id=1, character_name='Ada', result='d20: 3'))
        db.session.commit()
    assert len(posted) == 1


def test_the_feed_needs_a_bot_token(game):
    assert 'cannot post' in content(warden(game, 'feed', on=True))


def test_travel_toward_a_hex_of_the_partys_map(campaign):
    with campaign[0].app_context():
        row = PartyPresentation.query.filter_by(entry_id=2, party_id=1).one()
        row.travel = {'hex': '1,2', 'log': []}
        db.session.get(PointcrawlMap, 1).hex_grid = {
            'orientation': 'flat',
            'size': 60,
            'cols': 6,
            'rows': 6,
            'cells': {'3,3': {'name': 'Heronry'}},
        }
        db.session.commit()
    choices = warden(
        campaign, 'wilderness', 'travel', interaction_type=4, focused='destination', destination='hero'
    ).json['data']['choices']
    assert choices == [{'name': 'The Marsh: Hex 0404 · Heronry', 'value': '1:3,3'}]
    text = said(warden(campaign, 'wilderness', 'travel', destination='1:3,3'))
    assert 'Travel toward hex 0404 · Heronry on The Marsh' in text
    with campaign[0].app_context():
        travel = PartyPresentation.query.filter_by(entry_id=2, party_id=1).one().travel
        assert travel['goal'] == '3,3' and travel['log'][0]['by'] == 'warden'


def test_the_discord_page_lists_the_warden_procedures(game):
    html = game[0].test_client().get('/account/discord').get_data(as_text=True)
    section = html[html.index('id="discord-warden-commands-title"') :]
    assert '/warden bind' in section and '/warden roll' in section
    assert '/warden wilderness travel' in section and '/warden feed on:true' in section
    assert '/kw where' not in html and '/kw jobs' in html


def test_an_unconnected_account_gets_the_link_to_connect(game):
    for response in (command(game, 'party', user=555), warden(game, 'wilderness', 'watch', user=555)):
        assert 'Connect your Kettlewright account first: https://kw.example/account/discord' in content(response)


def test_the_warden_binds_and_rolls_with_warden(game):
    choices = warden(game, 'bind', interaction_type=4, focused='party', party='').json['data']['choices']
    assert [c['value'] for c in choices] == ['1']
    assert 'Only the party’s Warden' in content(warden(game, 'roll', user=PLAYER, kind='fate'))
    response = warden(game, 'roll', kind='fate', public=True)
    assert '**Warden** rolled' in content(response) and 'flags' not in response.json['data']
    panel = warden(game, 'roll').json['data']['components'][0]['components'][0]
    assert panel['custom_id'].startswith('kw:warden-roll:3:1:0:')  # Its buttons stay as they were.
