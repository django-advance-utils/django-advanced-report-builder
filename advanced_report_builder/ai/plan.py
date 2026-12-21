"""The plan the report assistant hands back, and the checks it has to pass before anything is built.

The model never writes a report: it fills in this plan, naming report types, columns, pivots and
filters by the ids the catalogue gave it. :func:`resolve_plan` checks every one of those names
against the catalogue, turns each filter reference into the rule the report editor would have
saved, and applies the rules a person learns the hard way (a pivot on a field with hundreds of
values makes a page thousands of pixels tall; a pie is one filtered count per slice). It collects
every problem rather than stopping at the first, so the model can fix them in one go.
"""

import json
import re

from django.db.models import Q

from advanced_report_builder.ai.catalogue import CatalogueError, ReportTypeCatalogue, financial_month
from advanced_report_builder.ai.existing import (
    EDITABLE,
    TILES,
    ExistingError,
    editable_report,
    rebuild_losses,
    visible_dashboards,
    visible_reports,
)
from advanced_report_builder.models import DashboardReport, Report
from advanced_report_builder.utils import encode_attribute
from advanced_report_builder.variable_date import VariableDate
from advanced_report_builder.views.kanban import KanbanView

KINDS = ('table', 'tiles', 'bar', 'pie', 'kanban', 'calendar')
#: Kinds whose query lives on each lane or set of entries rather than on the report: no versions, no Standard query.
BOARDS = ('kanban', 'calendar')
VIEWS = {'month': 1, 'week': 2, 'list': 3, 'day': 4, 'year': 5}  # CALENDAR_VIEW_TYPE_*
PERIODS = {'day': 5, 'week': 4, 'month': 3, 'quarter': 2, 'year': 1}  # ANNOTATION_VALUE_*
WIDTHS = {'full': 1, 'half': 2, 'third': 3, 'quarter': 4, 'sixth': 6}  # DisplayOption
SUM_BY = {'sum': 1, 'max': 2, 'min': 3, 'count': 4, 'average': 5}  # ANNOTATION_CHOICE_*
ALIGNS = {'left': 0, 'centre': 1, 'right': 2}  # ALIGNMENT_CHOICE_*
PAGE_LENGTHS = (10, 25, 50, 100, 150, 200)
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

#: A pivot lists every value of its field down the side of the table; past this it stops being a
#: filter and becomes a wall (a pivot on every project ran a page to 14,000 pixels).
MAX_PIVOT_VALUES = 30
MAX_SERIES = 16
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

# --- The shape the model fills in -----------------------------------------------------------------
_FILTER = {
    'type': 'object',
    'description': (
        'One filter, by the filter_id search_report_type returned. value is one of the listed values '
        '(key or label) for a filter with values, otherwise text or a number; null for is_null / '
        'is_not_null. A list of values with equal/contains/begins_with means "any of these"; with '
        'not_equal it means "none of these".'
    ),
    'properties': {
        'filter_id': {'type': 'string'},
        'operator': {'type': 'string'},
        'value': {},
    },
    'required': ['filter_id', 'operator', 'value'],
}
_COLUMN = {
    'type': 'object',
    'properties': {
        'column': {'type': 'string', 'description': 'A column id from search_report_type.'},
        'title': {'type': 'string', 'description': 'The heading, as the reader says it.'},
        # A table's columns only, each where search_report_type lists the column as one it can take.
        'sum_by': {
            'type': ['string', 'null'],
            'enum': [*SUM_BY, None],
            'description': (
                'table, a number_column: add it up across the rows that share every other column, so the table has '
                'one row per group -- e.g. companies and the sum of their payments. average is the mean.'
            ),
        },
        'group_by': {
            'type': ['string', 'null'],
            'enum': [*PERIODS, None],
            'description': 'table, a date_column: show it as its period, so rows group by it -- e.g. sales by month.',
        },
        'total': {'type': 'boolean', 'description': 'table, a number_column: a total of it under the table.'},
        'decimal_places': {'type': ['integer', 'null'], 'description': 'table, a number_column.'},
        'prefix': {
            'type': ['string', 'null'],
            'description': 'table, a currency column: put before each amount, e.g. "$"; "" for none.',
        },
        'align': {'type': ['string', 'null'], 'enum': [*ALIGNS, None], 'description': 'table, a number_column.'},
        'filters': {
            'type': 'array',
            'items': _FILTER,
            'description': 'table, a number_column with sum_by: count or add up only the rows these match.',
        },
        'after_column': {'type': ['string', 'null'], 'description': 'add_columns only: the column to go after.'},
    },
    'required': ['column', 'title'],
}
_SERIES = {
    'type': 'object',
    'properties': {
        'label': {'type': 'string'},
        'filters': {'type': 'array', 'items': _FILTER},
        # A kanban lane or a calendar set only: each falls back to the report's own when left out.
        'report_type': {
            'type': ['string', 'null'],
            'description': (
                "kanban/calendar: this lane or set's own report type, when it is not the report's -- e.g. "
                "payments beside contracts' end dates. It then takes none of the report's filters or settings: "
                'give its own heading, columns, dates and link, as ids of its type.'
            ),
        },
        'heading': {'type': ['string', 'null']},
        'columns': {'type': 'array', 'items': _COLUMN},
        'link': {'type': ['string', 'null']},
        'colour_field': {'type': ['string', 'null']},
        'order_by': {'type': ['string', 'null']},
        'descending': {'type': 'boolean'},
        'date_field': {'type': ['string', 'null']},
        'end_date_field': {'type': ['string', 'null']},
        'split': {
            'type': ['object', 'null'],
            'description': (
                'kanban only: draw this lane as one lane per day, week or month over a date range, side by side '
                '-- "deliveries by week for the next 6 weeks". by: day/week/month. date_field: the date each card '
                'falls on; end_date_field too for cards that span two dates (in a lane while it overlaps). from / '
                'to: date ranges by name -- the lanes start where "from" starts and end where "to" ends, e.g. '
                'from "This week" to "6 weeks time". label: put before each lane\'s date, e.g. "Week".'
            ),
            'properties': {
                'by': {'type': 'string', 'enum': ['day', 'week', 'month']},
                'date_field': {'type': 'string'},
                'end_date_field': {'type': ['string', 'null']},
                'from': {'type': 'string'},
                'to': {'type': 'string'},
                'label': {'type': 'string'},
            },
            'required': ['by', 'date_field', 'from', 'to'],
        },
    },
    'required': ['label', 'filters'],
}

_SERIES_VERSION = {
    'type': 'object',
    'properties': {'name': {'type': 'string'}, 'filters': {'type': 'array', 'items': _FILTER}},
    'required': ['name', 'filters'],
}
#: A version is one entry in the report's dropdown; past this the dropdown stops being a choice.
MAX_VERSIONS = 8
MAX_VERSION_NAME = 100

PLAN_SCHEMA = {
    'type': 'object',
    'properties': {
        'dashboard_name': {
            'type': ['string', 'null'],
            'description': 'Put the new reports on a new dashboard of this name, or null.',
        },
        'dashboard_id': {
            'type': ['integer', 'null'],
            'description': 'Add the new reports to this existing dashboard (from find_existing) instead.',
        },
        'reports': {
            'type': 'array',
            'items': {
                'type': 'object',
                'properties': {
                    'report_id': {
                        'type': ['integer', 'null'],
                        'description': (
                            'Change this existing report (from find_existing / read_report) instead of making a '
                            'new one. Only the parts given change; the rest stay as they are.'
                        ),
                    },
                    'replaces': {
                        'type': ['integer', 'null'],
                        'description': (
                            'A new report only: it takes the place of this existing report on the dashboard '
                            '(dashboard_id), which comes off it. How a chart changes kind, e.g. a pie to a bar.'
                        ),
                    },
                    'after': {
                        'type': ['integer', 'null'],
                        'description': (
                            'A new report only: place it straight after this report on the dashboard '
                            '(dashboard_id). Use arrange to move a report that is already there.'
                        ),
                    },
                    'keep_filters': {
                        'type': 'boolean',
                        'description': 'Changing a report: true (the default) leaves its stored filters as they are.',
                    },
                    'kind': {
                        'type': 'string',
                        'enum': list(KINDS),
                        'description': (
                            'table = rows of records; tiles = one count per tile; bar = counts over time, '
                            'one coloured series each; pie = one count per slice (a doughnut); kanban = a board of '
                            'cards, one lane per item; calendar = records on a calendar by their dates.'
                        ),
                    },
                    'name': {'type': 'string'},
                    'report_type': {'type': 'string', 'description': 'A report_type from list_report_types.'},
                    'filters': {
                        'type': 'array',
                        'items': _FILTER,
                        'description': 'Applied to the whole report (every tile, series and slice).',
                    },
                    'columns': {
                        'type': 'array',
                        'items': _COLUMN,
                        'description': (
                            'table: the columns, in order. tiles/bar: what clicking through lists. '
                            'kanban/calendar: the lines under each card or entry heading.'
                        ),
                    },
                    'heading': {
                        'type': ['string', 'null'],
                        'description': 'kanban/calendar only: the column each card or entry is titled with.',
                    },
                    'link': {
                        'type': ['string', 'null'],
                        'description': (
                            'table/kanban/calendar: a link_field from search_report_type -- the record a row, card '
                            'or entry opens, e.g. its company. A table shows it as a column.'
                        ),
                    },
                    'colour_field': {
                        'type': ['string', 'null'],
                        'description': (
                            'kanban/calendar only: a colour_field from search_report_type each card or entry is '
                            "coloured by (a company's colour). Records with no colour keep the board's own."
                        ),
                    },
                    'end_date_field': {
                        'type': ['string', 'null'],
                        'description': (
                            'calendar only: where each entry ends, a date field. Leave out for one-day entries.'
                        ),
                    },
                    'view': {
                        'type': ['string', 'null'],
                        'enum': [*VIEWS, None],
                        'description': 'calendar only: what it opens on (default month).',
                    },
                    'pivots': {'type': 'array', 'items': {'type': 'string'}, 'description': 'table only.'},
                    'add_columns': {
                        'type': 'array',
                        'items': _COLUMN,
                        'description': (
                            'Changing a table (report_id): columns to add after those it has. Each may give '
                            'after_column, a column it already has, to go straight after that one. A column it already '
                            'has is changed where it is instead: its title and the options given, e.g. a sum_by.'
                        ),
                    },
                    'remove_columns': {
                        'type': 'array',
                        'items': {'type': 'string'},
                        'description': 'Changing a table (report_id): column ids to take out of it.',
                    },
                    'page_length': {
                        'type': ['integer', 'null'],
                        'enum': [*PAGE_LENGTHS, None],
                        'description': 'table only: rows per page.',
                    },
                    'order_by': {
                        'type': ['string', 'null'],
                        'description': 'table: a column. kanban: a column each lane is sorted by.',
                    },
                    'descending': {'type': 'boolean'},
                    'date_field': {
                        'type': ['string', 'null'],
                        'description': 'bar: a date field. calendar: where each entry starts, a date field.',
                    },
                    'period': {'type': ['string', 'null'], 'enum': [*PERIODS, None]},
                    'stacked': {'type': 'boolean'},
                    'items': {
                        'type': 'array',
                        'items': _SERIES,
                        'description': (
                            'tiles: one per tile. bar: one per series. pie: one per slice. kanban: one per lane, '
                            'left to right. calendar: optional sets of entries (each its own filters); none means '
                            'one set, the report itself.'
                        ),
                    },
                    'versions': {
                        'type': 'array',
                        'items': _SERIES_VERSION,
                        'description': (
                            'table/bar/pie: saved versions of the report, picked from a dropdown on it and on its '
                            'dashboard tile. Each is a name and its filters: one on a field the report already '
                            "filters takes the place of the report's, others are added. On a "
                            'new report, the first version is what it opens on; on an existing report (report_id) '
                            'these are added to the versions it already has, each starting from the filters '
                            'those all share.'
                        ),
                    },
                    'colour': {
                        'type': 'string',
                        'description': 'tiles only: the tile background, as #RRGGBB (e.g. "#C0392B" for red).',
                    },
                    'text_colour': {
                        'type': 'string',
                        'description': 'tiles only: the colour of the tile text, as #RRGGBB.',
                    },
                    'width': {
                        'type': 'string',
                        'enum': list(WIDTHS),
                        'description': 'Share of a dashboard row. Tiles: the width of each tile.',
                    },
                    'top': {'type': 'boolean', 'description': 'Put at the top of the dashboard (headline tiles).'},
                },
                'required': ['kind', 'name'],
            },
        },
        'remove': {
            'type': 'array',
            'items': {'type': 'integer'},
            'description': (
                'Take these reports off the dashboard (dashboard_id). The reports themselves are kept in the '
                'report list; nothing is deleted.'
            ),
        },
        'arrange': {
            'type': 'array',
            'description': (
                'Move or resize reports already on the dashboard (dashboard_id). after: put this report '
                'straight after that one. top: true moves it into the top row (headline tiles), false out of '
                'it; without after it goes first there. width: its share of a row there.'
            ),
            'items': {
                'type': 'object',
                'properties': {
                    'report_id': {'type': 'integer'},
                    'after': {'type': ['integer', 'null']},
                    'top': {'type': ['boolean', 'null']},
                    'width': {'type': 'string', 'enum': list(WIDTHS)},
                },
                'required': ['report_id'],
            },
        },
        'summary': {'type': 'string', 'description': 'A few sentences for the person: what was built and how scoped.'},
    },
    'required': ['reports', 'summary'],
}


class PlanErrors(Exception):
    def __init__(self, errors):
        self.errors = errors
        super().__init__('\n'.join(errors))


def resolve_plan(plan, user=None, catalogues=None):
    """``plan`` checked and made ready to build, or :class:`PlanErrors` listing everything wrong.

    ``user`` is who asked: existing reports and dashboards are only those they can see.
    ``catalogues`` ({slug: ReportTypeCatalogue}) lets a run share the ones its lookups built."""
    errors = []
    reports = plan.get('reports') or []
    if isinstance(reports, str):
        # A model sometimes hands a long nested list over as its JSON text; read it as it was meant.
        try:
            reports = json.loads(reports)
        except json.JSONDecodeError:
            reports = None
    if not isinstance(reports, list) or not all(isinstance(report, dict) for report in reports):
        raise PlanErrors(['reports must be a list of report objects, not text.'])
    if not reports and not plan.get('arrange') and not plan.get('remove'):
        errors.append('The plan has no reports.')
    if len(reports) > MAX_REPORTS:
        errors.append(f'At most {MAX_REPORTS} reports in one plan.')
    catalogues = {} if catalogues is None else catalogues
    resolved = []
    seen_ids = set()
    for index, report in enumerate(reports[:MAX_REPORTS]):
        where = f'Report {index + 1} ("{report.get("name", "")}")'
        report = _normalise(report, where, errors)
        existing = None
        if report.get('report_id'):
            if report['report_id'] in seen_ids:
                # Changed twice, it would be snapshotted twice -- and Undo would stop at the first change.
                errors.append(f'{where}: report {report["report_id"]} is already changed above. Change it once.')
                continue
            seen_ids.add(report['report_id'])
            try:
                existing = editable_report(user, report['report_id'], tiles=True)
            except ExistingError as error:
                errors.append(f'{where}: {error}')
                continue
            if existing.instance_type == TILES:
                # Only its own settings change, so no report type to look anything up in.
                resolved.append(_resolve_tile_edit(report, existing, where, errors))
                continue
            report = {**report, 'report_type': existing.report_type.slug if existing.report_type else ''}
        slug = report.get('report_type', '')
        catalogue = _catalogue_for(slug, catalogues, where, errors)
        if catalogue is None:
            continue
        if existing is not None:
            resolved.append(_resolve_edit(report, existing, catalogue, where, errors))
        else:
            resolved.append({**_resolve_report(report, catalogue, where, errors, catalogues), 'source_index': index})
    dashboard = None
    if plan.get('dashboard_id'):
        dashboard = visible_dashboards(user).filter(pk=plan['dashboard_id']).first() if user else None
        if dashboard is None:
            errors.append(f'There is no dashboard {plan["dashboard_id"]}. Use find_existing.')
    _check_replacements(reports[:MAX_REPORTS], resolved, seen_ids, dashboard, user, errors)
    _check_after(reports[:MAX_REPORTS], resolved, dashboard, errors)
    replaced = {spec['replaces'] for spec in resolved if spec.get('replaces')}
    arrange = _check_arrange(plan.get('arrange'), dashboard, errors, replaced)
    remove = _check_remove(plan.get('remove'), dashboard, errors, reports[:MAX_REPORTS], arrange, replaced)
    dashboard_name = (plan.get('dashboard_name') or '').strip() or None
    if dashboard_name and len(dashboard_name) > MAX_NAME:
        errors.append(f'The dashboard name can be at most {MAX_NAME} characters.')
    if errors:
        raise PlanErrors(errors)
    return {
        'dashboard_name': None if dashboard else dashboard_name,
        'dashboard': dashboard,
        'reports': resolved,
        'arrange': arrange,
        'remove': remove,
    }


def _on_dashboard(dashboard, report_id):
    return DashboardReport.objects.filter(dashboard=dashboard, report_id=report_id).exists()


def _is_id(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _text(value):
    """``value`` if it is a string, else ''. A model's plan can hold anything where a name is wanted, and a
    list or object cannot be looked up in a dict."""
    return value if isinstance(value, str) else ''


def _check_after(reports, resolved, dashboard, errors):
    """Each new report's ``after``: a report already on the plan's dashboard."""
    by_index = {spec['source_index']: spec for spec in resolved if 'source_index' in spec}
    for index, report in enumerate(reports):
        if not isinstance(report, dict) or report.get('after') in (None, ''):
            continue
        where = f'Report {index + 1} ("{report.get("name", "")}")'
        after = report['after']
        if report.get('report_id'):
            errors.append(f'{where}: after places a new report. To move this one, use arrange.')
        elif report.get('replaces'):
            errors.append(f"{where}: a replacement takes the old report's place; give replaces or after, not both.")
        elif not _is_id(after):
            errors.append(f'{where}: after must be a report id.')
        elif dashboard is None:
            errors.append(f'{where}: after needs the dashboard the report is on, as dashboard_id.')
        elif not _on_dashboard(dashboard, after):
            errors.append(f'{where}: report {after} is not on dashboard {dashboard.pk}.')
        elif index in by_index:
            by_index[index]['after'] = after


def _check_remove(remove, dashboard, errors, reports, arrange, replaced):
    """The reports to take off the plan's dashboard, checked: each on it, and not wanted there as well."""
    if not remove:
        return []
    if not isinstance(remove, list) or not all(_is_id(report_id) for report_id in remove):
        errors.append('remove must be a list of report ids.')
        return []
    if dashboard is None:
        errors.append('remove needs the dashboard, as dashboard_id.')
        return []
    wanted = {move['report_id'] for move in arrange} | {move['after'] for move in arrange if move['after']}
    # Only ids: an after that isn't one is reported by _check_after, and need not be hashable.
    wanted |= {report.get('after') for report in reports if isinstance(report, dict) and _is_id(report.get('after'))}
    checked = []
    for report_id in dict.fromkeys(remove):
        if not _on_dashboard(dashboard, report_id):
            errors.append(f'remove: report {report_id} is not on dashboard {dashboard.pk}.')
        elif report_id in replaced:
            errors.append(f'remove: report {report_id} is being replaced, which takes it off already.')
        elif report_id in wanted:
            errors.append(f'remove: report {report_id} is also being arranged or placed after.')
        else:
            checked.append(report_id)
    return checked


def _check_arrange(arrange, dashboard, errors, replaced=frozenset()):
    """The moves and resizes of reports already on the plan's dashboard, checked."""
    if not arrange:
        return []
    if not isinstance(arrange, list) or not all(isinstance(move, dict) for move in arrange):
        errors.append('arrange must be a list of objects.')
        return []
    if dashboard is None:
        errors.append('arrange needs the dashboard, as dashboard_id.')
        return []
    checked = []
    for number, move in enumerate(arrange, start=1):
        where = f'arrange {number}'
        report_id, after, width, top = move.get('report_id'), move.get('after'), move.get('width'), move.get('top')
        if not _is_id(report_id) or not _on_dashboard(dashboard, report_id):
            errors.append(f'{where}: report {report_id} is not on dashboard {dashboard.pk}.')
            continue
        if report_id in replaced or (_is_id(after) and after in replaced):
            # Its slot goes to its replacement: arrange the replacement in the same plan with after.
            errors.append(f'{where}: report {report_id if report_id in replaced else after} is being replaced.')
            continue
        if after is not None and (not _is_id(after) or after == report_id or not _on_dashboard(dashboard, after)):
            errors.append(f'{where}: after must be another report on dashboard {dashboard.pk}.')
            continue
        if width is not None and _text(width) not in WIDTHS:
            errors.append(f'{where}: width must be one of {", ".join(WIDTHS)}.')
            continue
        if top is not None and not isinstance(top, bool):
            errors.append(f'{where}: top must be true or false.')
            continue
        if after is None and width is None and top is None:
            errors.append(f'{where}: give after, top, width or a mix.')
            continue
        slots = DashboardReport.objects.filter(dashboard=dashboard, report_id=report_id)
        if (
            after is not None
            and top is not None
            and slots.model.objects.filter(dashboard=dashboard, report_id=after).exclude(top=top).exists()
        ):
            errors.append(
                f'{where}: report {after} is {"not " if top else ""}in the top row, so this cannot go after it '
                f'there. Leave top out to go wherever report {after} is.'
            )
            continue
        if after is None and top is None and not slots.exclude(display_option=WIDTHS[width]).exists():
            # A move that moves nothing: the summary would claim a change that never happens.
            errors.append(
                f'{where}: report {report_id} is already {width} wide, so this changes nothing. To move it give '
                'after (the report it should follow) or top (true for the top row of headline tiles).'
            )
            continue
        if any(move['report_id'] == report_id for move in checked):
            errors.append(f'{where}: report {report_id} is arranged twice; give it one entry.')
            continue
        checked.append({'report_id': report_id, 'after': after, 'top': top, 'width': WIDTHS.get(_text(width))})
    _check_arrange_cycles(checked, errors)
    return checked


def _check_arrange_cycles(moves, errors):
    """A report cannot end up after itself: each move whose anchors, followed through the moves, lead back to it
    is a problem. Moves that depend on one another without a loop are fine -- the build applies anchors first."""
    anchor_of = {move['report_id']: move['after'] for move in moves if move['after']}
    for report_id in anchor_of:
        seen = {report_id}
        anchor = anchor_of[report_id]
        while anchor in anchor_of and anchor not in seen:
            seen.add(anchor)
            anchor = anchor_of[anchor]
        if anchor == report_id:
            errors.append(f'arrange: report {report_id} would end up after itself; the afters go round in a loop.')


def _check_replacements(reports, resolved, edited_ids, dashboard, user, errors):
    """Each ``replaces``: a report the person can see, on the plan's dashboard, taken by one new report.

    The new report takes over the old one's dashboard slot, so it has to be a whole-report slot: a
    tile report has a slot per query, which one new report cannot step into."""
    by_index = {spec['source_index']: spec for spec in resolved if 'source_index' in spec}
    taken = set()
    for index, report in enumerate(reports):
        # Present or not, rather than truthy: replaces 0 is a mistake to point out, not "no replacement".
        if not isinstance(report, dict) or report.get('replaces') is None:
            continue
        where = f'Report {index + 1} ("{report.get("name", "")}")'
        old_id = report['replaces']
        spec = by_index.get(index)
        if not _is_id(old_id):
            errors.append(f'{where}: replaces must be a report id.')
            continue
        if report.get('report_id'):
            errors.append(f'{where}: give report_id to change a report, or replaces to build its successor, not both.')
        elif old_id in taken or old_id in edited_ids:
            errors.append(f'{where}: report {old_id} is already changed or replaced above.')
        elif report.get('kind') == 'tiles':
            errors.append(f'{where}: tiles cannot replace a report. Build them as new tiles instead.')
        elif dashboard is None:
            errors.append(f'{where}: replaces needs the dashboard it is on, as dashboard_id.')
        elif not user or not visible_reports(user).filter(pk=old_id).exists():
            errors.append(f'{where}: there is no report {old_id} you can see. Use find_existing.')
        elif losses := rebuild_losses(Report.objects.get(pk=old_id)):
            # Its successor is built from read_report, which cannot carry these over: replacing would lose them.
            errors.append(
                f'{where}: report {old_id} cannot be replaced without losing what was set in the report editor '
                f'({"; ".join(losses)}). Tell the person to change it there.'
            )
        else:
            slots = DashboardReport.objects.filter(dashboard=dashboard, report_id=old_id)
            if not slots.exists():
                errors.append(f'{where}: report {old_id} is not on dashboard {dashboard.pk}.')
            elif slots.filter(report_query__isnull=False).exists():
                errors.append(f'{where}: report {old_id} is shown as tiles there, which cannot be replaced.')
            elif spec is not None:
                spec['replaces'] = old_id
        taken.add(old_id)


HEX = re.compile(r'^#([0-9A-Fa-f]{6})$')
#: What a change to a tile report may give: its name and colours. Everything else is its tiles.
TILE_EDIT_KEYS = {'report_id', 'kind', 'name', 'colour', 'text_colour', 'keep_filters', 'report_type'}


#: What only a table takes; anything else given them is a mistake to point out, not to drop quietly.
TABLE_ONLY = ('pivots', 'page_length', 'add_columns', 'remove_columns')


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


def _check_table_only(report, kind, where, errors):
    given = [key for key in TABLE_ONLY if report.get(key) not in (None, [], '')]
    if kind != 'table' and given:
        errors.append(f'{where}: {", ".join(given)} are for tables only.')


def _page_length(value, where, errors):
    """Rows per page, or None to leave it (a new table's default is 25)."""
    if value in (None, ''):
        return None
    if value not in PAGE_LENGTHS:
        errors.append(f'{where}: page_length must be one of {", ".join(map(str, PAGE_LENGTHS))}.')
        return None
    return value


def _check_tile_only(report, kind, where, errors):
    """A tile colour given to anything else is a mistake to point out, not something to drop quietly and
    report as done."""
    given = [label for label in ('colour', 'text_colour') if report.get(label) not in (None, '')]
    if kind != 'tiles' and given:
        errors.append(f"{where}: {' and '.join(given)} are for tiles only; a {kind}'s colours are its items' own.")


def _colour(value, where, label, errors):
    """A colour as the report builder stores it (six hex digits, no #), or None when not given."""
    if value in (None, ''):
        return None
    match = HEX.match(str(value).strip())
    if not match:
        errors.append(f'{where}: {label} must be a colour as #RRGGBB, not "{value}".')
        return None
    return match.group(1).upper()


def _resolve_tile_edit(report, existing, where, errors):
    """A change to a tile report: its name and colours, and nothing else."""
    if report.get('kind') not in (None, 'tiles'):
        errors.append(f'{where}: this report is tiles; it cannot become a {report["kind"]}. Build a new one.')
    others = sorted(key for key, value in report.items() if key not in TILE_EDIT_KEYS and value not in (None, [], ''))
    if others or report.get('keep_filters') is False:
        errors.append(
            f'{where}: on tiles only the name, colour and text_colour can change, not '
            f'{", ".join(others) or "the filters"}. For anything else, add a new tile report.'
        )
    name = (report.get('name') or '').strip()
    if len(name) > MAX_NAME:
        errors.append(f'{where}: a name can be at most {MAX_NAME} characters.')
    colour = _colour(report.get('colour'), where, 'colour', errors)
    text_colour = _colour(report.get('text_colour'), where, 'text_colour', errors)
    if not (name or colour or text_colour):
        errors.append(f'{where}: give a new name, colour or text_colour.')
    return {'kind': 'tiles', 'edit': existing, 'name': name or None, 'colour': colour, 'text_colour': text_colour}


def _resolve_edit(report, existing, catalogue, where, errors):
    """A change to an existing report: only what the plan gives is replaced."""
    kind = EDITABLE[existing.instance_type]
    if report.get('kind') and report['kind'] != kind:
        errors.append(f'{where}: this report is a {kind}; it cannot become a {report["kind"]}. Build a new one.')
    name = (report.get('name') or '').strip()
    if len(name) > MAX_NAME:
        errors.append(f'{where}: a name can be at most {MAX_NAME} characters.')
    resolved = {'kind': kind, 'edit': existing, 'catalogue': catalogue, 'name': name or None}
    _check_tile_only(report, kind, where, errors)
    if report.get('link'):
        errors.append(f'{where}: to add a link to an existing table, give its link column in columns.')
    # Kept unless the plan says otherwise; with no keep_filters given, giving filters replaces them.
    # keep_filters false with no filters clears them -- it must not quietly keep them.
    # Stored filters are kept unless the plan says keep_filters false -- then the given filters (none
    # at all clears them) replace them. Filters without that are a mistake to point out, not a
    # silent replacement of someone's rules.
    keep_filters = report.get('keep_filters', True) is not False
    if keep_filters and report.get('filters'):
        errors.append(f"{where}: to replace this report's filters, set keep_filters to false; to keep them, give none.")
    resolved['query'] = None if keep_filters else _query(catalogue, report.get('filters') or [], where, errors)
    if resolved['query'] is not None and existing.reportquery_set.count() > 1:
        errors.append(f'{where}: this report has several saved versions; its filters can only be kept.')
    # Present or not, rather than truthy: an empty list is a change -- it clears a bar chart's
    # click-through columns -- where a missing one leaves them alone.
    given = report['columns'] if report.get('columns') is not None else None
    if given and kind == 'pie':
        errors.append(f'{where}: a doughnut has no columns to change.')
        given = None
    if given == [] and kind == 'table':
        errors.append(f'{where}: a table needs columns.')
        given = None
    resolved['columns'] = _columns(given, catalogue, where, errors) if given is not None else None
    _check_table_only(report, kind, where, errors)
    resolved['column_options'] = _column_options(
        [*(report.get('columns') or []), *(report.get('add_columns') or [])],
        catalogue,
        where,
        errors,
        table=kind == 'table',
    )
    if kind == 'table':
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
        if order_by is not UNCHANGED and order_by and order_by not in catalogue.columns:
            errors.append(f'{where}: order_by "{order_by}" is not a column of {catalogue.report_type.name}.')
        resolved['order_by'] = order_by
        resolved['descending'] = report.get('descending')
    items = report.get('items')
    if items and len(items) > MAX_SERIES:
        errors.append(f'{where}: at most {MAX_SERIES} items.')
    resolved['items'] = (
        [
            {
                'label': (item.get('label') or '').strip() or f'Item {number + 1}',
                'rules': _rules(catalogue, item.get('filters') or [], f'{where} item {number + 1}', errors),
            }
            for number, item in enumerate(items[:MAX_SERIES])
        ]
        if items and kind in ('bar', 'pie')
        else None
    )
    if kind == 'bar':
        date_field = report.get('date_field')
        if date_field and date_field not in catalogue.date_fields:
            errors.append(f'{where}: date_field "{date_field}" is not a date field of {catalogue.report_type.name}.')
        period = report.get('period')
        if period and period not in PERIODS:
            errors.append(f'{where}: period must be one of {", ".join(PERIODS)}.')
        resolved.update(date_field=date_field, period=PERIODS.get(period), stacked=report.get('stacked'))
    stored = list(existing.reportquery_set.order_by('order', 'pk').values_list('name', 'query'))
    resolved['versions'] = _versions(report, kind, catalogue, where, errors, taken=[name for name, _ in stored])
    if resolved['versions'] and resolved['query'] is not None:
        errors.append(f'{where}: add versions or replace the filters, not both in one change.')
    elif resolved['versions']:
        base = version_base([query for _, query in stored])
        for version in resolved['versions']:
            if tangled := tangled_fields(base, version['rules']):
                errors.append(
                    f'{where} version "{version["name"]}": the report\'s filter on {", ".join(sorted(tangled))} is '
                    'one of several alternatives ("any of"), so a version cannot take its place. Filter this '
                    'version on something else, or build a new report.'
                )
    return resolved


def _resolve_column_changes(report, existing, catalogue, resolved, where, errors):
    """An existing table's add_columns and remove_columns, checked against the columns it will have: those given
    in columns, else those it has."""
    added = report.get('add_columns') or []
    removed = report.get('remove_columns') or []
    resolved['add_columns'] = []
    resolved['remove_columns'] = []
    if not added and not removed:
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
    stored = {field['field']: field.get('data_attr', '') for field in existing.tablereport.table_fields or []}
    options = {column: stored.get(column, '') for column in left}
    options.update(resolved['column_options'])
    _check_grouping([(column, '') for column in left], options, catalogue, where, errors)


def _fields(rule):
    """Every field a rule, or a group of rules, filters on."""
    if 'rules' in rule:
        return {field for nested in rule['rules'] for field in _fields(nested)}
    return {rule.get('field')}


def _parts(query):
    """A query as the rules all of which must be met: an AND's rules, those of any AND inside it too --
    however deep -- and anything else whole (a group of alternatives, a negated group, a filter)."""
    if 'rules' in query and query.get('condition', 'AND') == 'AND' and not query.get('not'):
        return [part for nested in query['rules'] for part in _parts(nested)]
    return [query]


def version_base(queries):
    """The filters a report's versions share, which a version added to it starts from: what every stored
    query must meet. Not simply the first query -- that is the first version, its own filter included,
    and every version added after it would carry that too."""
    queries = [query for query in queries if query]
    if len(queries) < 2:
        return queries[0] if queries else None
    rest = [_parts(query) for query in queries[1:]]
    return {'condition': 'AND', 'valid': True, 'rules': [r for r in _parts(queries[0]) if all(r in o for o in rest)]}


def tangled_fields(query, rules):
    """The fields ``rules`` filter on that ``query`` has among alternatives -- in an OR or negated group
    with other fields. A version cannot take such a filter's place: dropping it would change what the rest
    of its group means, keeping it would keep the filter the version replaces, and replacing the whole
    group with the version's filters would turn its alternatives into requirements."""
    overridden = set().union(*(_fields(rule) for rule in rules)) if rules else set()

    def tangled(rule):
        if 'rules' not in rule:
            return set()
        fields = _fields(rule)
        # A group of alternatives, or a negated group, over more than one field: replacing any of its fields --
        # even all of them -- would change what it means ((A OR B) is not A' AND B').
        whole = rule.get('condition', 'AND') != 'AND' or rule.get('not')
        if whole and len(fields) > 1 and fields & overridden:
            return fields & overridden
        return set().union(*(tangled(nested) for nested in rule['rules']))

    return tangled(query) if query and overridden else set()


def _without(rule, fields):
    """``rule`` with every filter on ``fields`` taken out, or None if nothing is left. A group of
    alternatives goes whole when all of it is on ``fields``, and stays whole when only part is (see
    :func:`tangled_fields`, which the plan is checked with)."""
    if 'rules' not in rule:
        return None if rule.get('field') in fields else rule
    if rule.get('condition', 'AND') != 'AND' or rule.get('not'):
        return None if _fields(rule) <= fields else rule
    kept = [kept for nested in rule['rules'] if (kept := _without(nested, fields)) is not None]
    return {**rule, 'rules': kept} if kept else None


def with_rules(query, rules):
    """``query`` with ``rules`` added, all of them to be met -- a version's own filter on a field taking
    the place of the report's on that field, however deep in its groups, so "Last 6 months" is not cut to
    the report's "Last 28 days". Filters on other fields are kept alongside."""
    query = query or {'condition': 'AND', 'valid': True, 'rules': []}
    if not rules:
        return query
    base = _without(query, set().union(*(_fields(rule) for rule in rules)))
    if base is None:
        # Nothing of it left: every filter it had was on a field the version replaces.
        return {**query, 'condition': 'AND', 'rules': list(rules)}
    if base.get('condition', 'AND') == 'AND':
        return {**base, 'rules': [*base['rules'], *rules]}
    return {'condition': 'AND', 'valid': True, 'rules': [base, *rules]}


def _versions(report, kind, catalogue, where, errors, taken=()):
    """A report's named versions, each the rules its filters add. ``taken`` are names already used."""
    versions = report.get('versions') or []
    if not versions:
        return []
    if kind == 'tiles':
        errors.append(f'{where}: tiles have no versions; each tile is already its own filter.')
        return []
    if kind in BOARDS:
        errors.append(f'{where}: a {kind} has no versions. Give it items with their own filters instead.')
        return []
    if not isinstance(versions, list) or not all(isinstance(version, dict) for version in versions):
        errors.append(f'{where}: versions must be a list of objects.')
        return []
    if len(taken) + len(versions) > MAX_VERSIONS:
        errors.append(f'{where}: a report can have at most {MAX_VERSIONS} versions.')
    seen = {name.lower() for name in taken}
    resolved = []
    for number, version in enumerate(versions[:MAX_VERSIONS], start=1):
        name = str(version.get('name') or '').strip()
        if not name:
            errors.append(f'{where} version {number}: needs a name.')
        elif len(name) > MAX_VERSION_NAME:
            errors.append(f'{where} version {number}: a name can be at most {MAX_VERSION_NAME} characters.')
        elif name.lower() in seen:
            errors.append(f'{where} version {number}: there is already a version called "{name}".')
        seen.add(name.lower())
        filters = version.get('filters') or []
        if not isinstance(filters, list) or not all(isinstance(reference, dict) for reference in filters):
            errors.append(f'{where} version {number}: filters must be a list of objects.')
            filters = []
        resolved.append({'name': name, 'rules': _rules(catalogue, filters, f'{where} version {number}', errors)})
    return resolved


def _resolve_report(report, catalogue, where, errors, catalogues=None):
    kind = report.get('kind')
    if kind not in KINDS:
        errors.append(f'{where}: kind must be one of {", ".join(KINDS)}.')
    if not (report.get('name') or '').strip():
        errors.append(f'{where}: needs a name.')
    if len((report.get('name') or '').strip()) > MAX_NAME:
        errors.append(f'{where}: a name can be at most {MAX_NAME} characters.')

    if kind in KINDS:
        _check_tile_only(report, kind, where, errors)
    if report.get('width') not in (None, '') and _text(report.get('width')) not in WIDTHS:
        errors.append(f'{where}: width must be one of {", ".join(WIDTHS)}.')
    resolved = {
        'kind': kind,
        'name': (report.get('name') or '').strip(),
        'catalogue': catalogue,
        'query': _query(catalogue, report.get('filters') or [], where, errors),
        'columns': _columns(report.get('columns') or [], catalogue, where, errors),
        'width': WIDTHS.get(_text(report.get('width')), WIDTHS['sixth' if kind == 'tiles' else 'full']),
        'top': bool(report.get('top')),
        'versions': _versions(report, kind, catalogue, where, errors),
        'colour': _colour(report.get('colour'), where, 'colour', errors) if kind == 'tiles' else None,
        'text_colour': _colour(report.get('text_colour'), where, 'text_colour', errors) if kind == 'tiles' else None,
    }

    items = report.get('items') or []
    if kind in ('tiles', 'bar', 'pie'):
        limit = MAX_TILES if kind == 'tiles' else MAX_SERIES
        if not items:
            errors.append(f'{where}: a {kind} needs at least one entry in items.')
        if len(items) > limit:
            errors.append(f'{where}: at most {limit} items.')
        resolved['items'] = [
            {
                'label': (item.get('label') or '').strip() or f'Item {number + 1}',
                'rules': _rules(catalogue, item.get('filters') or [], f'{where} item {number + 1}', errors),
            }
            for number, item in enumerate(items[:limit])
        ]

    if kind == 'table':
        resolved['link'] = _link(report.get('link'), catalogue, where, errors)
    elif kind in KINDS and kind not in BOARDS and report.get('link'):
        errors.append(f'{where}: a {kind} has no link; give columns for what clicking through lists.')
    if kind in BOARDS:
        _resolve_board(report, kind, resolved, catalogue, where, errors, catalogues)

    resolved['column_options'] = _column_options(report.get('columns'), catalogue, where, errors, table=kind == 'table')
    _check_table_only(report, kind, where, errors)
    if kind == 'table':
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
        order_by = report.get('order_by')
        if order_by and order_by not in catalogue.columns:
            errors.append(f'{where}: order_by "{order_by}" is not a column of {catalogue.report_type.name}.')
            order_by = None
        resolved['order_by'] = order_by
        resolved['descending'] = bool(report.get('descending'))

    if kind == 'bar':
        date_field = report.get('date_field')
        if date_field not in catalogue.date_fields:
            errors.append(
                f'{where}: date_field "{date_field}" is not a date field of {catalogue.report_type.name}. '
                'Search for one.'
            )
        period = report.get('period') or 'week'
        if period not in PERIODS:
            errors.append(f'{where}: period must be one of {", ".join(PERIODS)}.')
        resolved.update(date_field=date_field, period=PERIODS.get(period), stacked=report.get('stacked', True))
    return resolved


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


#: What each lane or set of entries can set for itself, else takes from its report -- when it is on the report's
#: own report type. One on another type has nothing to take: the ids are another type's.
LANE_SETTINGS = {
    'kanban': ('heading', 'columns', 'link', 'colour_field', 'order_by', 'descending'),
    'calendar': ('heading', 'columns', 'link', 'colour_field', 'date_field', 'end_date_field'),
}
#: Settings only the other kind takes. A kanban's dates are in a lane's split.
OTHER_KINDS_SETTINGS = {
    'kanban': ('date_field', 'end_date_field', 'view'),
    'calendar': ('split', 'order_by', 'descending'),
}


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


def _resolve_board(report, kind, resolved, catalogue, where, errors, catalogues=None):
    """A kanban's lanes or a calendar's sets of entries, each with everything it draws: its report type, its
    whole query, its heading, lines, link and colour, a kanban lane's order and date split, a set's dates."""
    catalogues = {} if catalogues is None else catalogues
    catalogues.setdefault(catalogue.report_type.slug, catalogue)
    items = report.get('items') or []
    if not items:
        if kind == 'kanban':
            errors.append(f'{where}: a kanban needs at least one entry in items, one per lane.')
        # A calendar given no sets is one: the report itself.
        items = [{'label': resolved['name']}]
    if len(items) > MAX_LANES:
        errors.append(f'{where}: at most {MAX_LANES} items.')
    # The other kind's settings would be accepted and quietly not built -- and the summary would describe them.
    for key in OTHER_KINDS_SETTINGS[kind]:
        if report.get(key) not in (None, '', [], False):
            errors.append(f'{where}: {key} is not for a {kind}.')
        for number, item in enumerate(items[:MAX_LANES], start=1):
            if isinstance(item, dict) and item.get(key) not in (None, '', [], False):
                errors.append(f'{where} item {number}: {key} is not for a {kind}.')
    if kind == 'calendar':
        view = report.get('view') or 'month'
        if view not in VIEWS:
            errors.append(f'{where}: view must be one of {", ".join(VIEWS)}.')
        resolved['view'] = VIEWS.get(view, VIEWS['month'])
    lanes = []
    for number, item in enumerate(items[:MAX_LANES], start=1):
        if not isinstance(item, dict):
            continue
        label = (item.get('label') or '').strip() or f'Item {number}'
        here = f'{where} item {number} ("{label}")'
        slug = _text(item.get('report_type')) or catalogue.report_type.slug
        own = _catalogue_for(slug, catalogues, here, errors)
        if own is None:
            continue
        same = own is catalogue
        # A setting the report gives is checked where it is given, against the report's type; a lane's own
        # against the lane's.
        # An empty columns is given: a lane that shows its heading alone, though the report has lines.
        given = {
            key: item[key]
            for key in LANE_SETTINGS[kind]
            if item.get(key) not in (None, '', []) or (key == 'columns' and item.get(key) == [])
        }
        inherited = {key: report[key] for key in LANE_SETTINGS[kind] if report.get(key) not in (None, '', [])}
        settings = {**inherited, **given} if same else given
        at = {key: here if key in given else where for key in settings}
        lane = {
            'label': label,
            'catalogue': own,
            # The report's filters are the report's type's: a lane on another type has only its own.
            'rules': (resolved['query']['rules'] if same else [])
            + _rules(own, item.get('filters') or [], here, errors),
            'columns': _columns(given['columns'], own, here, errors)
            if 'columns' in given
            else (resolved['columns'] if same else []),
            'link': _link(settings.get('link'), own, at.get('link', here), errors),
        }
        heading = settings.get('heading')
        if not heading:
            errors.append(f'{here}: needs a heading, the column each card or entry is titled with.')
        elif heading not in own.columns:
            errors.append(f'{at["heading"]}: heading "{heading}" is not a column of {own.report_type.name}.')
        lane['heading'] = heading
        colour_field = settings.get('colour_field')
        if colour_field and colour_field not in own.colour_fields:
            errors.append(
                f'{at["colour_field"]}: colour_field "{colour_field}" is not a colour field of '
                f'{own.report_type.name}. Search for one.'
            )
            colour_field = None
        lane['colour_field'] = colour_field
        if kind == 'kanban':
            order_by = settings.get('order_by')
            if order_by and order_by not in own.order_fields:
                errors.append(
                    f'{at["order_by"]}: a lane cannot be sorted by "{order_by}". Choose a plain column, such as a date.'
                )
                order_by = None
            lane.update(
                order_by=order_by,
                descending=bool(settings.get('descending')),
                split=_split(item.get('split'), own, here, errors),
            )
        else:
            for key in ('date_field', 'end_date_field'):
                value = settings.get(key)
                if value or key == 'date_field':
                    _check_single_date(value, key, own, at.get(key, here), errors)
                lane[key] = value
        _check_lane_size(kind, lane, here, errors)
        lanes.append(lane)
    resolved['items'] = lanes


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


SPLITS = {'day': 1, 'week': 3, 'month': 5}  # KanbanReportLane.MULTIPLE_TYPE_*; one more is "within two dates"
#: A split lane draws a lane for every day, week or month in its range, side by side.
MAX_SPLIT = 14


def _range_type(value, where, label, errors):
    """A variable date range (VariableDate), by its label ("This week") or its number."""
    for key, name in VariableDate.RANGE_TYPE_CHOICES:
        if str(value).strip().lower() in (str(key), name.lower()):
            return key
    names = ', '.join(name for _, name in VariableDate.RANGE_TYPE_CHOICES[:40])
    errors.append(f'{where}: split {label} must be a date range such as {names}; not "{value}".')
    return None


def _split(split, catalogue, where, errors):
    """A kanban lane drawn as one lane per day, week or month over a date range, or None for one lane."""
    if not split:
        return None
    if not isinstance(split, dict):
        errors.append(f'{where}: split must be an object.')
        return None
    by = split.get('by')
    if by not in SPLITS:
        errors.append(f'{where}: split by must be one of {", ".join(SPLITS)}.')
    for key in ('date_field', 'end_date_field'):
        value = split.get(key)
        if (value or key == 'date_field') and not _check_single_date(value, f'split {key}', catalogue, where, errors):
            return None
    start = _range_type(split.get('from', ''), where, 'from', errors)
    end = _range_type(split.get('to', ''), where, 'to', errors)
    if by not in SPLITS or start is None or end is None:
        return None
    resolved = {
        'multiple_type': SPLITS[by] + (1 if split.get('end_date_field') else 0),
        'date_field': split['date_field'],
        'end_date_field': split.get('end_date_field') or None,
        'start_period': start,
        'end_period': end,
        'label': str(split.get('label') or '').strip()[:MAX_LABEL],
    }
    resolved['windows'] = split_windows(resolved)
    if not resolved['windows']:
        errors.append(f'{where}: from "{split["from"]}" to "{split["to"]}" holds no whole {by}. Widen the range.')
    elif len(resolved['windows']) > MAX_SPLIT:
        errors.append(
            f'{where}: from "{split["from"]}" to "{split["to"]}" is {len(resolved["windows"])} lanes of a {by}; at '
            f'most {MAX_SPLIT} fit side by side. Narrow the range or split by a longer period.'
        )
    return resolved


def split_windows(split):
    """The (start, end) of each lane a split lane draws: the kanban's own reckoning of them."""
    return KanbanView.get_lane_windows(
        multiple_type=split['multiple_type'],
        start_period=split['start_period'],
        end_period=split['end_period'],
        financial_year_start_month=financial_month(),
    )


def _check_lane_size(kind, lane, where, errors):
    """Refuse a lane, or a set of entries, too full to draw: neither pages, so all of it is drawn at once."""
    limit, noun = (MAX_CARDS, 'cards') if kind == 'kanban' else (MAX_ENTRIES, 'entries')
    catalogue = lane['catalogue']
    query = {'condition': 'AND', 'valid': True, 'rules': lane['rules']}
    split = lane.get('split')
    if split and len(split['windows']) > MAX_SPLIT:
        # Already refused as too wide: counting every one of its lanes would be work for nothing.
        return
    try:
        rows = catalogue.queryset(query)
        if split and split['windows']:
            start = catalogue.database_field(split['date_field'])
            end = catalogue.database_field(split['end_date_field']) if split['end_date_field'] else None
            counts = []
            for since, until in split['windows']:
                window = Q((f'{end or start}__gte', since)) & Q((f'{start}__lt', until))
                counts.append(rows.filter(window).order_by()[: limit + 1].count())
            fullest = max(counts)
        else:
            fullest = rows.order_by()[: limit + 1].count()
    except Exception:  # noqa: BLE001 -- a lane that cannot be counted is left to the render check
        return
    if fullest > limit:
        errors.append(
            f'{where}: more than {limit} {noun}, which draws as one endless page. Filter it to what is live now, '
            'or to a date range.'
        )


#: Where a column's label ends in one of these, the part before says what it is: "Company -> Name"
#: is the company, "Account manager -> Display Name" the account manager.
GENERIC_ENDINGS = {'name', 'display name', 'link', 'title', 'id'}


def default_title(label):
    parts = [part.strip() for part in label.split('->')]
    while len(parts) > 1 and parts[-1].lower() in GENERIC_ENDINGS:
        parts.pop()
    return parts[-1]


MAX_LABEL = 100
#: A part of a report an edit does not mention, as opposed to one it sets to nothing.
UNCHANGED = object()


def _normalise(report, where, errors):
    """The report entry with every list really a list of the right things. A model sometimes hands a
    nested list over as its JSON text, or an entry of the wrong kind; each becomes a problem to fix
    rather than an exception that ends the run."""
    report = dict(report)
    shapes = {
        'filters': dict,
        'items': dict,
        'columns': (str, dict),
        'add_columns': (str, dict),
        'remove_columns': str,
        'pivots': str,
        'versions': dict,
    }
    for key, kind in shapes.items():
        value = report.get(key)
        if value is None:
            continue
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except json.JSONDecodeError:
                value = None
        if not isinstance(value, list) or not all(isinstance(entry, kind) for entry in value):
            errors.append(f'{where}: {key} must be a list of {"objects" if kind is dict else "ids"}.')
            value = []
        report[key] = value
    for number, item in enumerate(report.get('items') or []):
        filters = item.get('filters')
        if isinstance(filters, str):
            try:
                filters = json.loads(filters)
            except json.JSONDecodeError:
                filters = None
        if filters is not None and (not isinstance(filters, list) or not all(isinstance(f, dict) for f in filters)):
            errors.append(f'{where} item {number + 1}: filters must be a list of objects.')
            filters = []
        columns = item.get('columns')
        if columns is not None and (
            not isinstance(columns, list) or not all(isinstance(c, str | dict) for c in columns)
        ):
            errors.append(f'{where} item {number + 1}: columns must be a list of columns.')
            columns = None
        report['items'][number] = {**item, 'filters': filters or [], 'columns': columns}
        if len(str(item.get('label') or '')) > MAX_LABEL:
            errors.append(f'{where} item {number + 1}: a label can be at most {MAX_LABEL} characters.')
    return report


def _columns(columns, catalogue, where, errors):
    """``[(column id, title)]``; a column may come as a bare id, titled from its label."""
    result = []
    for entry in columns:
        column, title = (entry, '') if isinstance(entry, str) else (entry.get('column', ''), entry.get('title', ''))
        if column not in catalogue.columns:
            errors.append(f'{where}: "{column}" is not a column of this report type. Search for one.')
            continue
        result.append((column, (title or '').strip() or default_title(catalogue.columns[column])))
    return result


#: The options a column entry may give besides its id and title.
COLUMN_OPTIONS = ('sum_by', 'group_by', 'total', 'decimal_places', 'prefix', 'align', 'filters')


def _column_options(entries, catalogue, where, errors, table=True):
    """{column id: data_attr} for the columns in ``entries`` that give options -- the attributes the table
    editor saves for them. Only a table's columns take options, and each only those its kind can have."""
    options = {}
    for entry in entries or ():
        if not isinstance(entry, dict):
            continue
        given = {key: entry[key] for key in COLUMN_OPTIONS if entry.get(key) not in (None, [], False)}
        if 'prefix' in entry and entry['prefix'] == '':
            given['prefix'] = ''
        if not given:
            continue
        column = entry.get('column', '')
        if column not in catalogue.columns:
            continue  # Reported by _columns.
        here = f'{where} column "{column}"'
        if not table:
            errors.append(f"{here}: {', '.join(given)} are for a table's columns only.")
            continue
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


def _checked(ids, known, noun, where, errors):
    unknown = [value for value in ids if value not in known]
    for value in unknown:
        errors.append(f'{where}: "{value}" is not a {noun} of this report type. Search for one.')
    return [value for value in ids if value in known]


def _check_pivot_size(catalogue, pivot, query, where, errors):
    field = catalogue.pivot_database_field(pivot)
    if not field:
        return
    try:
        values = catalogue.queryset(query).order_by().values(field).distinct()[: MAX_PIVOT_VALUES + 1].count()
    except Exception:  # noqa: BLE001 -- a pivot we cannot count is left to the render check
        return
    if values > MAX_PIVOT_VALUES:
        errors.append(
            f'{where}: pivot "{pivot}" has more than {MAX_PIVOT_VALUES} values under these filters, which '
            'makes the page unusably long. Drop it; the table search box finds a value instead.'
        )


# --- Filters --------------------------------------------------------------------------------------
def _query(catalogue, filters, where, errors):
    return {'condition': 'AND', 'valid': True, 'rules': _rules(catalogue, filters, where, errors)}


def _rules(catalogue, filters, where, errors):
    rules = []
    for reference in filters:
        try:
            rules.append(filter_rule(catalogue, reference))
        except CatalogueError as error:
            errors.append(f'{where}: {error}')
    return rules


def filter_rule(catalogue, reference):
    """The rule the report editor would save for ``reference``, built from its own definition."""
    filter_id = reference.get('filter_id', '')
    definition = catalogue.filter_definition(filter_id)
    operator = reference.get('operator', '')
    if operator not in definition['operators']:
        raise CatalogueError(f'{filter_id} takes {", ".join(definition["operators"])}, not "{operator}".')

    base = {
        'id': definition['id'],
        'field': definition['field'],
        'type': definition.get('type', 'string'),
        'input': definition.get('input', 'text'),
        'operator': operator,
    }
    value = reference.get('value')
    if operator in ('is_null', 'is_not_null'):
        return {**base, 'value': None}

    choices = definition.get('values')
    if choices and definition.get('multiple'):
        values = value if isinstance(value, list) else [value]
        return {**base, 'value': [_coerce(_choice(filter_id, choices, v), base['type']) for v in values]}

    if isinstance(value, list):
        if not value:
            raise CatalogueError(f'{filter_id}: an empty list matches nothing.')
        # A list on a single-value operator: "any of" these, or for a negative operator "none of".
        rules = [filter_rule(catalogue, {**reference, 'value': v}) for v in value]
        negative = operator.startswith('not_')
        return {'condition': 'AND' if negative else 'OR', 'rules': rules}

    if choices:
        return {**base, 'value': _choice(filter_id, choices, value)}
    if value is None or value == '':
        raise CatalogueError(f'{filter_id} needs a value (use is_null for "is empty").')
    return {**base, 'value': _coerce(value, base['type'])}


def _choice(filter_id, choices, value):
    """A listed value, given as its key or its label."""
    text = str(value)
    for key in choices:
        # Keys can be numbers (a status is 3) while the model can only send text ("3").
        if str(key) == text:
            return key
    for key, label in choices.items():
        if str(label).lower() == text.lower():
            return key
    listed = ', '.join(f'{label}' for label in list(choices.values())[:15])
    raise CatalogueError(f'{filter_id} has no value "{value}". Its values include: {listed}.')


def _coerce(value, value_type):
    if value_type == 'integer':
        try:
            return int(value)
        except (TypeError, ValueError) as error:
            raise CatalogueError(f'"{value}" is not a whole number.') from error
    if value_type == 'double':
        try:
            return float(value)
        except (TypeError, ValueError) as error:
            raise CatalogueError(f'"{value}" is not a number.') from error
    return value
