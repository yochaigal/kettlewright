"""#580: the reader chooses the site's fonts on the Account page; the browser keeps the choice, like dark mode."""
import re
from pathlib import Path

import sass

from app.models import User, db
from tests.helpers import login

FONTS = ['classic', 'book', 'plain', 'readable']


def account_page(app):
    with app.app_context():
        db.session.add(User(id=1, username='ann', email='a@example.com'))
        db.session.commit()
    return login(app.test_client(), 1).get('/account').get_data(as_text=True)


def test_the_account_page_offers_four_fonts_each_drawn_in_its_own(app_with_babel):
    html = account_page(app_with_babel)
    section = html[html.index('id="account-font-title"'):]
    section = section[:section.index('</section>')]
    assert re.findall(r'name="kw-font" value="(\w+)"', section) == FONTS
    assert re.findall(r'class="font-option font-sample" data-font="(\w+)"', section) == FONTS
    assert 'value="classic" checked' in section and section.count('checked') == 1   # Until the browser says otherwise.
    assert 'src/js/font-choice.js' in html


def test_every_page_applies_the_stored_font_before_it_is_drawn(app_with_babel):
    html = account_page(app_with_babel)
    head = html[:html.index('</head>')]
    script = head[head.index("localStorage.getItem('kw-font')") - 40:]
    assert "['book', 'plain', 'readable']" in script and "setAttribute('data-font'" in script
    assert 'family=Atkinson+Hyperlegible' in head and 'family=Source+Sans+3' in head and 'family=Vollkorn' in head


def test_the_fonts_are_one_setting_each_and_keep_their_quotes():
    css = sass.compile(filename='app/static/src/scss/main.scss')
    for font in FONTS[1:]:
        assert f':root[data-font="{font}"], .font-sample[data-font="{font}"]' in css
    assert '--kw-text-font: "Source Sans 3"' in css            # Unquoted, a name with a digit is invalid CSS.
    assert 'html[lang="ru"] .font-sample[data-font="classic"]' in css
    # No stylesheet names Averia outside the settings, so every choice reaches every page.
    for path in [p for p in Path('app/static/src').rglob('*') if p.is_file() and p.suffix in ('.css', '.scss')]:
        text = path.read_text(encoding='utf-8')
        if path.name == 'main.scss':
            text = text[:text.index('// Fonts (#580)')] + text[text.index('/* Terms of Service'):]
        if path.name == 'board-modals.scss':   # The standalone board page: the setting, Averia when it isn't there.
            text = text.replace('var(--kw-heading-font, "Averia Libre"', '')
        assert not re.search(r'font-family:[^;]*Averia', text), path
