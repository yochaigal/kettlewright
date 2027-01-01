

# Kettlewright

[Kettlewright](https://kettlewright.com) is a free, open-source application for managing characters and parties for the Cairn adventure game, currently in Beta. Read the [user guide](docs/guide/README.md), submit [issues](https://github.com/yochaigal/kettlewright/issues), or check out the [source code](https://github.com/yochaigal/kettlewright) on GitHub.

## Local Development

For local development, follow the [Dev Container instructions](.devcontainer/README.md), which cover Docker Compose and IDE setup with automatic reloading.

## Setup

1. Create a file in ~/docker/kettlewright/ called `.env` and populate it with the following:

       BASE_URL=http://127.0.0.1:8000
       SECRET_KEY=[unique string]
       SQLALCHEMY_DATABASE_URI=sqlite:///db.sqlite
       MAIL_SERVER=[enter mail server details]
       MAIL_PORT=[Probably 587]
       MAIL_USE_TLS=[Probably 1]
       MAIL_USERNAME=[enter email address]
       MAIL_PASSWORD=[enter email password]
       REQUIRE_SIGNUP_CODE=[True_or_False]
       SIGNUP_CODE=[only needed if previous statement is True]
       WORKERS=[1 OR MORE]
       USE_REDIS=[True_or_False]
       REDIS_URL=redis://redis-server:6379/0
       USE_CAPTCHA=[True_or_False]
       CAPTCHA_KEY=[Fill in if Required]
       CAPTCHA_PROJECT_ID=[Fill in if Required]
       CAPTCHA_API_KEY=[Fill in if Required]
       GAME_SYSTEM=cairn

> Note: `GAME_SYSTEM` is the game system the instance plays, a folder in `system/` (only `cairn` today, also the default when it is not set). Choose it before the first start: everything the instance stores plays that system. See [docs/game-systems.md](docs/game-systems.md).

> Note: One worker (`WORKERS=1`, without Redis) is enough for a small group. Each worker is a gevent process that serves many users at once, so for more of them set `WORKERS` to about the number of CPU cores (the usual "2 × cores + 1" is for workers that handle one request at a time), and allow about 100 MB of memory for each. Two or more workers need Redis (`USE_REDIS=True`), which carries live updates between them: see "Using a redis server" below.


1. Pull the Docker image:

       docker pull yochaigal/kettlewright

2. Start Kettlewright

       docker run -d --name kettlewright --env-file ~/docker/kettlewright/.env -v kettlewright_db:/app/instance -p 8000:8000 --restart always yochaigal/kettlewright

3. Open [http://127.0.0.1:8000](http://127.0.0.1:8000) to access Kettlewright in your browser.

## After Kettlewright Has Been Installed

By default the Kettlewright container should be labeled _kettlewright_, but it helps to know how to do the following anyway!
To find the container id (typically the most recent container):

       docker ps -a

Then start or stop the container with:

       docker start/stop [container/label]

To see the logs, run:

       docker logs -f [container/label]
       Ctrl+C to exit

To remove old containers:

       docker rm [container/label]

To copy the database from the container volume, while Kettlewright runs, make a complete copy inside the container and take that:

       docker exec [container/label] python -m sqlite3 instance/db.sqlite "VACUUM INTO 'instance/db-copy.sqlite'"
       docker cp [container/label]:/app/instance/db-copy.sqlite db.sqlite
       docker exec [container/label] rm instance/db-copy.sqlite

Don't copy `db.sqlite` alone from a running container: the latest changes are in `db.sqlite-wal`, beside it, until SQLite folds them in. To put a copy back, stop the container, replace `db.sqlite` in the volume and delete `db.sqlite-wal` and `db.sqlite-shm`, which belong to the old one.

Uploaded pictures are not in the database but in the folders beside it: `portraits`, `material-images` (articles) and `drawing-images` (maps, whiteboards and the drawings of party notes). Copy those too, for example with `docker cp [container/label]:/app/instance/drawing-images .`

## Updating Kettlewright Manually

1. First, stop the container:

       docker stop [container/label]

2. Then remove it:

       docker rm [container/label]

3. Pull the latest image:

       docker pull yochaigal/kettlewright

4. Start a new container using the latest image:

       docker run -d --name kettlewright --env-file ~/docker/kettlewright/.env -v kettlewright_db:/app/instance -p 8000:8000 --restart always yochaigal/kettlewright

## Using a redis server

If you plan to launch Kettlewright with multiple workers, you _must_ use a redis server as a message queue.

1. Create a docker network:
   
   docker network create kettlewright-net

2. Set the USE_REDIS value to True in your .env file. 

3. Install redis:

       docker pull redis

4. Run the redis container:

       docker run --name redis-server --network kettlewright-net --restart unless-stopped -d redis redis-server --save 60 1 --loglevel warning

   Kettlewright reaches it over `kettlewright-net`, so it needs no published port. Don't add `-p 6379:6379`: Docker's published ports get past most firewalls (ufw included), and this redis has no password.

5. Launch Kettlewright:

       docker run -d --name kettlewright --network kettlewright-net --env-file ~/docker/kettlewright/.env -v kettlewright_db:/app/instance --link redis-server:redis-server -p 8000:8000 --restart always yochaigal/kettlewright

## HTTPS and HTTP/2 with a reverse proxy

Kettlewright's gunicorn serves plain HTTP/1.1, over which a browser fetches a page's styles, scripts and icons a few at a time. A reverse proxy in front of it adds HTTPS and HTTP/2, which fetches them all at once over one connection: for a visitor far from the server, a first visit takes about half as long. [Caddy](https://caddyserver.com) does both on its own, gets the certificate from Let's Encrypt and passes the live-update WebSockets through. Caddy reaches Kettlewright by its container name over a Docker network they share: create it with `docker network create kettlewright-net` and start Kettlewright with `--network kettlewright-net`, as in "Using a redis server" above. Then:

1. Create `~/docker/caddy/Caddyfile`, with your domain:

       kettlewright.example.com {
           reverse_proxy kettlewright:8000
       }

2. Run Caddy on the same network:

       docker run -d --name caddy --network kettlewright-net --restart unless-stopped -p 80:80 -p 443:443 -p 443:443/udp -v ~/docker/caddy/Caddyfile:/etc/caddy/Caddyfile -v caddy_data:/data -v caddy_config:/config caddy

3. In your `.env`, set:

       BASE_URL=https://kettlewright.example.com
       FORWARDED_ALLOW_IPS=*

   `BASE_URL` is the origin Socket.IO accepts, and with `https://` sign-in cookies are sent over HTTPS only. `FORWARDED_ALLOW_IPS` lets gunicorn believe Caddy's `X-Forwarded-Proto` header (by default it only believes 127.0.0.1, and Caddy's container has another address), so the links the app builds, such as the public API's, start with `https://`.

4. Start Kettlewright again with port 8000 closed to the outside, since only Caddy needs it and anyone who reaches it directly could send that header too: `-p 127.0.0.1:8000:8000` in place of `-p 8000:8000`, or no `-p` at all.

Another proxy, such as nginx on the server itself, works the same way if it speaks HTTP/2 to browsers (in nginx, `listen 443 ssl http2;`, or `http2 on;` from 1.25.1), passes WebSocket upgrades on `/socket.io/` (`proxy_http_version 1.1` and the `Upgrade` and `Connection` headers) and sends `X-Forwarded-Proto`. Steps 3 and 4 apply to it too: Docker hands gunicorn the proxy's requests from the network's gateway address, not from 127.0.0.1. A CDN such as Cloudflare in front of the site already serves HTTP/2.

## Running the app without Docker (gunicorn)

1. Clone the repository.

2. Copy `.env.template` to `.env` and insert the appropriate values.

3. Install [uv](https://docs.astral.sh/uv/), then the locked dependencies (into `.venv`):

       uv sync

4. Initialize database:

       uv run flask db upgrade

5. Run the app:

       uv run dotenv run -- gunicorn -k gevent --preload -w 1 -b 0.0.0.0:8000 --timeout 120 'wsgi:application'

   The production `wsgi` entry point applies gevent's networking patches before importing the application. This order is required with `--preload` so HTTPS requests (including Discord OAuth) use compatible SSL classes. The Flask development server and migration commands continue to use `app:application`.

## Running the app without Docker (flask)

It can be helpful to run the app with flask, as you can see changes immediately rather than after restarting the server.

1. Add USE_FLASK=True to the .env file

2. Install the locked dependencies:

       uv sync

3. Initialize database:

       uv run flask db upgrade

4. Run the app:

       uv run flask run --port=8000 --debug

## Frontend components

Flask/Jinja and HTMX own server-rendered content and persistence. Alpine.js owns
local UI state: item editors, collapsible party sections, and the mobile menu.
The browser loads native ES modules directly, without a JavaScript build step:

```text
app/static/src/js/alpine/
  index.js                       # Alpine import, registration, and one start()
  components/
    item-editor.js               # Item draft, tags, and library selection
    collapse-section.js          # Collapsed state and localStorage preference
    mobile-menu.js               # Mobile navigation state
```

Each component exports a factory returning fresh state for one instance. Keep its logic and component-specific constants in that module. To add a component, create its file, import and register it with `Alpine.data()` in `index.js`, then use its registered name in `x-data`. Components do not register themselves or start Alpine. Extract shared helpers only when multiple components actually need them.

`base.html` loads only `alpine/index.js`. It imports the pinned Alpine ESM build from the CDN and registers all components before calling `Alpine.start()`. HTMX fragments only declare `x-data`; Alpine initializes inserted components automatically. Do not add the auto-starting CDN script alongside this entry point.

Keep component roots outside HTMX swap targets when their state must survive an update. Item editor drafts intentionally reset when the editor is replaced; the existing named form fields remain the contract with Flask. Socket.IO and the stat refresh modules continue to handle live updates and preserve active edits. Do not add a second owner for those same fields in Alpine.

### Animations

Motion lives in one place, `app/static/src/scss/_motion.scss`: its timings (`--motion-fast`, `--motion-base`, `--motion-ease`) and the entrances every modal shares. A `.modal-card`, a native `<dialog>`, a SweetAlert popup and their backdrops fade and scale in without extra code, so new dialogs need no animation of their own. Cards that open something lift on hover with the tokens in `cards.scss` (`--card-lift`, `--card-shadow-hover`). `src/js/motion.js` keeps a modal still when HTMX renders it again while it is open. Animate with `scale` and `translate`, not `transform`, where an element is centred with a transform, and give each new animation a reduced-motion version (a fade, or none).

## Campaigns and maps

See [Campaigns and party knowledge](docs/campaigns.md) for private preparation,
independent party versions, Tools results and pointcrawl maps. Apply the database
migrations (`flask db upgrade`) before serving the updated application.

## Sign in with Google

Optional: set `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` from a Google OAuth client to let
users link Google to their account and sign in with it. See [Sign in with Google](docs/google-sign-in.md).

## Public API

Read-only JSON endpoints for the public Tools (random characters, monsters and
tables), with no login. See [the API documentation](docs/api.md).

## Uploaded portraits

Uploads live in `instance/portraits`, alongside the SQLite database in the existing
Docker volume. Back up the whole `instance` directory, with the container stopped
or with a copy of the database made as above. Character JSON exports
contain the portrait URL, not the image bytes; keep the image files when moving
an installation. Replacing a portrait removes its previous uploaded file after
the change is saved, unless another character still references the same file.
Images are currently retained when a character is deleted.

Uploaded material-description images use the neighboring `instance/material-images` folder in the same volume; include it in backups. See [campaign documentation](docs/campaigns.md) for access rules and migrating older embedded images.

The pictures in maps, whiteboards and the drawings of party notes are in `instance/drawing-images`, in the same volume: include it in backups too, or the drawings come back without their pictures. Each file is named after what is in it, so a picture that several maps show is there once, and one that nothing shows any more is removed about a month later.


## Attribution

- [**David Stearns**](https://github.com/david-stearns): Software Development, QA, Testing.
- [**Yochai Gal**](https://newschoolrevolution.com): Project Design, DevOps, Documentation.
- [**tlomdev**](https://tlomdev.itch.io/tlomdevs-tokens): Token Art licensed under CC-BY 4.0.
- [**Oozejar**](https://oozejar.com): Monster token art from the [Illustrated Bestiary](https://gourdin-konbo-club.itch.io/illustrated-bestiary), via [Cairn for Atlas VTT](https://github.com/ByteMirror/atlas-vtt-cairn), licensed under CC-BY-SA 4.0.
- [**Adam Hensley**](https://adamhensley.itch.io/): Logo/favicon Art.

### Tools

- [**flask**](https://flask.palletsprojects.com/en/3.0.x/): A lightweight Python framework for building web applications.
- [**gunicorn**](https://gunicorn.org/): A "green" python-based WSGI HTTP Server for UNIX-like systems.
- [**sqlite**](https://www.sqlite.org): A fast, self-contained and full-featured SQL database engine.
- [**redis**](https://redis.io): A real-time in-memory data structure store used as a database, cache, and message broker.
- [**docker**](https://www.docker.com): A platform for building and managing containerized applications.
- [**magick.css**](https://css.winterveil.net) - A classless CSS framework designed by [winterveil](https://github.com/wintermute-cell).
- [**bulma**](https://github.com/jgthms/bulma): A modern CSS framework based on Flexbox.

## AI policy

Contributions may use AI tools for code and automation (CI, scripts, tooling), along with the tests, docs and pull request description that come with them. They may not be used for writing (game content), images or any other art: those are made by people.

A change made with AI follows the same rules for testing and documentation as any other, and its author must understand every line of it. Its pull request opens with a short summary and screenshots for reviewers, then gives a complete summary, with screenshots and data (test results, measurements) that show the change does what it should. See the [AI policy](docs/ai-policy.md) for the details.

## Preparing data for translation

Run these inside the project environment (`uv sync`, then prefix each with `uv run`, or activate `.venv`).

### Extracting strings

`python -m babel.messages.frontend extract -F babel.cfg -k _l -k N_ -o messages.pot .`

### Generating language catalog

`pybabel init -i messages.pot -d app/translations -l es`

### Compiling translations

`pybabel compile -d app/translations`

### Updating translations

```python
       python -m babel.messages.frontend extract -F babel.cfg -k _l -k N_ -o messages.pot . # generate new definitions, including JSON tables
       pybabel update -i messages.pot -d app/translations   # merge with existing translations
```
