"""A campaign's job board, and parties taking jobs."""

from __future__ import annotations

from flask.typing import ResponseReturnValue
from flask import (
    abort,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)


from app.models import (
    db,
    Campaign,
)
from app.lib.campaigns import (
    integer,
    notify_parties,
    owned,
    party_access,
    text_value,
)

from .common import (
    campaigns,
    module_page,
)
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.models.job import Job
    from app.models.party import Party

# ----- Jobs (#465): West Marches missions on the campaign's job board -----


def campaign_job(campaign: Campaign, job_id: int) -> Job:
    from app.models import Job

    job = db.get_or_404(Job, job_id)
    if job.campaign_id != campaign.id:
        abort(404)
    return job


def jobs_back(campaign: Campaign | None, party: Party | None = None) -> str:
    """Back to where the job was acted on: the party's Jobs tab, or the campaign's job board."""
    if party is not None:
        return url_for('party.party_view', ownername=party.owner_username, party_url=party.party_url) + '#jobs'
    assert campaign is not None  # Without a party, the job was acted on from its campaign.
    return url_for('campaigns.lobby', campaign_id=campaign.id) + '#jobs'


@campaigns.route('/campaigns/<int:campaign_id>/job', methods=['GET', 'POST'])
def job_editor(campaign_id: int) -> ResponseReturnValue:
    """Write a job (Markdown) in one of the campaign's modules, edit one (?id=), or remove one (#465)."""
    from app.lib.jobs import JobError, MissingArticles, apply_job, job_markdown, job_template, parse_job_text
    from app.lib.modules import default_module
    from app.models import Job

    campaign = owned(Campaign, campaign_id)
    job = campaign_job(campaign, integer(request.values['id'])) if request.values.get('id') else None
    modules = sorted(campaign.modules, key=lambda module: (module.title.casefold(), module.id))
    back_url = (
        module_page(job.module) + '#jobs'
        if job and request.values.get('next') == 'module'
        else url_for('campaigns.lobby', campaign_id=campaign.id) + '#jobs'
    )
    error, text, missing = None, None, []
    if request.method == 'POST':
        action = request.form.get('action')
        if action == 'remove' and job is not None:
            db.session.delete(job)
            db.session.commit()
            return redirect(back_url)
        if action != 'save':
            abort(400)
        text = text_value(request.form.get('text'), 20000, True)
        try:
            title, data = parse_job_text(text)
            if job is None:
                chosen = request.form.get('module_id')
                module = (
                    next((m for m in campaign.modules if str(m.id) == chosen), None)
                    if chosen
                    else default_module(campaign)
                )
                if module is None:
                    abort(400)
                job = Job(campaign=campaign, module=module, status='draft')
                db.session.add(job)
            job.title = title
            # Create the articles and save (#667): the links to no article get an empty one each.
            apply_job(job, data, campaign, job.module, create=request.form.get('create_articles') == '1')
        except JobError as exc:
            error = str(exc)
            missing = exc.titles if isinstance(exc, MissingArticles) else []
            db.session.rollback()
            job = campaign_job(campaign, integer(request.values['id'])) if request.values.get('id') else None
        if error is None:
            db.session.commit()
            return redirect(back_url)
    if text is None:
        text = job_markdown(job) if job is not None else job_template()
    return render_template(
        'campaigns/job.html',
        campaign=campaign,
        job=job,
        text=text,
        error=error,
        missing=missing,
        modules=modules,
        module_id=request.values.get('module_id', ''),
        back_url=back_url,
        next=request.values.get('next', ''),
    )


@campaigns.route('/campaigns/<int:campaign_id>/jobs/<int:job_id>/<action>', methods=['POST'])
def job_action(campaign_id: int, job_id: int, action: str) -> ResponseReturnValue:
    """The Warden moves a job on the board: post, back to draft, assign to a party, release, done, failed, reopen."""
    from app.lib.jobs import JobError, finish, release, set_status, take
    from app.socket_events import notify_roll_history_changed

    campaign = owned(Campaign, campaign_id)
    job = campaign_job(campaign, job_id)
    party = job.party
    back = None
    if request.form.get('next', '').isdigit():
        back = next((p for p in campaign.parties if p.id == int(request.form['next'])), None)
    try:
        if action in ('post', 'draft', 'reopen'):
            set_status(job, action)
        elif action == 'assign':
            party = next((p for p in campaign.parties if str(p.id) == request.form.get('party_id')), None)
            if party is None:
                abort(400, 'Choose one of this campaign\'s parties.')
            if job.status == 'draft':
                set_status(job, 'post')
            take(job, party)
        elif action == 'release':
            release(job)
        elif action in ('done', 'failed'):
            finish(job, action == 'done')
        else:
            abort(404)
    except JobError as exc:
        db.session.rollback()
        flash(str(exc), 'error')
        return redirect(jobs_back(campaign, back))
    db.session.commit()
    if party is not None:
        notify_roll_history_changed(party)
        notify_parties([party.id])
    return redirect(jobs_back(campaign, back))


@campaigns.route('/party/<int:party_id>/jobs/<int:job_id>/take', methods=['POST'])
def take_job(party_id: int, job_id: int) -> ResponseReturnValue:
    """A player takes a posted job for their party (#465); the Warden may too, from the party page."""
    from app.lib.jobs import JobError, take
    from app.models import Job
    from app.socket_events import notify_roll_history_changed

    party = party_access(party_id)
    job = db.get_or_404(Job, job_id)
    if party.campaign_id is None or job.campaign_id != party.campaign_id:
        abort(404)
    try:
        take(job, party)
    except JobError as exc:
        db.session.rollback()
        flash(str(exc), 'error')
        return redirect(jobs_back(None, party))
    db.session.commit()
    notify_roll_history_changed(party)
    notify_parties([party.id])
    return redirect(jobs_back(None, party))
