"""The adventure database's public page for creators (#559).

/adventures/                    what the database is, how to write an adventure in Markdown, free or paid, and a
                                form to offer one (anyone may read; signed-in users check files and submit)
/adventures/check               an adventure's files, checked as an import would read them, nothing saved
/adventures/submit              the form: kept for the team (AdventureSubmission), and mailed to
                                ADVENTURE_SUBMISSIONS_EMAIL when it is set
/adventures/submissions         the team's list: users named in ADMIN_USERNAMES (comma-separated)
"""

from __future__ import annotations

from flask.typing import ResponseReturnValue
import os
from datetime import datetime, timedelta, timezone
from typing import Any

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for
from flask_babel import _, lazy_gettext as _l
from flask_login import current_user, login_required
from flask_wtf import FlaskForm
from wtforms import RadioField, SelectField, StringField, TextAreaField
from wtforms.validators import URL, DataRequired, Email, Length, Optional

from app.lib.aside import returning_memory
from app.lib.drawing_files import pictures_apart
from app.lib.token_form import TokenForm
from app.models import AdventureSubmission, db

adventures = Blueprint('adventures', __name__)

DAILY_LIMIT = 5  # Submissions per account per day.
MAX_CHECK = 50 * 1024 * 1024

LICENSE_CHOICES = (
    ('cc-by', _l('CC-BY 4.0')),
    ('cc-by-sa', _l('CC-BY-SA 4.0')),
    ('cc0', _l('CC0 (public domain)')),
    ('other-open', _l('Another open license')),
    ('commercial', _l('All rights reserved (sold elsewhere)')),
)


class SubmissionForm(FlaskForm):
    title = StringField(_l('Adventure title'), validators=[DataRequired(), Length(max=200)])
    author = StringField(_l('Author or publisher'), validators=[DataRequired(), Length(max=200)])
    contact = StringField(_l('Contact email'), validators=[DataRequired(), Email(), Length(max=200)])
    description = TextAreaField(_l('What is it about?'), validators=[DataRequired(), Length(max=2000)])
    license = SelectField(_l('License'), choices=LICENSE_CHOICES, validators=[DataRequired()])
    pricing = RadioField(
        _l('Free or paid'),
        choices=(('free', _l('Free')), ('paid', _l('Paid'))),
        default='free',
        validators=[DataRequired()],
    )
    link = StringField(_l('Where to get it'), validators=[DataRequired(), URL(require_tld=True), Length(max=500)])
    notes = TextAreaField(_l('Anything else for us?'), validators=[Optional(), Length(max=2000)])


def admin_usernames() -> set[str]:
    return {name.strip().lower() for name in os.environ.get('ADMIN_USERNAMES', '').split(',') if name.strip()}


def is_admin(user: Any) -> bool:
    """Who reads submissions: the usernames ADMIN_USERNAMES lists."""
    return bool(getattr(user, 'is_authenticated', False)) and user.username.lower() in admin_usernames()


@adventures.before_request
def limits() -> None:
    if request.endpoint == 'adventures.check_files':
        request.max_content_length = MAX_CHECK + 1024 * 1024


def page(form: SubmissionForm | None = None, check: dict[str, Any] | None = None, status: int = 200) -> tuple[str, int]:
    from app.lib.modules import MODULES, SOURCE, bundle_cover

    listed = [
        dict(info, slug=slug, url=SOURCE.format(slug), cover=bundle_cover(slug)) for slug, info in MODULES.items()
    ]
    if form is None:
        form = SubmissionForm()
        if current_user.is_authenticated:
            form.contact.data = current_user.email
    return render_template(
        'adventures/index.html',
        form=form,
        listed=listed,
        check=check,
        check_form=TokenForm(),
        is_admin=is_admin(current_user),
    ), status


@adventures.route('/adventures/')
def index() -> ResponseReturnValue:
    return page()


@adventures.post('/adventures/check')
@login_required
@returning_memory()
@pictures_apart()
def check_files() -> ResponseReturnValue:
    """Read the files as an import would and say what it finds: the parts, and any error or warning. Nothing is
    saved: a creator checks the files before offering or selling them."""
    from app.lib.campaign_import import ImportError as ArchiveError, MAX_FILE, preview_archive, single_file_preview
    from app.lib.modules import preview_counts

    if not TokenForm().validate_on_submit():
        abort(400)
    upload = request.files.get('archive')
    check: dict[str, Any] = {'name': (upload.filename if upload else '') or ''}
    try:
        if not upload or not upload.filename:
            raise ArchiveError(_('Choose a Markdown file or a ZIP/TAR archive.'))
        name = upload.filename.lower()
        if name.endswith('.md'):
            preview = single_file_preview(upload.stream.read(MAX_FILE + 1), upload.filename, owner_id=current_user.id)
        elif name.endswith(('.zip', '.tar', '.tar.gz', '.tgz')):
            preview = preview_archive(upload.stream, owner_id=current_user.id)
        else:
            raise ArchiveError(
                _(
                    'Unsupported file type. Upload a .md file or put your Markdown articles in a ZIP, TAR or TAR.GZ archive.'
                )
            )
    except ArchiveError as error:
        check['errors'] = [str(error)]
    else:
        check.update(
            errors=preview['errors'],
            warnings=preview['warnings'],
            counts=preview_counts(preview),
            title=next((row.get('title') for row in preview['rows'] if row['category'] == 'campaign'), None),
        )
    if request.headers.get('HX-Request'):
        return render_template('adventures/check_result.html', check=check)
    return page(check=check)


@adventures.post('/adventures/submit')
@login_required
def submit() -> ResponseReturnValue:
    form = SubmissionForm()
    if not form.validate_on_submit():
        return page(form=form, status=400)
    since = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=1)
    if (
        AdventureSubmission.query.filter(
            AdventureSubmission.user_id == current_user.id, AdventureSubmission.created_at >= since
        ).count()
        >= DAILY_LIMIT
    ):
        flash(_('You have sent several adventures today. Please try again tomorrow.'), 'error')
        return redirect(url_for('adventures.index') + '#submit')
    submission = AdventureSubmission(
        user_id=current_user.id,
        title=form.title.data.strip(),
        author=form.author.data.strip(),
        contact=form.contact.data.strip(),
        description=form.description.data.strip(),
        license=form.license.data,
        pricing=form.pricing.data,
        link=form.link.data.strip(),
        notes=(form.notes.data or '').strip(),
    )
    db.session.add(submission)
    db.session.commit()
    notify(submission)
    flash(
        _(
            'Thank you! We will read about %(title)s and write to you at %(contact)s.',
            title=submission.title,
            contact=submission.contact,
        ),
        'success',
    )
    return redirect(url_for('adventures.index') + '#submit')


def notify(submission: AdventureSubmission) -> None:
    """Mail the team, when ADVENTURE_SUBMISSIONS_EMAIL names an address (and mail is set up)."""
    address = os.environ.get('ADVENTURE_SUBMISSIONS_EMAIL', '').strip()
    if not address or not current_app.config.get('MAIL_SERVER'):
        return
    from app.email import send_email

    try:
        send_email(
            address,
            f'Adventure submission: {submission.title}',
            'adventures/email/submission',
            submission=submission,
            licenses=dict(LICENSE_CHOICES),
        )
    except Exception:  # The submission is kept: the team still reads it on the page.
        current_app.logger.exception('Unable to mail an adventure submission')


@adventures.route('/adventures/submissions')
@login_required
def submissions() -> ResponseReturnValue:
    if not is_admin(current_user):
        abort(404)
    rows = AdventureSubmission.query.order_by(AdventureSubmission.status, AdventureSubmission.created_at.desc()).all()
    return render_template(
        'adventures/submissions.html', submissions=rows, licenses=dict(LICENSE_CHOICES), status_form=TokenForm()
    )


@adventures.post('/adventures/submissions/<int:submission_id>/status')
@login_required
def submission_status(submission_id: int) -> ResponseReturnValue:
    if not is_admin(current_user):
        abort(404)
    if not TokenForm().validate_on_submit():
        abort(400)
    submission = db.get_or_404(AdventureSubmission, submission_id)
    status = request.form.get('status')
    if status not in ('new', 'read'):
        abort(400)
    submission.status = status
    db.session.commit()
    return redirect(url_for('adventures.submissions'))
