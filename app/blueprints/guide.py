"""The user guide in the app (#602): docs/guide/*.md, open to everyone, signed in or not."""

from __future__ import annotations

from flask.typing import ResponseReturnValue
from flask import Blueprint, abort, render_template, send_file
from flask_babel import get_locale

from app.lib.guide import INDEX, REPOSITORY, load, video_path

guide = Blueprint('guide', __name__, url_prefix='/guide')


def show(name: str) -> str:
    page = load(name, str(get_locale() or 'en'))
    if page is None:
        abort(404)
    return render_template(
        'main/guide.html', page=page, index=name == INDEX, edit_url=f'{REPOSITORY}/edit/main/{page["file"]}'
    )


@guide.route('/')
def index() -> ResponseReturnValue:
    return show(INDEX)


@guide.route('/<name>')
def page(name: str) -> ResponseReturnValue:
    if name == INDEX:
        abort(404)  # The index lives at /guide/.
    return show(name)


@guide.route('/videos/<name>')
def video(name: str) -> ResponseReturnValue:
    path = video_path(name)
    if path is None:
        abort(404)
    return send_file(path, mimetype='video/webm', conditional=True, max_age=86400)
