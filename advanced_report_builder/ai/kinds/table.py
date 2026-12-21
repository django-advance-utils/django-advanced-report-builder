"""A table: rows of records, or of groups when a column adds them up. Its columns take the table editor's options
(sum_by, group_by, total, decimal places, alignment, prefix, a column's own filter); an existing table can have
columns added, taken out and changed, its pivots, ordering and rows per page."""

import json

from django.db import transaction

from advanced_report_builder.ai.common import (
    _COLUMN,
    ALIGNS,
    COLUMN_OPTIONS,
    MAX_PIVOT_VALUES,
    PAGE_LENGTHS,
    PERIODS,
    SUM_BY,
    UNCHANGED,
    _checked,
    _columns,
    _is_id,
    _link,
    default_title,
    option_given,
)
from advanced_report_builder.ai.kinds.base import PERIOD_NAMES, ReportKind, _column, _save_queries, _series_filter
from advanced_report_builder.ai.rules import _rules
from advanced_report_builder.models import TableReport
from advanced_report_builder.utils import decode_attribute, encode_attribute, split_attr

#: What each option of a table column needs the column to be.
COLUMN_OPTION_KINDS = {
    'sum_by': ('number', 'currency'),
    'total': ('number', 'currency'),
    'decimal_places': ('number', 'currency'),
    'align': ('number', 'currency'),
    'filters': ('number', 'currency'),
    'prefix': ('currency',),
    'group_by': ('date',),
}


def _groups(column_options):
    """Whether any column adds up its rows or groups them by a period."""
    return any('annotations_' in attributes for attributes in column_options.values())


def _check_grouping(columns, column_options, catalogue, where, errors):
    """In a table that adds up its rows, every column either adds up, shows a date as its period, or is text the rows
    are grouped by. A number, a date or a link shown as it is would be one per record, splitting every group back
    into its records."""
    if not _groups(column_options):
        return
    for column, _ in columns:
        if 'annotations_' in column_options.get(column, ''):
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


def _resolve_column_changes(report, existing, catalogue, resolved, where, errors):
    """An existing table's add_columns and remove_columns, checked against the columns it will have: those given
    in columns, else those it has."""
    added = report.get('add_columns') or []
    removed = report.get('remove_columns') or []
    resolved['add_columns'] = []
    resolved['remove_columns'] = []
    stored = {field['field']: field.get('data_attr', '') for field in existing.tablereport.table_fields or []}
    resolved['column_options'] = with_currency_totals(
        resolved['column_options'], [*(report.get('columns') or []), *added], catalogue, existing=stored
    )
    if not added and not removed:
        if resolved['columns'] is not None:
            # The whole list: each column keeps the options it had unless it is given its own.
            options = {column: stored.get(column, '') for column, _ in resolved['columns']}
            options.update(resolved['column_options'])
            _check_grouping(resolved['columns'], options, catalogue, where, errors)
        return
    if resolved['columns'] is not None:
        errors.append(f'{where}: give columns (the whole list), or add_columns and remove_columns, not both.')
        return
    having = [field['field'] for field in existing.tablereport.table_fields or []]
    for column in removed:
        if column not in having:
            errors.append(f'{where}: remove_columns: the table has no column "{column}".')
        else:
            resolved['remove_columns'].append(column)
    left = [column for column in having if column not in resolved['remove_columns']]
    known = [
        entry for entry in added if (entry if isinstance(entry, str) else entry.get('column', '')) in catalogue.columns
    ]
    for entry, (column, title) in zip(known, _columns(added, catalogue, where, errors), strict=True):
        after = entry.get('after_column') if isinstance(entry, dict) else None
        if after and after not in left:
            errors.append(f'{where}: add_columns "{column}": after_column "{after}" is not a column of the table.')
            continue
        # One the table has already is changed where it is: its title, and the options given.
        changed = column in left
        if changed and after:
            errors.append(f'{where}: add_columns "{column}" is already in the table; to move it, give columns.')
            continue
        resolved['add_columns'].append({'column': column, 'title': title, 'after': after, 'changed': changed})
        if not changed:
            left.append(column)
    if not left:
        errors.append(f'{where}: a table needs columns; this would take them all out.')
        return
    # The columns it will have, each with the options it keeps or is given.
    options = {column: stored.get(column, '') for column in left}
    options.update(resolved['column_options'])
    _check_grouping([(column, '') for column in left], options, catalogue, where, errors)


#: The options a column entry may give besides its id and title.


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
        if not given:
            continue
        column = entry.get('column', '')
        if column not in catalogue.columns:
            continue  # Reported by _columns.
        here = f'{where} column "{column}"'
        if column in options:
            errors.append(f'{here}: give each column with options once.')
            continue
        kind = catalogue.column_kind(column)
        wrong = [key for key in given if kind not in COLUMN_OPTION_KINDS[key]]
        if wrong:
            needs = ' or '.join(sorted({k for key in wrong for k in COLUMN_OPTION_KINDS[key]}))
            errors.append(f'{here}: {", ".join(wrong)} need a {needs} column; this one is {kind}.')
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
            # A custom prefix, or none at all for "".
            attributes.append(f'currency_prefix_type-{2 if prefix else 1}')
            if prefix:
                attributes.append(f'currency_prefix-{encode_attribute(prefix)}')
        if 'filters' in given:
            if 'sum_by' not in given:
                errors.append(f'{here}: filters count or add up only some rows, so they need sum_by too.')
                continue
            rules = _rules(catalogue, given['filters'], here, errors)
            query = {'condition': 'AND', 'valid': True, 'rules': rules}
            attributes += ['has_filter-1', f'filter-{encode_attribute(json.dumps(query))}']
        options[column] = '-'.join(attributes)
    return options


def with_currency_totals(column_options, entries, catalogue, existing=None):
    """``column_options`` with a total line under each currency column in ``entries`` that is new (not one of
    ``existing``, {column: its stored attributes}, which keep what they have) and isn't given ``total: false``: an
    amount of money is added up at the foot of the table unless asked not to be. ``total: false`` takes a total off a
    column that has one."""
    options = dict(column_options)
    existing = existing or {}
    for entry in entries or ():
        column = entry if isinstance(entry, str) else entry.get('column', '') if isinstance(entry, dict) else ''
        if column not in catalogue.columns:
            continue
        if isinstance(entry, dict) and entry.get('total') is False:
            attributes = options.get(column, existing.get(column, ''))
            if 'show_totals-' in attributes:
                options[column] = _without(attributes, 'show_totals')
            continue
        if column in existing or catalogue.column_kind(column) != 'currency':
            continue
        attributes = options.get(column, '')
        if 'show_totals-' not in attributes:
            options[column] = '-'.join(filter(None, (attributes, 'show_totals-1')))
    return options


def _without(attributes, key):
    """``attributes`` (key-value-key-value, as a column stores them) less ``key``."""
    parts = attributes.split('-')
    pairs = [(parts[i], parts[i + 1]) for i in range(0, len(parts) - 1, 2)]
    return '-'.join(f'{name}-{value}' for name, value in pairs if name != key)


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


def _columns_of(spec):
    """The columns as the table stores them, each with the options the plan gave it."""
    options = spec.get('column_options') or {}
    return [_column(field, title, options.get(field)) for field, title in spec['columns']]


def _grouped(columns, catalogue):
    """``columns`` made to group their rows where any adds them up or shows a date as its period: each plain column
    is then one the rows are grouped by (the editor's "annotation label"), or every record would be a row of its
    own."""
    attributes = [column.get('data_attr', '') for column in columns]
    if not any('annotations_' in attribute for attribute in attributes):
        return columns
    grouped = []
    for column, attribute in zip(columns, attributes, strict=True):
        plain = 'annotations_' not in attribute and 'annotation_label-1' not in attribute
        if plain and catalogue.column_kind(column['field']) == 'other':
            column = {**column, 'data_attr': '-'.join(filter(None, (attribute, 'annotation_label-1')))}
        grouped.append(column)
    return grouped


def _table_columns(spec, stored):
    """An existing table's columns after the change: the plan's whole list if it gave one -- each column keeping the
    options it had unless the plan gives it new ones -- else the ones it has, less those taken out, plus those
    added."""
    options = spec.get('column_options') or {}
    had = {column['field']: column for column in stored or []}

    def kept(field, title):
        if field in options:
            return _column(field, title, options[field])
        return {**had[field], 'title': title} if field in had else _column(field, title)

    if spec['columns'] is not None:
        return [kept(field, title) for field, title in spec['columns']]
    columns = [column for column in stored or [] if column['field'] not in spec.get('remove_columns', ())]
    for added in spec.get('add_columns', ()):
        if added['changed']:
            columns = [kept(added['column'], added['title']) if c['field'] == added['column'] else c for c in columns]
            continue
        column = _column(added['column'], added['title'], options.get(added['column']))
        at = next((i + 1 for i, c in enumerate(columns) if c['field'] == added['after']), len(columns))
        columns.insert(at, column)
    return columns


SUM_BY_NAMES = {1: 'sum', 2: 'max', 3: 'min', 4: 'count', 5: 'average'}  # ANNOTATION_CHOICE_*


ALIGN_NAMES = {0: 'left', 1: 'centre', 2: 'right'}  # ALIGNMENT_CHOICE_*


def read_column(field):
    """A table column in the plan's shape: its id, title and the options the plan can give it. Options the table
    editor sets that a plan cannot give are kept when the column is given again without options of its own."""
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
    if number('decimal_places') is not None:
        column['decimal_places'] = number('decimal_places')
    if number('alignment') in ALIGN_NAMES:
        column['align'] = ALIGN_NAMES[number('alignment')]
    if number('currency_prefix_type') == 1:
        column['prefix'] = ''
    elif number('currency_prefix_type') == 2 and attributes.get('currency_prefix'):
        column['prefix'] = decode_attribute(attributes['currency_prefix'])
    if attributes.get('has_filter') == '1':
        column['stored_filter'] = _series_filter(field)
    return column


class TableKind(ReportKind):
    """A table: rows of records, or of groups when a column adds them up."""

    kind = 'table'
    instance_type = 'tablereport'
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
        'order_by': {'type': ['string', 'null'], 'description': 'a column the rows are sorted by.'},
        'descending': {'type': 'boolean', 'description': 'order_by highest first.'},
        'pivots': {'type': 'array', 'items': {'type': 'string'}, 'description': 'pivots from search_report_type.'},
        'add_columns': {
            'type': 'array',
            'items': _COLUMN,
            'description': (
                'changing a table (report_id): columns to add after those it has. Each may give after_column, a '
                'column it already has, to go straight after that one. A column it already has is changed where it '
                'is instead: its title and the options given, e.g. a sum_by.'
            ),
        },
        'remove_columns': {
            'type': 'array',
            'items': {'type': 'string'},
            'description': 'changing a table (report_id): column ids to take out of it.',
        },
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
        elif resolved['link'] and (report.get('link') or not _groups(resolved['column_options'])):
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
        resolved['pivots'] = _checked(report.get('pivots') or [], catalogue.pivots, 'pivot', where, errors)
        for pivot in resolved['pivots']:
            _check_pivot_size(catalogue, pivot, resolved['query'], where, errors)
        resolved['order_by'] = self.field(
            report.get('order_by'), catalogue.columns, 'order_by', 'a column', catalogue, where, errors
        )
        resolved['descending'] = bool(report.get('descending'))

    def resolve_own_change(self, report, existing, resolved, catalogue, where, errors):
        """A change to an existing table: only what the plan gives changes."""
        resolved['page_length'] = _page_length(report.get('page_length'), where, errors)
        _resolve_column_changes(report, existing, catalogue, resolved, where, errors)
        pivots = report.get('pivots')
        resolved['pivots'] = _checked(pivots, catalogue.pivots, 'pivot', where, errors) if pivots is not None else None
        stored = existing.reportquery_set.order_by('order', 'pk').first()
        query = resolved['query'] or (stored.query if stored else None)
        for pivot in resolved['pivots'] or []:
            _check_pivot_size(catalogue, pivot, query, where, errors)
        # UNCHANGED when not given; None when given as null, which removes the ordering.
        order_by = report.get('order_by', UNCHANGED)
        if order_by is not UNCHANGED:
            self.field(order_by, catalogue.columns, 'order_by', 'a column', catalogue, where, errors)
        resolved['order_by'] = order_by
        resolved['descending'] = report.get('descending')

    def build(self, spec, name, note, number=0):
        report = TableReport(
            name=name,
            report_type=spec['catalogue'].report_type,
            notes=note,
            table_fields=_grouped(_columns_of(spec), spec['catalogue']),
            pivot_fields=[{'field': pivot, 'title': spec['catalogue'].pivots[pivot]} for pivot in spec['pivots']]
            or None,
            order_by_field=spec['order_by'],
            order_by_ascending=not spec['descending'],
            page_length=spec.get('page_length') or 25,
        )
        report.save()
        _save_queries(report, spec)
        return report

    def edit(self, spec, typed):
        """An existing table's own settings, as the plan changes them."""
        if spec['columns'] is not None or spec.get('add_columns') or spec.get('remove_columns'):
            typed.table_fields = _grouped(_table_columns(spec, typed.table_fields), spec['catalogue'])
        if spec.get('page_length'):
            typed.page_length = spec['page_length']
        if spec['pivots'] is not None:
            typed.pivot_fields = [{'field': p, 'title': spec['catalogue'].pivots[p]} for p in spec['pivots']] or None
        if spec['order_by'] is not UNCHANGED:
            typed.order_by_field = spec['order_by'] or None
        if spec['descending'] is not None:
            typed.order_by_ascending = not spec['descending']

    def read(self, report, typed):
        return {
            'columns': [read_column(field) for field in typed.table_fields or []],
            'pivots': [p['field'] for p in typed.pivot_fields or []],
            'order_by': typed.order_by_field,
            'descending': not typed.order_by_ascending,
            'page_length': typed.page_length,
        }


#: The options a breakdown's columns can take: it lists the rows, so nothing that adds them up or groups them.
BREAKDOWN_OPTIONS = ('total', 'decimal_places', 'prefix', 'align')


def breakdown_columns(columns, options=None, stored=()):
    """What clicking through lists, as stored: each column with the options the plan gave it, else those it had."""
    options = options or {}
    had = {field['field']: field for field in stored or []}

    def column(field, title):
        if field in options:
            return _column(field, title, options[field])
        return {**had[field], 'title': title} if field in had else _column(field, title)

    return [column(field, title) for field, title in columns or []]


class BreakdownColumns:
    """For a kind whose columns are what clicking through lists (a tile's breakdown, a bar's): they take a table's
    options for what it lists -- a total line, decimal places, a prefix, alignment -- not those that add its rows
    up; and a currency column gets a total line unless given total false."""

    def column_options(self, entries, catalogue, where, errors):
        adds_up = ('sum_by', 'group_by', 'filters')
        for entry in entries or ():
            if isinstance(entry, dict) and (wrong := [key for key in adds_up if entry.get(key)]):
                errors.append(
                    f'{where} column "{entry.get("column", "")}": a breakdown lists the rows, so it takes no '
                    f'{", ".join(wrong)}; give {", ".join(BREAKDOWN_OPTIONS)}.'
                )
        allowed = [
            {key: value for key, value in entry.items() if key not in adds_up} if isinstance(entry, dict) else entry
            for entry in entries or ()
        ]
        return _column_options(allowed, catalogue, where, errors)

    @staticmethod
    def breakdown_options(column_options, entries, catalogue, stored=None):
        """``column_options`` with a total line under the currency columns in ``entries`` -- those not in
        ``stored`` (the breakdown it has), which keep what they have."""
        existing = {field['field']: field.get('data_attr', '') for field in stored or []}
        return with_currency_totals(column_options, entries, catalogue, existing=existing)
