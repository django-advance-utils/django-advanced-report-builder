"""The plan the report assistant hands back, and the checks it has to pass before anything is built.

The model never writes a report: it fills in this plan, naming report types, columns, pivots and
filters by the ids the catalogue gave it. :func:`resolve_plan` checks every one of those names
against the catalogue, turns each filter reference into the rule the report editor would have
saved, and applies the rules a person learns the hard way (a pivot on a field with hundreds of
values makes a page thousands of pixels tall; a pie is one filtered count per slice). It collects
every problem rather than stopping at the first, so the model can fix them in one go.

What each kind of report takes is its module's in :mod:`.kinds`; this module holds what they share -- names,
filters, versions, widths -- and what a plan does to a dashboard: placing, replacing, arranging and removing.
"""

import json

from advanced_report_builder.ai import kinds
from advanced_report_builder.ai.common import (
    _COLUMN,
    _FILTER,
    _SERIES,
    _SERIES_VERSION,
    MAX_LABEL,
    MAX_NAME,
    MAX_REPORTS,
    MAX_VERSION_NAME,
    MAX_VERSIONS,
    PERIODS,
    WIDTHS,
    _catalogue_for,
    _columns,
    _is_id,
    _text,
)
from advanced_report_builder.ai.common import UNCHANGED as UNCHANGED
from advanced_report_builder.ai.common import default_title as default_title
from advanced_report_builder.ai.existing import (
    ExistingError,
    editable_report,
    rebuild_losses,
    visible_dashboards,
    visible_reports,
)
from advanced_report_builder.ai.kinds import BOARDS, EDITABLE, KINDS, single_value, table
from advanced_report_builder.ai.kinds.kanban import split_windows as split_windows
from advanced_report_builder.ai.kinds.single_value import TILES_INSTANCE_TYPE as TILES
from advanced_report_builder.ai.rules import (
    _query,
    _rules,
    tangled_fields,
    version_base,
)
from advanced_report_builder.ai.rules import filter_rule as filter_rule
from advanced_report_builder.ai.rules import with_rules as with_rules
from advanced_report_builder.models import DashboardReport, Report

# filter_rule, with_rules, version_base, default_title, split_windows and UNCHANGED are imported from here too.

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
                        'items': {**_SERIES, 'properties': {**_SERIES['properties'], **kinds.item_schema()}},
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
                    'width': {
                        'type': 'string',
                        'enum': list(WIDTHS),
                        'description': 'Share of a dashboard row. Tiles: the width of each tile.',
                    },
                    'top': {'type': 'boolean', 'description': 'Put at the top of the dashboard (headline tiles).'},
                    **kinds.schema(),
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
            report = {**report, 'report_type': existing.report_type.slug if existing.report_type else ''}
        slug = report.get('report_type', '')
        catalogue = _catalogue_for(slug, catalogues, where, errors)
        if catalogue is None:
            continue
        if existing is not None and existing.instance_type == TILES:
            # Its settings and its tiles' targets and colours: never its tiles' own filters.
            resolved.append(single_value.resolve_settings_edit(report, existing, catalogue, where, errors))
        elif existing is not None:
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


def _resolve_edit(report, existing, catalogue, where, errors):
    """A change to an existing report: only what the plan gives is replaced. What is its kind's own is its kind's
    module's to check."""
    kind = EDITABLE[existing.instance_type]
    module = kinds.BY_KIND[kind]
    if report.get('kind') and report['kind'] != kind:
        errors.append(f'{where}: this report is a {kind}; it cannot become a {report["kind"]}. Build a new one.')
    name = (report.get('name') or '').strip()
    if len(name) > MAX_NAME:
        errors.append(f'{where}: a name can be at most {MAX_NAME} characters.')
    resolved = {'kind': kind, 'edit': existing, 'catalogue': catalogue, 'name': name or None}
    single_value._check_tile_only(report, kind, where, errors)
    if report.get('link'):
        errors.append(f'{where}: to add a link to an existing table, give its link column in columns.')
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
    if given and not getattr(module, 'HAS_COLUMNS', True):
        errors.append(f'{where}: a doughnut has no columns to change.')
        given = None
    if given == [] and kind == 'table':
        errors.append(f'{where}: a table needs columns.')
        given = None
    resolved['columns'] = _columns(given, catalogue, where, errors) if given is not None else None
    table._check_table_only(report, kind, where, errors)
    resolved['column_options'] = table._column_options(
        [*(report.get('columns') or []), *(report.get('add_columns') or [])],
        catalogue,
        where,
        errors,
        table=kind == 'table',
    )
    module.resolve_edit(report, existing, resolved, catalogue, where, errors)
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
    """A new report: what every kind has -- a name, filters, columns, a width, versions -- and then its kind's own,
    which its kind's module checks."""
    kind = report.get('kind')
    module = kinds.BY_KIND.get(kind)
    if module is None:
        errors.append(f'{where}: kind must be one of {", ".join(KINDS)}.')
    if not (report.get('name') or '').strip():
        errors.append(f'{where}: needs a name.')
    if len((report.get('name') or '').strip()) > MAX_NAME:
        errors.append(f'{where}: a name can be at most {MAX_NAME} characters.')

    if module is not None:
        single_value._check_tile_only(report, kind, where, errors)
    if report.get('width') not in (None, '') and _text(report.get('width')) not in WIDTHS:
        errors.append(f'{where}: width must be one of {", ".join(WIDTHS)}.')
    default_width = getattr(module, 'DEFAULT_WIDTH', 'full')
    resolved = {
        'kind': kind,
        'name': (report.get('name') or '').strip(),
        'catalogue': catalogue,
        'query': _query(catalogue, report.get('filters') or [], where, errors),
        'columns': _columns(report.get('columns') or [], catalogue, where, errors),
        'width': WIDTHS.get(_text(report.get('width')), WIDTHS[default_width]),
        'top': bool(report.get('top')),
        'versions': _versions(report, kind, catalogue, where, errors),
        'colour': None,
        'text_colour': None,
    }
    if module is not None and not module.LINKS and report.get('link'):
        errors.append(f'{where}: a {kind} has no link; give columns for what clicking through lists.')
    resolved['column_options'] = table._column_options(
        report.get('columns'), catalogue, where, errors, table=kind == 'table'
    )
    table._check_table_only(report, kind, where, errors)
    if module is not None:
        module.resolve(report, resolved, catalogue, where, errors, catalogues)
    return resolved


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
