"""Targets made and changed from a plan (``target_changes``), as the targets editor does: a target's name, what it counts, its period,
its value and its colours. A tile is measured against one (by its slug), so a target made here is used by giving its
slug to a tile in a plan after this one.

What a build does to a target is recorded with the dashboard's moves (``layout_changes``), and Undo puts it back:
a target it made is deleted, one it changed is set back -- each only while it is still as the build left it."""

from django.utils.text import slugify

from advanced_report_builder.ai.common import HEX
from advanced_report_builder.globals import PeriodType
from advanced_report_builder.models import ReportQuery, Target, TargetColour

MAX_TARGETS = 10
TYPES = {'count': Target.TargetType.COUNT, 'money': Target.TargetType.MONEY, 'percentage': Target.TargetType.PERCENTAGE}
PERIODS = {
    'none': PeriodType.NO_PERIOD,
    'day': PeriodType.DAILY,
    'week': PeriodType.WEEKLY,
    'month': PeriodType.MONTHLY,
    'quarter': PeriodType.QUARTER,
    'year': PeriodType.YEARLY,
}
MAX_COLOURS = 10

SCHEMA = {
    'type': 'array',
    'description': (
        'Make targets, or change them (target: its slug, from list_targets). A tile is measured against a target by '
        "its slug: to use a new one, make it in one plan and give its slug (the plan's result) to tiles in the next."
    ),
    'items': {
        'type': 'object',
        'properties': {
            'target': {
                'type': ['string', 'null'],
                'description': 'changing a target: its slug. Leave out to make one.',
            },
            'name': {'type': ['string', 'null']},
            'type': {'type': ['string', 'null'], 'enum': [*TYPES, None], 'description': 'what it counts.'},
            'period': {'type': ['string', 'null'], 'enum': [*PERIODS, None], 'description': 'what each value is for.'},
            'value': {
                'type': ['number', 'null'],
                'description': 'the value to reach each period: a whole number, or a percentage for a percentage one.',
            },
            'colour': {'type': ['string', 'null'], 'description': 'its colour, as #RRGGBB ("" for none).'},
            'colours': {
                'type': ['array', 'null'],
                'description': (
                    'colours by how far towards it a value is, replacing those it has: each up_to (a percentage of '
                    'the target) and its colour (#RRGGBB). [] for none.'
                ),
                'items': {
                    'type': 'object',
                    'properties': {'up_to': {'type': 'number'}, 'colour': {'type': 'string'}},
                    'required': ['up_to', 'colour'],
                },
            },
        },
    },
}

#: A target's settings as Undo records them.
FIELDS = ('name', 'target_type', 'period_type', 'default_colour', 'default_value', 'default_percentage')


def resolve(entries, errors):
    """``entries`` checked: each {'pk': the target changed, or None for a new one, 'fields': {field: value},
    'colours': [(percentage, colour)] or None to leave them}."""
    if not entries:
        return []
    if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
        errors.append('targets must be a list of objects.')
        return []
    if len(entries) > MAX_TARGETS:
        errors.append(f'At most {MAX_TARGETS} targets in one plan.')
    resolved = []
    for number, entry in enumerate(entries[:MAX_TARGETS], start=1):
        where = f'target {number}'
        target = None
        if entry.get('target'):
            target = Target.objects.filter(slug=entry['target']).first()
            if target is None:
                errors.append(f'{where}: there is no target "{entry["target"]}". Use list_targets.')
                continue
        fields = {}
        name = entry.get('name')
        if name is not None:
            name = str(name).strip()
            if not name or len(name) > Target._meta.get_field('name').max_length:
                errors.append(f'{where}: a name is 1 to {Target._meta.get_field("name").max_length} characters.')
            else:
                fields['name'] = name
        if entry.get('type') is not None:
            if entry['type'] not in TYPES:
                errors.append(f'{where}: type must be one of {", ".join(TYPES)}.')
            else:
                fields['target_type'] = TYPES[entry['type']]
        if entry.get('period') is not None:
            if entry['period'] not in PERIODS:
                errors.append(f'{where}: period must be one of {", ".join(PERIODS)}.')
            else:
                fields['period_type'] = PERIODS[entry['period']]
        if target is None and not ({'name', 'target_type'} <= set(fields)):
            errors.append(f'{where}: a new target needs a name and a type.')
            continue
        kind = fields.get('target_type', target.target_type if target else None)
        if entry.get('value') is not None:
            value = entry['value']
            if not isinstance(value, int | float) or isinstance(value, bool) or value < 0:
                errors.append(f'{where}: value must be a number, 0 or more.')
            elif kind == Target.TargetType.PERCENTAGE:
                fields['default_percentage'] = float(value)
            elif value != int(value):
                errors.append(f'{where}: a {"money" if kind == TYPES["money"] else "count"} target is a whole number.')
            else:
                fields['default_value'] = int(value)
        if entry.get('colour') is not None:
            colour = str(entry['colour']).strip().lstrip('#')
            if colour and not HEX.fullmatch(f'#{colour}'):
                errors.append(f'{where}: colour must be #RRGGBB.')
            else:
                fields['default_colour'] = colour.upper() or None
        colours = None
        if entry.get('colours') is not None:
            colours = _colours(entry['colours'], where, errors)
        if target is not None and not fields and colours is None:
            errors.append(f'{where}: give what to change: name, type, period, value, colour or colours.')
            continue
        resolved.append({'pk': target.pk if target else None, 'fields': fields, 'colours': colours})
    return resolved


def _colours(colours, where, errors):
    if not isinstance(colours, list) or not all(isinstance(band, dict) for band in colours):
        errors.append(f'{where}: colours must be a list of {{up_to, colour}}.')
        return None
    if len(colours) > MAX_COLOURS:
        errors.append(f'{where}: at most {MAX_COLOURS} colours.')
    bands = []
    for band in colours[:MAX_COLOURS]:
        up_to, colour = band.get('up_to'), str(band.get('colour') or '').strip().lstrip('#')
        if not isinstance(up_to, int | float) or isinstance(up_to, bool) or up_to < 0:
            errors.append(f"{where}: each colour's up_to is a percentage, 0 or more.")
        elif not HEX.fullmatch(f'#{colour}'):
            errors.append(f'{where}: each colour is #RRGGBB.')
        else:
            bands.append((float(up_to), colour.upper()))
    return sorted(bands)


def state(target):
    """A target's settings and colours, as Undo compares and puts them back."""
    return {
        **{field: getattr(target, field) for field in FIELDS},
        'colours': [[band.percentage, band.colour] for band in target.targetcolour_set.order_by('percentage', 'pk')],
    }


def apply(resolved):
    """Make and change the targets, and return what each was and is, for Undo."""
    changes = []
    for entry in resolved or ():
        target = Target.objects.select_for_update().filter(pk=entry['pk']).first() if entry['pk'] else None
        before = state(target) if target else None
        if target is None:
            target = Target(slug=_free_slug(entry['fields']['name']))
        for field, value in entry['fields'].items():
            setattr(target, field, value)
        target.save()
        if entry['colours'] is not None:
            target.targetcolour_set.all().delete()
            for percentage, colour in entry['colours']:
                TargetColour.objects.create(target=target, percentage=percentage, colour=colour)
        changes.append({'target_id': target.pk, 'slug': target.slug, 'before': before, 'after': state(target)})
    return changes


def _free_slug(name):
    base = slugify(name)[:40] or 'target'
    slug, number = base, 1
    while Target.objects.filter(slug=slug).exists():
        number += 1
        slug = f'{base}-{number}'
    return slug


def is_target_change(change):
    return 'target_id' in change


def restore(change):
    """Put a target back as it was before the build -- deleting one it made -- while it is still as the build left
    it, and (one it made) no tile has been pointed at it since by anyone but the build."""
    target = Target.objects.filter(pk=change['target_id']).first()
    if target is None or state(target) != change['after']:
        return
    if change['before'] is None:
        if not ReportQuery.objects.filter(target=target).exists():
            target.delete()
        return
    before = change['before']
    for field in FIELDS:
        setattr(target, field, before[field])
    target.save()
    target.targetcolour_set.all().delete()
    for percentage, colour in before['colours']:
        TargetColour.objects.create(target=target, percentage=percentage, colour=colour)
