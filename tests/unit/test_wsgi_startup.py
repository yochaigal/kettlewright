"""Exercise production import order in a fresh process, outside pytest's imports."""

import os
from pathlib import Path
import subprocess
import sys


def run_wsgi(code, **env):
    """Run code in a fresh process with production's settings, as gunicorn --preload would load wsgi.py."""
    return subprocess.run(
        [sys.executable, '-c', code],
        cwd=Path(__file__).resolve().parents[2],
        env={
            **os.environ,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'USE_FLASK': 'False',
            'USE_REDIS': 'False',
            'FLASK_DEBUG': '0',
            **env,
        },
        capture_output=True,
        text=True,
        timeout=20,
    )


def test_preloaded_wsgi_patches_before_https_libraries():
    result = run_wsgi(
        '''
import warnings
import gunicorn.app.wsgiapp
from gevent.monkey import MonkeyPatchWarning
warnings.simplefilter('error', MonkeyPatchWarning)
from wsgi import application
from gevent import monkey
assert monkey.is_module_patched('ssl')
assert monkey.is_module_patched('socket')
from urllib3.util.ssl_ import create_urllib3_context
import ssl
context = create_urllib3_context()
assert context.minimum_version == ssl.TLSVersion.TLSv1_2
assert context.verify_mode == ssl.CERT_REQUIRED
assert context.check_hostname
assert application is not None
print('production TLS context OK')
'''
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'production TLS context OK' in result.stdout


def test_preloaded_workers_each_have_their_own_message_queue_id():
    # Several workers fork from the app gunicorn --preload built. With one shared host_id, each worker's Redis
    # listener skipped the others' events as its own, so a save reached only the pages on the worker that made it.
    result = run_wsgi(
        '''
import os
from wsgi import application
from app import socketio
master = socketio.server.manager.host_id
read, write = os.pipe()
pid = os.fork()
if pid == 0:
    os.write(write, socketio.server.manager.host_id.encode())
    os._exit(0)
worker = os.read(read, 64).decode()  # Waits for the child; gevent's own waitpid can miss one that ended at once.
assert worker and worker != master, (master, worker)
print('worker queue id OK')
''',
        USE_REDIS='True',
        REDIS_URL='redis://127.0.0.1:1/0',  # Never connected to: building the app opens no connection.
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'worker queue id OK' in result.stdout


def test_a_password_check_lets_the_worker_serve_others_meanwhile():
    result = run_wsgi(
        '''
from wsgi import application
import gevent
from app.models import User

user = User(username='mira')
served = []


def others():
    while True:
        served.append(1)
        gevent.sleep(0.001)


gevent.spawn(others)  # Runs only while the code below waits.
user.password = 'a long password'
after_hashing = len(served)
assert after_hashing > 1, after_hashing
assert user.verify_password('a long password')
assert len(served) > after_hashing + 1
assert not user.verify_password('another password')
'''
    )
    assert result.returncode == 0, result.stderr


def test_a_server_loads_what_it_may_never_use_when_it_is_used():
    """Each would hold memory in every worker from its start: import them in the function that needs them."""
    libraries = ['PIL', 'alembic', 'pypdf', 'redis', 'reportlab', 'requests', 'yaml']
    result = run_wsgi(f'import sys\nfrom wsgi import application\nprint([n for n in {libraries} if n in sys.modules])')
    assert (result.returncode, result.stdout.splitlines()[-1]) == (0, '[]'), result.stdout + result.stderr


def test_the_migration_commands_work_with_the_apps_a_container_and_a_developer_name(tmp_path):
    for app_name in ('', 'app:application'):  # entrypoint.sh names none, so Flask finds wsgi.py.
        database = tmp_path / f'{app_name[:3]}.sqlite'
        result = subprocess.run(
            [sys.executable, '-m', 'flask', 'db', 'heads'],
            cwd=Path(__file__).resolve().parents[2],
            env={
                **{key: value for key, value in os.environ.items() if key != 'FLASK_APP'},
                **({'FLASK_APP': app_name} if app_name else {}),
                'SQLALCHEMY_DATABASE_URI': f'sqlite:///{database}',
                'FLASK_DEBUG': '0',
            },
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert result.returncode == 0, result.stderr
        assert '(head)' in result.stdout


def test_only_the_about_page_loads_the_fork_ribbon(client):
    assert 'gh-fork-ribbon.min.css' in client.get('/about').text
    assert 'gh-fork-ribbon.min.css' not in client.get('/login').text


def test_the_garbage_collector_leaves_the_loaded_app_alone():
    result = run_wsgi('import gc\nfrom wsgi import application\nassert gc.get_freeze_count() > 100_000')
    assert result.returncode == 0, result.stderr
