"""The deploy script (docker-image.yml) and the image's entrypoint, run with stand-ins for docker, flask and gunicorn."""

import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]

# Containers are files in $STATE named after them, holding their image. Images named in $BROKEN never answer.
DOCKER = r"""#!/bin/sh
echo "$@" >> "$STATE/calls"
command="$1"; shift
case "$command" in
  ps) [ -e "$STATE/kettlewright" ] && echo abc123 ;;
  inspect) cat "$STATE/kettlewright" ;;
  run)
    while [ "$1" != "--name" ]; do shift; done
    for image; do :; done
    echo "$image" > "$STATE/$2"
    case " $BROKEN " in *" start:$image "*) exit 125 ;; esac ;;
  exec) case " $BROKEN " in *" $(cat "$STATE/$1") "*) exit 1 ;; esac ;;
  rm) [ "$1" = "-f" ] && shift; rm "${STATE:?}/${1:?}" ;;
  rename) mv "$STATE/$1" "$STATE/$2" ;;
  pull) [ -z "$OFFLINE" ] ;;
esac
"""
LATEST = 'yochaigal/kettlewright:latest'


def stand_in(folder, name, text):
    folder.mkdir(exist_ok=True)
    (folder / name).write_text(text)
    (folder / name).chmod(0o755)


@pytest.fixture
def deploy(tmp_path):
    workflow = yaml.safe_load((ROOT / '.github/workflows/docker-image.yml').read_text())
    (script,) = [
        s['with']['script'] for s in workflow['jobs']['build-and-deploy']['steps'] if 'ssh' in s.get('uses', '')
    ]
    state = tmp_path / 'state'
    state.mkdir()
    stand_in(tmp_path / 'bin', 'docker', DOCKER)
    stand_in(tmp_path / 'bin', 'sleep', '#!/bin/sh\n')

    def run(running=None, **env):
        if running:
            (state / 'kettlewright').write_text(running + '\n')
        path = f'{tmp_path / "bin"}:{os.environ["PATH"]}'
        done = subprocess.run(
            ['sh', '-c', script], env={'PATH': path, 'HOME': '/root', 'STATE': str(state), **env}, capture_output=True
        )
        containers = {f.name: f.read_text().strip() for f in state.iterdir() if f.name != 'calls'}
        return done.returncode, containers, (state / 'calls').read_text().splitlines()

    return run


def test_a_version_that_answers_replaces_the_old_one(deploy):
    code, containers, calls = deploy(running='sha256:old')
    assert code == 0 and containers == {'kettlewright': LATEST}
    assert 'tag sha256:old kettlewright:previous' in calls  # Kept: only untagged images are pruned.
    assert calls[-1] == 'image prune -f'
    assert not any('SKIP_MIGRATIONS' in call for call in calls)


@pytest.mark.parametrize('broken', [LATEST, f'start:{LATEST}'])
def test_one_that_does_not_goes_back_to_the_old_one(deploy, broken):
    code, containers, calls = deploy(running='sha256:old', BROKEN=broken)
    assert code != 0  # The workflow run shows as failed.
    assert containers == {'kettlewright': 'kettlewright:previous', 'kettlewright-failed': LATEST}
    (restored,) = [call for call in calls if call.endswith(' kettlewright:previous') and call.startswith('run')]
    assert '-e SKIP_MIGRATIONS=1' in restored and '-v kettlewright_db:/app/instance' in restored
    assert 'update --restart no kettlewright' in calls  # The failed one stays stopped when the server restarts.


def test_the_first_deploy_has_nothing_to_go_back_to(deploy):
    assert deploy()[:2] == (0, {'kettlewright': LATEST})


def test_the_first_deploy_failing_says_so(deploy):
    assert deploy(BROKEN=LATEST)[:2] == (1, {'kettlewright-failed': LATEST})


def test_without_the_new_image_the_old_one_keeps_running(deploy):
    code, containers, calls = deploy(running='sha256:old', OFFLINE='1')
    assert code != 0 and containers == {'kettlewright': 'sha256:old'} and len(calls) == 1


@pytest.mark.parametrize(
    ('migration', 'env', 'expected'),
    [
        (0, {}, ['flask db upgrade', 'gunicorn']),
        (1, {}, ['flask db upgrade']),  # A failed migration: the site doesn't start on half a database.
        (1, {'SKIP_MIGRATIONS': '1'}, ['gunicorn']),
    ],
)
def test_the_site_starts_only_on_a_migrated_database(tmp_path, migration, env, expected):
    log = tmp_path / 'log'
    stand_in(tmp_path / 'bin', 'flask', f'#!/bin/sh\necho "flask $@" >> {log}\nexit {migration}\n')
    stand_in(tmp_path / 'bin', 'gunicorn', f'#!/bin/sh\necho gunicorn >> {log}\n')
    path = f'{tmp_path / "bin"}:{os.environ["PATH"]}'
    done = subprocess.run(['/bin/bash', str(ROOT / 'entrypoint.sh')], env={'PATH': path, **env})
    assert log.read_text().splitlines() == expected and (done.returncode == 0) == ('gunicorn' in expected)
