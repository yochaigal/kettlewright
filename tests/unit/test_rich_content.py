"""Sanitizing and rendering of rich content (nh3), and the caches in front of it."""

from app.lib import rich_content
from app.lib.rich_content import RICH_PREFIX, clean_html, render_content, render_inline


def test_clean_html_keeps_the_allow_list_and_the_text_of_removed_tags():
    html = (
        '<p style="color:red" onclick="x()">Hi <script>evil()</script><span>there</span></p>'
        '<a href="javascript:x()">bad</a><a href="https://example.com" title="t">good</a>'
        '<img src="https://example.com/a.png" alt="A" width="9"><img src="ftp://example.com/b.png">'
        '<h2 id="kw-h-ok">Ok</h2><h3 id="other">No id</h3><!-- note -->'
    )
    cleaned = clean_html(html)
    assert '<p>Hi evil()there</p>' in cleaned
    assert '<a>bad</a>' in cleaned and '<a href="https://example.com">good</a>' in cleaned
    assert '<img src="https://example.com/a.png" alt="A">' in cleaned and 'ftp:' not in cleaned
    assert '<h2 id="kw-h-ok">Ok</h2>' in cleaned and '<h3>No id</h3>' in cleaned
    assert 'note' not in cleaned and 'style' not in cleaned and 'onclick' not in cleaned


def test_internal_links_need_to_be_known():
    html = '<a href="/party/1/materials/2">known</a><a href="/party/1/materials/3">unknown</a>'
    assert clean_html(html, {'/party/1/materials/2'}) == '<a href="/party/1/materials/2">known</a><a>unknown</a>'


def test_removed_block_tags_leave_the_words_apart():
    """bleach left a line break where it removed a block tag; old rich text (<div> lines) depends on it."""
    assert clean_html('<div>One</div><div>Two</div>') == 'One\nTwo'
    assert str(render_content(RICH_PREFIX + '<div>One</div><div>Two</div>')) == 'One\nTwo'
    assert str(render_inline('<p>First</p><p><strong>Second</strong></p>')) == 'First\n<strong>Second</strong>'
    assert str(render_inline('# Title\n\nBody *text*.')) == 'Title\n\nBody <em>text</em>.'


def test_a_removed_block_tag_inside_a_paragraph_keeps_the_words_in_it():
    """By HTML's rules a <div> closes the paragraph it is in; bleach removed it before that, and so do we."""
    assert str(render_content('Before <div>inside</div> after')) == '<p>Before \ninside after</p>\n'
    assert clean_html('<p>Keep <div title="a>b">this</div> together</p>') == '<p>Keep \nthis together</p>'
    assert str(render_content('One <dialog open>two</dialog> three')) == '<p>One \ntwo three</p>\n'
    assert str(render_content('<template>Shown</template> too')) == '<p>Shown too</p>\n'
    assert str(render_inline('Name <div>x</div> y')) == 'Name \nx y'


def test_links_get_rel_and_lose_bad_addresses():
    rendered = str(render_content('[site](https://example.com) and <a href="javascript:x()">bad</a>'))
    assert '<a href="https://example.com" rel="nofollow noopener noreferrer">site</a>' in rendered
    assert '>bad<' not in rendered and 'bad' in rendered and '<a>' not in rendered


def test_bare_web_addresses_still_become_links():
    rendered = str(render_content('Visit example.com today, or https://example.org/x.'))
    assert '<a href="http://example.com" rel="nofollow noopener noreferrer">example.com</a>' in rendered
    assert '<a href="https://example.org/x" rel="nofollow noopener noreferrer">https://example.org/x</a>' in rendered
    assert '<a' not in str(render_content('`example.com` in code'))


def test_render_inline_plain_words_skip_markdown():
    assert str(render_inline('  Ada Vell  ')) == 'Ada Vell'
    assert str(render_inline('He said "hi"')) == 'He said "hi"'
    assert str(render_inline('**Bold** name')) == '<strong>Bold</strong> name'
    assert str(render_inline('Tom & <b>Jerry</b> <i onclick="x()">x</i>')) == 'Tom &amp; <b>Jerry</b> <i>x</i>'
    assert str(render_inline('[link](https://example.com)')) == 'link'
    assert str(render_inline('-')) == '' and str(render_inline('---')) == ''  # a list item, a rule
    assert str(render_inline('- item')) == 'item' and str(render_inline('1. First')) == 'First'
    assert str(render_inline('    code')) == '<code>code</code>'
    assert str(render_inline('-1 STR')) == '-1 STR' and str(render_inline('')) == ''


def test_references_only_matter_for_links():
    references = {'Mill': '/party/1/materials/3'}
    assert '<a href="/party/1/materials/3"' in str(render_content('The [[Mill]] burns', references))
    assert str(render_content('The [[Mill]] burns')) == '<p>The Mill burns</p>\n'
    assert str(render_content('No links here', references)) == '<p>No links here</p>\n'


def test_rendering_is_cached_only_for_short_texts():
    rich_content._cached_render.cache_clear()
    render_content('Cached *once*')
    render_content('Cached *once*')
    assert rich_content._cached_render.cache_info().hits == 1
    long = 'word ' * (rich_content.CACHED_TEXT_LIMIT // 4)
    render_content(long)
    render_content(long)
    assert rich_content._cached_render.cache_info().currsize == 1
    # Equal references (each page builds its own dict) are kept once for all the cached texts that use them.
    rich_content._shared.cache_clear()
    first, second = ({'A': '/party/1/materials/1', 'B': '/party/1/materials/2'} for _ in range(2))
    render_content('[[A]] one', first)
    render_content('[[A]] two', second)
    assert rich_content._shared.cache_info().hits == 1
