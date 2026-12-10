# Dependency security

Issue #320 review (2026-10-09): the repository had 68 open Dependabot alerts,
representing 34 advisories duplicated across `Pipfile` and `requirements.txt`.
Both manifests then excluded the affected versions. Since then, `pyproject.toml`
is the only manifest: its floors are below, and `uv.lock` pins every version
(direct and transitive) that Docker, CI and development install.

| Package | Minimum version |
| --- | --- |
| bleach | 6.4.0 |
| Flask | 3.1.3 |
| h11 | 0.16.0 |
| idna | 3.15 |
| Jinja2 | 3.1.6 |
| Mako | 1.3.12 |
| python-dotenv | 1.2.2 |
| python-engineio | 4.13.2 |
| python-socketio | 5.16.2 |
| Werkzeug | 3.1.9 |
| mistune | 3.3.3 |
| pypdf | 6.19.0 |
| PyNaCl | 1.6.2 |

Flask 3.1 also requires Blinker 1.9 or later; the old Pipfile pin was updated.
The Greenlet floor is 3.1.1 so the Pipfile can resolve compatible Gevent wheels.
The audit found additional advisories for the previous minimum versions of
Werkzeug, Mistune, pypdf, and PyNaCl, beyond the repository's current alert list.

Dependabot checks `pyproject.toml` and `uv.lock` weekly. Audit a freshly installed
application environment, including its transitive dependencies, with:

```sh
uv export --frozen --no-dev --no-hashes -o /tmp/kettlewright-locked.txt
uvx pip-audit -r /tmp/kettlewright-locked.txt --no-deps --disable-pip
```

Also check the security floors on their own, whatever the lock currently pins:

```sh
python - <<'PY'
import re, tomllib
from pathlib import Path
deps = tomllib.loads(Path('pyproject.toml').read_text())['project']['dependencies']
Path('/tmp/kettlewright-security-floors.txt').write_text('\n'.join(
    re.sub(r'>=([^,]+).*', r'==\1', dep) for dep in deps if '>=' in dep) + '\n')
PY
uvx pip-audit -r /tmp/kettlewright-security-floors.txt --no-deps --disable-pip
```

The floor audit does not resolve wildcard or transitive dependencies; use both
checks. Both checks returned no known vulnerabilities during this review.
GitHub will reassess repository alerts after these changes reach its default
branch; a local audit does not close alerts on GitHub.
