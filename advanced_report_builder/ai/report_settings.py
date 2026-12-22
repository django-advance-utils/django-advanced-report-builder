"""What the report editors set on a report beyond its columns, filters and kind's own settings: its tags and notes,
which every report has, and the switches only some kinds have (``ReportKind.flags``): record navigation, the New
Version button and rows that open their record."""

from advanced_report_builder.models import Report, ReportTag

MAX_NOTES = 2000

#: Each switch a kind can have: the plan's key, its field on the kind's model, and what it does.
FLAGS = {
    'record_nav': (
        'record_nav',
        'Tables, tiles and bar charts: previous and next buttons on a record opened from its rows, to step through '
        'them.',
    ),
    'allow_new_version': ('allow_new_version', 'Tables: a New Version button on its page, to save a version there.'),
}

SCHEMA = {
    'tags': {
        'type': ['array', 'null'],
        'items': {'type': 'string'},
        'description': (
            'the tags it is filed under in the list of reports, by name, from list_tags; replaces the ones it has. '
            '[] takes them all off.'
        ),
    },
    'notes': {'type': ['string', 'null'], 'description': 'its notes, shown in its editor; "" clears them.'},
    **{key: {'type': ['boolean', 'null'], 'description': description} for key, (_, description) in FLAGS.items()},
    'row_link': {
        'type': ['string', 'boolean', 'null'],
        'description': (
            'tables: a link_field whose record a click anywhere on a row opens (an arrow shows at its end); false '
            'turns it off.'
        ),
    },
}


def tag_names():
    """Every tag a report can be filed under, as list_tags gives them."""
    return list(ReportTag.objects.order_by('order', 'name').values_list('name', flat=True))


def resolve(report, kind, catalogue, where, errors):
    """The tags, notes and switches ``report`` gives, checked: {'tags': [tag ids] or None, 'notes': text or None,
    'fields': {model field: value}}. None when it gives none."""
    resolved = {'tags': None, 'notes': None, 'fields': {}}
    tags = report.get('tags')
    if tags is not None:
        if not isinstance(tags, list) or not all(isinstance(tag, str) for tag in tags):
            errors.append(f'{where}: tags must be a list of tag names.')
        else:
            known = {}
            for tag in ReportTag.objects.all():
                known[tag.name.strip().lower()] = tag.pk
                known[tag.slug.lower()] = tag.pk
            unknown = [tag for tag in tags if tag.strip().lower() not in known]
            if unknown:
                errors.append(
                    f'{where}: there is no tag {", ".join(unknown)} (the tags: {", ".join(tag_names()) or "none"}). '
                    'Tags are made in the report builder, not here.'
                )
            resolved['tags'] = sorted({known[tag.strip().lower()] for tag in tags if tag.strip().lower() in known})
    notes = report.get('notes')
    if notes is not None:
        if not isinstance(notes, str):
            errors.append(f'{where}: notes must be text.')
        elif len(notes) > MAX_NOTES:
            errors.append(f'{where}: notes can be at most {MAX_NOTES} characters.')
        else:
            resolved['notes'] = notes.strip()
    flags = getattr(kind, 'flags', ()) if kind is not None else ()
    for key, (field, _) in FLAGS.items():
        value = report.get(key)
        if value is None:
            continue
        if key not in flags:
            errors.append(f'{where}: {kind.label if kind else "it"} has no {key}.')
        elif not isinstance(value, bool):
            errors.append(f'{where}: {key} must be true or false.')
        else:
            resolved['fields'][field] = value
    row_link = report.get('row_link')
    if row_link is not None:
        if 'row_link' not in flags:
            errors.append(f"{where}: {kind.label if kind else 'it'} has no row_link: only a table's rows open records.")
        elif row_link is False:
            resolved['fields'].update(has_clickable_rows=False)
        elif row_link is True or not isinstance(row_link, str):
            errors.append(f'{where}: row_link is a link_field from search_report_type, or false.')
        elif catalogue is None or row_link not in catalogue.link_fields or row_link.endswith('_icon'):
            errors.append(f'{where}: row_link "{row_link}" is not a link_field of this report type. Search for one.')
        else:
            resolved['fields'].update(has_clickable_rows=True, link_field=row_link)
    if resolved['tags'] is None and resolved['notes'] is None and not resolved['fields']:
        return None
    return resolved


def apply(report, settings, note=None):
    """Write ``settings`` (from :func:`resolve`) to ``report``. ``note``: the marker a new report's notes carry, kept
    after the notes given."""
    from advanced_report_builder.ai.builder import MARKER_PREFIX

    if not settings:
        return
    report = Report.objects.get(pk=report.pk)
    typed = getattr(report, report.instance_type)
    for field, value in settings['fields'].items():
        setattr(typed, field, value)
    if settings['notes'] is not None:
        # A marker it has -- where it came from -- stays, after the notes.
        marker = note or next(
            (line for line in (typed.notes or '').splitlines() if line.startswith(MARKER_PREFIX)), None
        )
        typed.notes = '\n\n'.join(part for part in (settings['notes'], marker) if part) or None
    if settings['fields'] or settings['notes'] is not None:
        typed.save()
    if settings['tags'] is not None:
        report.report_tags.set(settings['tags'])


def read(report, kind):
    """Its tags, notes and switches, as a plan gives them."""
    from advanced_report_builder.ai.builder import MARKER_PREFIX

    typed = getattr(report, report.instance_type)
    notes = '\n'.join(line for line in (report.notes or '').splitlines() if not line.startswith(MARKER_PREFIX))
    read = {'tags': list(report.report_tags.order_by('order').values_list('name', flat=True)), 'notes': notes.strip()}
    flags = getattr(kind, 'flags', ())
    for key, (field, _) in FLAGS.items():
        if key in flags:
            read[key] = getattr(typed, field)
    if 'row_link' in flags:
        read['row_link'] = typed.link_field if typed.has_clickable_rows and typed.link_field else False
    return read
