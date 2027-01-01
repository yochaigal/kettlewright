"""Jobs (#465): West Marches missions on a campaign's job board.

The Warden writes a job in one of the campaign's modules, as Markdown like items and monsters: a ### heading with its
title, then its fields as list items, then its details.

    ### Clear the Old Mill
    - **Pay**: 200 gp
    - **Quest-giver**: [[Reeve Trellis]]
    - **Destination**: [[Deadmill]]
    - **Travel**: Half a day north, along the Old Mill Road.

    Something has been taking the miller's sheep. Find out what, and stop it.

The quest-giver and destination are a name, or an article of the campaign as a [[link]], by title (#667). A name that
is an article's title links to it too. A module may bring its jobs as type: Jobs files; they arrive as drafts. The
Warden posts a job on the board every party of the campaign sees; a player takes it for their party (or the Warden
assigns it). Taking it shows the party its quest-giver's and destination's articles, if it has them. The Warden can
release it back to the board, or mark it done (its pay goes to the party's Stash) or failed. Each step is a line in
the party's roll history.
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
LINKED = ('giver', 'destination')  # The fields that may name an article.
STUB_CATEGORY = {'giver': 'npc', 'destination': 'pois'}  # What an article made for one of them is.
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


class MissingArticles(JobError):
    """A job links to articles the campaign doesn't have (their titles, in order)."""

    def __init__(self, titles: list[str]) -> None:
        super().__init__(', '.join(titles))
        self.titles = titles


# ----- Markdown: the editor, Jobs files and export -----


def _target(value: str) -> tuple[str, bool]:
    """A quest-giver or destination as (the name it gives, whether it was written as a [[link]]); '' for none."""
    value = (value or '').strip()
    match = LINK.match(value)
    return (match[1] if match else value).strip(), match is not None


def jobs_from_markdown(body: str, where: str = 'Jobs') -> dict[str, dict[str, Any]]:
    """Jobs from a Jobs file's body (after any front matter): {title: job}, in order, where a job is {pay, giver,
    destination, travel, details, links}: giver and destination are names, and links says which of the two were
    written as [[links]] to an article. Raises JobError."""
    lines = (body or '').replace('\r\n', '\n').replace('\r', '\n').split('\n')
    starts = [i for i, line in enumerate(lines) if re.match(r'^###\s+(?!#)\S', line)]
    if any(line.strip() for line in lines[: starts[0] if starts else len(lines)]):
        raise JobError(f'{where}: each job starts with a ### heading with its title.')
    found: dict[str, dict[str, Any]] = {}
    for n, start in enumerate(starts):
        title = re.sub(r'^###\s+', '', lines[start]).strip()
        if len(title) > 200:
            raise JobError(f'{where}: a job title is at most 200 characters.')
        if title in found:
            raise JobError(f'{where}: job "{title}" is defined twice.')
        job: dict[str, Any] = {'pay': '', 'giver': '', 'destination': '', 'travel': '', 'details': '', 'links': []}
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
            if key in LINKED:
                job[key], linked = _target(match[2])
                job['links'] = [other for other in job['links'] if other != key] + ([key] if linked else [])
            else:
                job[key] = match[2].strip()
            i += 1
        job['details'] = '\n'.join(block[i:]).strip()
        if len(job['pay']) > 200 or len(job['travel']) > 500:
            raise JobError(f'{where}: "{title}": its pay is at most 200 characters, its travel 500.')
        if any(len(job[key]) > 200 for key in LINKED):
            raise JobError(f'{where}: "{title}": its quest-giver and destination are at most 200 characters.')
        found[title] = job
    return found


def parse_job_text(text: str) -> tuple[str, dict[str, Any]]:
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
        ('Quest-giver', f'[[{job.giver.title}]]' if job.giver else job.giver_name),
        ('Destination', f'[[{job.destination.title}]]' if job.destination else job.destination_name),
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
    # Compared here, not in the query: SQLite's lower() leaves accented capitals as they are (Ágata, Éowyn).
    rows = (
        db.session.query(ContentEntry.id, ContentEntry.title, ContentEntry.module_id)
        .filter(ContentEntry.campaign_id == campaign.id, ContentEntry.category != 'map_note')
        .order_by(ContentEntry.id)
    )
    found = [(entry_id, module_id) for entry_id, name, module_id in rows if (name or '').strip().casefold() == key]
    if not found:
        return None
    own = next((entry_id for entry_id, module_id in found if module is not None and module_id == module.id), None)
    return db.session.get(ContentEntry, own if own is not None else found[0][0])


def add_stub(job: Job, field: str, title: str) -> ContentEntry:
    """An empty article for a job's quest-giver or destination, in the job's module (#667). The caller commits."""
    entry = ContentEntry(
        owner_id=job.campaign.owner_id,
        campaign=job.campaign,
        module=job.module,
        title=title,
        category=STUB_CATEGORY[field],
        body='',
    )
    db.session.add(entry)
    return entry


def apply_job(
    job: Job,
    data: dict[str, Any],
    campaign: Campaign,
    module: Module,
    strict: bool = True,
    extra: tuple[Any, ...] = (),
    create: bool = False,
) -> list[str]:
    """Fill a job row from parsed Markdown. A quest-giver or destination is kept as a name, and linked to the article
    of that title if there is one. A [[link]] to no article makes an empty one (create), is an error (strict, the
    editor: MissingArticles) or stays a name (an import, which says so in its warnings). Returns those titles."""
    job.pay, job.travel, job.details = data['pay'], data['travel'], data['details']
    missing: list[str] = []
    made: tuple[Any, ...] = ()
    for field in LINKED:
        name = data[field]
        article = find_article(campaign, name, module, extra + made) if name else None
        if article is None and field in data.get('links', ()):
            if create:
                article = add_stub(job, field, name)
                made += (article,)
            elif name not in missing:
                missing.append(name)
        setattr(job, field, article)
        setattr(job, f'{field}_name', name)
    if missing and strict:
        raise MissingArticles(missing)
    return missing


def add_jobs(module: Module, jobs: dict[str, dict[str, Any]], extra: tuple[Any, ...] = ()) -> list[Any]:
    """Add jobs to a module (from a Jobs file), as drafts. Returns warnings: links to no article. The caller commits."""
    if len(module.jobs) + len(jobs) > MAX_JOBS:
        raise JobError(f'An adventure can have at most {MAX_JOBS} jobs.')
    warnings = []
    for title, data in jobs.items():
        job = Job(campaign=module.campaign, module=module, title=title, status='draft')
        missing = apply_job(job, data, module.campaign, module, strict=False, extra=extra)
        warnings += [f'{title}: no article titled "{name}"; kept as a name.' for name in missing]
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


def posted_count(campaign_id: int) -> int:
    """How many jobs are on the campaign's board: the number on a party's Jobs tab."""
    return Job.query.filter_by(campaign_id=campaign_id, status='posted').count()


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
