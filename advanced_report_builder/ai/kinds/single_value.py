"""Tiles: a single value report, one value per tile -- each tile one of its saved queries, shown on a dashboard as
a tile of its own. Everything the single value editor sets: what the value is (a count, a sum, a percentage, an
average), its field and numerator, a percentage's part, an average's period, prefix, decimal places, icon, style,
breakdown, and each tile's target and colour.

An existing one can have any of its settings changed in place, and each tile's target and colour, but not its tiles'
own filters: its queries are its tiles, each with a dashboard slot of its own."""

import re

from advanced_report_builder.ai import queries, report_settings
from advanced_report_builder.ai.common import (
    _FILTER,
    MAX_NAME,
    MAX_TILES,
    UNCHANGED,
    _colour,
    _columns,
    range_type,
    series_items,
)
from advanced_report_builder.ai.kinds.base import TILE_COLOURS, ReportKind, _range_name, _save_query
from advanced_report_builder.ai.kinds.table import (
    COLUMN_CHANGES_SCHEMA,
    BreakdownColumns,
    changed_columns,
    has_column_changes,
    new_columns,
    read_column,
    with_currency_totals,
)
from advanced_report_builder.ai.rules import _query, _rules, version_base, with_rules
from advanced_report_builder.globals import PREFIX_TYPE_AUTOMATIC, PREFIX_TYPE_CUSTOM, PREFIX_TYPE_NONE
from advanced_report_builder.models import Report, SingleValueReport, Target
from advanced_report_builder.utils import get_single_value_icons, get_template_type_class

ValueType = SingleValueReport.SingleValueType
IconType = SingleValueReport.IconType

#: What a tile shows, by its name in a plan.
VALUES = {
    'count': ValueType.COUNT,
    'sum': ValueType.SUM,
    'count_and_sum': ValueType.COUNT_AND_SUM,
    'percent': ValueType.PERCENT,
    'percent_of_count': ValueType.PERCENT_FROM_COUNT,
    'average': ValueType.AVERAGE_SUM_FROM_COUNT,
    'average_over_time': ValueType.AVERAGE_SUM_OVER_TIME,
    'average_over_working_days': ValueType.AVERAGE_SUM_OVER_TIME_EXCLUDING_WEEKENDS,
}
VALUE_NAMES = {number: name for name, number in VALUES.items()}
#: Values worked out from field: all but the two that only count records.
WITH_FIELD = {name for name in VALUES if name not in ('count', 'percent_of_count')}
PERCENTS = ('percent', 'percent_of_count')
OVER_TIME = ('average_over_time', 'average_over_working_days')
#: What an average over time is divided by (ANNOTATION_VALUE_*).
AVERAGE_PER = {'year': 1, 'quarter': 2, 'month': 3, 'week': 4, 'day': 5}
AVERAGE_PER_NAMES = {number: name for name, number in AVERAGE_PER.items()}
MAX_DECIMALS = 6
MAX_PREFIX = 64
MAX_DESCRIPTION = 200
#: Font Awesome classes for an icon of its own ("fas fa-truck").
ICON_CLASSES = re.compile(r'^(?:fa[a-z]*|fa-[\w-]+)(?: (?:fa[a-z]*|fa-[\w-]+))+$')
#: The styles beyond Standard and Gauge, and what each takes.
DESCRIBED_STYLES = ('icon_badge', 'progress', 'segments')

SCHEMA = {
    'colour': {
        'type': 'string',
        'description': 'the tile background, as #RRGGBB (e.g. "#C0392B" for red).',
    },
    'text_colour': {
        'type': 'string',
        'description': 'the colour of the tile text, as #RRGGBB.',
    },
    'value': {
        'type': ['string', 'null'],
        'enum': [*VALUES, None],
        'description': (
            'what each tile shows (default count). sum, count_and_sum, average (the sum over the '
            'count), average_over_time / average_over_working_days (the sum per average_per over a date range) '
            'take field. percent: numerator summed over field summed, as a percentage -- part_filters narrow the '
            'numerator, denominator_filters the field. percent_of_count: the share of records part_filters match.'
        ),
    },
    'field': {
        'type': ['string', 'null'],
        'description': "the number field it sums or averages -- one of the type's number_fields.",
    },
    'numerator': {
        'type': ['string', 'null'],
        'description': "tiles only, percent: the number field over field -- one of the type's number_fields.",
    },
    'part_filters': {
        'type': 'array',
        'items': _FILTER,
        'description': (
            'percent / percent_of_count: the filters for the part -- e.g. the paid invoices of all '
            "of them. Each tile's own filters still apply to both. On an existing report, [] removes them."
        ),
    },
    'denominator_filters': {
        'type': 'array',
        'items': _FILTER,
        'description': 'percent: filters that narrow what the numerator is a percentage of.',
    },
    'average_per': {
        'type': ['string', 'null'],
        'enum': [*AVERAGE_PER, None],
        'description': 'average_over_time / average_over_working_days: per what.',
    },
    'average_from': {
        'type': ['string', 'null'],
        'description': 'an average over time: where its range starts, a date range ("Last month").',
    },
    'average_to': {
        'type': ['string', 'null'],
        'description': 'an average over time: where its range ends, a date range ("This month").',
    },
    'prefix': {
        'type': ['string', 'null'],
        'description': (
            'before the value. "auto" (the default: a currency sign for money), "none", or the text itself, e.g. "£".'
        ),
    },
    'decimal_places': {'type': ['integer', 'null'], 'description': 'decimal places (0 to 6).'},
    'icon': {
        'type': ['string', 'null'],
        'description': (
            '"auto" (by what the value is), "none", a name from the icon list (e.g. "truck", '
            '"money_pound", "percent"), or Font Awesome classes such as "fas fa-truck".'
        ),
    },
    'style': {
        'type': ['string', 'null'],
        'description': (
            'standard (default), gauge (against its target), progress (a bar to its target, with '
            'description under it), icon_badge (description under the title, and first_item), or segments (a '
            'bar split by segment_field, with description under it).'
        ),
    },
    'description': {
        'type': ['string', 'null'],
        'description': 'style icon_badge / progress / segments: the line it shows.',
    },
    'segment_field': {
        'type': ['string', 'null'],
        'description': 'style segments: what to split the records by -- one of split_fields.',
    },
    'first_item': {
        'type': ['string', 'null'],
        'description': (
            'style icon_badge: the first record\'s field shown, with how many more ("Little Yellow '
            'Cottage +30") -- one of model_fields.'
        ),
    },
    'first_by': {
        'type': ['string', 'null'],
        'description': 'style icon_badge: which record is first -- one of model_fields.',
    },
    'first_descending': {'type': ['boolean', 'null'], 'description': 'first_by, highest first.'},
    'breakdown_order_by': {
        'type': ['string', 'null'],
        'description': 'the order of what clicking through lists (its columns).',
    },
    'breakdown_descending': {'type': ['boolean', 'null']},
}
#: What each tile (item) of a tile report can have beyond its label and filters.
ITEM_SCHEMA = {
    'target': {
        'type': ['string', 'null'],
        'description': 'the target this tile is measured against, by its slug from list_targets.',
    },
    'colour': {
        'type': ['string', 'null'],
        'description': "this tile's own colour, as #RRGGBB, over the report's.",
    },
    'part_filters': {
        'type': ['array', 'null'],
        'items': _FILTER,
        'description': "percent / percent_of_count: this tile's own part, instead of the report's part_filters.",
    },
    'was': {
        'type': ['string', 'null'],
        'description': 'changing tiles: the label a tile has now, to rename it to label.',
    },
    'new': {'type': 'boolean', 'description': 'changing tiles: add this as a new tile, with its own filters.'},
    'delete': {'type': 'boolean', 'description': 'changing tiles: take this tile out (and its places on dashboards).'},
}
#: What a change to a tile report may give: its settings, its breakdown columns and each tile's target and colour.
#: What a change to tiles may give: its own settings, and what any report has that isn't a query (its options, tags,
#: notes and switches, and whether it is shared).
TILE_EDIT_KEYS = {
    'report_id', 'kind', 'name', 'keep_filters', 'report_type', 'columns', 'items', 'options', 'shared', *SCHEMA,
    *COLUMN_CHANGES_SCHEMA, 'reorder', *report_settings.SCHEMA,
}  # fmt: skip


def settings_of(typed):
    """A tile report's settings in the plan's terms, from ``typed`` -- or a new one's defaults when None."""
    if typed is None:
        return {
            'value': 'count',
            'field': None,
            'numerator': None,
            'average_per': None,
            'average_from': None,
            'average_to': None,
            'prefix': 'auto',
            'decimal_places': 0,
            'icon': 'none',
            'style': 'standard',
            'description': None,
            'segment_field': None,
            'first_item': None,
            'first_by': None,
            'first_descending': False,
            'breakdown_order_by': None,
            'breakdown_descending': False,
            'colour': None,
            'text_colour': None,
        }
    if typed.prefix_type == PREFIX_TYPE_CUSTOM and typed.prefix:
        prefix = typed.prefix
    else:
        prefix = 'none' if typed.prefix_type == PREFIX_TYPE_NONE else 'auto'
    return {
        'value': VALUE_NAMES.get(typed.single_value_type, 'count'),
        'field': typed.field or None,
        'numerator': typed.numerator or None,
        'average_per': AVERAGE_PER_NAMES.get(typed.average_scale),
        'average_from': _range_name(typed.average_start_period) if typed.average_start_period else None,
        'average_to': _range_name(typed.average_end_period) if typed.average_end_period else None,
        'prefix': prefix,
        'decimal_places': typed.decimal_places,
        'icon': _icon_name(typed),
        'style': typed.template_style or 'standard',
        'description': typed.description or None,
        'segment_field': typed.segment_field or None,
        'first_item': typed.item_field or None,
        'first_by': typed.item_order_field or None,
        'first_descending': not typed.item_order_ascending,
        'breakdown_order_by': typed.breakdown_order_by_field or None,
        'breakdown_descending': not typed.breakdown_order_by_ascending,
        'colour': f'#{typed.tile_colour}' if typed.tile_colour else None,
        'text_colour': f'#{typed.font_colour}' if typed.font_colour else None,
    }


def _icon_name(typed):
    if typed.icon_type == IconType.AUTOMATIC:
        return 'auto'
    if typed.icon_type == IconType.LIST and typed.icon_name:
        return typed.icon_name
    if typed.icon_type == IconType.CUSTOM and typed.icon:
        return typed.icon
    if typed.icon_type == IconType.IMAGE:
        # An uploaded picture: a plan cannot give one, so it is described, and kept unless an icon is given.
        return 'image'
    return 'none'


def styles():
    """The tile styles this project offers, by their name in a plan: {'standard': '', 'gauge': 'gauge', ...}."""
    choices = get_template_type_class().get_template_style_choices(instance_type='singlevaluereport')
    return {code or 'standard': code for code, _ in choices} or {'standard': ''}


def _resolve_settings(report, current, catalogue, has_breakdown, where, errors):
    """The report's own settings as it stores them: ``current`` (a new one's defaults, or an existing one's) with
    what ``report`` gives. A setting given that the value or style does not use is a mistake to point out; one
    already stored that no longer applies is cleared."""
    given = {key: report[key] for key in SCHEMA if key in report}
    merged = {**current, **{key: value for key, value in given.items() if value is not None}}
    for key, value in given.items():
        # null clears a setting (back to its default), where leaving it out keeps it.
        if value is None:
            merged[key] = settings_of(None)[key]

    value = merged['value']
    if value not in VALUES:
        errors.append(f'{where}: value must be one of {", ".join(VALUES)}.')
        value = 'count'
    stored = {'single_value_type': VALUES[value]}

    # The fields it is worked out from.
    for key, needed, noun in (
        ('field', value in WITH_FIELD, 'field'),
        ('numerator', value == 'percent', 'numerator'),
    ):
        chosen = merged[key]
        if not needed:
            if given.get(key):
                errors.append(f'{where}: {key} is not used by a {value} value.')
            stored[key] = None
            continue
        if not chosen:
            errors.append(f"{where}: a {value} value needs a {noun}: one of the type's number_fields.")
        elif chosen not in catalogue.number_fields:
            errors.append(
                f'{where}: {noun} "{chosen}" is not a number field of {catalogue.report_type.name}. Search for '
                'one: its number_fields.'
            )
        stored[key] = chosen

    # An average over time: per what, over which range.
    over_time = value in OVER_TIME
    stored.update(average_scale=None, average_start_period=None, average_end_period=None)
    for key in ('average_per', 'average_from', 'average_to'):
        if not over_time:
            if given.get(key):
                errors.append(f'{where}: {key} is only for an average over time.')
            continue
        if not merged[key]:
            errors.append(f'{where}: an average over time needs {key}.')
    if over_time:
        if merged['average_per']:
            if merged['average_per'] not in AVERAGE_PER:
                errors.append(f'{where}: average_per must be one of {", ".join(AVERAGE_PER)}.')
            stored['average_scale'] = AVERAGE_PER.get(merged['average_per'])
        if merged['average_from']:
            stored['average_start_period'] = range_type(merged['average_from'], where, 'average_from', errors)
        if merged['average_to']:
            stored['average_end_period'] = range_type(merged['average_to'], where, 'average_to', errors)

    # How the value is written.
    prefix = str(merged['prefix'] or 'auto').strip()
    if prefix.lower() == 'auto':
        stored.update(prefix_type=PREFIX_TYPE_AUTOMATIC, prefix=None)
    elif prefix.lower() == 'none':
        stored.update(prefix_type=PREFIX_TYPE_NONE, prefix=None)
    else:
        if len(prefix) > MAX_PREFIX:
            errors.append(f'{where}: a prefix can be at most {MAX_PREFIX} characters.')
        stored.update(prefix_type=PREFIX_TYPE_CUSTOM, prefix=prefix[:MAX_PREFIX])
    decimals = merged['decimal_places']
    if not isinstance(decimals, int) or isinstance(decimals, bool) or not 0 <= decimals <= MAX_DECIMALS:
        errors.append(f'{where}: decimal_places must be a whole number from 0 to {MAX_DECIMALS}.')
        decimals = 0
    stored['decimal_places'] = decimals

    stored.update(_resolve_icon(merged['icon'], given.get('icon'), where, errors))
    stored.update(_resolve_style(merged, given, catalogue, where, errors))

    # What clicking through lists, in what order.
    order_by = merged['breakdown_order_by']
    if order_by and not has_breakdown:
        if given.get('breakdown_order_by'):
            errors.append(f'{where}: breakdown_order_by orders the columns clicking through lists: give columns.')
        order_by = None
    if order_by and order_by not in catalogue.order_fields:
        errors.append(f'{where}: breakdown_order_by "{order_by}" is not a column it can be ordered by.')
    stored['breakdown_order_by_field'] = order_by
    stored['breakdown_order_by_ascending'] = not merged['breakdown_descending']

    stored['tile_colour'] = _colour(merged['colour'], where, 'colour', errors)
    stored['font_colour'] = _colour(merged['text_colour'], where, 'text_colour', errors)
    return stored


def _resolve_icon(icon, given, where, errors):
    icon = str(icon or 'none').strip()
    if icon == 'image':
        if given:
            errors.append(f'{where}: an image icon is uploaded in the report editor; give an icon name instead.')
        return {}  # the picture it has stays
    if icon.lower() == 'none':
        return {'icon_type': IconType.NONE, 'icon_name': None, 'icon': None}
    if icon.lower() == 'auto':
        return {'icon_type': IconType.AUTOMATIC, 'icon_name': None, 'icon': None}
    icons = get_single_value_icons()
    if icon in icons:
        return {'icon_type': IconType.LIST, 'icon_name': icon, 'icon': None}
    if ICON_CLASSES.match(icon) and len(icon) <= 64:
        return {'icon_type': IconType.CUSTOM, 'icon_name': None, 'icon': icon}
    some = ', '.join(list(icons)[:30])
    errors.append(f'{where}: icon "{icon}" is not one of the icons ({some}, ...) or Font Awesome classes.')
    return {}


def _resolve_style(merged, given, catalogue, where, errors):
    offered = styles()
    style = str(merged['style'] or 'standard').strip().lower()
    if style not in offered:
        errors.append(f'{where}: style must be one of {", ".join(offered)}.')
        style = 'standard'
    stored = {'template_style': offered.get(style, '') or None}
    uses = {
        'description': style in DESCRIBED_STYLES,
        'segment_field': style == 'segments',
        'first_item': style == 'icon_badge',
        'first_by': style == 'icon_badge',
    }
    for key, used in uses.items():
        if not used and given.get(key):
            errors.append(f'{where}: {key} is not shown by the {style} style.')
    description = (merged['description'] or '').strip() if uses['description'] else ''
    if len(description) > MAX_DESCRIPTION:
        errors.append(f'{where}: a description can be at most {MAX_DESCRIPTION} characters.')
    stored['description'] = description[:MAX_DESCRIPTION] or None
    segment_field = merged['segment_field'] if uses['segment_field'] else None
    if uses['segment_field'] and not segment_field:
        errors.append(f"{where}: a segments tile needs segment_field: one of the type's split_fields.")
    elif segment_field and segment_field not in catalogue.split_fields:
        errors.append(
            f'{where}: segment_field "{segment_field}" is not a field to split {catalogue.report_type.name} by. '
            'Choose one of its split_fields.'
        )
    stored['segment_field'] = segment_field
    for key, field in (('first_item', 'item_field'), ('first_by', 'item_order_field')):
        chosen = merged[key] if uses[key] else None
        if chosen and chosen not in catalogue.model_fields:
            errors.append(f'{where}: {key} "{chosen}" is not one of the model_fields of {catalogue.report_type.name}.')
        stored[field] = chosen
    stored['item_order_ascending'] = not merged['first_descending']
    return stored


def _resolve_parts(report, stored, catalogue, where, errors, new):
    """A percentage's part (part_filters) and what it is a part of (denominator_filters), as the queries saved on
    each tile. UNCHANGED for each one an existing report keeps; None for none."""
    value = VALUE_NAMES[stored['single_value_type']]
    results = []
    for key, used in (('part_filters', value in PERCENTS), ('denominator_filters', value == 'percent')):
        filters = report.get(key)
        if not used:
            if filters:
                which = ' or '.join(PERCENTS) if key == 'part_filters' else 'percent'
                errors.append(f'{where}: {key} are only for a {which} value.')
            # Cleared when the value no longer uses it, as the report editor would not show it.
            results.append(None)
        elif filters is None:
            results.append(None if new else UNCHANGED)
        else:
            results.append(_query(catalogue, filters, f'{where} {key}', errors) if filters else None)
    items = report.get('items') or [{}]
    own = all(isinstance(item, dict) and item.get('part_filters') for item in items)
    if new and value == 'percent_of_count' and not report.get('part_filters') and not own:
        errors.append(f'{where}: percent_of_count needs part_filters: which records it is the share of.')
    return results


def _target(slug, value, where, errors):
    """The target a tile is measured against, by its slug or name. A percentage is measured against a percentage
    target, and anything else against a count or money one."""
    target = Target.objects.filter(slug=slug).first() or Target.objects.filter(name__iexact=slug).first()
    if target is None:
        errors.append(f'{where}: there is no target "{slug}". Use list_targets.')
        return None
    percentage = target.target_type == Target.TargetType.PERCENTAGE
    if percentage != (value in PERCENTS):
        errors.append(
            f'{where}: target "{target.name}" is a {target.get_target_type_display().lower()} target, which a '
            f'{value} value is not measured against.'
        )
    return target


def _tile_part(item, value, catalogue, where, errors):
    """{'extra_query': a tile's own part of a percentage}, or {} where it gives none and takes the report's."""
    filters = item.get('part_filters')
    if filters is None or (not filters and value not in PERCENTS):
        return {}
    if value not in PERCENTS:
        errors.append(f'{where}: part_filters are only for a {" or ".join(PERCENTS)} value.')
        return {}
    if not isinstance(filters, list):
        errors.append(f'{where}: part_filters must be a list of filters.')
        return {}
    if not filters and value == 'percent_of_count':
        errors.append(f'{where}: percent_of_count needs part_filters: which records it is the share of.')
    return {'extra_query': _query(catalogue, filters, f'{where} part_filters', errors) if filters else None}


def _has_part(query):
    return bool(query and query.get('rules'))


def _check_parts(typed, part_query, tiles, entries, added, where, errors):
    """Every tile a change leaves is a share of something: without a part it shows 100%. One that had no part
    before, in a report that was percent_of_count already, is as its editor left it, and does not stop other changes."""
    was_share = VALUE_NAMES.get(typed.single_value_type) == 'percent_of_count'
    deleted = {entry['name'] for entry in entries if entry['delete']}
    queries = list(typed.reportquery_set.order_by('order', 'pk'))
    missing = []
    for query in queries:
        if query.name in deleted:
            continue
        part = tiles.get(query.pk, {}).get('extra_query', query.extra_query if part_query is UNCHANGED else part_query)
        if not _has_part(part) and (not was_share or _has_part(query.extra_query)):
            missing.append(query.name)
    # A new tile takes the report's part, or the first tile's.
    shared = part_query if part_query is not UNCHANGED else (queries[0].extra_query if queries else None)
    missing += [tile['label'] for tile in added if not _has_part(tile.get('extra_query', shared))]
    if missing:
        errors.append(
            f'{where}: percent_of_count needs part_filters: which records it is the share of. There are none for '
            f'{", ".join(missing)}. Give them for the report, or for each tile.'
        )


def _resolve_tile(item, stored, catalogue, where, errors):
    """A new tile's target and colour, and its own part of a percentage."""
    value = VALUE_NAMES[stored['single_value_type']]
    item = item if isinstance(item, dict) else {}
    return {
        'target': _target(item['target'], value, where, errors) if item.get('target') else None,
        'colour': _colour(item.get('colour'), where, 'colour', errors),
        **_tile_part(item, value, catalogue, where, errors),
    }


def _resolve_tile_changes(items, existing, stored, catalogue, where, errors):
    """Each tile a change names: one it has, by its label or the label it had (``was``, to rename it) -- its target,
    colour, own filters (those given replace them; none keeps them) or ``delete``; or a new one (``new``). Returns
    ({query pk: target and colour}, [renames, filters and deletes, for queries.resolve], [new tiles])."""
    if not items:
        return {}, [], []
    value = VALUE_NAMES[stored['single_value_type']]
    tiles = {query.name.strip().lower(): query for query in existing.reportquery_set.all()}
    changes, entries, added = {}, [], []
    for number, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            continue
        here = f'{where} item {number}'
        label = str(item.get('label') or '').strip()
        was = str(item.get('was') or '').strip()
        change = {}
        if 'target' in item:
            change['target'] = _target(item['target'], value, here, errors) if item['target'] else None
        if 'colour' in item:
            change['colour'] = _colour(item['colour'], here, 'colour', errors)
        change.update(_tile_part(item, value, catalogue, here, errors))
        if item.get('new'):
            if was or item.get('delete'):
                errors.append(f'{here}: a new tile has no was or delete.')
            elif not label:
                errors.append(f'{here}: a new tile needs a label.')
            else:
                added.append({'label': label, 'rules': _rules(catalogue, item.get('filters') or [], here, errors),
                              **change})  # fmt: skip
            continue
        query = tiles.get((was or label).lower())
        if query is None:
            errors.append(
                f'{here}: it has no tile "{was or label}" (its tiles: {", ".join(q.name for q in tiles.values())}). '
                'To add one, give new: true.'
            )
            continue
        entry = {
            'name': query.name,
            'rename': label if was else None,
            'filters': item.get('filters') or None,
            'delete': bool(item.get('delete')),
        }
        if entry['rename'] or entry['filters'] is not None or entry['delete']:
            entries.append(entry)
        elif not change:
            errors.append(f"{here}: give the tile's new label (with was), filters, target or colour, or delete.")
        if change:
            changes[query.pk] = change
    return changes, entries, added


#: What a change to a tile report can change.
CHANGEABLE = (
    "its settings, columns and tiles: each one's label, filters, target and colour; tiles added, taken out or reordered"
)


class TilesKind(BreakdownColumns, ReportKind):
    """A single value report: one value per tile, each tile one of its saved queries with a dashboard slot of its
    own."""

    kind = 'tiles'
    instance_type = 'singlevaluereport'
    flags = ('record_nav',)
    label = 'a tile report'
    plural = 'tiles'
    description = 'one value per tile: a count, sum, percentage or average'
    editable_summary = CHANGEABLE
    has_versions = False
    no_versions_reason = 'Each tile is already its own filter.'
    #: A slot per tile on a dashboard, which one report cannot step into.
    can_replace = False
    slot_per_query = True
    default_width = 'sixth'
    columns_use = 'what clicking through a tile lists.'
    items_use = 'one per tile.'
    schema = {**SCHEMA, **COLUMN_CHANGES_SCHEMA}
    item_schema = ITEM_SCHEMA

    def resolve(self, report, resolved, catalogue, where, errors, catalogues=None):
        resolved['column_options'] = with_currency_totals(resolved['column_options'], report.get('columns'), catalogue)
        resolved['colour'] = _colour(report.get('colour'), where, 'colour', errors)
        resolved['text_colour'] = _colour(report.get('text_colour'), where, 'text_colour', errors)
        resolved['items'] = series_items(report, catalogue, where, errors, MAX_TILES)
        current = settings_of(None)
        resolved['settings'] = _resolve_settings(report, current, catalogue, bool(resolved['columns']), where, errors)
        parts = _resolve_parts(report, resolved['settings'], catalogue, where, errors, new=True)
        resolved['part_query'], resolved['denominator_query'] = parts
        for number, (item, given) in enumerate(zip(resolved['items'], report.get('items') or [], strict=False), 1):
            item.update(_resolve_tile(given, resolved['settings'], catalogue, f'{where} item {number}', errors))

    def resolve_change(self, report, existing, catalogue, where, errors):
        """A change to a tile report: its settings, its breakdown columns, and each tile's target and colour --
        never its tiles' own filters. Its own, rather than the generic change: its queries are its tiles."""
        if report.get('kind') not in (None, 'tiles'):
            errors.append(f'{where}: this report is tiles; it cannot become a {report["kind"]}. Build a new one.')
        others = sorted(
            key for key, value in report.items() if key not in TILE_EDIT_KEYS and value not in (None, [], '')
        )
        if others or report.get('keep_filters') is False:
            errors.append(
                f'{where}: on tiles, {", ".join(others) or "the filters"} cannot change: each tile is its own '
                'filter, with its own place on dashboards. Add a new tile report for other tiles.'
            )
        name = (report.get('name') or '').strip()
        if len(name) > MAX_NAME:
            errors.append(f'{where}: a name can be at most {MAX_NAME} characters.')
        typed = existing.singlevaluereport
        given_columns = report.get('columns')
        columns = _columns(given_columns, catalogue, where, errors) if given_columns is not None else None
        breakdown = {
            'columns': columns,
            'column_options': self.column_options(
                [*(given_columns or []), *(report.get('add_columns') or [])], catalogue, where, errors
            ),
        }
        self.breakdown_change(report, typed.breakdown_fields, catalogue, breakdown, where, errors)
        if has_column_changes(breakdown):
            removed = set(breakdown['remove_columns'])
            left = [f['field'] for f in typed.breakdown_fields or [] if f['field'] not in removed]
            has_breakdown = bool(columns if columns is not None else left or breakdown['add_columns'])
        else:
            has_breakdown = bool(typed.show_breakdown and typed.breakdown_fields)
        settings = _resolve_settings(report, settings_of(typed), catalogue, has_breakdown, where, errors)
        part_query, denominator_query = _resolve_parts(report, settings, catalogue, where, errors, new=False)
        tiles, entries, added = _resolve_tile_changes(report.get('items'), existing, settings, catalogue, where, errors)
        if VALUE_NAMES[settings['single_value_type']] == 'percent_of_count':
            _check_parts(typed, part_query, tiles, entries, added, where, errors)
        query_changes = None
        if entries or report.get('reorder'):
            labels = [tile['label'] for tile in added]
            query_changes = queries.resolve(
                entries, report.get('reorder'), existing, catalogue, where, errors, noun='tile', adding=labels
            )
        deleted = sum(1 for entry in entries if entry['delete'])
        if existing.reportquery_set.count() - deleted + len(added) > MAX_TILES:
            errors.append(f'{where}: a tile report can have at most {MAX_TILES} tiles.')
        changes = [key for key in SCHEMA if key in report] + (['columns'] if has_column_changes(breakdown) else [])
        given = tiles or query_changes or added
        others = any(report.get(key) is not None for key in ('options', 'shared', *report_settings.SCHEMA))
        if not (name or changes or given or others):
            errors.append(f'{where}: give what to change: a name, a setting such as value or colour, or its tiles.')
        return {
            'kind': 'tiles',
            'edit': existing,
            'catalogue': catalogue,
            'name': name or None,
            **breakdown,
            'settings': settings,
            'part_query': part_query,
            'denominator_query': denominator_query,
            'tiles': tiles,
            'query_changes': query_changes,
            'added_tiles': added,
        }

    def build(self, spec, name, note, number=0):
        """One single value report; each item is a saved query, which a dashboard shows as its own tile. ``number``: how
        many tile reports this plan has built before it, for its default colour."""
        columns = new_columns(spec)
        settings = {**spec['settings']}
        settings['tile_colour'] = settings['tile_colour'] or TILE_COLOURS[number % len(TILE_COLOURS)]
        report = SingleValueReport(
            name=name,
            report_type=spec['catalogue'].report_type,
            notes=note,
            show_breakdown=bool(columns),
            breakdown_fields=columns or None,
            **settings,
        )
        report.save()
        for item in spec['items']:
            rules = spec['query']['rules'] + item['rules']
            query = _save_query(report, {'condition': 'AND', 'valid': True, 'rules': rules}, name=item['label'])
            query.extra_query = item.get('extra_query', spec['part_query'])
            query.denominator_query = spec['denominator_query']
            query.target = item.get('target')
            query.colour = item.get('colour')
            query.save()
        return report

    def change(self, spec, typed, prefix=''):
        """Its own settings, its breakdown, and each tile's target and colour, as the plan changes them."""
        for field, value in spec['settings'].items():
            setattr(typed, field, value)
        if has_column_changes(spec):
            typed.breakdown_fields = changed_columns(spec, typed.breakdown_fields) or None
            typed.show_breakdown = bool(typed.breakdown_fields)
        typed.save()
        report = Report.objects.get(pk=typed.pk)
        # The filters its tiles share, before any is changed or added: a tile's own go on top of them.
        base = version_base([query.query for query in report.reportquery_set.order_by('order', 'pk')])
        for query in report.reportquery_set.order_by('order', 'pk'):
            changed = False
            for key in ('part_query', 'denominator_query'):
                field = 'extra_query' if key == 'part_query' else key
                if spec[key] is not UNCHANGED and getattr(query, field) != spec[key]:
                    setattr(query, field, spec[key])
                    changed = True
            for field, value in spec['tiles'].get(query.pk, {}).items():
                setattr(query, field, value)
                changed = True
            if changed:
                query.report = report
                query.save()
        queries.apply(Report.objects.get(pk=typed.pk), spec.get('query_changes'), base=base)
        first = Report.objects.get(pk=typed.pk).reportquery_set.order_by('order', 'pk').first()
        for tile in spec.get('added_tiles') or ():
            part = spec['part_query'] if spec['part_query'] is not UNCHANGED else (first.extra_query if first else None)
            denominator = spec['denominator_query']
            if denominator is UNCHANGED:
                denominator = first.denominator_query if first else None
            query = _save_query(Report.objects.get(pk=typed.pk), with_rules(base, tile['rules']), name=tile['label'])
            query.extra_query = tile.get('extra_query', part)
            query.denominator_query = denominator
            query.target = tile.get('target')
            query.colour = tile.get('colour')
            query.save()
            queries.place_new(Report.objects.get(pk=typed.pk), query, tile['label'])
        if spec.get('added_tiles') and spec.get('query_changes') and spec['query_changes']['order']:
            # The order names the new tiles too: put once they are there.
            queries.apply(Report.objects.get(pk=typed.pk), {'queries': [], 'order': spec['query_changes']['order']})
        return Report.objects.get(pk=typed.pk)

    def read(self, report, typed):
        """Its settings, its breakdown columns and each tile, with its target, colour and stored filter."""
        tiles = []
        part = denominator = None
        for query in report.reportquery_set.select_related('target').order_by('order', 'pk'):
            part = part or query.extra_query
            denominator = denominator or query.denominator_query
            tiles.append(
                {
                    'label': query.name,
                    'target': query.target.slug if query.target else None,
                    'colour': f'#{query.colour}' if query.colour else None,
                    'stored_filter': query.query,
                    'stored_part_filter': query.extra_query,
                }
            )
        if all(tile['stored_part_filter'] == part for tile in tiles):
            # The report's, given once below.
            for tile in tiles:
                del tile['stored_part_filter']
        return {
            'changeable': CHANGEABLE,
            **settings_of(typed),
            'columns': [read_column(field) for field in typed.breakdown_fields or []],
            'stored_part_filter': part,
            'stored_denominator_filter': denominator,
            'items': tiles,
        }
