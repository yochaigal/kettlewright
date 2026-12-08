"""The user guide (docs/guide/): every link leads to a file and heading."""
import re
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
