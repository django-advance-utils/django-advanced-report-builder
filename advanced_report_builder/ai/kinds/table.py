"""A table: rows of records, or of groups when a column adds them up. Its columns take the table editor's options
(sum_by, group_by, total, decimal places, alignment, prefix, a column's own filter); an existing table can have
columns added, taken out and changed, its pivots, ordering and rows per page."""

import json
import re

from django.db import transaction

from advanced_report_builder.ai.catalogue import MATHS_ID, MATHS_PREFIX, REPEAT
from advanced_report_builder.ai.common import (
    _COLUMN,
    ALIGNS,
    COLUMN_OPTIONS,
    COMBINE_DATES,
    COMBINE_YES_NO,
    DATE_FORMATS,
    DATE_TIME_FORMATS,
    DELIMITERS,
    MATHS,
    MAX_PIVOT_VALUES,
    PAGE_LENGTHS,
    PERIODS,
    SUM_BY,
    UNCHANGED,
    _checked,
    _columns,
    _is_id,
    _link,
    check_split_size,
    default_title,
    option_given,
)
from advanced_report_builder.ai.kinds.base import PERIOD_NAMES, ReportKind, _pairs, _save_queries, _series_filter
from advanced_report_builder.ai.rules import _rules
from advanced_report_builder.models import TableReport
from advanced_report_builder.utils import decode_attribute, encode_attribute, split_attr

ALL_KINDS = (
    'date',
    'currency',
    'number',
    'link',
    'many_text',
    'many_yes_no',
    'many_date',
    'worked_out',
    'other',
    'maths',
)

#: What each option of a table column needs the column to be.
COLUMN_OPTION_KINDS = {
    'sum_by': ('number', 'currency'),
    'total': ('number', 'currency', 'worked_out', 'maths'),
    'extra_total': ('number', 'currency', 'worked_out'),
    # A currency column is always shown to 2 places: the editor has no decimal places for one.
    'decimal_places': ('number', 'maths'),
    'align': ('number', 'currency', 'maths'),
    'id': ('number', 'currency'),
    'split_by': ('number', 'currency'),
    'maths': ('maths',),
    'of': ('maths',),
    'hidden': ('maths',),
    'filters': ('number', 'currency', 'many_text', 'many_yes_no', 'many_date'),
    'prefix': ('currency',),
    'group_by': ('date',),
    'heading': ALL_KINDS,
    'max_width': ALL_KINDS,
    'date_format': ('date', 'many_date'),
    'link_text': ('link',),
    'link_css': ('link',),
    'icon': ('link',),
    'delimiter': ('many_text', 'many_date'),
    'combine': ('many_yes_no', 'many_date'),
}


def _groups(column_options, catalogue):
    """Whether any column adds up its rows or groups them by a period -- not one combining several records' values,
    which stores how it does so the same way."""
    return any(
        'annotations_' in attributes and not catalogue.column_kind(column).startswith('many_')
        for column, attributes in column_options.items()
    )


def _check_grouping(columns, column_options, catalogue, where, errors):
    """In a table that adds up its rows, every column either adds up, shows a date as its period, or is text the rows
    are grouped by. A number, a date or a link shown as it is would be one per record, splitting every group back
    into its records."""
    if not _groups(column_options, catalogue):
        return
    for column, _ in columns:
        # One that comes with a sum of its own adds up the group's as it is.
        if 'annotations_' in column_options.get(column, '') or catalogue.is_worked_out(column):
            continue
        kind = catalogue.column_kind(column)
        if kind in ('number', 'currency'):
            errors.append(f'{where}: "{column}" needs a sum_by, as the table adds up its rows -- or leave it out.')
        elif kind == 'date':
            errors.append(f'{where}: "{column}" needs a group_by, as the table adds up its rows -- or leave it out.')
        elif kind == 'link':
            errors.append(f'{where}: "{column}" links to one record, so it cannot be in a table that adds up its rows.')


def _page_length(value, where, errors):
    """Rows per page, or None to leave it (a new table's default is 25)."""
    if value in (None, ''):
        return None
    if value not in PAGE_LENGTHS:
        errors.append(f'{where}: page_length must be one of {", ".join(map(str, PAGE_LENGTHS))}.')
        return None
    return value


def resolve_column_changes(report, stored_fields, catalogue, resolved, where, errors, *, table=True):
    """A change's columns, checked against the columns it will have: the whole list in ``columns``, or
    add_columns and remove_columns against ``stored_fields``, the ones it has. An added column it already has is
    changed where it is -- its title and the options given -- or moved, given after_column or first. ``table``: a
    table's columns, which must not all go, and which add up their rows together; else a breakdown's (what clicking
    through lists), which can all go."""
    added = report.get('add_columns') or []
    removed = report.get('remove_columns') or []
    resolved['add_columns'] = []
    resolved['remove_columns'] = []
    stored_fields = keyed(stored_fields)
    stored = {field['field']: field.get('data_attr', '') for field in stored_fields}
    resolved['column_options'] = with_currency_totals(
        resolved['column_options'], [*(report.get('columns') or []), *added], catalogue, existing=stored
    )
    noun = 'table' if table else 'breakdown'
    if not added and not removed:
        if resolved['columns'] is not None and table:
            options = {column: merge_attributes(stored.get(column, ''), resolved['column_options'].get(column))
                       for column, _ in resolved['columns']}  # fmt: skip
            shown = [column for column, _ in resolved['columns']]
            _check_grouping(resolved['columns'], options, catalogue, where, errors)
            _check_repeats(shown, options, stored, catalogue, where, errors)
            _check_maths(shown, options, catalogue, where, errors)
        elif table:
            options = {column: merge_attributes(attributes, resolved['column_options'].get(column))
                       for column, attributes in stored.items()}  # fmt: skip
            _check_maths(list(stored), options, catalogue, where, errors)
        return
    if resolved['columns'] is not None:
        errors.append(f'{where}: give columns (the whole list), or add_columns and remove_columns, not both.')
        return
    having = [field['field'] for field in stored_fields or []]
    for column in removed:
        if column not in having:
            errors.append(
                f'{where}: remove_columns: the {noun} has no column "{column}".{_named(column, having, catalogue)}'
            )
        else:
            resolved['remove_columns'].append(column)
    left = [column for column in having if column not in resolved['remove_columns']]
    known = [
        entry
        for entry in added
        if catalogue.is_column(entry if isinstance(entry, str) else entry.get('column', ''), maths=table)
    ]
    for entry, (column, title) in zip(known, _columns(added, catalogue, where, errors, table), strict=True):
        after = entry.get('after_column') if isinstance(entry, dict) else None
        first = bool(entry.get('first')) if isinstance(entry, dict) else False
        if after and first:
            errors.append(f'{where}: add_columns "{column}": give after_column or first, not both.')
            continue
        if after and (after not in left or after == column):
            errors.append(
                f'{where}: add_columns "{column}": after_column "{after}" is not another column of the {noun}.'
            )
            continue
        changed = column in left
        if changed and not (isinstance(entry, dict) and entry.get('change') is True):
            # One that combines several records' values stores how the same way, but it adds up no rows.
            many = catalogue.column_kind(column).startswith('many_')
            differs = [] if many else _counts_differently(stored[column], resolved['column_options'].get(column))
            if differs:
                beside = (
                    f' To add another beside it, give it as "{catalogue.field_of(column)}{REPEAT}<name>".'
                    if catalogue.column_kind(column) in ('number', 'currency') and not catalogue.is_worked_out(column)
                    else ''
                )
                errors.append(
                    f'{where}: add_columns "{column}": the table has that column already, and this would replace its '
                    f'{" and ".join(differs)}.{beside} To change the one it has, give change: true.'
                )
                continue
        resolved['add_columns'].append(
            {'column': column, 'title': title, 'after': after, 'first': first, 'changed': changed}
        )
        if not changed:
            left.append(column)
    if not left and table:
        errors.append(f'{where}: a table needs columns; this would take them all out.')
        return
    if table:
        # The columns it will have, each with the options it keeps or is given.
        options = {column: merge_attributes(stored.get(column, ''), resolved['column_options'].get(column))
                   for column in left}  # fmt: skip
        _check_grouping([(column, '') for column in left], options, catalogue, where, errors)
        _check_repeats(left, options, stored, catalogue, where, errors)
        _check_maths(left, options, catalogue, where, errors)


def _named(column, columns, catalogue):
    """What to say of a field given by itself, when the table has it only in columns with names of their own."""
    names = [f'"{name}"' for name in columns if REPEAT in name and catalogue.field_of(name) == column]
    return f' It shows that field as {", ".join(names)}: say which.' if names and column not in columns else ''


def _counts_differently(stored, given):
    """What the options ``given`` would replace of how a stored column counts, adds up or groups its rows, in the
    plan's words: asked to add a column, a change of that would lose the one there."""
    had, new = _pairs(stored), _pairs(given or '')
    if 'annotations_type' not in had and 'annotations_value' not in had:
        return []
    differs = [
        word
        for key, word in (('annotations_type', 'sum_by'), ('annotations_value', 'group_by'),
                          ('annotation_column_id', 'id'))
        if key in new and key in had and new[key] != had[key]
    ]  # fmt: skip
    # Taking a filter or a split off is asked for by name ([] or ""); giving one makes it a column of something else.
    for key, word in (('filter', 'filters'), ('multiple_column_field', 'split_by')):
        if new.get(key, REMOVE) != REMOVE and new[key] != had.get(key):
            differs.append(word)
    return differs


def _check_repeats(columns, options, stored, catalogue, where, errors):
    """Each column that is another of a field the table shows adds it up its own way, under a name of its own."""
    for column in columns:
        if REPEAT not in column:
            if column not in stored and (named := _named(column, list(stored), catalogue)):
                errors.append(f'{where}: "{column}":{named}')
            continue
        name = column.partition(REPEAT)[2]
        if column not in stored and not (MATHS_ID.match(name) and catalogue.is_free_id(name)):
            errors.append(
                f'{where}: "{column}": the name after {REPEAT} is letters, digits and _, starting with a letter, and '
                'not a field of the report type.'
            )
        elif 'annotations_type' not in _pairs(options.get(column, '')):
            errors.append(f'{where}: "{column}" needs a sum_by: it is another column of that field, added up.')


def _sorted_by(field, columns):
    """The column a table ordered by ``field`` is sorted on: the last that shows it."""
    return next((c for c in reversed(columns) if c == field or c.partition(REPEAT)[0] == field), field)


def _order_by(order_by, columns, catalogue, where, errors):
    """The field stored to sort a table by the column ``order_by``, which must be the last to show that field."""
    if not order_by:
        return None
    field = catalogue.field_of(order_by) if catalogue.is_repeat(order_by) else order_by
    last = _sorted_by(field, columns)
    if field in catalogue.columns and last != order_by:
        errors.append(
            f'{where}: a table with several columns of a field is sorted by the last of them, "{last}", not '
            f'"{order_by}": put the one to sort by last, or give order_by "{last}".'
        )
    return field


def _column_options(entries, catalogue, where, errors):
    """{column id: data_attr} for the columns in ``entries`` that give options -- the attributes the table
    editor saves for them. Only a table's columns take options, and each only those its kind can have."""
    options = {}
    for entry in entries or ():
        if not isinstance(entry, dict):
            continue
        given = {key: entry[key] for key in COLUMN_OPTIONS if option_given(entry.get(key))}
        if 'prefix' in entry and entry['prefix'] == '':
            given['prefix'] = ''
        # False is an answer for these: take a total off, hide a heading, a link's text no icon.
        off = {key for key in ('total', 'extra_total', 'heading', 'icon', 'hidden') if entry.get(key) is False}
        if entry.get('filters') == []:
            off.add('filters')
        given.pop('heading', None)
        if entry.get('heading') is True:
            given['heading'] = True
        for key in ('link_text', 'date_format', 'split_by'):
            if entry.get(key) == '':
                given[key] = ''
        if not given and not off:
            continue
        column = entry.get('column', '')
        if not catalogue.is_column(column, maths=True):
            continue  # Reported by _columns.
        here = f'{where} column "{column}"'
        if column in options:
            errors.append(
                f'{here}: give each column with options once. For another column of the same field, name it: '
                f'"{catalogue.field_of(column)}{REPEAT}<name>".'
            )
            continue
        kind = catalogue.column_kind(column)
        # total false on a column that can't have one is no mistake: there is none to take off.
        wrong = [
            key
            for key in [*given, *(off - {'total', 'extra_total', 'filters', 'hidden'})]
            if kind not in COLUMN_OPTION_KINDS[key]
        ]
        if wrong:
            needs = ' or '.join(sorted({k for key in wrong for k in COLUMN_OPTION_KINDS[key]}))
            errors.append(f'{here}: {", ".join(wrong)} need a {needs} column; this one is {kind}.')
            continue
        worked_out = catalogue.is_worked_out(column)
        if worked_out and (wrong := [key for key in ('sum_by', 'id') if key in given]):
            errors.append(f'{here}: it comes with a sum of its own, so it takes no {" or ".join(wrong)}; leave it out.')
            continue
        if 'extra_total' in given and not catalogue.has_extra_totals(column):
            errors.append(f'{here}: extra_total needs one of the extra_total_columns; this one has no extra rows.')
            continue
        attributes = []
        if 'sum_by' in given:
            if given['sum_by'] not in SUM_BY:
                errors.append(f'{here}: sum_by must be one of {", ".join(SUM_BY)}.')
                continue
            attributes.append(f'annotations_type-{SUM_BY[given["sum_by"]]}')
        if 'group_by' in given:
            if given['group_by'] not in PERIODS:
                errors.append(f'{here}: group_by must be one of {", ".join(PERIODS)}.')
                continue
            attributes.append(f'annotations_value-{PERIODS[given["group_by"]]}')
        if 'align' in given:
            if given['align'] not in ALIGNS:
                errors.append(f'{here}: align must be one of {", ".join(ALIGNS)}.')
                continue
            attributes.append(f'alignment-{ALIGNS[given["align"]]}')
        if given.get('total'):
            attributes.append('show_totals-1')
        elif 'total' in off:
            attributes.append(f'show_totals-{REMOVE}')
        if given.get('extra_total'):
            attributes.append('extra_totals-1')
        elif 'extra_total' in off:
            attributes.append(f'extra_totals-{REMOVE}')
        if 'heading' in off:
            attributes.append('display_heading-0')
        elif given.get('heading'):
            attributes.append(f'display_heading-{REMOVE}')
        if 'max_width' in given:
            width = given['max_width']
            if not _is_id(width) and width != 0 or not 0 <= width <= 2000:
                errors.append(f'{here}: max_width must be a whole number of pixels up to 2000, or 0 for no limit.')
                continue
            attributes.append(f'max_width-{width or REMOVE}')
        if 'date_format' in given:
            formats = {**DATE_FORMATS, **(DATE_TIME_FORMATS if catalogue.is_date_time(column) else {})}
            name = given['date_format']
            if name in ('', 'auto'):
                attributes.append(f'date_format-{REMOVE}')
            elif name not in formats:
                errors.append(f'{here}: date_format must be one of auto, {", ".join(formats)}.')
                continue
            else:
                attributes.append(f'date_format-{formats[name]}')
        if 'link_text' in given:
            text = str(given['link_text'])
            if '<' in text or len(text) > 100:
                errors.append(f'{here}: link_text is plain text (no <), at most 100 characters.')
                continue
            attributes.append(f'link_html-{encode_attribute(text) if text else REMOVE}')
        if 'link_css' in given:
            classes = str(given['link_css'])
            if not re.fullmatch(r'[\w\- ]{0,100}', classes):
                errors.append(f'{here}: link_css is CSS class names, separated by spaces.')
                continue
            attributes.append(f'link_css-{encode_attribute(classes) if classes else REMOVE}')
        if given.get('icon'):
            attributes.append('is_icon-1')
        elif 'icon' in off:
            attributes.append(f'is_icon-{REMOVE}')
        if 'delimiter' in given:
            if given['delimiter'] not in DELIMITERS:
                errors.append(f'{here}: delimiter must be one of {", ".join(DELIMITERS)}.')
                continue
            attributes.append(f'delimiter_type-{DELIMITERS[given["delimiter"]]}')
        if 'combine' in given:
            choices = COMBINE_YES_NO if kind == 'many_yes_no' else COMBINE_DATES
            if given['combine'] not in choices:
                errors.append(f'{here}: combine must be one of {", ".join(choices)} for this column.')
                continue
            attributes.append(f'annotations_type-{choices[given["combine"]]}')
        if 'decimal_places' in given:
            places = given['decimal_places']
            if not _is_id(places) or not 0 <= places <= 6:
                errors.append(f'{here}: decimal_places must be a whole number from 0 to 6.')
                continue
            attributes.append(f'decimal_places-{places}')
        if 'prefix' in given:
            prefix = str(given['prefix'])
            if len(prefix) > 10:
                errors.append(f'{here}: a prefix can be at most 10 characters.')
                continue
            # The site's own sign for "auto", none at all for "", else a custom one.
            kind_of_prefix = 0 if prefix.lower() == 'auto' else 2 if prefix else 1
            attributes.append(f'currency_prefix_type-{kind_of_prefix}')
            if kind_of_prefix == 2:
                attributes.append(f'currency_prefix-{encode_attribute(prefix)}')
        if not _maths_options(column, given, off, kind, catalogue, here, errors, attributes):
            continue
        if 'filters' in given:
            many = kind.startswith('many_')
            if 'sum_by' not in given and not many and not worked_out:
                errors.append(f'{here}: filters count or add up only some rows, so they need sum_by too.')
                continue
            rules = _rules(catalogue.list_catalogue(column) if many else catalogue, given['filters'], here, errors)
            query = {'condition': 'AND', 'valid': True, 'rules': rules}
            attributes += ['has_filter-1', f'filter-{encode_attribute(json.dumps(query))}']
        elif 'filters' in off:
            attributes += [f'has_filter-{REMOVE}', f'filter-{REMOVE}']
        if worked_out and (given.get('filters') or given.get('split_by')):
            # How a column with a sum of its own is told to take them.
            attributes.append('append_annotation_query-1')
        options[column] = '-'.join(attributes)
    return options


def _maths_options(column, given, off, kind, catalogue, here, errors, attributes):
    """A column's id, split and maths settings added to ``attributes``; False, with the problem added, if any is
    wrong. Whether a maths column's operands are columns of the table is checked with all its columns
    (``_check_maths``)."""
    own_name = '' if kind == 'maths' else _own_name(column)
    if own_name and given.get('id', own_name) != own_name:
        errors.append(f'{here}: its id is the name after {REPEAT}, "{own_name}"; leave id out.')
        return False
    if own_name:
        attributes.append(f'annotation_column_id-{encode_attribute(own_name)}')
    elif 'id' in given:
        name = str(given['id'])
        if not MATHS_ID.match(name) or not catalogue.is_free_id(name):
            errors.append(
                f'{here}: id is letters, digits and _, starting with a letter, and not a field of the report type.'
            )
            return False
        attributes.append(f'annotation_column_id-{encode_attribute(name)}')
    if 'split_by' in given:
        split = given['split_by']
        if split == '':
            attributes += [f'multiple_columns-{REMOVE}', f'multiple_column_field-{REMOVE}']
        elif split not in catalogue.split_by_fields:
            errors.append(
                f'{here}: split_by "{split}" is not one of its split_by_fields: '
                f'{", ".join(catalogue.split_by_fields) or "none"}.'
            )
            return False
        else:
            attributes += ['multiple_columns-1', f'multiple_column_field-{split}']
    if kind != 'maths':
        return True
    if 'maths' in given:
        if given['maths'] not in MATHS:
            errors.append(f'{here}: maths must be one of {", ".join(MATHS)}.')
            return False
        field, first, second = MATHS[given['maths']]
        # The operands under the names this sum stores them by; any under another sum's names go.
        others = {name for _, *names in MATHS.values() for name in names} - {first, second}
        attributes += [f'rb_field-{field}', *(f'{name}-{REMOVE}' for name in sorted(others))]
        of = given.get('of')
        if not isinstance(of, list) or len(of) != 2 or not all(isinstance(o, str) and o for o in of):
            errors.append(f'{here}: a maths column gives of: its two columns, in order.')
            return False
        attributes += [f'{first}-{encode_attribute(of[0])}', f'{second}-{encode_attribute(of[1])}']
    elif 'of' in given:
        errors.append(f'{here}: give maths with of, as the sum says which is which.')
        return False
    if given.get('hidden'):
        attributes.append('hidden-1')
    elif 'hidden' in off:
        attributes.append(f'hidden-{REMOVE}')
    return True


def _own_name(column):
    """The name a plan gave another column of a field (``amount#total``), or '': one the table editor made without
    an id goes by its place, which is not a name to store."""
    name = column.partition(REPEAT)[2]
    return name if MATHS_ID.match(name) else ''


def keyed(columns):
    """Stored columns with each maths column under its plan name (``maths:<id>``) and its sum in ``rb_field``:
    two maths columns of the same sum are both stored as that sum. A field added up in more than one column goes by
    ``<field>#<id>`` in each -- the first without an id by the field alone, any other by its place."""
    result = []
    summed = [c.get('field') for c in columns or [] if 'annotations_type' in _pairs(c.get('data_attr', ''))]
    for index, column in enumerate(columns or []):
        if column.get('field') in MATHS_FIELDS:
            pairs = _pairs(column.get('data_attr', ''))
            name = decode_attribute(pairs['column_id']) if pairs.get('column_id') else f'{column["field"]}_{index}'
            column = {
                **column,
                'field': f'{MATHS_PREFIX}{name}',
                'data_attr': merge_attributes(column.get('data_attr', ''), f'rb_field-{column["field"]}'),
            }
        elif summed.count(column.get('field')) > 1:
            pairs = _pairs(column.get('data_attr', ''))
            if pairs.get('annotation_column_id'):
                name = decode_attribute(pairs['annotation_column_id'])
            else:
                name = str(index + 1) if any(c['field'] == column['field'] for c in result) else ''
            if name:
                column = {**column, 'field': f'{column["field"]}{REPEAT}{name}'}
        result.append(column)
    return result


def unkeyed(columns):
    """Columns as the table editor stores them: each maths column as its sum, named by its column id, and another
    column of a field as that field."""
    result = []
    for column in columns:
        if column['field'].startswith(MATHS_PREFIX):
            pairs = _pairs(column.get('data_attr', ''))
            field = pairs.pop('rb_field')
            pairs['column_id'] = encode_attribute(column['field'][len(MATHS_PREFIX) :])
            # The editor stores a maths column's alignment and decimal places always: right, and 2 for a percentage.
            pairs.setdefault('alignment', '2')
            pairs.setdefault('decimal_places', '2' if field == 'rb_percentage' else '0')
            column = {**column, 'field': field, 'data_attr': '-'.join(f'{k}-{v}' for k, v in pairs.items())}
        elif REPEAT in column['field']:
            column = {**column, 'field': column['field'].partition(REPEAT)[0]}
        result.append(column)
    return result


MATHS_FIELDS = {field for field, _, _ in MATHS.values()}
MATHS_NAMES = {field: name for name, (field, _, _) in MATHS.items()}


def _check_maths(columns, options, catalogue, where, errors):
    """Each maths column of a table, with ``options`` its attributes as they will be, says its sum, and works on
    two of the table's other columns: a summed column's id, another maths column, or a number column."""
    ids = {}
    for column in columns:
        pairs = _pairs(options.get(column, ''))
        if column.startswith(MATHS_PREFIX):
            ids[column[len(MATHS_PREFIX) :]] = column
        elif pairs.get('annotation_column_id'):
            name = decode_attribute(pairs['annotation_column_id'])
            if name in ids:
                errors.append(f'{where}: two columns are named "{name}"; give each its own id.')
            ids[name] = column
    for column in columns:
        if not column.startswith(MATHS_PREFIX):
            continue
        pairs = _pairs(options.get(column, ''))
        if pairs.get('rb_field') not in MATHS_FIELDS:
            errors.append(f'{where}: maths column "{column}" needs maths (the sum) and of (its two columns).')
            continue
        _, first, second = MATHS[MATHS_NAMES[pairs['rb_field']]]
        for name in (pairs.get(first), pairs.get(second)):
            operand = decode_attribute(name) if name else ''
            if operand == column[len(MATHS_PREFIX) :]:
                errors.append(f'{where}: maths column "{column}" cannot work on itself.')
            elif operand not in ids and operand not in catalogue.maths_operands.values():
                named = ', '.join(sorted(ids)) or 'none yet: give a summed column an id'
                errors.append(
                    f'{where}: maths column "{column}" works on "{operand}", which is not a column of the table '
                    f"by id ({named}) or a number_column of the report type's own."
                )


def with_currency_totals(column_options, entries, catalogue, existing=None):
    """``column_options`` with a total line under each currency column in ``entries`` that is new (not one of
    ``existing``, {column: its stored attributes}, which keep what they have) and isn't given ``total: false``: an
    amount of money is added up at the foot of the list unless asked not to be."""
    options = dict(column_options)
    existing = existing or {}
    for entry in entries or ():
        column = entry if isinstance(entry, str) else entry.get('column', '') if isinstance(entry, dict) else ''
        if (
            column in existing
            or not catalogue.is_column(column, maths=True)
            or catalogue.column_kind(column) != 'currency'
        ):
            continue
        if isinstance(entry, dict) and entry.get('total') is False:
            continue
        attributes = options.get(column, '')
        if 'show_totals-' not in attributes:
            options[column] = '-'.join(filter(None, (attributes, 'show_totals-1')))
    return options


#: In the options a plan gives a column, the value of a key it takes off (``total: false``).
REMOVE = '~'


def merge_attributes(stored, given):
    """A column's stored attributes with those a plan gives set over them: what the editor set and the plan didn't
    mention -- a date format, a width, a sum -- is kept. A key given as REMOVE is taken off; a prefix that is not a
    custom one takes the custom text with it."""
    pairs = _pairs(stored)
    for key, value in _pairs(given).items():
        if value == REMOVE:
            pairs.pop(key, None)
        else:
            pairs[key] = value
    if pairs.get('currency_prefix_type') != '2':
        pairs.pop('currency_prefix', None)
    return '-'.join(f'{key}-{value}' for key, value in pairs.items())


def store_column(field, title, given, had, catalogue, *, named=False):
    """A column as it is stored after a plan: ``had`` (the stored one, or None for a new one) titled ``title``, with
    the attributes the plan ``given`` it merged in. A currency column given any -- or ``named`` on its own, added or
    moved -- says which prefix it shows, the site's sign unless it says otherwise, as the editor always does: one
    with attributes and no prefix type is drawn with none."""
    column = {**had, 'title': title} if had else {'field': field, 'title': title}
    if given is None and not named:
        return column
    attributes = merge_attributes(column.pop('data_attr', ''), given or '')
    if had and 'rb_field' not in _pairs(attributes) and field.startswith(MATHS_PREFIX):
        attributes = merge_attributes(attributes, f'rb_field-{_pairs(had.get("data_attr", "")).get("rb_field", "")}')
    if catalogue.column_kind(field) == 'currency' and attributes and 'currency_prefix_type' not in _pairs(attributes):
        attributes += '-currency_prefix_type-0'
    if attributes:
        column['data_attr'] = attributes
    return column


def new_columns(spec):
    """A new report's columns as it stores them, each with the options the plan gave it."""
    options = spec.get('column_options') or {}
    return unkeyed(
        [
            store_column(field, title, options.get(field), None, spec['catalogue'])
            for field, title in spec['columns'] or []
        ]
    )


def _after(spec, stored):
    """The columns a change leaves, in order, from ``stored`` ones (or their names): those the plan gives as
    ``{'field', 'title', 'given': True}``."""
    stored = [column if isinstance(column, dict) else {'field': column} for column in stored]
    if spec['columns'] is not None:
        return [{'field': field, 'title': title, 'given': True} for field, title in spec['columns']]
    columns = [column for column in stored if column['field'] not in (spec.get('remove_columns') or ())]
    for added in spec.get('add_columns') or ():
        column = {'field': added['column'], 'title': added['title'], 'given': True}
        if added['changed']:
            index = next(i for i, c in enumerate(columns) if c['field'] == added['column'])
            if not (added['after'] or added.get('first')):
                columns[index] = column
                continue
            columns.pop(index)
        if added.get('first'):
            at = 0
        else:
            at = next((i + 1 for i, c in enumerate(columns) if c['field'] == added['after']), len(columns))
        columns.insert(at, column)
    return columns


def changed_columns(spec, stored):
    """Columns after a change: the plan's whole list if it gave one -- each keeping what it had, with the options
    given merged in -- else the ones there are, less those taken out, with those added: a new one after its
    after_column (or first, or last), one already there changed where it is, or moved."""
    options = spec.get('column_options') or {}
    stored = keyed(stored)
    had = {column['field']: column for column in stored}

    def kept(field, title, named=False):
        return store_column(field, title, options.get(field), had.get(field), spec['catalogue'], named=named)

    if spec['columns'] is not None:
        return unkeyed([kept(field, title) for field, title in spec['columns']])
    return unkeyed(
        [
            kept(column['field'], column['title'], named=True) if column.get('given') else column
            for column in _after(spec, stored)
        ]
    )


def has_column_changes(spec):
    return spec['columns'] is not None or bool(spec.get('add_columns')) or bool(spec.get('remove_columns'))


def _check_split_columns(column_options, query, catalogue, where, errors):
    """Each column the plan splits into one per value has few enough values under the report's filters."""
    for column, attributes in column_options.items():
        field = _pairs(attributes).get('multiple_column_field')
        if field and field != REMOVE:
            check_split_size(catalogue, field, query, MAX_PIVOT_VALUES, 'columns', f'{where} column "{column}"', errors)


def _check_pivot_size(catalogue, pivot, query, where, errors):
    field = catalogue.pivot_database_field(pivot)
    if not field:
        return
    try:
        # In a savepoint: a query the database refuses would otherwise leave the caller's transaction aborted.
        with transaction.atomic():
            values = catalogue.queryset(query).order_by().values(field).distinct()[: MAX_PIVOT_VALUES + 1].count()
    except Exception:  # noqa: BLE001 -- a pivot we cannot count is left to the render check
        return
    if values > MAX_PIVOT_VALUES:
        errors.append(
            f'{where}: pivot "{pivot}" has more than {MAX_PIVOT_VALUES} values under these filters, which '
            'makes the page unusably long. Drop it; the table search box finds a value instead.'
        )


def _grouped(columns, catalogue):
    """``columns`` made to group their rows where any adds them up or shows a date as its period: each plain column
    is then one the rows are grouped by (the editor's "annotation label"), or every record would be a row of its
    own."""
    attributes = [column.get('data_attr', '') for column in columns]
    if not _groups({c['field']: a for c, a in zip(columns, attributes, strict=True)}, catalogue):
        return columns
    grouped = []
    for column, attribute in zip(columns, attributes, strict=True):
        kind = 'maths' if column['field'] in MATHS_FIELDS else catalogue.column_kind(column['field'])
        plain = ('annotations_' not in attribute or kind.startswith('many_')) and 'annotation_label-1' not in attribute
        if plain and (kind == 'other' or kind.startswith('many_')):
            column = {**column, 'data_attr': '-'.join(filter(None, (attribute, 'annotation_label-1')))}
        grouped.append(column)
    return grouped


SUM_BY_NAMES = {1: 'sum', 2: 'max', 3: 'min', 4: 'count', 5: 'average'}  # ANNOTATION_CHOICE_*


ALIGN_NAMES = {0: 'left', 1: 'centre', 2: 'right'}  # ALIGNMENT_CHOICE_*
DATE_FORMAT_NAMES = {value: name for name, value in {**DATE_FORMATS, **DATE_TIME_FORMATS}.items()}
DELIMITER_NAMES = {value: name for name, value in DELIMITERS.items()}


def read_column(field):
    """A table column in the plan's shape: its id, title and the options the plan can give it. Options the table
    editor sets that a plan cannot give are kept when the column is given again without options of its own."""
    field = keyed([field])[0]
    attributes = split_attr(field)
    column = {'column': field['field'], 'title': field.get('title', '')}

    def number(key):
        try:
            return int(attributes[key])
        except (KeyError, ValueError):
            return None

    if number('annotations_type') in SUM_BY_NAMES:
        column['sum_by'] = SUM_BY_NAMES[number('annotations_type')]
    if number('annotations_value') in PERIOD_NAMES:
        column['group_by'] = PERIOD_NAMES[number('annotations_value')]
    if attributes.get('show_totals') == '1':
        column['total'] = True
    if attributes.get('extra_totals') == '1':
        column['extra_total'] = True
    if number('decimal_places') is not None:
        column['decimal_places'] = number('decimal_places')
    if number('alignment') in ALIGN_NAMES:
        column['align'] = ALIGN_NAMES[number('alignment')]
    if number('currency_prefix_type') == 0:
        column['prefix'] = 'auto'
    elif number('currency_prefix_type') == 1:
        column['prefix'] = ''
    elif number('currency_prefix_type') == 2 and attributes.get('currency_prefix'):
        column['prefix'] = decode_attribute(attributes['currency_prefix'])
    if attributes.get('has_filter') == '1':
        column['stored_filter'] = _series_filter(field)
    if attributes.get('display_heading') == '0':
        column['heading'] = False
    if number('max_width'):
        column['max_width'] = number('max_width')
    if number('date_format') in DATE_FORMAT_NAMES:
        column['date_format'] = DATE_FORMAT_NAMES[number('date_format')]
    for key, name in (('link_html', 'link_text'), ('link_css', 'link_css')):
        if attributes.get(key):
            column[name] = decode_attribute(attributes[key])
    if attributes.get('is_icon') == '1':
        column['icon'] = True
    if number('delimiter_type') in DELIMITER_NAMES:
        column['delimiter'] = DELIMITER_NAMES[number('delimiter_type')]
    if attributes.get('annotation_column_id') and not field['field'].startswith(MATHS_PREFIX):
        column['id'] = decode_attribute(attributes['annotation_column_id'])
    if attributes.get('multiple_columns') == '1' and attributes.get('multiple_column_field'):
        column['split_by'] = attributes['multiple_column_field']
    if attributes.get('rb_field') in MATHS_NAMES:
        _, first, second = MATHS[MATHS_NAMES[attributes['rb_field']]]
        column['maths'] = MATHS_NAMES[attributes['rb_field']]
        column['of'] = [decode_attribute(attributes[name]) if attributes.get(name) else '' for name in (first, second)]
        if attributes.get('hidden') == '1':
            column['hidden'] = True
    return column


#: Changing one column at a time, for any report with columns: a table's, or what clicking through lists.
COLUMN_CHANGES_SCHEMA = {
    'add_columns': {
        'type': 'array',
        'items': _COLUMN,
        'description': (
            'changing a report (report_id): columns to add after those it has, each straight after its after_column '
            'if it gives one, or first. A column it already has is changed where it is instead -- its title and the '
            'options given, merged with those it has -- or moved, given after_column or first; what it adds up is '
            'changed only with change: true. Another column of a field it has: "<column id>#<name>".'
        ),
    },
    'remove_columns': {
        'type': 'array',
        'items': {'type': 'string'},
        'description': 'changing a report (report_id): column ids to take out of it.',
    },
}


def _collapsed(report, pivots, where, errors):
    """The pivots ``collapsed_pivots`` names, each one of the table's ``pivots``; None when not given."""
    collapsed = report.get('collapsed_pivots')
    if collapsed is None:
        return None
    if not isinstance(collapsed, list):
        errors.append(f'{where}: collapsed_pivots must be a list of its pivots.')
        return None
    unknown = [pivot for pivot in collapsed if pivot not in pivots]
    if unknown:
        errors.append(f'{where}: collapsed_pivots names {", ".join(map(str, unknown))}, not pivots of this table.')
    return [pivot for pivot in collapsed if pivot in pivots]


def _pivot_fields(pivots, catalogue, collapsed=None, stored=None):
    """A table's pivot_fields: each pivot as stored (``stored``), or new, collapsed or open as ``collapsed`` says
    (None: as it was, new ones open)."""
    fields = []
    for pivot in pivots:
        field = {**(stored or {}).get(pivot, {'field': pivot, 'title': catalogue.pivots[pivot]})}
        if collapsed is not None:
            field['data_attr'] = merge_attributes(field.get('data_attr'), f'collapsed-{int(pivot in collapsed)}')
        fields.append(field)
    return fields or None


class TableKind(ReportKind):
    """A table: rows of records, or of groups when a column adds them up."""

    kind = 'table'
    instance_type = 'tablereport'
    maths_columns = True
    flags = ('record_nav', 'allow_new_version', 'row_link')
    label = 'a table'
    plural = 'tables'
    description = 'rows of records'
    links = True
    fetches_rows = True
    columns_use = 'the columns, in order.'
    schema = {
        'link': {
            'type': ['string', 'null'],
            'description': (
                'a link_field from search_report_type -- the record a row opens, e.g. its company. It is shown as a '
                'column.'
            ),
        },
        'order_by': {
            'type': ['string', 'null'],
            'description': 'a column the rows are sorted by; of several columns of one field, the last.',
        },
        'descending': {'type': 'boolean', 'description': 'order_by highest first.'},
        'pivots': {'type': 'array', 'items': {'type': 'string'}, 'description': 'pivots from search_report_type.'},
        'collapsed_pivots': {
            'type': ['array', 'null'],
            'items': {'type': 'string'},
            'description': 'which of its pivots start collapsed; the rest start open.',
        },
        **COLUMN_CHANGES_SCHEMA,
        'page_length': {
            'type': ['integer', 'null'],
            'enum': [*PAGE_LENGTHS, None],
            'description': 'rows per page.',
        },
    }

    def column_options(self, entries, catalogue, where, errors):
        """A table's columns take the table editor's options, each only those its kind of column can have."""
        return _column_options(entries, catalogue, where, errors)

    def resolve_change(self, report, existing, catalogue, where, errors):
        if report.get('columns') == []:
            errors.append(f'{where}: a table needs columns.')
            report = {**report, 'columns': None}
        return super().resolve_change(report, existing, catalogue, where, errors)

    def resolve(self, report, resolved, catalogue, where, errors, catalogues=None):
        """A new table's own parts: its link, columns, pivots, ordering and rows per page."""
        resolved['column_options'] = with_currency_totals(resolved['column_options'], report.get('columns'), catalogue)
        resolved['link'] = _link(report.get('link'), catalogue, where, errors)
        resolved['page_length'] = _page_length(report.get('page_length'), where, errors)
        if not resolved['columns']:
            errors.append(f'{where}: a table needs columns.')
        elif resolved['link'] and (report.get('link') or not _groups(resolved['column_options'], catalogue)):
            # Every table links to what its rows are about, so a reader can open one from it: the link asked for
            # unless the columns already have it, or -- when none was asked for -- any link the columns have. Not
            # unasked on a table that adds up or groups its rows: a row is then a group, and a link column on each
            # record would split every group back into its records.
            shown = [column for column, _ in resolved['columns']]
            asked = bool(report.get('link'))
            if resolved['link'] not in shown if asked else not any(c in catalogue.link_fields for c in shown):
                column = resolved['link']
                resolved['columns'].insert(0, (column, default_title(catalogue.link_fields[column])))
        _check_grouping(resolved['columns'], resolved['column_options'], catalogue, where, errors)
        shown = [column for column, _ in resolved['columns']]
        _check_repeats(shown, resolved['column_options'], {}, catalogue, where, errors)
        _check_maths(shown, resolved['column_options'], catalogue, where, errors)
        _check_split_columns(resolved['column_options'], resolved['query'], catalogue, where, errors)
        resolved['pivots'] = _checked(report.get('pivots') or [], catalogue.pivots, 'pivot', where, errors)
        for pivot in resolved['pivots']:
            _check_pivot_size(catalogue, pivot, resolved['query'], where, errors)
        resolved['collapsed_pivots'] = _collapsed(report, resolved['pivots'], where, errors)
        resolved['order_by'] = self.field(
            _order_by(report.get('order_by'), shown, catalogue, where, errors),
            catalogue.columns, 'order_by', 'a column', catalogue, where, errors,
        )  # fmt: skip
        resolved['descending'] = bool(report.get('descending'))

    def resolve_own_change(self, report, existing, resolved, catalogue, where, errors):
        """A change to an existing table: only what the plan gives changes."""
        resolved['page_length'] = _page_length(report.get('page_length'), where, errors)
        resolve_column_changes(report, existing.tablereport.table_fields, catalogue, resolved, where, errors)
        pivots = report.get('pivots')
        resolved['pivots'] = _checked(pivots, catalogue.pivots, 'pivot', where, errors) if pivots is not None else None
        stored = existing.reportquery_set.order_by('order', 'pk').first()
        query = resolved['query'] or (stored.query if stored else None)
        _check_split_columns(resolved['column_options'], query, catalogue, where, errors)
        for pivot in resolved['pivots'] or []:
            _check_pivot_size(catalogue, pivot, query, where, errors)
        stored_pivots = [p['field'] for p in existing.tablereport.pivot_fields or []]
        pivots_after = resolved['pivots'] if resolved['pivots'] is not None else stored_pivots
        resolved['collapsed_pivots'] = _collapsed(report, pivots_after, where, errors)
        # UNCHANGED when not given; None when given as null, which removes the ordering.
        order_by = report.get('order_by', UNCHANGED)
        had = [column['field'] for column in keyed(existing.tablereport.table_fields)]
        after = [column['field'] for column in _after(resolved, had)]
        if order_by is not UNCHANGED:
            order_by = _order_by(order_by, after, catalogue, where, errors)
            self.field(order_by, catalogue.columns, 'order_by', 'a column', catalogue, where, errors)
        elif field := existing.tablereport.order_by_field:
            was, now = _sorted_by(field, had), _sorted_by(field, after)
            if was != now and was in after:
                errors.append(
                    f'{where}: the table is sorted by "{was}", and this would sort it by "{now}" instead, as the last '
                    f'column of that field: put "{now}" before it, or give order_by "{now}".'
                )
        resolved['order_by'] = order_by
        resolved['descending'] = report.get('descending')

    def build(self, spec, name, note, number=0):
        report = TableReport(
            name=name,
            report_type=spec['catalogue'].report_type,
            notes=note,
            table_fields=_grouped(new_columns(spec), spec['catalogue']),
            pivot_fields=_pivot_fields(spec['pivots'], spec['catalogue'], spec['collapsed_pivots']),
            order_by_field=spec['order_by'],
            order_by_ascending=not spec['descending'],
            page_length=spec.get('page_length') or 25,
        )
        report.save()
        _save_queries(report, spec)
        return report

    def edit(self, spec, typed):
        """An existing table's own settings, as the plan changes them."""
        if has_column_changes(spec):
            typed.table_fields = _grouped(changed_columns(spec, typed.table_fields), spec['catalogue'])
        if spec.get('page_length'):
            typed.page_length = spec['page_length']
        if spec['pivots'] is not None or spec['collapsed_pivots'] is not None:
            # Each pivot kept keeps how it was set up in the editor (its title, open or collapsed), unless given.
            stored = {p['field']: p for p in typed.pivot_fields or []}
            pivots = spec['pivots'] if spec['pivots'] is not None else list(stored)
            typed.pivot_fields = _pivot_fields(pivots, spec['catalogue'], spec['collapsed_pivots'], stored)
        if spec['order_by'] is not UNCHANGED:
            typed.order_by_field = spec['order_by'] or None
        if spec['descending'] is not None:
            typed.order_by_ascending = not spec['descending']

    def read(self, report, typed):
        return {
            'columns': [read_column(field) for field in keyed(typed.table_fields)],
            'pivots': [p['field'] for p in typed.pivot_fields or []],
            'collapsed_pivots': [p['field'] for p in typed.pivot_fields or [] if split_attr(p).get('collapsed') == '1'],
            'order_by': _sorted_by(typed.order_by_field, [c['field'] for c in keyed(typed.table_fields)]),
            'descending': not typed.order_by_ascending,
            'page_length': typed.page_length,
        }


#: The options a breakdown's columns can take: it lists the rows, so nothing that adds them up or groups them.
BREAKDOWN_OPTIONS = ('total', 'extra_total', 'decimal_places', 'prefix', 'align')


class BreakdownColumns:
    """For a kind whose columns are what clicking through lists (a tile's breakdown, a bar's): they go the same way
    as a table's -- the same options for what a list shows (a total line, decimal places, a prefix, alignment) but
    not those that add its rows up, the same total under money, the same add_columns and remove_columns."""

    def breakdown_change(self, report, stored_fields, catalogue, resolved, where, errors):
        """A change's breakdown columns into ``resolved``: the whole list, or added, moved and taken out."""
        resolve_column_changes(report, stored_fields, catalogue, resolved, where, errors, table=False)

    def column_options(self, entries, catalogue, where, errors):
        def adds_up(entry):
            column = entry.get('column', '')
            # A list's own filter, or that of a column with a sum of its own, changes no rows.
            own = catalogue.is_column(column) and (
                catalogue.is_worked_out(column) or catalogue.column_kind(column).startswith('many_')
            )
            return ('sum_by', 'group_by') if own else ('sum_by', 'group_by', 'filters')

        allowed = []
        for entry in entries or ():
            if isinstance(entry, dict):
                if wrong := [key for key in adds_up(entry) if entry.get(key)]:
                    errors.append(
                        f'{where} column "{entry.get("column", "")}": a breakdown lists the rows, so it takes no '
                        f'{", ".join(wrong)}; give {", ".join(BREAKDOWN_OPTIONS)}.'
                    )
                entry = {key: value for key, value in entry.items() if key not in adds_up(entry)}
            allowed.append(entry)
        return _column_options(allowed, catalogue, where, errors)
