"""Templates compiled once for each language, with their words already in them (app/templating.py)."""

import re
from dataclasses import replace

import pytest
from werkzeug.routing import BuildError

from app.templating import MAX_SETS
from kettlewright import system, use_system

# What the app's templates do with their words and links.
TEMPLATES = [
    "{{ _('Close') }} & {{ _('Hello %(name)s', name=who) }}",
    "{{ _('%(num)s characters', num='<3>') }} {{ _('%(num)s characters', num=who|length) }}",
    '<a title="{{ _("Close") }}" href="{{ url_for("main.tools", tab="a&b") }}">{{ pgettext("season", "Spring") }}</a>',
    "{{ {'close': _('Close'), 'who': who}|tojson }} {{ _('Close')|tojson }} {{ (_('Close') ~ '!')|upper }}",
    "{% set title = _('Close') %}{{ title }} {{ _('Close') if who else _('Rest') }} {{ _(label) }}",
    "{% for _ in 'ab' %}{{ _ }}{% endfor %}{% macro bold(url_for) %}<b>{{ url_for }}</b>{% endmacro %}{{ bold('x') }}",
    "{% trans name=who %}Hello {{ name }}{% endtrans %} {{ ngettext('%(num)d day', '%(num)d days', 2) }}",
    "{{ modal_close() }} {{ modal_close(alpine='hide()', id=who) }} {{ stylesheet('scss_all') }}",
    "{{ kettlewright_importmap() }} {{ kettlewright_importmap({who: 'x.js'}) }} {{ kettlewright_manifest() }}",
    "{{ generator_labels()|tojson }} {{ generator_labels().Forest }} {{ {who: generator_labels()}|tojson }}",
    "{{ url_for('static', filename='src/js/main.js') }} {{ url_for('main.index', _external=True) }}",
    "{{ '100%' }} {{ _('100%%') }}",
]


@pytest.mark.parametrize('source', TEMPLATES)
def test_a_template_writes_the_same_with_its_words_in_it(app, source):
    for language in ('en', 'es', 'ru'):
        with app.test_request_context(f'/?lang={language}'):
            as_jinja = app.jinja_env.from_string(source)  # Only the sets for each language put the words in.
            with_words = app.jinja_env.for_page().from_string(source)
            for who in ('Ada <3>', '', '100%'):
                assert with_words.render(who=who, label='Close') == as_jinja.render(who=who, label='Close')


def test_words_and_links_are_text_in_the_template(app):
    source = """<a href="{{ url_for('main.tools') }}">{{ _('Close') }}</a> {{ _('Hello %(name)s', name=who) }}"""
    with app.test_request_context('/?lang=es'):
        known = app.jinja_env.for_page()
        page, mail = known.compile(source, 'page.html', raw=True), known.compile(source, 'mail.txt', raw=True)
    assert """'<a href="/tools/">Cerrar</a> '""" in page and "Markup('Hello %(name)s')" in page
    assert """'<a href="/tools/">Cerrar</a> '""" in mail and 'Markup(' not in mail
    for code in (page, mail):
        assert "resolve('who')" in code and "resolve('_')" not in code and "resolve('url_for')" not in code


@pytest.mark.parametrize('call, error', [("_('Hello %(name)s')", KeyError), ("url_for('no.page')", BuildError)])
def test_what_can_t_be_written_fails_only_where_it_is(app, call, error):
    with app.test_request_context('/'):
        template = app.jinja_env.for_page().from_string('{% if who %}{{ ' + call + ' }}{% endif %}ok')
        assert template.render() == 'ok'
        with pytest.raises(error):
            template.render(who='Ada')


def test_a_link_that_depends_on_the_visit_is_never_kept(app):
    """The first visitor's Host header would be in everyone's links."""
    source = "{{ url_for('main.index', _external=True) }} {{ url_for('.index') }}"
    with app.test_request_context('/', headers={'Host': 'someone.example'}):
        template = app.jinja_env.for_page().from_string(source)
        assert template.render() == 'http://someone.example/ /'
    with app.test_request_context('/guide/', headers={'Host': 'kettlewright.example'}):
        assert template.render() == 'http://kettlewright.example/ /guide/'


def test_each_game_system_has_its_own_templates(app, client):
    def key_on_the_page():
        return re.search(r'<script id="game-system"[^>]*>{"key": "(\w+)"', client.get('/about').text)[1]

    assert key_on_the_page() == 'cairn'
    with use_system(replace(system(), key='grim')):
        assert key_on_the_page() == 'grim'
    assert key_on_the_page() == 'cairn'


def test_each_language_and_path_has_its_own_templates(app, client):
    def about(language, path=''):
        page = client.get(f'/about?lang={language}', environ_overrides={'SCRIPT_NAME': path})
        return page.get_data(as_text=True)

    app.jinja_env.sets.clear()
    for _ in range(2):
        assert 'Acerca de' in about('es') and 'Acerca de' not in about('en')
        assert 'href="/cairn/tools/"' in about('es', '/cairn') and '/cairn/tools/' not in about('es')
    sets = lambda: {(language, path) for language, path, _ in app.jinja_env.sets}
    assert sets() == {('es', ''), ('en', ''), ('es', '/cairn')}
    with app.app_context():  # A message, written outside a request.
        app.jinja_env.get_template('auth/email/mfa.txt')
    assert ('en', None) in sets()
    for number in range(MAX_SETS + 1):
        with app.test_request_context('/', environ_overrides={'SCRIPT_NAME': f'/{number}'}):
            app.jinja_env.get_template('auth/email/mfa.txt')
    assert len(app.jinja_env.sets) <= MAX_SETS
