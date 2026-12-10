"""The user guide (docs/guide/): every link leads to a file and heading."""

import re

import pytest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GUIDE = ROOT / 'docs' / 'guide'
LINK = re.compile(r'\]\(([^)\s]+)\)')
CODE = re.compile(r'^ *```.*?^ *```', re.M | re.S)  # Examples in code blocks aren't links.


def slug(heading):
    """GitHub's anchor for a heading."""
    return re.sub(r'[^\w\- ]', '', heading.strip().lower()).replace(' ', '-')


def links():
    for page in sorted(GUIDE.glob('*.md')):
        for url in LINK.findall(CODE.sub('', page.read_text(encoding='utf-8'))):
            if not url.startswith(('http://', 'https://')):
                yield page, url


def test_every_link_in_the_guide_leads_to_a_file_and_heading():
    broken = []
    for page, url in links():
        path, _, anchor = url.partition('#')
        target = (page.parent / path).resolve() if path else page
        if not target.exists():
            broken.append(f'{page.name}: {url}')
        elif anchor and target.suffix == '.md':
            headings = re.findall(r'^#+ (.*)$', target.read_text(encoding='utf-8'), re.M)
            if anchor not in {slug(h) for h in headings}:
                broken.append(f'{page.name}: {url} (no such heading)')
    assert not broken


# The guide in the app, at /guide (#602).


def guide_hrefs(html):
    content = html[html.index('class="rich-content guide-content"') : html.index('class="guide-footer"')]
    return re.findall(r'<a href="([^"]*)"', content)


def test_every_guide_page_shows_in_the_app_and_its_links_lead_somewhere(app_with_babel):
    client = app_with_babel.test_client()
    pages = {'/guide/': client.get('/guide/')}
    for path in sorted(GUIDE.glob('*.md')):
        if path.stem != 'README':
            pages[f'/guide/{path.stem}'] = client.get(f'/guide/{path.stem}')
    ids = {}
    for url, response in pages.items():
        assert response.status_code == 200, url
        html = response.get_data(as_text=True)
        ids[url] = set(re.findall(r'<h[1-6] id="([^"]+)"', html))
        assert 'This page is available in English only.' not in html
        assert f'href="https://github.com/yochaigal/kettlewright/edit/main/docs/guide/' in html
    for url, response in pages.items():
        for href in guide_hrefs(response.get_data(as_text=True)):
            assert href.startswith(('/guide', 'https://', '#')), (url, href)
            if href.startswith('/guide'):
                target, _, anchor = href.partition('#')
                assert target in pages, (url, href)
                assert not anchor or anchor in ids[target], (url, href)


def test_the_guide_index_lists_the_pages_and_pages_lead_back_to_it(app_with_babel):
    client = app_with_babel.test_client()
    index = client.get('/guide/').get_data(as_text=True)
    assert 'href="/guide/getting-started"' in index and 'href="/guide/walkthrough"' in index
    assert 'class="guide-breadcrumb"' not in index
    page = client.get('/guide/maps').get_data(as_text=True)
    crumb = page[page.index('class="guide-breadcrumb"') :]
    assert 'href="/guide/"' in crumb[: crumb.index('</nav>')] and '>Maps</span>' in crumb
    assert '› Maps' not in page[page.index('guide-content') :]  # GitHub's breadcrumb line is dropped.
    assert 'id="fog-of-war"' in page
    # Links out of the guide (the README, docs/) go to GitHub.
    assert 'href="https://github.com/yochaigal/kettlewright/blob/main/README.md"' in index


def test_the_guide_is_open_to_everyone_and_in_the_top_bar(app_with_babel):
    html = app_with_babel.test_client().get('/about').get_data(as_text=True)
    assert 'href="/guide/"' in html
    assert 'aria-current="page"> guide' in app_with_babel.test_client().get('/guide/tools').get_data(as_text=True)


def test_only_guide_pages_and_recordings_are_served(app_with_babel):
    client = app_with_babel.test_client()
    for url in (
        '/guide/nope',
        '/guide/README',
        '/guide/..%2F..%2FREADME',
        '/guide/videos/missing.webm',
        '/guide/videos/..%2Fmaps.md',
        '/guide/videos/x.mp4',
        '/guide/Maps',
    ):
        assert client.get(url).status_code == 404, url


@pytest.fixture
def small_guide(tmp_path, monkeypatch):
    """A guide of its own: an index, a page with a recording, and a Spanish translation."""
    from app.lib import guide

    root = tmp_path
    folder = root / 'docs' / 'guide'
    (folder / 'videos').mkdir(parents=True)
    (folder / 'es').mkdir()
    (folder / 'README.md').write_text('# Guide\n\n[Steps](steps.md#two)\n')
    (folder / 'steps.md').write_text(
        '# Steps\n\n[Guide](README.md) › Steps\n\n## Two\n\n▶ [Watch: two](videos/two.webm)\n\n'
        '[gone](videos/gone.webm) and [code](../../app/x.py) and [docs](..)\n<script>alert(1)</script>\n'
    )
    (folder / 'videos' / 'two.webm').write_bytes(b'\x1aE\xdf\xa3 webm')
    (folder / 'es' / 'steps.md').write_text('# Pasos\n\n## Dos\n\n[Guía](README.md)\n')
    monkeypatch.setattr(guide, 'ROOT', root)
    monkeypatch.setattr(guide, 'GUIDE', folder)
    monkeypatch.setattr(guide, 'VIDEOS', folder / 'videos')
    return folder


def test_a_recording_link_plays_in_the_page(app_with_babel, small_guide):
    client = app_with_babel.test_client()
    html = client.get('/guide/steps').get_data(as_text=True)
    figure = re.search(r'<figure class="guide-video">(.*?)</figure>', html).group(1)
    assert figure.startswith('<video src="/guide/videos/two.webm" controls')
    assert 'muted' in figure and '<figcaption>Watch: two</figcaption>' in figure
    content = html[html.index('guide-content') : html.index('guide-footer')]
    assert '<script>' not in content
    # A missing recording, or a repository path that isn't there, is plain text rather than a broken link.
    assert '<a>' not in content and '<p>gone and code and ' in content
    assert 'href="https://github.com/yochaigal/kettlewright/tree/main/docs"' in content
    video = client.get('/guide/videos/two.webm')
    assert video.status_code == 200 and video.mimetype == 'video/webm'
    assert video.data.startswith(b'\x1aE\xdf\xa3')


def test_a_translated_page_is_shown_in_the_readers_language(app, small_guide):
    from flask_babel import Babel
    from app import get_locale

    Babel(app, locale_selector=get_locale)
    client = app.test_client()
    spanish = client.get('/guide/steps?lang=es').get_data(as_text=True)
    assert 'id="dos"' in spanish and 'Pasos' in spanish and 'href="/guide/"' in spanish
    assert 'docs/guide/es/steps.md' in spanish  # Its edit link opens the translation.
    assert 'Esta página solo está disponible en inglés.' not in spanish
    index = client.get('/guide/?lang=es').get_data(as_text=True)
    assert 'Esta página solo está disponible en inglés.' in index
