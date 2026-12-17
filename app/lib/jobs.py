"""Jobs (#465): West Marches missions on a campaign's job board.

The Warden writes a job in one of the campaign's modules, as Markdown like items and monsters: a ### heading with its
title, then its fields as list items, then its details.

    ### Clear the Old Mill
    - **Pay**: 200 gp
    - **Quest-giver**: [[Reeve Trellis]]
    - **Destination**: [[Deadmill]]
    - **Travel**: Half a day north, along the Old Mill Road.

    Something has been taking the miller's sheep. Find out what, and stop it.

The quest-giver and destination are articles of the campaign ([[links]], by title). A module may bring its jobs as
type: Jobs files; they arrive as drafts. The Warden posts a job on the board every party of the campaign sees; a
player takes it for their party (or the Warden assigns it). Taking it shows the party its quest-giver and destination.
The Warden can release it back to the board, or mark it done (its pay goes to the party's Stash) or failed. Each step
is a line in the party's roll history.
"""

from __future__ import annotations

import re

from flask_babel import gettext as _

from app.models import ContentEntry, Job, PartyRoll, db
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from app.models.campaign import Campaign
    from app.models.campaign import Module
    from app.models.party import Party

MAX_JOBS = 200

# The field labels a job's list items may use (any case), and the field each fills.
FIELDS = {
    'pay': 'pay',
    'reward': 'pay',
    'quest-giver': 'giver',
    'quest giver': 'giver',
    'questgiver': 'giver',
    'giver': 'giver',
    'patron': 'giver',
    'contact': 'giver',
    'destination': 'destination',
    'location': 'destination',
    'where': 'destination',
    'travel': 'travel',
}
FIELD = re.compile(r'^\s*[-*+]\s+\*\*([^*:]+?)\s*:?\*\*\s*:?\s*(.*)$')
LINK = re.compile(r'^\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]$')

# What "New job" starts from: a complete, valid example to change.
JOB_TEMPLATE = """### Clear the Old Mill
- **Pay**: 200 gp
- **Quest-giver**:
- **Destination**:
- **Travel**: Half a day north, along the Old Mill Road.

Something has been taking the miller's sheep. Find out what, and stop it.
"""


class JobError(ValueError):
    pass


# ----- Markdown: the editor, Jobs files and export -----


def _target(value: str) -> str:
    """A [[link]] (or a plain title) as the title it names; '' for none."""
    value = (value or '').strip()
    match = LINK.match(value)
    return (match[1] if match else value).strip()


def jobs_from_markdown(body: str, where: str = 'Jobs') -> dict[str, dict[str, str]]:
    """Jobs from a Jobs file's body (after any front matter): {title: job}, in order, where a job is {pay, giver,
    destination, travel, details} and giver and destination are article titles. Raises JobError."""
    lines = (body or '').replace('\r\n', '\n').replace('\r', '\n').split('\n')
    starts = [i for i, line in enumerate(lines) if re.match(r'^###\s+(?!#)\S', line)]
    if any(line.strip() for line in lines[: starts[0] if starts else len(lines)]):
        raise JobError(f'{where}: each job starts with a ### heading with its title.')
    found = {}
    for n, start in enumerate(starts):
        title = re.sub(r'^###\s+', '', lines[start]).strip()
        if len(title) > 200:
            raise JobError(f'{where}: a job title is at most 200 characters.')
        if title in found:
            raise JobError(f'{where}: job "{title}" is defined twice.')
        job = {'pay': '', 'giver': '', 'destination': '', 'travel': '', 'details': ''}
        block = lines[start + 1 : starts[n + 1] if n + 1 < len(starts) else len(lines)]
        i = 0
        while i < len(block):  # Its fields come first; the first other line starts its details.
            match = FIELD.match(block[i])
            if not block[i].strip():
                i += 1
                continue
            if not match or match[1].strip().casefold() not in FIELDS:
                break
            key = FIELDS[match[1].strip().casefold()]
            job[key] = _target(match[2]) if key in ('giver', 'destination') else match[2].strip()
            i += 1
        job['details'] = '\n'.join(block[i:]).strip()
        if len(job['pay']) > 200 or len(job['travel']) > 500:
            raise JobError(f'{where}: "{title}": its pay is at most 200 characters, its travel 500.')
        found[title] = job
    return found


def parse_job_text(text: str) -> tuple[str, dict[str, str]]:
    """One job written in the editor: (title, job). Raises JobError."""
    found = jobs_from_markdown(text)
    if len(found) != 1:
        raise JobError('Write one job: a ### heading with its title, its fields below it.')
    return next(iter(found.items()))


def job_markdown(job: Job) -> str:
    """A job (a row) as the editor and export write it."""
    lines = [f'### {job.title}']
    for label, value in (
        ('Pay', job.pay),
        ('Quest-giver', f'[[{job.giver.title}]]' if job.giver else ''),
        ('Destination', f'[[{job.destination.title}]]' if job.destination else ''),
        ('Travel', job.travel),
    ):
        if value:
            lines.append(f'- **{label}**: {value}')
    text = '\n'.join(lines) + '\n'
    return text + (f'\n{job.details.strip()}\n' if job.details.strip() else '')


def job_template() -> str:
    return JOB_TEMPLATE


def jobs_file(title: str, jobs: list[Job]) -> str:
    """A Jobs file (type: Jobs) with every job, for export."""
    body = '\n'.join(job_markdown(job) for job in jobs)
    return f'---\nlayout: default\ntitle: "{title}"\ntype: Jobs\n---\n{body}'


# ----- A job's articles: its quest-giver and destination -----


def find_article(
    campaign: Campaign, title: str, module: Module | None = None, extra: tuple[Any, ...] = ()
) -> ContentEntry | None:
    """The campaign's article with this title (any case): the module's first, then the campaign's; extra (articles
    being imported, not in the database yet) before both. None if there's none."""
    key = (title or '').strip().casefold()
    if not key:
        return None
    for entry in extra:
        if (entry.title or '').strip().casefold() == key:
            return entry
    query = ContentEntry.query.filter(
        ContentEntry.campaign_id == campaign.id,
        db.func.lower(ContentEntry.title) == key,
        ContentEntry.category != 'map_note',
    )
    found = query.order_by(ContentEntry.id).all()
    return next((entry for entry in found if module is not None and entry.module_id == module.id), None) or (
        found[0] if found else None
    )


def apply_job(
    job: Job, data: dict[str, str], campaign: Campaign, module: Module, strict: bool = True, extra: tuple[Any, ...] = ()
) -> list[Any]:
    """Fill a job row from parsed Markdown. A quest-giver or destination that names no article is an error (strict,
    the editor) or left out (an import, which says so in its warnings). Returns the titles left out."""
    missing = []
    job.pay, job.travel, job.details = data['pay'], data['travel'], data['details']
    for field, key in (('giver', 'giver'), ('destination', 'destination')):
        article = find_article(campaign, data[key], module, extra) if data[key] else None
        if data[key] and article is None:
            if strict:
                raise JobError(f'There is no article titled "{data[key]}" in this campaign for its {key}.')
            missing.append(data[key])
        setattr(job, field, article)
    return missing


def add_jobs(module: Module, jobs: dict[str, dict[str, Any]], extra: tuple[Any, ...] = ()) -> list[Any]:
    """Add jobs to a module (from a Jobs file), as drafts. Returns warnings: links to no article. The caller commits."""
    if len(module.jobs) + len(jobs) > MAX_JOBS:
        raise JobError(f'An adventure can have at most {MAX_JOBS} jobs.')
    warnings = []
    for title, data in jobs.items():
        job = Job(campaign=module.campaign, module=module, title=title, status='draft')
        missing = apply_job(job, data, module.campaign, module, strict=False, extra=extra)
        warnings += [f'{title}: no article titled "{name}"; left out.' for name in missing]
        db.session.add(job)
    return warnings


# ----- The board -----


def history(party: Party, text: str) -> None:
    """A line in the party's roll history, by whoever acted."""
    from flask_login import current_user
    from app.lib.party_utils import fit_roll

    db.session.add(PartyRoll(party_id=party.id, character_name=current_user.username, result=fit_roll(text)))


def _with_pay(job: Job) -> str:
    return f'{job.title} · {job.pay}' if job.pay else job.title


def take(job: Job, party: Party) -> None:
    """The party takes a posted job: it's theirs, and they're shown its quest-giver and destination."""
    from app.lib.campaigns import reveal_entry

    if job.status != 'posted':
        raise JobError('This job is not on the board.')
    job.status, job.party = 'taken', party
    for article in (job.giver, job.destination):
        if article is not None:
            reveal_entry(article, party)
    history(party, _('Job taken: %(job)s', job=_with_pay(job)))


def release(job: Job) -> None:
    """Back on the board: its party no longer has it (what they were shown, they keep)."""
    if job.status != 'taken':
        raise JobError('This job is not taken.')
    party, job.status, job.party = job.party, 'posted', None
    if party is not None:
        history(party, _('Job released: %(job)s', job=job.title))


def finish(job: Job, done: bool) -> None:
    """Done (its pay goes to the party's Stash) or failed. The job stays with its party, on the board's Completed."""
    from app.lib.module_items import send_item

    if job.status != 'taken' or job.party is None:
        raise JobError('Only a taken job can be done or failed.')
    job.status = 'done' if done else 'failed'
    if not done:
        history(job.party, _('Job failed: %(job)s', job=job.title))
        return
    if job.pay:
        # Petty, so it always fits: the party shares it out.
        send_item(
            {'name': _('Pay: %(job)s', job=job.title)[:100], 'tags': ['petty'], 'description': job.pay}, job.party, 0
        )
        history(job.party, _('Job done: %(job)s. The pay (%(pay)s) is in the Stash.', job=job.title, pay=job.pay))
    else:
        history(job.party, _('Job done: %(job)s', job=job.title))


def set_status(job: Job, status: str) -> None:
    """The Warden's moves that touch no party: post a draft, take a posted job back to draft, reopen a finished one."""
    allowed = {'post': ('draft',), 'draft': ('posted',), 'reopen': ('done', 'failed')}
    if job.status not in allowed[status]:
        raise JobError('This job cannot do that now.')
    if status == 'reopen':
        job.party = None
    job.status = 'posted' if status in ('post', 'reopen') else 'draft'


def board(campaign: Campaign, party: Party | None = None) -> dict[str, list[Job]]:
    """The campaign's jobs by board column: {'draft', 'posted', 'taken', 'completed'}, each newest last. A party's
    board: posted for everyone, and its own taken jobs apart from the others'."""
    jobs = Job.query.filter_by(campaign_id=campaign.id).order_by(Job.id).all() if campaign is not None else []
    columns: dict[str, list[Job]] = {'draft': [], 'posted': [], 'taken': [], 'mine': [], 'completed': []}
    for job in jobs:
        if job.status in ('done', 'failed'):
            columns['completed'].append(job)
        elif job.status == 'taken' and party is not None and job.party_id == party.id:
            columns['mine'].append(job)
        else:
            columns[job.status].append(job)
    return columns
