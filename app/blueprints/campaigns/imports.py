"""Importing campaign archives and single generated results."""

from flask.typing import ResponseReturnValue
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from typing import cast
from uuid import uuid4
from flask import (
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    send_file,
)
from flask_babel import _
from flask_login import current_user


from app.models import (
    db,
    Module,
    CampaignImport,
)
from app.lib.aside import returning_memory
from app.lib.campaign_import import (
    preview_archive,
    single_file_preview,
    import_preview,
    apply_overrides,
    ImportError,
    MAX_FILE,
)
from app.lib.campaign_backgrounds import BackgroundError
from app.lib.campaigns import (
    campaign_for,
    integer,
    text_value,
)

from .common import (
    campaign_module,
    campaigns,
    chosen_module,
    module_choices,
    module_page,
    my_campaigns,
)


@campaigns.route('/materials/import-archive', methods=['GET', 'POST'])
@returning_memory()
def import_archive() -> ResponseReturnValue:
    preview, preview_id, message = None, None, None
    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=1)
    if request.method == 'POST':
        preview_id = request.form.get('preview_id')
        if preview_id:
            batch = CampaignImport.query.filter_by(id=preview_id, owner_id=current_user.id).first_or_404()
            if batch.consumed or batch.created_at < cutoff:
                abort(409, 'This preview was already imported or expired. Upload the archive again.')
            try:
                payload = apply_overrides(deepcopy(batch.payload), request.form)
            except ImportError as exc:
                abort(400, str(exc))
            # Destination: a new module in one of my campaigns, or more files for one of my modules.
            module = (
                chosen_module({'module_id': request.form.get('module_id')}) if request.form.get('module_id') else None
            )
            target = module.campaign if module is not None else campaign_for(request.form.get('target_campaign'))
            if target is None:
                abort(400, 'Choose the campaign to add this adventure to.')
            claimed = (
                CampaignImport.query.filter_by(id=batch.id, owner_id=current_user.id, consumed=False)
                .filter(CampaignImport.created_at >= cutoff)
                .update({'consumed': True}, synchronize_session=False)
            )
            if not claimed:
                abort(409, 'This preview was already imported.')
            try:
                import_preview(payload, current_user.id, into=target, module=module, name=payload.get('name', ''))
            except BackgroundError as exc:
                abort(400, str(exc))
            batch.payload = {}
            db.session.commit()
            module = module or target.modules[-1]
            flash(_('%(title)s was added to %(campaign)s.', title=module.title, campaign=target.name), 'success')
            return redirect(module_page(module))
        upload = request.files.get('archive')
        filename = (upload.filename or '') if upload else ''
        if not upload:
            message = _('Choose a Markdown file or a ZIP/TAR archive.')
        elif filename.lower().endswith('.md'):
            try:
                preview = single_file_preview(upload.stream.read(MAX_FILE + 1), filename, owner_id=current_user.id)
            except ImportError as exc:
                message = str(exc)
        elif not filename.lower().endswith(('.zip', '.tar', '.tar.gz', '.tgz')):
            message = _(
                'Unsupported file type. Upload a .md file or put your Markdown articles in a ZIP, TAR or TAR.GZ archive.'
            )
        else:
            try:
                preview = preview_archive(upload.stream, owner_id=current_user.id)
            except ImportError as exc:
                message = str(exc)
        if preview is not None:
            # A module without a front page is named after its file.
            from pathlib import PurePosixPath

            stem = PurePosixPath(filename).name
            for suffix in ('.tar.gz', '.tgz', '.zip', '.tar', '.md'):
                if stem.lower().endswith(suffix):
                    stem = stem[: -len(suffix)]
                    break
            preview['name'] = stem[:200] or 'Imported adventure'
        if preview and not preview['errors']:
            preview_id = uuid4().hex
            # Keep staging bounded; expired previews never contain library records.
            CampaignImport.query.filter(CampaignImport.created_at < cutoff).delete(synchronize_session=False)
            CampaignImport.query.filter_by(owner_id=current_user.id, consumed=False).delete(synchronize_session=False)
            db.session.add(CampaignImport(id=preview_id, owner_id=current_user.id, payload=preview))
            db.session.commit()
    selected = request.values.get('campaign_id', '')
    module_id = request.values.get('module_id', '')
    module = chosen_module({'module_id': module_id}) if module_id else None
    from app.lib.modules import preview_counts

    return render_template(
        'campaigns/import_archive.html',
        preview=preview,
        preview_id=preview_id,
        message=message,
        campaigns_list=my_campaigns(),
        module=module,
        preview_counts=preview_counts(preview) if preview else None,
        selected_campaign=module.campaign_id if module else int(selected) if selected.isdigit() else None,
    )


@campaigns.route('/materials/import-example.zip')
def import_example() -> ResponseReturnValue:
    import io
    import zipfile
    from pathlib import Path

    stream = io.BytesIO()
    # An example module in the format exports use: one folder per part, all Markdown.
    examples = Path(cast(str, current_app.static_folder)) / 'examples' / 'module'
    with zipfile.ZipFile(stream, 'w', zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(examples.rglob('*.md')):
            archive.writestr(path.relative_to(examples).as_posix(), path.read_bytes())
    stream.seek(0)
    return send_file(stream, mimetype='application/zip', as_attachment=True, download_name='module-example.zip')


# The format guide shows these files of the example module, the same that the download holds.
GUIDE_EXAMPLES = {
    'module': 'module.md',
    'article': 'articles/mara-the-ferryman.md',
    'background': 'backgrounds/tidewatcher.md',
    'items': 'items/abbey-relics.md',
    'monsters': 'monsters/bestiary.md',
    'jobs': 'jobs/missions.md',
}


@campaigns.route('/materials/format')
def format_guide() -> ResponseReturnValue:
    """How to write each part of a module in Markdown, with the example module's files."""
    from pathlib import Path

    examples = Path(cast(str, current_app.static_folder)) / 'examples' / 'module'
    files = {key: (name, (examples / name).read_text(encoding='utf-8')) for key, name in GUIDE_EXAMPLES.items()}
    return render_template('campaigns/format_guide.html', examples=files)


@campaigns.route('/materials/import')
def import_result() -> ResponseReturnValue:
    return render_template('campaigns/import.html', campaigns=my_campaigns())


@campaigns.route('/materials/import-item', methods=['GET', 'POST'])
def import_item_result() -> ResponseReturnValue:
    """Save a Tools relic or spellbook (#476) as an item of one of my modules, ready to send to a party."""
    from app.lib.module_items import ItemError, add_items, parse_item_text

    error, text, module_id = None, '', request.values.get('module_id', '')
    if request.method == 'POST':
        module = db.get_or_404(Module, integer(module_id))
        campaign, module = campaign_module(module.campaign_id, module.id)  # One of mine.
        text = text_value(request.form.get('text'), 20000, True)
        try:
            name, item = parse_item_text(text)
            if name in (module.items or {}):
                raise ItemError(
                    _(
                        '%(module)s already has an item named %(item)s. Rename this one, or choose another adventure.',
                        module=module.title,
                        item=name,
                    )
                )
            add_items(module, {name: item})
        except ItemError as exc:
            error = str(exc)
        else:
            module.version += 1
            db.session.commit()
            flash(
                _('%(item)s is an item of %(module)s. Send it to a party from there.', item=name, module=module.title),
                'success',
            )
            return redirect(module_page(module) + '#items')
    return render_template(
        'campaigns/import_item.html', module_groups=module_choices(), text=text, module_id=str(module_id), error=error
    )
