"""The user guide (docs/guide/*.md) shown in the app at /guide (#602).

The Markdown files stay the one source: contributors edit them on GitHub and the app shows them as they are.
Links between pages become /guide/<page>, links elsewhere in the repository go to GitHub, and a link to a
recording in docs/guide/videos/ becomes a player. A translation, when someone writes one, goes in
docs/guide/<language>/<page>.md; until then a page is shown in English."""

from __future__ import annotations

import re
from pathlib import Path, PurePosixPath

import bleach
import mistune
from flask import url_for
from markupsafe import Markup

from app.lib.rich_content import TAGS
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
GUIDE = ROOT / 'docs' / 'guide'
VIDEOS = GUIDE / 'videos'
REPOSITORY = 'https://github.com/yochaigal/kettlewright'
INDEX = 'README'
NAME = re.compile(r'[a-z0-9][a-z0-9-]*')
BREADCRUMB = re.compile(r'^\[[^\]]*\]\(README\.md\) ›.*\n+', re.M)  # The GitHub breadcrumb; the page has its own.
TITLE = re.compile(r'^# +(.+?) *$', re.M)
VIDEO_URL = re.compile(r'/guide/videos/[a-z0-9][a-z0-9-]*\.webm')


def page_names() -> set[str]:
    """The guide's pages, by name: README is the index."""
    return {path.stem for path in GUIDE.glob('*.md') if path.stem == INDEX or NAME.fullmatch(path.stem)}


def video_path(name: str) -> Path | None:
    """A recording in docs/guide/videos/, or None."""
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]*\.webm', name):
        return None
    path = VIDEOS / name
    return path if path.is_file() else None


def page_url(name: str, anchor: str = '') -> str:
    url = url_for('guide.index') if name == INDEX else url_for('guide.page', name=name)
    return url + ('#' + anchor if anchor else '')


def heading_id(text: str) -> str:
    """GitHub's anchor for a heading, so links written for GitHub (page.md#heading) work here too."""
    plain = re.sub(r'<[^>]+>', '', text)
    return re.sub(r'[^\w\- ]', '', plain.strip().lower()).replace(' ', '-')


class GuideRenderer(mistune.HTMLRenderer):
    def __init__(self, folder: Path) -> None:
        super().__init__(escape=False)
        self.folder = folder  # The page's own folder, which relative links start from.

    def heading(self, text: str, level: int, **attrs: Any) -> str:
        return f'<h{level} id="{heading_id(text)}">{text}</h{level}>\n'

    def link(self, text: str, url: str, title: str | None = None) -> str:
        destination = self.destination(url)
        return super().link(text, destination, title) if destination else text

    def destination(self, url: str) -> str:
        if url.startswith(('http://', 'https://', '#')):
            return url
        path, _, anchor = url.partition('#')
        target = (self.folder / path).resolve()
        if target.suffix == '.md' and target.parent in (GUIDE, self.folder) and target.stem in page_names():
            return page_url(target.stem, anchor)
        if target.parent in (VIDEOS, self.folder / 'videos') and video_path(target.name):
            return url_for('guide.video', name=target.name)
        if target.is_relative_to(ROOT) and target.exists():
            kind = 'tree' if target.is_dir() else 'blob'
            relative = PurePosixPath(*target.relative_to(ROOT).parts)
            return f'{REPOSITORY}/{kind}/main/{relative}' + ('#' + anchor if anchor else '')
        return ''  # Nowhere to go: the text stays, without a link.

    def paragraph(self, text: str) -> str:
        # "▶ [Watch: …](videos/x.webm)" on a line of its own plays here.
        video = re.fullmatch(r'(?:▶\s*)?<a href="(/guide/videos/[^"]+)">([^<]*)</a>', text.strip())
        if video:
            src, caption = video.groups()
            return (
                f'<figure class="guide-video"><video src="{src}" controls muted playsinline preload="metadata">'
                f'</video><figcaption>{caption}</figcaption></figure>\n'
            )
        return super().paragraph(text)


def clean(html: str) -> str:
    def attribute(tag: str, name: str, value: str) -> bool:
        if tag == 'a' and name == 'href':
            return value.startswith(('http://', 'https://', '#', '/guide'))
        if tag in {'h1', 'h2', 'h3', 'h4', 'h5', 'h6'} and name == 'id':
            return bool(re.fullmatch(r'[\w-]+', value))
        if tag == 'figure':
            return name == 'class' and value == 'guide-video'
        if tag == 'video':
            return name in {'controls', 'muted', 'playsinline', 'preload'} or (
                name == 'src' and bool(VIDEO_URL.fullmatch(value))
            )
        return False

    html = bleach.clean(
        html,
        tags=TAGS | {'video', 'figure', 'figcaption'},
        attributes=attribute,
        protocols=['http', 'https'],
        strip=True,
    )
    # External links open beside the app; links inside the guide stay in the tab.
    return re.sub(r'<a href="(https?://[^"]+)"', r'<a href="\1" target="_blank" rel="noopener noreferrer"', html)


def source(name: str, locale: str = 'en') -> tuple[Path | None, bool]:
    """The page's Markdown file, in the reader's language when there is one, and whether it is that language."""
    for folder in ([GUIDE / locale] if locale and locale != 'en' else []) + [GUIDE]:
        path = folder / f'{name}.md'
        if path.is_file():
            return path, folder != GUIDE or locale in (None, '', 'en')
    return None, False


def load(name: str, locale: str = 'en') -> dict[str, Any] | None:
    """The page as {'title', 'html', 'file', 'translated'}, or None for no such page."""
    if name not in page_names():
        return None
    path, translated = source(name, locale)
    if path is None:
        return None
    text = BREADCRUMB.sub('', path.read_text(encoding='utf-8'), count=1)
    title = TITLE.search(text)
    markdown = mistune.create_markdown(renderer=GuideRenderer(path.parent), plugins=['strikethrough', 'table'])
    return {
        'name': name,
        'title': title.group(1) if title else name,
        'html': Markup(clean(str(markdown(text)))),
        'file': PurePosixPath(*path.relative_to(ROOT).parts),
        'translated': translated,
    }
