"""Shared components (components.scss): every tab bar is .kw-tabs, every view or kind switch is .kw-switch."""

import re
from pathlib import Path

from app.assets import STYLESHEETS
from tests.unit.test_modals import live_templates


def test_every_tab_bar_uses_the_shared_tabs():
    bars = []
    for path in live_templates():
        text = path.read_text()
        for tag in re.findall(r'<(?:div|nav)\b[^>]*(?:role="tablist"|class="[^"]*edition-tabs)[^>]*>', text):
            if 'aria-orientation="vertical"' in tag:
                continue  # The party page's sidebar: a list of sections, not a bar of tabs.
            if 'id="board-docs-tabs"' in tag:
                continue  # The whiteboard's open articles: documents to close, on a page without the site's styles.
            bars.append((str(path), 'kw-tabs' in tag))
    assert len(bars) >= 4 and all(shared for _, shared in bars), bars


def test_view_and_kind_switches_use_the_shared_switch():
    new_map = Path('app/templates/campaigns/new_map.html').read_text()
    assert 'class="kw-switch map-kind-choice"' in new_map


def test_the_components_are_bundled_and_defined_once():
    assert 'components.scss' in STYLESHEETS['scss_all'][1]
    styles = '\n'.join(
        p.read_text() for p in [*Path('app/static/src/scss').glob('*.scss'), *Path('app/static/src/css').glob('*.css')]
    )
    # The old per-page tab looks are gone: only the shared components draw tabs and switches.
    assert 'border-bottom: 3px solid transparent' not in styles
    assert '.campaigns-view-switch a[aria-current' not in styles and '.map-kind-choice input:checked' not in styles


def test_buttons_chips_and_labels_come_from_the_shared_tokens():
    """_tokens.scss defines the action button, the chip and the section label; the stylesheets build on it."""
    tokens = Path('app/static/src/scss/_tokens.scss').read_text()
    for mixin in (
        '@mixin kw-label',
        '@mixin kw-button(',
        '@mixin kw-button-primary',
        '@mixin kw-button-danger',
        '@mixin kw-chip',
    ):
        assert mixin in tokens
    for sheet in ('components', 'sheet-clean', 'cards', 'main'):
        assert "@import 'tokens'" in Path(f'app/static/src/scss/{sheet}.scss').read_text(), sheet
    clean = Path('app/static/src/scss/sheet-clean.scss').read_text()
    # The party page and sheet no longer draw their actions as pills or 8px boxes of their own.
    assert 'border: 1px solid $hairline; border-radius: 8px; box-shadow' not in clean and 'kw-button(compact)' in clean
    campaigns = Path('app/static/src/css/campaigns.css').read_text()
    assert '.campaign-lobby .section-button {display' not in campaigns  # Drawn by components.scss now.


def test_the_shared_stylesheets_compile():
    import sass

    for name in ('components', 'sheet-clean', 'cards', 'main', 'tools', 'board-modals'):
        css = sass.compile(filename=f'app/static/src/scss/{name}.scss', include_paths=['app/static/src/scss'])
        assert css, name
