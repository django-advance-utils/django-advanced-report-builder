"""What every kind of report in a plan shares: the limits, the shapes the model fills in for filters, columns and
items, and the small checks each kind's own resolving uses."""

import re

from advanced_report_builder.ai.catalogue import CatalogueError, ReportTypeCatalogue
from advanced_report_builder.ai.rules import _rules
from advanced_report_builder.globals import DATE_FORMAT_TYPES, DATE_TIME_FORMAT_TYPES
from advanced_report_builder.variable_date import VariableDate

PERIODS = {'day': 5, 'week': 4, 'month': 3, 'quarter': 2, 'year': 1}  # ANNOTATION_VALUE_*


WIDTHS = {'full': 1, 'half': 2, 'third': 3, 'quarter': 4, 'sixth': 6}  # DisplayOption


SUM_BY = {'sum': 1, 'max': 2, 'min': 3, 'count': 4, 'average': 5}  # ANNOTATION_CHOICE_*


ALIGNS = {'left': 0, 'centre': 1, 'right': 2}  # ALIGNMENT_CHOICE_*

#: A date column's format, as the table editor names them (DATE_FORMAT_TYPES); the second lot for a date and time.
DATE_FORMATS = {label: value for value, label in DATE_FORMAT_TYPES}
DATE_TIME_FORMATS = {label: value for value, label in DATE_TIME_FORMAT_TYPES}
#: What goes between the values of a column listing several records' (REVERSE_FOREIGN_KEY_DELIMITER_*).
DELIMITERS = {'comma': 1, 'semicolon': 2, 'pipe': 3, 'dash': 4, 'space': 5}
#: How a column over several records shows them: yes/no ones (REVERSE_FOREIGN_KEY_ANNOTATION_BOOLEAN_*), dates
#: (REVERSE_FOREIGN_KEY_ANNOTATION_DATE_*).
COMBINE_YES_NO = {'any': 1, 'all': 2, 'list': 3}
COMBINE_DATES = {'list': 1, 'earliest': 2, 'latest': 3}


PAGE_LENGTHS = (10, 25, 50, 100, 150, 200)

#: A pivot lists every value of its field down the side of the table; past this it stops being a
#: filter and becomes a wall (a pivot on every project ran a page to 14,000 pixels).
MAX_PIVOT_VALUES = 30


MAX_SERIES = 16


#: Said wherever a plan can give a share of records. Told only that a part is needed, the model gave one that every
#: record matches, and the tile showed 100%.
ASK_WHICH_PART = (
    'If the person has not said which, ask them and submit no plan until they answer, even if they said to just do '
    'it: never choose for them, or give a filter that every record matches.'
)
PART_NEEDED = f'percent_of_count needs part_filters: which records it is the share of. {ASK_WHICH_PART}'


MAX_TILES = 24


MAX_REPORTS = 20


MAX_LANES = 10


#: A kanban lane draws every card it holds, with no paging: past this a lane stops being a board and
#: becomes a page a person scrolls for ever (and a slow one to draw).
MAX_CARDS = 150


#: A calendar draws every entry of every set at once, whichever month it shows.
MAX_ENTRIES = 2000


#: Report and dashboard names are 200 characters; this leaves room for a prefix in front.
MAX_NAME = 150


MAX_LABEL = 100
#: A split lane draws a lane for every day, week or month in its range, side by side.
MAX_SPLIT = 14


#: A version is one entry in the report's dropdown; past this the dropdown stops being a choice.
MAX_VERSIONS = 8


MAX_VERSION_NAME = 100

#: A part of a report an edit does not mention, as opposed to one it sets to nothing.
#: What a table column can give besides its id and title.
COLUMN_OPTIONS = (
    'sum_by', 'group_by', 'total', 'extra_total', 'decimal_places', 'prefix', 'align', 'filters',
    'heading', 'max_width', 'date_format', 'link_text', 'link_css', 'icon', 'delimiter', 'combine',
    'id', 'maths', 'of', 'hidden', 'split_by',
)  # fmt: skip
#: A maths column's sums, as a plan names them: the column the table editor stores, and its two operands' names.
MATHS = {
    'add': ('rb_addition', 'first_value_column', 'second_value_column'),
    'subtract': ('rb_subtraction', 'first_value_column', 'second_value_column'),
    'times': ('rb_times', 'multiplicand_column', 'multiplier_column'),
    'divide': ('rb_division', 'numerator_column', 'denominator_column'),
    'percent': ('rb_percentage', 'numerator_column', 'denominator_column'),
}

UNCHANGED = object()


def option_given(value):
    """A column option the model gave: not left out, empty or off. 0 is given: ``0 in (False,)`` is true, so this
    can't be an ``in`` test."""
    return value is not None and value is not False and value != []


# --- The shapes the model fills in -------------------------------------------------------------------
# --- The shape the model fills in -----------------------------------------------------------------
_FILTER = {
    'type': 'object',
    'description': (
        'One filter, by the filter_id search_report_type returned. value is one of the listed values '
        '(key or label) for a filter with values, otherwise text or a number; null for is_null / '
        'is_not_null. A list of values with equal/contains/begins_with means "any of these"; with '
        'not_equal it means "none of these". All the filters given must be met; for "either ... or ..." across '
        'different fields, give {"any_of": [filters]} in place of a filter, and {"all_of": [filters]} inside it for '
        'one alternative that is several filters together.'
    ),
    'properties': {
        'filter_id': {'type': 'string'},
        'operator': {'type': 'string'},
        'value': {},
        'value_field': {
            'type': 'string',
            'description': (
                'instead of value: another field of the same sort (two dates, two numbers) to compare it with, as '
                'search_report_type lists in field_comparisons -- e.g. end_date less than due_date.'
            ),
        },
        'any_of': {'type': 'array', 'items': {'type': 'object'}, 'description': 'filters, at least one to be met.'},
        'all_of': {'type': 'array', 'items': {'type': 'object'}, 'description': 'filters, all to be met.'},
    },
}


_COLUMN = {
    'type': 'object',
    'properties': {
        'column': {
            'type': 'string',
            'description': (
                'A column id from search_report_type. For a table to show a number_column more than once -- a count '
                'and a sum of one field -- give each after the first a name of its own: "<column id>#<name>", with its '
                'own sum_by, e.g. "amount" with sum_by count and "amount#total" with sum_by sum. The name is its id '
                'too, so it takes no id.'
            ),
        },
        'title': {'type': 'string', 'description': 'The heading, as the reader says it.'},
        # A table's columns only, each where search_report_type lists the column as one it can take.
        'sum_by': {
            'type': ['string', 'null'],
            'enum': [*SUM_BY, None],
            'description': (
                'table, a number_column: add it up across the rows that share every other column, so the table has '
                'one row per group -- e.g. companies and the sum of their payments. average is the mean. Not a '
                'worked_out_column, which adds up its own way already.'
            ),
        },
        'group_by': {
            'type': ['string', 'null'],
            'enum': [*PERIODS, None],
            'description': 'table, a date_column: show it as its period, so rows group by it -- e.g. sales by month.',
        },
        'total': {
            'type': 'boolean',
            'description': (
                'a number_column or worked_out_column: a total of it at the foot of the list. A currency column gets one unless given '
                'false; false also takes one off.'
            ),
        },
        'extra_total': {
            'type': 'boolean',
            'description': "an extra_total_column: the project's own extra rows under its total; false takes them off.",
        },
        'decimal_places': {'type': ['integer', 'null'], 'description': 'a number_column (not currency: always 2).'},
        'prefix': {
            'type': ['string', 'null'],
            'description': 'a currency column: "auto" for the site\'s own sign, "" for none, or the text, e.g. "$".',
        },
        'align': {'type': ['string', 'null'], 'enum': [*ALIGNS, None], 'description': 'table, a number_column.'},
        'filters': {
            'type': 'array',
            'items': _FILTER,
            'description': (
                'table, a number_column with sum_by, or a worked_out_column that is a currency or number: count or add '
                'up only the rows these match. A column of many_columns: list only the records these match, by the '
                'filters many_filters gives for it. [] takes them off.'
            ),
        },
        'heading': {'type': 'boolean', 'description': 'any column: false hides its heading; true shows it again.'},
        'max_width': {
            'type': ['integer', 'null'],
            'description': 'any column: its widest, in pixels (longer text is cut short with ...); 0 for no limit.',
        },
        'date_format': {
            'type': ['string', 'null'],
            'enum': [*DATE_FORMATS, *DATE_TIME_FORMATS, 'auto', None],
            'description': 'a date column (or many_columns dates): how dates show; hh:mm ones for a date and time.',
        },
        'link_text': {
            'type': ['string', 'null'],
            'description': 'a link column: the text of its link (plain text); "" for the default.',
        },
        'link_css': {
            'type': ['string', 'null'],
            'description': 'a link column: CSS classes for its link, e.g. "btn btn-sm".',
        },
        'icon': {
            'type': 'boolean',
            'description': 'a link column: link_text is an icon\'s classes, e.g. "fas fa-eye".',
        },
        'delimiter': {
            'type': ['string', 'null'],
            'enum': [*DELIMITERS, None],
            'description': 'a column of many_columns text or dates: what goes between its values.',
        },
        'combine': {
            'type': ['string', 'null'],
            'enum': sorted({*COMBINE_YES_NO, *COMBINE_DATES}) + [None],
            'description': (
                'a column of many_columns: yes/no ones -- any (yes if any is), all, or list; dates -- list, earliest '
                'or latest.'
            ),
        },
        'id': {
            'type': ['string', 'null'],
            'description': (
                'table, a number_column with sum_by: a name for it (letters, digits, _) that maths columns use in of.'
            ),
        },
        'maths': {
            'type': ['string', 'null'],
            'enum': [*MATHS, None],
            'description': (
                'table: a maths column, given as column "maths:<a name for it>": works out the two columns in of '
                'for each row -- a + b, a - b, a * b, a / b, or a as a percentage of b.'
            ),
        },
        'of': {
            'type': ['array', 'null'],
            'items': {'type': 'string'},
            'description': (
                'a maths column: its two columns, in order: the id of a summed column, the name of another maths '
                'column, or a number_column.'
            ),
        },
        'hidden': {
            'type': 'boolean',
            'description': 'a maths column: worked out but not shown, for another maths column to use.',
        },
        'split_by': {
            'type': ['string', 'null'],
            'description': (
                'table, a number_column with sum_by, or that is a worked_out_column: one column per value of this split_by_field -- e.g. '
                'payments per account manager. "" takes the split off.'
            ),
        },
        'after_column': {
            'type': ['string', 'null'],
            'description': 'add_columns only: the column to go after -- for one already there, a move.',
        },
        'first': {'type': 'boolean', 'description': 'add_columns only: put it first -- for one already there, a move.'},
        'change': {
            'type': 'boolean',
            'description': (
                'add_columns only: true to change what a column already there adds up or groups by (its sum_by, '
                'group_by, split_by or filters). Leave it out when adding a column.'
            ),
        },
    },
    'required': ['column', 'title'],
}


#: What every item (a tile, a series, a slice, a lane) has. Each kind adds its own (``item_schema``).
_SERIES = {
    'type': 'object',
    'properties': {
        'label': {'type': 'string'},
        'filters': {'type': 'array', 'items': _FILTER},
    },
    'required': ['label', 'filters'],
}


_SERIES_VERSION = {
    'type': 'object',
    'properties': {'name': {'type': 'string'}, 'filters': {'type': 'array', 'items': _FILTER}},
    'required': ['name', 'filters'],
}


# --- Small checks ------------------------------------------------------------------------------------
def _is_id(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _text(value):
    """``value`` if it is a string, else ''. A model's plan can hold anything where a name is wanted, and a
    list or object cannot be looked up in a dict."""
    return value if isinstance(value, str) else ''


HEX = re.compile(r'^#([0-9A-Fa-f]{6})$')


def _colour(value, where, label, errors):
    """A colour as the report builder stores it (six hex digits, no #), or None when not given."""
    if value in (None, ''):
        return None
    match = HEX.match(str(value).strip())
    if not match:
        errors.append(f'{where}: {label} must be a colour as #RRGGBB, not "{value}".')
        return None
    return match.group(1).upper()


def check_split_size(catalogue, field, query, limit, noun, where, errors):
    """A split into one column or series per value of ``field`` that would have more than ``limit`` under ``query``
    is a mistake to point out: past that it can't be read."""
    from django.db import transaction

    try:
        # In a savepoint: a query the database refuses would otherwise leave the caller's transaction aborted.
        with transaction.atomic():
            values = catalogue.queryset(query).order_by().values(field).distinct()[: limit + 1].count()
    except Exception:  # noqa: BLE001 -- a split we cannot count is left to the render check
        return
    if values > limit:
        errors.append(
            f'{where}: split_by "{field}" makes more than {limit} {noun} under these filters, too many to read. '
            'Narrow it with filters, or split by something with fewer values.'
        )


def _checked(ids, known, noun, where, errors):
    unknown = [value for value in ids if value not in known]
    for value in unknown:
        errors.append(f'{where}: "{value}" is not a {noun} of this report type. Search for one.')
    return [value for value in ids if value in known]


#: Where a column's label ends in one of these, the part before says what it is: "Company -> Name"
#: is the company, "Account manager -> Display Name" the account manager.
GENERIC_ENDINGS = {'name', 'display name', 'link', 'title', 'id'}


def default_title(label):
    parts = [part.strip() for part in label.split('->')]
    while len(parts) > 1 and parts[-1].lower() in GENERIC_ENDINGS:
        parts.pop()
    return parts[-1]


def _columns(columns, catalogue, where, errors, maths=False):
    """``[(column id, title)]``; a column may come as a bare id, titled from its label. ``maths``: a table's,
    which can have maths columns."""
    result = []
    for entry in columns:
        column, title = (entry, '') if isinstance(entry, str) else (entry.get('column', ''), entry.get('title', ''))
        if not catalogue.is_column(column, maths):
            if isinstance(column, str) and column.startswith('maths:'):
                errors.append(
                    f'{where}: "{column}": only a table has maths columns, named "maths:" and letters, digits or _.'
                )
            else:
                errors.append(f'{where}: "{column}" is not a column of this report type. Search for one.')
            continue
        result.append((column, (title or '').strip() or default_title(catalogue.column_label(column))))
    return result


def _link(link, catalogue, where, errors):
    """The link column a table, card or entry opens: the one given, else the record's own, else the nearest thing
    it belongs to. None where the report type has no links at all."""
    if link:
        if link in catalogue.link_fields:
            return link
        errors.append(f'{where}: link "{link}" is not a link_field of {catalogue.report_type.name}. Search for one.')
        return None
    links = [key for key in catalogue.link_fields if not key.endswith('_icon')]
    if 'link' in links:
        return 'link'
    # The nearest: a row's company is a better link than its company's account manager.
    return min(links, key=lambda key: (key.count('__'), len(key)), default=None)


def _catalogue_for(slug, catalogues, where, errors):
    """``slug``'s catalogue from the run's shared ones, or None with the problem added. A report type that is not
    found is never remembered: the cache outlives this plan, and a resubmitted plan must hear about it again
    rather than quietly lose the report or lane."""
    if catalogues.get(slug) is None:
        try:
            catalogues[slug] = ReportTypeCatalogue(slug)
        except CatalogueError as error:
            errors.append(f'{where}: {error}')
            return None
    return catalogues[slug]


def _check_single_date(value, label, catalogue, where, errors):
    """``value`` is one date of ``catalogue`` -- not a pair of dates, which a calendar or a split lane cannot draw
    as one. Returns whether it is."""
    if not value:
        errors.append(f'{where}: needs a {label}, from the date fields search_report_type lists.')
        return False
    if value not in catalogue.date_fields:
        errors.append(
            f'{where}: {label} "{value}" is not a date field of {catalogue.report_type.name}. Search for one.'
        )
        return False
    if value in catalogue.date_ranges:
        start, end = catalogue.date_ranges[value]
        pair = (
            f'"{start}" as the start and "{end}" as the end'
            if start in catalogue.date_fields and end in catalogue.date_fields
            else 'one of its two dates'
        )
        errors.append(f'{where}: {label} "{value}" is two dates (earliest and latest), not one. Use {pair}.')
        return False
    return True


def series_items(report, catalogue, where, errors, limit, needed=True):
    """A report's items -- tiles, a chart's series, a pie's slices -- each a label and the rules its own filters
    add. ``needed``: a new report must have at least one."""
    items = report.get('items') or []
    if needed and not items:
        errors.append(f'{where}: a {report.get("kind")} needs at least one entry in items.')
    if len(items) > limit:
        errors.append(f'{where}: at most {limit} items.')
    return [
        {
            'label': (item.get('label') or '').strip() or f'Item {number + 1}',
            'rules': _rules(catalogue, item.get('filters') or [], f'{where} item {number + 1}', errors),
        }
        for number, item in enumerate(items[:limit])
    ]


def range_type(value, where, label, errors):
    """A variable date range (VariableDate), by its label ("This week") or its number."""
    for key, name in VariableDate.RANGE_TYPE_CHOICES:
        if str(value).strip().lower() in (str(key), name.lower()):
            return key
    names = ', '.join(name for _, name in VariableDate.RANGE_TYPE_CHOICES[:40])
    errors.append(f'{where}: {label} must be a date range such as {names}; not "{value}".')
    return None
