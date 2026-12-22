"""The plan the report assistant hands back, and the checks it has to pass before anything is built.

The model never writes a report: it fills in this plan, naming report types, columns, pivots and
filters by the ids the catalogue gave it. :func:`resolve_plan` checks every one of those names
against the catalogue, turns each filter reference into the rule the report editor would have
saved, and applies the rules a person learns the hard way (a pivot on a field with hundreds of
values makes a page thousands of pixels tall; a pie is one filtered count per slice). It collects
every problem rather than stopping at the first, so the model can fix them in one go.

What each kind of report takes is its kind's, in :mod:`.kinds`; this module holds what they share -- names,
filters, versions, widths -- and what a plan does to a dashboard: placing, replacing, arranging and removing.
"""

import json

from advanced_report_builder.ai import dashboards, kinds, report_settings, targets
from advanced_report_builder.ai.common import (
    _COLUMN,
    _FILTER,
    _SERIES,
    _SERIES_VERSION,
    MAX_LABEL,
    MAX_NAME,
    MAX_REPORTS,
    WIDTHS,
    _catalogue_for,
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
from advanced_report_builder.ai.kinds.kanban import split_windows as split_windows
from advanced_report_builder.ai.options import OPTIONS_SCHEMA
from advanced_report_builder.ai.rules import filter_rule as filter_rule
from advanced_report_builder.ai.rules import version_base as version_base
from advanced_report_builder.ai.rules import with_rules as with_rules
from advanced_report_builder.models import DashboardReport, Report

# filter_rule, with_rules, version_base, default_title, split_windows and UNCHANGED are imported from here too.


def plan_schema():
    """The shape the model fills in: what every report takes, and what each registered kind takes of its own."""
    return {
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
                            'description': (
                                'Changing a report: true (the default) leaves its stored filters as they are.'
                            ),
                        },
                        'kind': {'type': 'string', 'enum': kinds.names(), 'description': kinds.kind_description()},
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
                            'description': kinds.uses('columns_use'),
                        },
                        'items': {
                            'type': 'array',
                            'items': {**_SERIES, 'properties': {**_SERIES['properties'], **kinds.item_schema()}},
                            'description': kinds.uses('items_use'),
                        },
                        'versions': {
                            'type': 'array',
                            'items': _SERIES_VERSION,
                            'description': (
                                f'{kinds.versioned()}: saved versions of the report, picked from a dropdown on it '
                                'and on its dashboard tile. Each is a name and its filters: one on a field the report '
                                "already filters takes the place of the report's, others are added. On a "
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
                        'options': OPTIONS_SCHEMA,
                        **report_settings.SCHEMA,
                        'shared': {
                            'type': ['boolean', 'null'],
                            'description': (
                                'Whether it is in the list of reports (true), or only on its dashboards (false). A new '
                                'report made for a dashboard is only on it unless given true; one made with no '
                                'dashboard is always in the list. Left out on an existing report, it stays as it is.'
                            ),
                        },
                        'card': {
                            **dashboards.CARD_SCHEMA,
                            'description': (
                                'A new report only: its card on the dashboard. To change the card of a report '
                                'already there, use arrange.'
                            ),
                        },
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
            'dashboard': dashboards.DASHBOARD_SCHEMA,
            'target_changes': targets.SCHEMA,
            'place': {
                'type': 'array',
                'description': (
                    'Put reports that already exist (by report_id, from find_existing) on the dashboard (dashboard_id, '
                    'or a new one: dashboard_name) as they are -- not copies. after: the report on the dashboard it '
                    'goes straight after; top: into the top row; width: its share of a row; card: its card there.'
                ),
                'items': {
                    'type': 'object',
                    'properties': {
                        'report_id': {'type': 'integer'},
                        'after': {'type': ['integer', 'null']},
                        'top': {'type': ['boolean', 'null']},
                        'width': {'type': 'string', 'enum': list(WIDTHS)},
                        'card': dashboards.CARD_SCHEMA,
                    },
                    'required': ['report_id'],
                },
            },
            'arrange': {
                'type': 'array',
                'description': (
                    'Move, resize or change the cards of reports already on the dashboard (dashboard_id). after: put '
                    'this report straight after that one. top: true moves it into the top row (headline tiles), '
                    'false out of it; without after it goes first there. On a grid dashboard, top gives it a box in a '
                    'band along the top and moves the other boxes down to make room. width: its share of a row there (tiles '
                    'at the top share it evenly instead, as every report at the top of a rows dashboard does). '
                    'card: its title, size, text size, link, dropdowns and box on a grid.'
                ),
                'items': {
                    'type': 'object',
                    'properties': {
                        'report_id': {'type': 'integer'},
                        'after': {'type': ['integer', 'null']},
                        'top': {'type': ['boolean', 'null']},
                        'width': {'type': 'string', 'enum': list(WIDTHS)},
                        'card': dashboards.CARD_SCHEMA,
                    },
                    'required': ['report_id'],
                },
            },
            'summary': {
                'type': 'string',
                'description': 'A few sentences for the person: what was built and how scoped.',
            },
        },
        'required': ['reports', 'summary'],
    }


#: As the kinds registered when this module was imported: plan_schema() is built afresh.
PLAN_SCHEMA = plan_schema()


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
    if not reports and not any(plan.get(key) for key in ('arrange', 'remove', 'dashboard', 'place', 'target_changes')):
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
                existing = editable_report(user, report['report_id'])
            except ExistingError as error:
                errors.append(f'{where}: {error}')
                continue
            report = {**report, 'report_type': existing.report_type.slug if existing.report_type else ''}
        kind = kinds.get(report.get('kind')) if existing is None else None
        if existing is None:
            if kind is None:
                errors.append(f'{where}: kind must be one of {", ".join(kinds.names())}.')
                continue
            kinds.check_owned(report, kind, where, errors)
        slug = report.get('report_type', '')
        if kind is not None and not kind.needs_report_type and not slug:
            # It gives its own report types (each cell's), or none (a custom report's view): it checks them.
            catalogue = None
        else:
            catalogue = _catalogue_for(slug, catalogues, where, errors)
            if catalogue is None:
                continue
        if existing is not None:
            kind = kinds.for_instance_type(existing.instance_type)
            kinds.check_owned(report, kind, where, errors)
            spec = kind.resolve_change(report, existing, catalogue, where, errors)
            spec['shared'] = _shared(report, where, errors)
            spec['report_settings'] = report_settings.resolve(report, kind, catalogue, where, errors)
            if spec['shared'] is False and not existing.dashboardreport_set.exists():
                errors.append(f'{where}: it is on no dashboard, so with shared false nothing would show it.')
            resolved.append({**spec, 'options': kind.resolve_options(report, catalogue, where, errors)})
            continue
        spec = kind.resolve_new(report, catalogue, where, errors, catalogues)
        if catalogue is not None or not kind.has_options:
            # A kind without options refuses them without needing a report type to check them against.
            spec['options'] = kind.resolve_options(report, catalogue, where, errors)
        spec['shared'] = _shared(report, where, errors)
        spec['report_settings'] = report_settings.resolve(report, kind, catalogue, where, errors)
        if spec['shared'] is False and not (plan.get('dashboard_id') or plan.get('dashboard_name')):
            errors.append(f'{where}: a report not shared is only on its dashboards; give it one, or leave shared out.')
        resolved.append({**spec, 'source_index': index})
    dashboard = None
    if plan.get('dashboard_id'):
        dashboard = visible_dashboards(user).filter(pk=plan['dashboard_id']).first() if user else None
        if dashboard is None:
            errors.append(f'There is no dashboard {plan["dashboard_id"]}. Use find_existing.')
    _check_replacements(reports[:MAX_REPORTS], resolved, seen_ids, dashboard, user, errors)
    _check_after(reports[:MAX_REPORTS], resolved, dashboard, errors)
    replaced = {spec['replaces'] for spec in resolved if spec.get('replaces')}
    dashboard_settings = dashboards.resolve_dashboard(plan.get('dashboard'), dashboard, errors)
    layout = dashboard_settings.get('layout') or (dashboard.layout if dashboard else dashboards.NEW_LAYOUT)
    grid = layout == dashboards.LAYOUTS['grid']
    _check_cards(reports[:MAX_REPORTS], resolved, dashboard, plan.get('dashboard_name'), grid, errors)
    arrange = _check_arrange(plan.get('arrange'), dashboard, errors, replaced, grid)
    remove = _check_remove(plan.get('remove'), dashboard, errors, reports[:MAX_REPORTS], arrange, replaced)
    dashboard_name = (_as_text(plan.get('dashboard_name'), 'dashboard_name', errors) or '').strip() or None
    place = _check_place(plan.get('place'), dashboard, dashboard_name, user, grid, remove, arrange, errors)
    target_changes = targets.resolve(plan.get('target_changes'), errors)
    if dashboard_name and len(dashboard_name) > MAX_NAME:
        errors.append(f'The dashboard name can be at most {MAX_NAME} characters.')
    if dashboard_settings and dashboard is None:
        if not dashboard_name:
            errors.append('dashboard settings need the dashboard: a new one (dashboard_name) or dashboard_id.')
        elif not any('source_index' in spec for spec in resolved) and not place:
            errors.append(
                'A new dashboard is made to hold reports: give it new ones or place some, or use dashboard_id.'
            )
    if errors:
        raise PlanErrors(errors)
    return {
        'dashboard_settings': dashboard_settings,
        'dashboard_name': None if dashboard else dashboard_name,
        'dashboard': dashboard,
        'reports': resolved,
        'arrange': arrange,
        'remove': remove,
        'place': place,
        'targets': target_changes,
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


def _shared(report, where, errors):
    """A report's shared as given: True, False, or None when left out."""
    shared = report.get('shared')
    if shared is not None and not isinstance(shared, bool):
        errors.append(f'{where}: shared must be true or false.')
        return None
    return shared


def _check_cards(reports, resolved, dashboard, dashboard_name, grid, errors):
    """Each new report's ``card``: on a dashboard, as the dashboard (a grid or not) allows."""
    by_index = {spec['source_index']: spec for spec in resolved if 'source_index' in spec}
    for index, report in enumerate(reports):
        if not isinstance(report, dict) or report.get('card') in (None, {}):
            continue
        where = f'Report {index + 1} ("{report.get("name", "")}")'
        if report.get('report_id'):
            errors.append(f"{where}: card is for a new report; change this one's card with arrange.")
        elif dashboard is None and not dashboard_name:
            errors.append(f'{where}: card needs a dashboard to be on: dashboard_name or dashboard_id.')
        elif index in by_index:
            spec = by_index[index]
            tiles = kinds.get(spec['kind']).slot_per_query
            about = {
                'kind': spec['kind'],
                'versions': [version['name'] for version in spec.get('versions') or []] or ['Standard'],
                'options': {option['name']: option['model'] for option in spec.get('options') or []},
            }
            spec['card'] = dashboards.resolve_card(report['card'], where, errors, grid=grid, tiles=tiles, report=about)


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


def _check_place(place, dashboard, dashboard_name, user, grid, remove, arrange, errors):
    """The reports a plan puts on its dashboard as they are, checked: each one the person can see, not on it
    already, placed once."""
    if not place:
        return []
    if not isinstance(place, list) or not all(isinstance(entry, dict) for entry in place):
        errors.append('place must be a list of objects.')
        return []
    if dashboard is None and not dashboard_name:
        errors.append('place needs the dashboard: dashboard_id, or dashboard_name for a new one.')
        return []
    checked = []
    for number, entry in enumerate(place, start=1):
        where = f'place {number}'
        report_id, after, width, top = entry.get('report_id'), entry.get('after'), entry.get('width'), entry.get('top')
        report = visible_reports(user).filter(pk=report_id).first() if user and _is_id(report_id) else None
        if report is None:
            errors.append(f'{where}: there is no report {report_id}. Use find_existing.')
            continue
        kind = kinds.for_instance_type(report.instance_type)
        if dashboard is not None and _on_dashboard(dashboard, report_id) and report_id not in (remove or ()):
            errors.append(f'{where}: report {report_id} is on dashboard {dashboard.pk} already; move it with arrange.')
            continue
        if any(other['report_id'] == report_id for other in checked):
            errors.append(f'{where}: report {report_id} is placed twice; give it one entry.')
            continue
        if any(move['report_id'] == report_id for move in arrange):
            errors.append(f'{where}: report {report_id} is placed, so give its card here, not in arrange.')
            continue
        if after is not None and (dashboard is None or not _is_id(after) or not _on_dashboard(dashboard, after)):
            errors.append(f'{where}: after must be a report on the dashboard already.')
            continue
        if width is not None and _text(width) not in WIDTHS:
            errors.append(f'{where}: width must be one of {", ".join(WIDTHS)}.')
            continue
        if top is not None and not isinstance(top, bool):
            errors.append(f'{where}: top must be true or false.')
            continue
        card = dashboards.resolve_card(
            entry.get('card'), where, errors, grid=grid, tiles=bool(kind and kind.slot_per_query), report=report
        )
        default = kind.default_width if kind else 'full'
        checked.append(
            {
                'report_id': report_id,
                'after': after,
                'top': bool(top),
                'width': WIDTHS[_text(width) if width else default],
                'card': card,
                'per_query': bool(kind and kind.slot_per_query),
            }
        )
    return checked


def _check_arrange(arrange, dashboard, errors, replaced=frozenset(), grid=False):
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
        slots = DashboardReport.objects.filter(dashboard=dashboard, report_id=report_id)
        kind = kinds.for_instance_type(slots.first().report.instance_type)
        tiles = slots.count() > 1 or bool(kind and kind.slot_per_query)
        card = dashboards.resolve_card(
            move.get('card'), where, errors, grid=grid, tiles=tiles, report=slots.first().report
        )
        if after is None and width is None and top is None and not card:
            if move.get('card') in (None, {}):
                errors.append(f'{where}: give after, top, width, card or a mix.')
            continue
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
        if after is None and top is None and not card and not slots.exclude(display_option=WIDTHS[width]).exists():
            # A move that moves nothing: the summary would claim a change that never happens.
            errors.append(
                f'{where}: report {report_id} is already {width} wide, so this changes nothing. To move it give '
                'after (the report it should follow) or top (true for the top row of headline tiles).'
            )
            continue
        if any(move['report_id'] == report_id for move in checked):
            errors.append(f'{where}: report {report_id} is arranged twice; give it one entry.')
            continue
        checked.append(
            {'report_id': report_id, 'after': after, 'top': top, 'width': WIDTHS.get(_text(width)), 'card': card}
        )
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
        elif kinds.get(report.get('kind')) is not None and not kinds.get(report['kind']).can_replace:
            errors.append(f'{where}: {report["kind"]} cannot replace a report. Build them as new ones instead.')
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


def _as_text(value, what, errors):
    """``value`` as text: a number becomes its digits (a label of 2024), and anything else that is not text a
    problem to fix, rather than an exception that ends the run."""
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, int | float) and not isinstance(value, bool):
        return str(value)
    errors.append(f'{what} must be text.')
    return None


#: The plan's own keys, about the dashboard rather than any one report.
PLAN_KEYS = ('dashboard_id', 'dashboard_name', 'dashboard', 'arrange', 'remove', 'place', 'target_changes')


def _normalise(report, where, errors):
    """The report entry with every list really a list of the right things. A model sometimes hands a
    nested list over as its JSON text, or an entry of the wrong kind; each becomes a problem to fix
    rather than an exception that ends the run."""
    report = dict(report)
    # The plan's own settings, given inside a report: silently dropped, the plan would claim a change never made.
    misplaced = [key for key in PLAN_KEYS if key in report]
    if misplaced:
        errors.append(
            f'{where}: {", ".join(misplaced)} {"go" if len(misplaced) > 1 else "goes"} at the top level of the plan, '
            'beside reports and summary, not inside a report.'
        )
    report['name'] = _as_text(report.get('name'), f'{where}: name', errors)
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
        label = _as_text(item.get('label'), f'{where} item {number + 1}: label', errors)
        report['items'][number] = {**item, 'label': label, 'filters': filters or [], 'columns': columns}
        if len(str(item.get('label') or '')) > MAX_LABEL:
            errors.append(f'{where} item {number + 1}: a label can be at most {MAX_LABEL} characters.')
    return report
