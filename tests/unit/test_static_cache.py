"""Versioned static URLs (app/static_cache.py)."""

import json
import re
from html import unescape

from flask import Response, render_template_string

from app.static_cache import ModuleGraph


def test_templates_version_static_files_and_modules_but_not_folders(app):
    with app.test_request_context():
        html = render_template_string(
            "{{ url_for('static', filename='images/portraits/beast/beast1.png') }} "
            "{{ url_for('static', filename='src/js/monsters.js') }} "
            "{{ url_for('static', filename='vendor/markdown/turndown.js') }} "
            "{{ url_for('static', filename='vendor/dice-box-threejs/dice-box-threejs.es.js') }} "
            "{{ url_for('static', filename='images/portraits/') }} "
            "{{ url_for('static', filename='no/such/file.png') }}"
        )
    image, module, imported, other_script, folder, missing = html.split()
    assert re.fullmatch(r'/static/images/portraits/beast/beast1\.png\?v=[0-9a-f]{10}', image)
    assert re.fullmatch(r'/static/src/js/monsters\.js\?v=[0-9a-f]{10}', module)
    # A library a module imports is a module too; a script no module imports keeps its plain URL.
    assert re.fullmatch(r'/static/vendor/markdown/turndown\.js\?v=[0-9a-f]{10}', imported)
    assert other_script == '/static/vendor/dice-box-threejs/dice-box-threejs.es.js'
    assert folder == '/static/images/portraits/'
    assert missing == '/static/no/such/file.png'


def test_only_the_current_version_is_cached_for_long(app, client):
    with app.test_request_context():
        url = render_template_string("{{ url_for('static', filename='images/portraits/beast/beast1.png') }}")
    current = client.get(url)
    assert current.status_code == 200 and current.headers['Cache-Control'] == 'public, max-age=31536000, immutable'
    current.close()
    for other in (
        '/static/images/portraits/beast/beast1.png',
        '/static/images/portraits/beast/beast1.png?v=0000000000',
    ):
        response = client.get(other)
        assert response.status_code == 200 and 'max-age=31536000' not in response.headers.get('Cache-Control', '')
        response.close()
    module = client.get('/static/src/js/monsters.js?v=anything')
    assert 'max-age=31536000' not in module.headers.get('Cache-Control', '')
    module.close()


def test_module_graph_reads_every_kind_of_relative_import(tmp_path):
    js = tmp_path / 'src' / 'js'
    (js / 'parts').mkdir(parents=True)
    (tmp_path / 'vendor').mkdir()
    (js / 'main.js').write_text(
        "import a from './a.js';\nimport { b, c } from \"./parts/b.js\";\nimport * as d from './d.js';\n"
        "import './side.js';\nexport * from './e.js';\nexport { f } from './f.js';\n"
        "import lib from '../../vendor/lib.js';\nimport missing from './missing.js';\nimport x from '#kettlewright';\n"
        "const later = () => import('./lazy.js');\n"
    )
    for name in ('a', 'd', 'side', 'e', 'f', 'lazy'):
        (js / f'{name}.js').write_text('export default 1;\n')
    (js / 'parts' / 'b.js').write_text("import a from '../a.js';\nexport const b = a, c = 2;\n")
    (tmp_path / 'vendor' / 'lib.js').write_text('export default 3;\n')
    graph = ModuleGraph(str(tmp_path))
    graph.refresh()
    assert graph.static['src/js/main.js'] == tuple(
        sorted(
            [
                'src/js/a.js',
                'src/js/parts/b.js',
                'src/js/d.js',
                'src/js/side.js',
                'src/js/e.js',
                'src/js/f.js',
                'vendor/lib.js',
            ]
        )
    )
    assert graph.dynamic['src/js/main.js'] == ('src/js/lazy.js',)
    assert graph.static['src/js/parts/b.js'] == ('src/js/a.js',)
    assert 'vendor/lib.js' in graph.static  # what a module imports is a module
    # A page maps what its entries can load, and preloads what they load right away (static imports).
    mapped, preloaded = graph.reach(frozenset({'src/js/main.js'}))
    assert 'src/js/lazy.js' in mapped and 'src/js/lazy.js' not in preloaded and 'src/js/parts/b.js' in preloaded
    assert graph.reach(frozenset({'src/js/parts/b.js'}))[1] == ('src/js/a.js', 'src/js/parts/b.js')
    # A changed module is read again.
    (js / 'a.js').write_text("import d from './d.js';\nexport default d;\n")
    graph.refresh()
    assert graph.static['src/js/a.js'] == ('src/js/d.js',)
    assert graph.reach(frozenset({'src/js/parts/b.js'}))[1] == ('src/js/a.js', 'src/js/d.js', 'src/js/parts/b.js')


def page_map(html):
    return json.loads(unescape(re.search(r'<script type="importmap">(.*?)</script>', html, re.S)[1]))['imports']


def test_pages_map_their_modules_to_their_versions_and_preload_them(app, client):
    html = client.get('/login').get_data(as_text=True)
    imports = page_map(html)
    assert imports['#kettlewright']  # the page's own entries stay
    modules = {url: versioned for url, versioned in imports.items() if url.startswith('/static/')}
    assert all(versioned == url + '?v=' + versioned.rsplit('=', 1)[1] for url, versioned in modules.items())
    # Each module the page loads, and everything it imports, appears once, with the URL its import map gives.
    scripts = re.findall(r'<script\b[^>]*\btype="module"[^>]*\bsrc="([^"]+)"', html)
    preloads = re.findall(r'<link rel="modulepreload" href="([^"]+)">', html)
    assert scripts and set(scripts) <= set(preloads) and len(preloads) == len(set(preloads))
    assert set(preloads) <= set(modules.values())
    assert html.index('<script type="importmap">') < html.index('modulepreload') < html.index('type="module"')
    # No module can be reached under a second URL: whatever a mapped module imports is mapped too.
    graph = ModuleGraph(app.static_folder)
    graph.refresh()
    names = {url.removeprefix('/static/') for url in modules}
    assert all(set(graph.static[name] + graph.dynamic[name]) <= names for name in names)
    assert '/static/src/js/warden_dice.js' not in modules  # only what this page can load


def test_current_module_versions_are_cached_and_pages_without_a_map_are_left_alone(app, client):
    with app.test_request_context():
        url = render_template_string("{{ url_for('static', filename='src/js/monsters.js') }}")
    module = client.get(url)
    assert module.headers['Cache-Control'] == 'public, max-age=31536000, immutable'
    module.close()
    # A fragment (HTMX) lands in a page that has the map; a map that isn't JSON is left to the browser.
    link_modules = next(hook for hook in app.after_request_funcs[None] if hook.__name__ == 'link_modules')
    for html in (
        '<p>Fragment</p><script type="module" src="/static/src/js/monsters.js"></script>',
        '<script type="importmap">{not json</script><script type="module" src="/static/src/js/monsters.js"></script>',
    ):
        with app.test_request_context():
            assert link_modules(Response(html, mimetype='text/html')).get_data(as_text=True) == html


def test_the_scripts_every_page_runs_come_from_the_site_itself(client):
    """A script from another site could do anything the person logged in can."""
    html = client.get('/login').get_data(as_text=True)
    scripts = re.findall(r'<script\b[^>]*\bsrc="([^"]+)"', html)
    assert scripts and all(src.startswith('/static/') for src in scripts), scripts
    for name in ('htmx/htmx.min.js', 'socket.io-client/socket.io.min.js', 'sweetalert2/sweetalert2.all.min.js'):
        assert any(src.startswith(f'/static/vendor/{name}?v=') for src in scripts), name
        assert client.get(f'/static/vendor/{name}').mimetype == 'text/javascript'
    assert '"/static/vendor/alpinejs/module.esm.min.js?v=' in html


def test_each_page_gets_the_modules_of_its_own_scripts(app):
    link_modules = next(hook for hook in app.after_request_funcs[None] if hook.__name__ == 'link_modules')

    def modules(script, path='', extra=''):
        html = (
            f'<script type="importmap">{{}}</script><script type="module" src="{path}/static/{script}"></script>{extra}'
        )
        with app.test_request_context(environ_overrides={'SCRIPT_NAME': path}):
            return page_map(link_modules(Response(html, mimetype='text/html')).get_data(as_text=True))

    dice, monsters = modules('src/js/warden_dice.js'), modules('src/js/monsters.js')
    assert '/static/src/js/warden_dice.js' in dice and '/static/src/js/warden_dice.js' not in monsters
    assert modules('src/js/warden_dice.js') == dice  # Kept, once made for these scripts.
    assert modules('src/js/warden_dice.js', extra='<code>import("some/article.js")</code>') == dice
    # Under another path, that path's addresses.
    assert modules('src/js/warden_dice.js', path='/cairn') == {'/cairn' + url: '/cairn' + dice[url] for url in dice}
