"""Turns a checked plan into report builder records: reports, their queries, and a dashboard.

Each report a request builds has the request's marker written into its notes, so a person can see
where it came from. That is provenance only: what a request built is found again by the ids the
caller recorded from :func:`build`, never by the marker -- the report builder's Duplicate copies
notes, and a person's copy must not go with a Discard.
"""

import json
from collections import defaultdict

from django.db.models import Q
from django.utils.html import escape

from advanced_report_builder.ai import existing
from advanced_report_builder.ai.host import get_host
from advanced_report_builder.ai.plan import UNCHANGED, version_base, with_rules
from advanced_report_builder.models import (
    BarChartReport,
    CalendarReport,
    CalendarReportDataSet,
    CalendarReportDescription,
    Dashboard,
    DashboardReport,
    KanbanReport,
    KanbanReportDescription,
    KanbanReportLane,
    PieChartReport,
    Report,
    ReportQuery,
    SingleValueReport,
    TableReport,
)
from advanced_report_builder.utils import encode_attribute

COUNT = 4  # ANNOTATION_CHOICE_COUNT
MARKER_PREFIX = '[ai-report:'

#: Series and slice colours, in order. Distinct next to each other and readable on white.
PALETTE = [
    '3B708A', 'D97A1F', '2D8360', '7A4FBF', 'BA536C', '2F8FBF', 'C25E2A', 'E7AD63',
    '34B1A6', '9B4FA8', 'A95D5D', '5336BE', '2AA0A0', '801C70', '6B8E23', '8A8D8F',
]  # fmt: skip
TILE_COLOURS = ['3B708A', 'D97A1F', '2D8360', '7A4FBF', 'BA536C', '2F8FBF']


def marker(request_id):
    """Written into the notes of every report a request builds, so a person can see where it came
    from. Nothing is found by it: the request records the ids of what it built, because the report
    builder's Duplicate copies notes, and a person's copy must never go with a Discard."""
    return f'{MARKER_PREFIX}{request_id}]'


def built_reports(report_ids):
    return Report.objects.filter(pk__in=report_ids or [])


def discard(report_ids, created_dashboard_id=None):
    """Delete the reports one request built, and the dashboard it made if that is now empty.

    Only a dashboard the request created can go: one it merely added reports to is someone's own,
    and may have been empty before it started."""
    built_reports(report_ids).delete()
    if created_dashboard_id:
        dashboard = Dashboard.objects.filter(pk=created_dashboard_id).first()
        if dashboard is not None and not dashboard.dashboardreport_set.exists():
            dashboard.delete()


def build(resolved, *, request_id, prefix=''):
    """Make the new reports, change the existing ones, and place the new ones on a dashboard.

    Returns what was made, what was changed, and a snapshot of every changed report as it was --
    which is what undoes the change. A changed report never carries the request's marker: that
    marker is what Discard deletes by, and the report is someone's own.
    """
    note = marker(request_id)
    made = []
    changed = []
    edits = []
    snapshots = []
    tile_number = 0
    for spec in resolved['reports']:
        if spec.get('edit') is not None:
            # Locked and read afresh inside the build's transaction: the copy the plan was checked
            # against may be minutes old, and an edit saved since must be neither overwritten by this
            # change nor missing from the snapshot Undo puts back.
            spec['edit'] = Report.objects.select_for_update().get(pk=spec['edit'].pk)
            saved = existing.snapshot(spec['edit'])
            changed.append(_edit(spec, prefix))
            edits.append(spec)
            # What the report looks like straight after the change: Undo only puts the old one back
            # while the report still looks like this, so it never overwrites later work.
            saved['after'] = existing.fingerprint(spec['edit'])
            snapshots.append(saved)
            continue
        name = f'{prefix}{spec["name"]}'
        maker = {
            'table': _table, 'tiles': _tiles, 'bar': _bar, 'pie': _pie, 'kanban': _kanban, 'calendar': _calendar,
        }[spec['kind']]  # fmt: skip
        if spec['kind'] == 'tiles':
            report = maker(spec, name, note, TILE_COLOURS[tile_number % len(TILE_COLOURS)])
            tile_number += 1
        else:
            report = maker(spec, name, note)
        if spec.get('replaces'):
            _carry_over(spec['replaces'], report)
        made.append((spec, report))

    dashboard = resolved.get('dashboard')
    created = None
    # A dashboard is made only to hold new reports: a plan that only changes reports makes none.
    if made and dashboard is None and resolved['dashboard_name']:
        dashboard = created = Dashboard.objects.create(name=f'{prefix}{resolved["dashboard_name"]}', display_option=2)
    layout_changes = []
    versioned = [report.pk for spec, report in zip(edits, changed, strict=True) if spec.get('versions')]
    if versioned:
        # A report given versions shows their dropdown wherever it is on a dashboard, a slot pinned to one
        # of its queries included. Locked first, so a dashboard edit saved meanwhile is neither lost nor
        # taken into what Undo would compare with.
        slots = DashboardReport.objects.select_for_update().filter(report_id__in=versioned)
        before = _layout(slots)
        DashboardReport.objects.filter(pk__in=before).update(show_versions=True)
        layout_changes += _changes(before, _layout(DashboardReport.objects.filter(pk__in=before)))
    if dashboard is not None and (made or resolved.get('arrange') or resolved.get('remove')):
        # Every slot as it was, locked for the rest of the build: Undo puts back whichever the build moved,
        # resized or handed over, and a dashboard edit cannot land between this reading and the moves.
        before = _layout(DashboardReport.objects.select_for_update().filter(dashboard=dashboard))
        _check_still_placed(dashboard, resolved, made)
        layout_changes += _take_off(dashboard, resolved.get('remove'))
        for spec, report in made:
            if spec.get('replaces'):
                _take_place(dashboard, spec['replaces'], report)
            elif spec['kind'] == 'tiles':
                for query in report.reportquery_set.order_by('order', 'pk'):
                    _place(dashboard, report, spec, query=query, name=query.name)
            else:
                _place(dashboard, report, spec)
        # Reports already there are moved first, so a new report put after one of them goes where that one
        # ends up. A report replaced in this plan has handed its slot to its successor: "after" it means
        # after that.
        successor = {spec['replaces']: report.pk for spec, report in made if spec.get('replaces')}
        moves = [
            (move['report_id'], move['after'], move.get('top'))
            for move in resolved.get('arrange', [])
            if move.get('after') or move.get('top') is not None
        ]
        moves += [
            (report.pk, successor.get(spec['after'], spec['after']), None) for spec, report in made if spec.get('after')
        ]
        _arrange(dashboard, moves)
        for move in resolved.get('arrange', []):
            if move.get('width'):
                DashboardReport.objects.filter(dashboard=dashboard, report_id=move['report_id']).update(
                    display_option=move['width']
                )
        layout_changes += _changes(before, _layout(DashboardReport.objects.filter(dashboard=dashboard)))
    return {
        'reports': [report for _, report in made],
        'changed': changed,
        'snapshots': snapshots,
        # A plan that arranges a dashboard is about it even when it was already laid out as asked.
        'dashboard': dashboard if made or layout_changes or resolved.get('arrange') or resolved.get('remove') else None,
        'created_dashboard': created,
        'layout_changes': layout_changes,
    }


def undo(
    report_ids, snapshots, created_dashboard_id=None, built_fingerprints=None, dashboard_id=None, layout_changes=()
):
    """Discard what one request built, put back every report it changed, and lay its dashboard out again.
    Returns the queries putting reports back re-created, old id to new (see :func:`remap_queries`).

    Refuses (:class:`existing.UndoConflict`) before touching anything if a person has since made
    any of it theirs: a built report changed or put on another dashboard, or a changed report
    changed again. Deleting or overwriting that would throw their work away."""
    existing.check_unchanged(snapshots)
    _check_handed_over_slots(layout_changes)
    if built_fingerprints is not None:
        existing.check_still_as_built(report_ids, built_fingerprints, {created_dashboard_id, dashboard_id} - {None})
    # Before the discard: deleting a new report would take a slot it was handed with it.
    _restore_layout(layout_changes)
    discard(report_ids, created_dashboard_id)
    # Newest first, so that were a report ever changed twice the first snapshot -- the original --
    # is the one that stands.
    query_ids = {}
    for saved in reversed(snapshots):
        existing.restore(saved, query_ids=query_ids)
    return query_ids


def remap_queries(layout_changes, query_ids):
    """``layout_changes`` with each re-created query's old id (``query_ids``, from :func:`undo`) replaced by
    its new one, so an earlier request's Undo still recognises the tiles pinned to them."""
    remapped = []
    for change in layout_changes or ():
        change = {**change}
        for key in ('before', 'after', 'row'):
            state = change.get(key)
            if state and state.get('report_query_id') in query_ids:
                change[key] = {**state, 'report_query_id': query_ids[state['report_query_id']]}
        remapped.append(change)
    return remapped


def _edit(spec, prefix):
    """Change an existing report in place: its row, its fields, and its query only if replaced."""
    report = spec['edit']
    typed = getattr(report, report.instance_type)
    if spec['name']:
        typed.name = f'{prefix}{spec["name"]}' if prefix and not spec['name'].startswith(prefix) else spec['name']
    if spec['kind'] == 'tiles':
        # Its own settings only: its queries are its tiles, each with a dashboard slot of its own.
        if spec['colour']:
            typed.tile_colour = spec['colour']
        if spec['text_colour']:
            typed.font_colour = spec['text_colour']
        typed.save()
        return Report.objects.get(pk=report.pk)
    if spec['kind'] == 'table':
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
    else:
        if spec['items'] is not None:
            typed.fields = _series(spec, 'positive_bar_colour' if spec['kind'] == 'bar' else 'pie_colour')
        if spec['kind'] == 'bar':
            if spec['columns'] is not None:
                typed.breakdown_fields = _columns(spec) or None
                typed.show_breakdown = bool(spec['columns'])
            for field in ('date_field', 'stacked'):
                if spec[field] is not None:
                    setattr(typed, field, spec[field])
            if spec['period'] is not None:
                typed.axis_scale = spec['period']
    typed.save()
    # From here on the report as just saved: a query's save() saves its report too, and the copy
    # the plan was checked with still has the old name -- saving that would undo a rename.
    report = Report.objects.get(pk=report.pk)
    if spec['query'] is not None:
        # Updated in place, never deleted and recreated: a dashboard slot pinned to the query
        # would go with it.
        query = report.reportquery_set.order_by('order', 'pk').first()
        if query is None:
            _save_query(report, spec['query'])
        else:
            query.report = report
            query.query = spec['query']
            query.save()
    if spec.get('versions'):
        # Added after the versions it has, each on the filters they all share -- not on the first
        # version's, which has that version's own filter in it.
        base = version_base([query.query for query in report.reportquery_set.order_by('order', 'pk')])
        for version in spec['versions']:
            _save_query(Report.objects.get(pk=report.pk), with_rules(base, version['rules']), name=version['name'])
    return Report.objects.get(pk=report.pk)


#: Everything about a dashboard slot that a person can change: what Undo compares and puts back. All
#: of it, so that a change to any of it after the request counts as theirs and is kept.
SLOT_FIELDS = (
    'report_id', 'report_query_id', 'order', 'top', 'display_option', 'name_override', 'size', 'show_versions',
    'show_options', 'options',
)  # fmt: skip


def _layout(slots):
    return {slot['id']: {field: slot[field] for field in SLOT_FIELDS} for slot in slots.values('id', *SLOT_FIELDS)}


def _matching(state):
    """``state`` as filter arguments. An empty ``options`` is SQL NULL, which ``options=None`` would not
    match: on a JSON field that means JSON null."""
    return {
        f'{field}__isnull' if value is None else field: True if value is None else value
        for field, value in state.items()
    }


def _check_still_placed(dashboard, resolved, made):
    """Raise :class:`existing.ExistingError` if a report the plan places by, moves, replaces or takes off
    has left ``dashboard`` since the plan was checked -- then the plan no longer fits it."""
    needed = {spec['replaces'] for spec, _ in made if spec.get('replaces')}
    needed |= {spec['after'] for spec, _ in made if spec.get('after')}
    needed |= {move['report_id'] for move in resolved.get('arrange', [])}
    needed |= {move['after'] for move in resolved.get('arrange', []) if move.get('after')}
    needed |= set(resolved.get('remove') or ())
    there = set(
        DashboardReport.objects.filter(dashboard=dashboard, report_id__in=needed).values_list('report_id', flat=True)
    )
    if gone := sorted(needed - there):
        raise existing.ExistingError(
            f'{", ".join(f"report {pk}" for pk in gone)} has been taken off dashboard {dashboard.pk} since the plan '
            'was checked. Look at it again with find_existing.'
        )


#: Everything a dashboard slot is made of: what Undo needs to put one back that was taken off.
SLOT_ROW = (
    'id', 'dashboard_id', 'report_id', 'report_query_id', 'order', 'top', 'name_override', 'display_option',
    'size', 'show_versions', 'show_options', 'options',
)  # fmt: skip


def _take_off(dashboard, report_ids):
    """Take each report's slots off ``dashboard``, recording each slot whole for Undo. The reports stay."""
    if not report_ids:
        return []
    slots = DashboardReport.objects.filter(dashboard=dashboard, report_id__in=report_ids)
    taken = [
        {'slot_id': row['id'], 'before': {field: row[field] for field in SLOT_FIELDS}, 'after': None, 'row': row}
        for row in slots.values(*SLOT_ROW)
    ]
    slots.delete()
    return taken


def _changes(before, after):
    """Each slot whose state differs between two :func:`_layout` readings, as Undo records it."""
    return [
        {'slot_id': pk, 'before': state, 'after': after[pk]}
        for pk, state in before.items()
        if pk in after and after[pk] != state
    ]


def _take_place(dashboard, old_report_id, report):
    """Put ``report`` where ``old_report_id`` is on ``dashboard``, which takes that report off it.

    The slot itself is handed over, so the new report sits exactly where the old one did, at its
    width and size. The old report is kept -- it may be on other dashboards, or wanted again."""
    # update(), not save(): DashboardReport.save() would renumber the slot's place. Its version dropdown
    # is the new report's: shown where it has versions to choose between.
    DashboardReport.objects.filter(dashboard=dashboard, report_id=old_report_id, report_query=None).update(
        report=report, name_override=None, show_versions=report.reportquery_set.count() > 1
    )


def _arrange(dashboard, moves):
    """Move each report's slots, in the order given: (report, after, top).

    A dashboard fills its rows left to right in slot order -- top slots first -- so "after" is
    "beside, if the row has room, else at the start of the next". With no after, top moves the
    report into (true) or out of (false) the top row, first there. Reports put after the same one, or
    first in the same row, keep the order they were given in. Every slot is numbered afresh, with
    update() so that DashboardReport.save() does not renumber it again."""
    if not moves:
        return
    moves = _anchors_first(moves)
    slots = list(DashboardReport.objects.filter(dashboard=dashboard).order_by('-top', 'order', 'pk'))
    # What this plan has put after each report, and first in each row: a report goes after the whole run
    # of those, so "A after B, X after A, Y after B" keeps X after A -- B, A, X, Y.
    placed_after = defaultdict(list)
    placed_first = defaultdict(list)

    def run(report_ids, found=None):
        """The reports given and everything this plan has put after them, however far down. ``found`` stops a
        loop going round for ever, though the plan's checks rule loops out."""
        found = set() if found is None else found
        for report_id in report_ids:
            if report_id not in found:
                found.add(report_id)
                run(placed_after[report_id], found)
        return found

    for report_id, anchor_id, top in moves:
        block = [slot for slot in slots if slot.report_id == report_id]
        rest = [slot for slot in slots if slot.report_id != report_id]
        if not block:
            continue
        if anchor_id:
            members = run([anchor_id])
            anchor = next((slot for slot in reversed(rest) if slot.report_id in members), None)
            if anchor is None:
                continue
            at = rest.index(anchor) + 1
            placed_after[anchor_id].append(report_id)
            for slot in block:
                slot.top = anchor.top
        else:
            # First in its row -- after whatever this plan has already put first there.
            members = run(placed_first[top])
            anchor = next((slot for slot in reversed(rest) if slot.report_id in members), None)
            if anchor is not None:
                at = rest.index(anchor) + 1
            else:
                at = next((i for i, slot in enumerate(rest) if slot.top == top), 0 if top else len(rest))
            placed_first[top].append(report_id)
            for slot in block:
                slot.top = top
        slots = rest[:at] + block + rest[at:]
    for top in (True, False):
        # From 0 in each row, as the dashboard editor numbers them when a report is dragged: the slots a move
        # leaves where they were keep their numbers, so neither records a change to them.
        for number, slot in enumerate(s for s in slots if s.top == top):
            DashboardReport.objects.filter(pk=slot.pk).update(order=number, top=top)


def _anchors_first(moves):
    """``moves`` reordered so that a report moved after one that is moved too goes once that one has: "A after
    B, B after C" then ends C, B, A, where taken in turn the second would pull B away from A. Moves that do
    not depend on one another keep their order. The plan has ruled out loops; one met here is cut."""
    by_report = {move[0]: move for move in moves}
    ordered = []
    done = set()

    def visit(move, chain):
        report_id, anchor = move[0], move[1]
        if report_id in done:
            return
        if anchor in by_report and anchor not in chain:
            visit(by_report[anchor], chain | {report_id})
        done.add(report_id)
        ordered.append(move)

    for move in moves:
        visit(move, frozenset())
    return ordered


def _check_handed_over_slots(layout_changes):
    """Raise :class:`existing.UndoConflict` if a slot the request handed to a replacement has been moved,
    resized or taken away since, or the report it was handed over from has been deleted. Undo deletes
    the replacement, and the slot would go with it -- that edit with it, or the dashboard's place for it."""
    moved = []
    for change in layout_changes or ():
        if change['after'] is None or change['before']['report_id'] == change['after']['report_id']:
            continue
        if not Report.objects.filter(pk=change['before']['report_id']).exists():
            raise existing.UndoConflict(
                f'Report {change["before"]["report_id"]}, which this request replaced on the dashboard, has been '
                'deleted since, so undoing would leave its place empty. Change the dashboard back by hand instead.'
            )
        # Locked for the rest of the Undo, so a change saved after this check cannot go with the slot.
        slot = DashboardReport.objects.select_for_update().filter(pk=change['slot_id']).select_related('report').first()
        if slot is None:
            # The replacement, or its place, has gone: nothing is left to give the old report its place back.
            raise existing.UndoConflict(
                f'The report that took the place of report {change["before"]["report_id"]} on the dashboard has '
                'been taken off it or deleted since, so undoing could not put the old one back. Add it again by '
                'hand instead.'
            )
        if {field: getattr(slot, field) for field in change['after']} != change['after']:
            moved.append(slot.report.name)
    if moved:
        raise existing.UndoConflict(
            f'{", ".join(moved)} has been moved or resized on the dashboard since, so undoing would throw that '
            'away. Change it back by hand instead.'
        )


def _restore_layout(layout_changes):
    """Put each slot a request moved, resized or handed over back as it was -- where it is still as
    the request left it, and any report it held is still there. A slot someone has moved since is
    theirs, and is left alone."""
    # Newest first: a slot changed twice in one build (its dropdown turned on, then moved) is put back
    # through each step in turn.
    for change in reversed(layout_changes or ()):
        if not Report.objects.filter(pk=change['before']['report_id']).exists():
            continue
        if change['after'] is None:
            # Taken off: put back, in the place it had, unless something has taken its id or its tile's query
            # has gone.
            row = change['row']
            query_gone = row['report_query_id'] and not ReportQuery.objects.filter(pk=row['report_query_id']).exists()
            dashboard_gone = not Dashboard.objects.filter(pk=row['dashboard_id']).exists()
            # Someone has put it back on the dashboard since: theirs stands, and a second copy would not do.
            back_since = DashboardReport.objects.filter(
                Q(pk=row['id'])
                | Q(
                    dashboard_id=row['dashboard_id'], report_id=row['report_id'], report_query_id=row['report_query_id']
                )
            ).exists()
            if not query_gone and not dashboard_gone and not back_since:
                DashboardReport.objects.create(**row)
            continue
        # "Still as the request left it" is the update's own condition, so an edit landing in between
        # makes it match nothing rather than be overwritten.
        DashboardReport.objects.filter(pk=change['slot_id'], **_matching(change['after'])).update(**change['before'])


def _place(dashboard, report, spec, query=None, name=None):
    DashboardReport(
        dashboard=dashboard,
        report=report,
        report_query=query,
        name_override=name,
        display_option=spec['width'],
        # The dropdown, where there is something to choose between.
        show_versions=len(spec.get('versions') or []) > 1,
        top=spec['top'],
    ).save()


def _column(field, title, data_attr=None):
    column = {'field': field, 'title': title}
    if data_attr:
        column['data_attr'] = data_attr
    return column


def _columns(spec):
    """The columns as the report stores them; a table's with the options the plan gave each."""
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


def _save_query(report, query, name='Standard'):
    return ReportQuery.objects.create(report=report, name=name, query=query)


def _save_queries(report, spec):
    """A new report's query, or one per version: each the report's filters and its own, in order."""
    if not spec.get('versions'):
        _save_query(report, spec['query'])
        return
    for version in spec['versions']:
        _save_query(report, with_rules(spec['query'], version['rules']), name=version['name'])


def _table(spec, name, note):
    report = TableReport(
        name=name,
        report_type=spec['catalogue'].report_type,
        notes=note,
        table_fields=_grouped(_columns(spec), spec['catalogue']),
        pivot_fields=[{'field': pivot, 'title': spec['catalogue'].pivots[pivot]} for pivot in spec['pivots']] or None,
        order_by_field=spec['order_by'],
        order_by_ascending=not spec['descending'],
        page_length=spec.get('page_length') or 25,
    )
    report.save()
    _save_queries(report, spec)
    return report


def _tiles(spec, name, note, colour):
    """One count report; each item is a saved query, which a dashboard shows as its own tile."""
    columns = _columns(spec)
    report = SingleValueReport(
        name=name,
        report_type=spec['catalogue'].report_type,
        notes=note,
        single_value_type=SingleValueReport.SingleValueType.COUNT,
        tile_colour=spec.get('colour') or colour,
        font_colour=spec.get('text_colour'),
        show_breakdown=bool(columns),
        breakdown_fields=columns or None,
    )
    report.save()
    for item in spec['items']:
        rules = spec['query']['rules'] + item['rules']
        _save_query(report, {'condition': 'AND', 'valid': True, 'rules': rules}, name=item['label'])
    return report


def _series(spec, colour_key):
    return [
        {
            'field': 'id',
            'title': item['label'],
            'data_attr': f'{colour_key}-{PALETTE[number % len(PALETTE)]}-has_filter-1-filter-{_encode(item["rules"])}',
        }
        for number, item in enumerate(spec['items'])
    ]


def _bar(spec, name, note):
    columns = _columns(spec)
    report = BarChartReport(
        name=name,
        report_type=spec['catalogue'].report_type,
        notes=note,
        axis_scale=spec['period'],
        date_field=spec['date_field'],
        axis_value_type=COUNT,
        fields=_series(spec, 'positive_bar_colour'),
        stacked=spec['stacked'],
        show_totals=True,
        show_blank_dates=True,
        show_breakdown=bool(columns),
        breakdown_fields=columns or None,
    )
    report.save()
    _save_queries(report, spec)
    return report


def _pie(spec, name, note):
    # A pie plots every row of every series, so it has to collapse to one row: counts, one filtered
    # series per slice.
    report = PieChartReport(
        name=name,
        report_type=spec['catalogue'].report_type,
        notes=note,
        axis_value_type=COUNT,
        style=PieChartReport.PieChartStyle.DOUGHNUT,
        fields=_series(spec, 'pie_colour'),
    )
    report.save()
    _save_queries(report, spec)
    return report


def _carry_over(old_report_id, report):
    """Give a replacement what goes with the place it takes -- its tags, and whatever else the host carries
    over, such as who may see it. All go with it on Discard."""
    get_host().carry_over(Report.objects.get(pk=old_report_id), report)


def _description_text(columns, as_html=True):
    """What a card or entry shows under its heading: a line per column, each titled. Written here from the plan's
    columns, never by the model -- the report builder renders it as a template, so a title can hold no template
    delimiters. A kanban card shows it as HTML, its titles escaped and its lines broken with <br>; a calendar entry
    as text, its titles as they are and its lines broken with newlines."""

    def line(field, title):
        title = title.replace('{', '(').replace('}', ')').replace('%', '')
        return f'{escape(title) if as_html else title}: {{{{ {field} }}}}'

    return ('<br>' if as_html else '\n').join(line(field, title) for field, title in columns)


def _descriptions(model, owner, name, as_html=True):
    """The description a lane or set of entries uses: one per report type and set of lines, shared by every lane
    that shows the same."""
    made = {}

    def description(lane):
        if not lane['columns']:
            return None
        report_type = lane['catalogue'].report_type
        text = _description_text(lane['columns'], as_html)
        if (report_type.pk, text) not in made:
            made[report_type.pk, text] = model.objects.create(
                **owner, name=f'{name} {len(made) + 1}' if made else name, report_type=report_type, description=text
            )
        return made[report_type.pk, text]

    return description


def _lane_query(lane):
    """A lane's or a set of entries' whole query -- a kanban or calendar has no query of its own."""
    return {'condition': 'AND', 'valid': True, 'rules': lane['rules']}


def _kanban(spec, name, note):
    """One lane per item -- or a lane per day, week or month of a split one -- every card titled by its heading,
    described by its columns, coloured by its colour field and opening its link."""
    report = KanbanReport.objects.create(name=name, report_type=spec['catalogue'].report_type, notes=note)
    description = _descriptions(KanbanReportDescription, {'kanban_report': report}, 'Card')
    for lane in spec['items']:
        split = lane['split'] or {}
        KanbanReportLane.objects.create(
            kanban_report=report,
            name=lane['label'],
            report_type=lane['catalogue'].report_type,
            heading_field=lane['heading'],
            kanban_report_description=description(lane),
            link_field=lane['link'],
            background_colour_field=lane['colour_field'],
            order_by_field=lane['order_by'],
            order_by_ascending=not lane['descending'],
            multiple_type=split.get('multiple_type', KanbanReportLane.MULTIPLE_TYPE_NA),
            multiple_type_label=split.get('label'),
            multiple_type_date_field=split.get('date_field'),
            multiple_type_end_date_field=split.get('end_date_field'),
            multiple_start_period=split.get('start_period'),
            multiple_end_period=split.get('end_period'),
            query_data=_lane_query(lane),
        )
    return Report.objects.get(pk=report.pk)


def _calendar(spec, name, note):
    """One set of entries per item, each from its start date to its end date (the start again when it has none)."""
    report = CalendarReport.objects.create(
        name=name, report_type=spec['catalogue'].report_type, notes=note, view_type=spec['view']
    )
    # An entry's description is set as text (innerText): newlines, and titles not escaped.
    description = _descriptions(CalendarReportDescription, {'calendar_report': report}, 'Entry', as_html=False)
    for lane in spec['items']:
        lines = description(lane)
        CalendarReportDataSet.objects.create(
            calendar_report=report,
            name=lane['label'],
            report_type=lane['catalogue'].report_type,
            heading_field=lane['heading'],
            display_type=CalendarReportDataSet.DISPLAY_TYPE_NAME_AND_DESCRIPTION
            if lines
            else CalendarReportDataSet.DISPLAY_TYPE_HEADING_ONLY,
            calendar_report_description=lines,
            start_date_field=lane['date_field'],
            end_date_type=CalendarReportDataSet.END_DATE_TYPE_FIELD,
            end_date_field=lane['end_date_field'] or lane['date_field'],
            link_field=lane['link'],
            background_colour_field=lane['colour_field'],
            query_data=_lane_query(lane),
        )
    return Report.objects.get(pk=report.pk)


def _encode(rules):
    """A series' own filter as a field's data_attr carries it, encoded the report builder's own way."""
    return encode_attribute(json.dumps({'condition': 'AND', 'valid': True, 'rules': rules}))
