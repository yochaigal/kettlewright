"""Cover and card images, uploaded material images, and the migrate-images command."""

from __future__ import annotations

from flask.typing import ResponseReturnValue
from flask import (
    abort,
    current_app,
    redirect,
    send_from_directory,
)
from flask_login import current_user
from werkzeug.wrappers import Response as WerkzeugResponse


from app.models import (
    db,
    Campaign,
    ContentEntry,
    PartyPresentation,
)
from app.lib.campaigns import (
    known_entries,
    owned,
    party_access,
)
from app.lib.material_images import LOCAL_IMAGE, image_directory, cleanup_images, image_references

from .common import (
    article,
    campaign_module,
    campaigns,
)


@campaigns.route('/campaigns/<int:campaign_id>/cover')
def campaign_cover(campaign_id: int) -> ResponseReturnValue:
    """The campaign card's picture: the first image in its articles."""
    from app.lib.campaign_wiki import campaign_entries, cover_image

    campaign = owned(Campaign, campaign_id)
    url = cover_image(campaign, campaign_entries(campaign))
    return card_image(url, own=bool(campaign.image) and url == campaign.image)


@campaigns.route('/party/<int:party_id>/image')
def party_image(party_id: int) -> ResponseReturnValue:
    """A party's own picture (#476), for anyone in the party."""
    party = party_access(party_id)
    return card_image(party.image or None, own=True)


@campaigns.route('/campaigns/<int:campaign_id>/modules/<int:module_id>/cover')
def module_cover(campaign_id: int, module_id: int) -> ResponseReturnValue:
    """A module's picture, for its wiki: the first image in its description, else in its articles."""
    from app.lib.campaign_wiki import module_cover as cover

    campaign, module = campaign_module(campaign_id, module_id)
    return card_image(cover(module, list(module.entries)))


def card_image(url: str | None, own: bool = False) -> WerkzeugResponse:
    """Serve a card's picture: inline uploads as bytes (not a 500 KB page attribute), anything else by redirect."""
    import base64
    from app.lib.rich_content import IMAGE_URL

    if url is None:
        abort(404)
    response: WerkzeugResponse
    if IMAGE_URL.fullmatch(url):
        kind, data = url[len('data:') :].split(';base64,', 1)
        response = current_app.response_class(base64.b64decode(data), mimetype=kind)
    elif own and (match := LOCAL_IMAGE.fullmatch(url)):
        # An article's own stored image (#476): the caller checked who may see it. It is in no text,
        # so /material-images (which checks the texts) would not serve it.
        response = send_from_directory(image_directory() / match[1], match[2], mimetype='image/webp')
    else:
        response = redirect(url)
    response.headers['X-Content-Type-Options'] = 'nosniff'  # Caching follows the blueprint: private, no-store.
    return response


@campaigns.route('/materials/<int:entry_id>/image')
def entry_image(entry_id: int) -> ResponseReturnValue:
    """An article card's picture, for its owner: its own image (#476), else the first image in its text."""
    from app.lib.material_images import article_image

    entry = article(entry_id)
    url = article_image(entry)
    return card_image(url, own=url == entry.image)


@campaigns.route('/party/<int:party_id>/materials/<int:entry_id>/image')
def party_entry_image(party_id: int, entry_id: int) -> ResponseReturnValue:
    """A party card's picture: the article's own image (#476), else the first image in what this party
    was shown. Only for what it was shown."""
    from app.lib.campaign_wiki import first_image

    party_access(party_id)
    entry = known_entries(party_id).get(entry_id)
    if entry is None:
        abort(404)
    return card_image(entry['image'] or first_image(entry['body']), own=bool(entry['image']))


@campaigns.get('/material-images/<int:owner_id>/<filename>')
def material_image(owner_id: int, filename: str) -> ResponseReturnValue:
    url = f'/material-images/{owner_id}/{filename}'
    if not LOCAL_IMAGE.fullmatch(url):
        abort(404)
    # Its owner sees it in a text or as an article's own image (#476), e.g. as a campaign cover.
    originals = (
        ContentEntry.query.filter_by(owner_id=owner_id)
        .filter(db.or_(ContentEntry.body.contains(url), ContentEntry.image == url))
        .all()
    )
    versions = (
        PartyPresentation.query.join(ContentEntry)
        .filter(ContentEntry.owner_id == owner_id, PartyPresentation.body.contains(url))
        .all()
    )
    allowed = current_user.id == owner_id and bool(originals or versions)
    if not allowed:
        from app.socket_events import party_recipient_ids

        for row in versions:
            if (
                row.published
                and current_user.id in party_recipient_ids(row.party)
                and url in image_references(known_entries(row.party_id).get(row.entry_id, {}).get('body', ''))
            ):
                allowed = True
                break
    if not allowed:
        abort(404)
    response = send_from_directory(image_directory() / str(owner_id), filename, mimetype='image/webp')
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response


@campaigns.cli.command('migrate-images')
def migrate_images() -> None:
    """Move existing embedded description images to instance storage."""
    import click
    from sqlalchemy.orm.attributes import flag_modified

    count = 0
    try:
        for model in (ContentEntry, PartyPresentation):
            for row in model.query.filter(model.body.contains('data:image/')).all():
                flag_modified(row, 'body')
                count += 1
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    finally:
        cleanup_images()
    click.echo(f'Migrated {count} descriptions.')
