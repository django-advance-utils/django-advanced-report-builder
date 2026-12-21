"""Reports and dashboards that already exist: finding them, reading them, and changing them safely.

The assistant can add reports to a dashboard someone already has, and change a table, bar chart or
doughnut in place. It reads a report in the plan's own shape, but its filters exactly as stored --
the rules a person built in the editor are never re-encoded, only kept or replaced.

A change to an existing report is a change for everyone who uses it, so each one is snapshotted
first (the host's :meth:`~.host.ReportAssistantHost.snapshot`) and can be undone; the dashboard slots
pinned to its queries are kept.
"""

import hashlib
import json

from django.db.models import Prefetch

from advanced_report_builder.ai import kinds
from advanced_report_builder.ai.host import get_host
from advanced_report_builder.ai.kinds import boards
from advanced_report_builder.models import DashboardReport, Report

#: What can be changed in place: report builder instance type -> its kind in a plan. A tile report is one query
#: per tile, each with its own dashboard slot; changing its queries would drop those slots, so tiles are added
#: rather than edited.
EDITABLE = kinds.EDITABLE
#: What each kind of report is called in a plan.
KINDS = {module.INSTANCE_TYPE: kind for kind, module in kinds.BY_KIND.items()}
#: Kanbans and calendars: read, never changed in place -- a change is a new one built with replaces.
BOARDS = tuple(kinds.BY_KIND[kind].INSTANCE_TYPE for kind in kinds.BOARDS)


class ExistingError(ValueError):
    """The model asked for something that isn't there or can't be changed. Goes back to it."""


class UndoConflict(Exception):
    """A report has been changed again since the request changed it. The message is for the person."""


def visible_reports(user):
    """The reports ``user`` may see, as the host decides."""
    return get_host().visible_reports(user)


def visible_dashboards(user):
    """The dashboards ``user`` may see, as the host decides."""
    return get_host().visible_dashboards(user)


def find(user, text, limit=25):
    """Reports and dashboards whose name contains every word of ``text``."""
    words = (text or '').split()
    reports = visible_reports(user).select_related('report_type')
    dashboards = visible_dashboards(user).prefetch_related(
        Prefetch(
            'dashboardreport_set',
            queryset=DashboardReport.objects.select_related('report').order_by('top', 'order'),
        )
    )
    for word in words:
        reports = reports.filter(name__icontains=word)
        dashboards = dashboards.filter(name__icontains=word)
    return {
        'reports': [
            {
                'report_id': report.pk,
                'name': report.name,
                'kind': KINDS.get(report.instance_type, report.instance_type),
                'report_type': report.report_type.slug if report.report_type else None,
                # A tile report's name and colours can be changed, though not its tiles.
                'editable': 'name and colours only'
                if report.instance_type == TILES
                else report.instance_type in EDITABLE,
            }
            for report in reports.order_by('name')[:limit]
        ],
        'dashboards': [
            {'dashboard_id': dashboard.pk, 'name': dashboard.name, 'layout': layout(dashboard)}
            for dashboard in dashboards.order_by('name')[:limit]
        ],
    }


WIDTH_NAMES = {1: 'full', 2: 'half', 3: 'third', 4: 'quarter', 6: 'sixth'}  # DisplayOption -> plan width


def layout(dashboard):
    """A dashboard's reports in the order it shows them -- top ones first, then left to right, row
    by row -- with each one's share of a row. A tile report has one entry per tile."""
    slots = sorted(dashboard.dashboardreport_set.all(), key=lambda slot: (not slot.top, slot.order, slot.pk))
    return [
        {
            'report_id': slot.report_id,
            'name': slot.name_override or slot.report.name,
            'kind': KINDS.get(slot.report.instance_type, slot.report.instance_type),
            'width': WIDTH_NAMES.get(slot.display_option or dashboard.display_option, 'full'),
            'top': slot.top,
        }
        for slot in slots
    ]


#: A tile report can have its name and colours changed -- they are the report's own settings -- but not
#: its queries, each of which is a tile with its own dashboard slot.
TILES = 'singlevaluereport'


def editable_report(user, report_id, tiles=False):
    """A report ``user`` can see and the plan may change. ``tiles`` lets a tile report through, for its
    name and colours only."""
    report = visible_reports(user).filter(pk=report_id).first()
    if report is None:
        raise ExistingError(f'There is no report {report_id} you can see. Use find_existing.')
    if report.instance_type == TILES and not tiles:
        raise ExistingError(
            f'"{report.name}" is tiles: its settings and its tiles\' targets and colours can be changed, not its '
            "tiles' own filters. For other tiles, add a new tile report."
        )
    if report.instance_type not in EDITABLE and report.instance_type != TILES:
        raise ExistingError(
            f'"{report.name}" is a {KINDS.get(report.instance_type, report.instance_type)}, which cannot be changed '
            "in place. Build a new report instead (replaces puts it in the old one's place on a dashboard)."
        )
    return report


def read(user, report_id):
    """A report as the plan describes one, with its filters exactly as stored; its kind's own settings from its
    kind's module."""
    board = visible_reports(user).filter(pk=report_id, instance_type__in=BOARDS).first()
    if board is not None:
        return boards.read_board(board, kinds.BY_INSTANCE_TYPE[board.instance_type])
    report = editable_report(user, report_id, tiles=True)
    typed = getattr(report, report.instance_type)
    described = {
        'report_id': report.pk,
        'kind': KINDS[report.instance_type],
        'name': report.name,
        'report_type': report.report_type.slug if report.report_type else None,
        'stored_queries': [
            {'name': query.name, 'query': query.query} for query in report.reportquery_set.order_by('order', 'pk')
        ],
        'dashboards': list(
            DashboardReport.objects.filter(report=report).values_list('dashboard__name', flat=True).distinct()
        ),
    }
    described.update(kinds.BY_INSTANCE_TYPE[report.instance_type].read(report, typed))
    return described


def rebuild_losses(report):
    """What building a kanban's or calendar's successor from ``read`` would lose: settings a plan cannot give,
    made in the report editor. [] when a successor can carry everything over."""
    module = kinds.BY_INSTANCE_TYPE.get(report.instance_type)
    return module.losses(report) if module is not None and hasattr(module, 'losses') else []


# --- Snapshot and undo -----------------------------------------------------------------------------
# --- Snapshot and undo -----------------------------------------------------------------------------
def snapshot(report):
    """Everything needed to put ``report`` back as it is now, as the host keeps it."""
    return get_host().snapshot(report)


def fingerprint(report):
    """A digest of ``report`` that changes when anyone changes it, but not when it is merely saved again."""
    return get_host().fingerprint(report)


#: Where a report sits on a dashboard and how it is shown there: what a person moving or resizing it changes.
#: By its query's name rather than its id: putting a report back re-creates its queries, and the tiles
#: pinned to them are the same tiles still.
PLACING = (
    'id', 'dashboard_id', 'report_query__name', 'order', 'top', 'display_option', 'name_override', 'size',
    'show_versions', 'show_options', 'options',
)  # fmt: skip


def built_fingerprint(report):
    """:func:`fingerprint`, and a digest of every dashboard slot ``report`` has: a built report someone
    has moved or resized since is theirs as much as one they have changed."""
    slots = list(DashboardReport.objects.filter(report_id=report.pk).order_by('pk').values(*PLACING))
    placing = hashlib.sha256(json.dumps(slots, sort_keys=True, default=str).encode('utf-8')).hexdigest()
    return f'{fingerprint(report)}:{placing}'


def _still_as_built(report, built):
    """``report`` matches its :func:`built_fingerprint`. One recorded before the slots were part of it
    (no ``:``) is checked on the report alone."""
    if built is None:
        return False
    return (built_fingerprint(report) if ':' in built else fingerprint(report)) == built


def check_unchanged(snapshots):
    """Raise :class:`UndoConflict` if any report has moved on since the request changed it."""
    moved = []
    pinned = []
    for saved in snapshots:
        report = Report.objects.filter(pk=saved['report_id']).first()
        if report is None or ('after' in saved and fingerprint(report) != saved['after']):
            moved.append(saved['name'])
            continue
        # A dashboard panel shows one of its versions that the snapshot doesn't have -- one the request
        # added. Putting the report back deletes that version, and the panel with it.
        kept = get_host().snapshot_query_names(saved)
        if (
            DashboardReport.objects.filter(report=report, report_query__isnull=False)
            .exclude(report_query__name__in=kept)
            .exists()
        ):
            pinned.append(saved['name'])
    if moved:
        raise UndoConflict(
            f'{", ".join(moved)} has been changed or removed since, so undoing would throw that work away. '
            'Change it back by hand instead.'
        )
    if pinned:
        raise UndoConflict(
            f'{", ".join(pinned)} has a dashboard panel showing a version this request added, so undoing would '
            'take that panel away. Take the panel off first, or change the report back by hand.'
        )


def check_still_as_built(report_ids, fingerprints, own_dashboard_ids):
    """Raise :class:`UndoConflict` if a built report has become someone's: changed, moved or resized
    since it was built, or placed on a dashboard other than the one the request put it on."""
    taken = []
    for report in Report.objects.filter(pk__in=report_ids or []):
        elsewhere = DashboardReport.objects.filter(report=report).exclude(dashboard_id__in=own_dashboard_ids)
        if not _still_as_built(report, fingerprints.get(str(report.pk))) or elsewhere.exists():
            taken.append(report.name)
    if taken:
        raise UndoConflict(
            f'{", ".join(taken)} has been changed, moved or put on another dashboard since it was built, so '
            'discarding it would throw that work away. Delete it by hand if that is what you want.'
        )


def restore(saved, query_ids=None):
    """Put a report back from its :func:`snapshot`, through the host.

    A host may put a report back by deleting and re-creating its queries, and every dashboard slot pinned
    to one goes with them -- so the slots pinned now, as they are now (including any added since the
    snapshot), are read first and put back after, on the query of the same name, with the ids they had:
    other requests' records of them still find them. ``query_ids``, when given, gets each re-created
    query's old id mapped to its new one, for the records that name queries by id."""
    report = Report.objects.filter(pk=saved['report_id']).first()
    if report is None:
        return False
    old_ids = {query.name: query.pk for query in report.reportquery_set.all()}
    before = set(old_ids.values())
    pinned = [
        {
            'id': slot.pk,
            'dashboard_id': slot.dashboard_id,
            'query_name': slot.report_query.name,
            'order': slot.order,
            'top': slot.top,
            'name_override': slot.name_override,
            'display_option': slot.display_option,
            'size': slot.size,
            'show_versions': slot.show_versions,
            'show_options': slot.show_options,
            'options': slot.options,
        }
        for slot in DashboardReport.objects.filter(report=report, report_query__isnull=False).select_related(
            'report_query'
        )
    ]
    get_host().restore(saved)
    queries = {query.name: query for query in report.reportquery_set.all()}
    if query_ids is not None:
        query_ids.update(
            {old_ids[name]: query.pk for name, query in queries.items() if old_ids.get(name, query.pk) != query.pk}
        )
    for slot in pinned:
        query = queries.get(slot['query_name'])
        # A slot whose query the host kept (the default host keeps every query's id) is still there.
        if query is None or (query.pk in before and DashboardReport.objects.filter(pk=slot['id']).exists()):
            continue
        values = {k: v for k, v in slot.items() if k not in ('query_name', 'order')}
        placed = DashboardReport(report=report, report_query=query, **values)
        placed.order = slot['order']
        # DashboardReport.save() only numbers a slot that has no order, so its place is kept.
        placed.save()
    return True
