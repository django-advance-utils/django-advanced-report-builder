"""Reports and dashboards that already exist: finding them, reading them, and changing them safely.

The assistant can add reports to a dashboard someone already has, and change any report it can build
in place. It reads a report in the plan's own shape, but its filters exactly as stored --
the rules a person built in the editor are never re-encoded, only kept or replaced.

A change to an existing report is a change for everyone who uses it, so each one is snapshotted
first (the host's :meth:`~.host.ReportAssistantHost.snapshot`) and can be undone; the dashboard slots
pinned to its queries are kept.
"""

import hashlib
import json

from django.db.models import Count, Prefetch

from advanced_report_builder.ai import dashboards as dashboard_settings
from advanced_report_builder.ai import kinds
from advanced_report_builder.ai.catalogue import COMPARISON, CatalogueError, ReportTypeCatalogue
from advanced_report_builder.ai.host import get_host
from advanced_report_builder.models import DashboardReport, Report, ReportQuery


def _kind_name(instance_type):
    """What a stored report is called in a plan: its kind's name, else the report builder's own."""
    kind = kinds.for_instance_type(instance_type)
    return kind.kind if kind is not None else instance_type


def _editable(instance_type):
    """What ``find`` tells the model can be changed of a report of this type in place."""
    kind = kinds.for_instance_type(instance_type)
    if kind is None or not kind.editable:
        return False
    return kind.editable_summary or True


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
                'kind': _kind_name(report.instance_type),
                'report_type': report.report_type.slug if report.report_type else None,
                'editable': _editable(report.instance_type),
            }
            for report in reports.order_by('name')[:limit]
        ],
        'dashboards': [
            {
                'dashboard_id': dashboard.pk,
                'name': dashboard.name,
                **dashboard_settings.describe_dashboard(dashboard),
                'reports': layout(dashboard),
            }
            for dashboard in dashboards.order_by('name')[:limit]
        ],
    }


WIDTH_NAMES = {1: 'full', 2: 'half', 3: 'third', 4: 'quarter', 6: 'sixth'}  # DisplayOption -> plan width


def layout(dashboard):
    """A dashboard's reports in the order it shows them -- top ones first, then left to right, row
    by row -- with each one's share of a row, and its card's settings where they are not every card's. A tile
    report has one entry per tile."""
    slots = sorted(dashboard.dashboardreport_set.all(), key=lambda slot: (not slot.top, slot.order, slot.pk))
    versioned = set(
        ReportQuery.objects.filter(report_id__in={slot.report_id for slot in slots})
        .values('report_id')
        .annotate(n=Count('pk'))
        .filter(n__gt=1)
        .values_list('report_id', flat=True)
    )
    entries = []
    for slot in slots:
        entry = {
            'report_id': slot.report_id,
            'name': slot.name_override or slot.report.name,
            'kind': _kind_name(slot.report.instance_type),
            'width': WIDTH_NAMES.get(slot.display_option or dashboard.display_option, 'full'),
            'top': slot.top,
        }
        if card := dashboard_settings.describe_card(slot, versioned=slot.report_id in versioned):
            entry['card'] = card
        entries.append(entry)
    return entries


def editable_report(user, report_id):
    """A report ``user`` can see and the plan may change in place: one whose kind is ``editable``."""
    report = visible_reports(user).filter(pk=report_id).first()
    if report is None:
        raise ExistingError(f'There is no report {report_id} you can see. Use find_existing.')
    kind = kinds.for_instance_type(report.instance_type)
    if kind is None or not kind.editable:
        raise ExistingError(
            f'"{report.name}" is a {_kind_name(report.instance_type)}, which cannot be changed in place. Build a new '
            "report instead (replaces puts it in the old one's place on a dashboard)."
        )
    return report


def read(user, report_id):
    """A report as the plan describes one, with its filters as stored, as its kind describes it. A filter on an amount
    held in pence has a ``unit`` saying so, as ``search`` gives it: 5000 is otherwise read as five thousand pounds."""
    report = visible_reports(user).filter(pk=report_id).first()
    kind = kinds.for_instance_type(report.instance_type) if report is not None else None
    if kind is None:
        raise ExistingError(f'There is no report {report_id} you can read. Use find_existing.')
    return _with_units(kind.describe(report), None, {})


def _with_units(value, catalogue, catalogues):
    """A copy of ``value`` with a ``unit`` on each filter in it whose values are pence. ``catalogue`` is the report
    type its filters are on: that of the nearest thing around it which gives one (a cell, a lane, the report)."""
    if isinstance(value, list):
        return [_with_units(item, catalogue, catalogues) for item in value]
    if not isinstance(value, dict):
        return value
    if 'report_type' in value:
        catalogue = _catalogue(value['report_type'], catalogues)
    inner = {'stored_filter': _filtered_list(value['column'], catalogue)} if 'column' in value else {}
    copy = {key: _with_units(item, inner.get(key, catalogue), catalogues) for key, item in value.items()}
    if catalogue is not None and 'operator' in value and value.get('value') not in (None, ''):
        filter_id = str(value.get('id') or '')
        if filter_id and not filter_id.endswith(COMPARISON) and catalogue.in_pence(filter_id):
            copy['unit'] = _pence(value['value'])
    return copy


def _pence(value):
    """What a filter's value in pence is, as reports show it."""
    try:
        return f'pence (or cents): {value} is {float(value) / 100:,.2f}'
    except (TypeError, ValueError):
        return 'pence (or cents)'


def _catalogue(slug, catalogues):
    if slug not in catalogues:
        try:
            catalogues[slug] = ReportTypeCatalogue(slug)
        except CatalogueError:
            catalogues[slug] = None  # None, or one the assistant is not offered.
    return catalogues[slug]


def _filtered_list(column, catalogue):
    """What a table column's own filter is on: the records it lists, when it lists many, or the report's."""
    if catalogue is not None and (catalogue.column_kind(column) or '').startswith('many_'):
        return catalogue.list_catalogue(column)
    return catalogue


def rebuild_losses(report):
    """What building a report's successor from ``read`` would lose: settings made in the report editor that a plan
    cannot give. [] when a successor can carry everything over."""
    kind = kinds.for_instance_type(report.instance_type)
    return kind.losses(report) if kind is not None else []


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
    'show_versions', 'show_options', 'options', 'grid_x', 'grid_y', 'grid_w', 'grid_h', 'link_text', 'link_url',
)  # fmt: skip


#: A slot's place on a grid dashboard and its card link: put back with it like the rest.
SLOT_EXTRAS = ('grid_x', 'grid_y', 'grid_w', 'grid_h', 'link_text', 'link_url')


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
        # Not one it had before (by id, when the build recorded them: a renamed one is still one it had), nor a
        # place the request itself gave a tile it added.
        kept = get_host().snapshot_query_names(saved)
        if (
            DashboardReport.objects.filter(report=report, report_query__isnull=False)
            .exclude(report_query__name__in=kept)
            .exclude(report_query_id__in=saved.get('query_ids') or [])
            .exclude(pk__in=saved.get('placed_slot_ids') or [])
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
            **{field: getattr(slot, field) for field in SLOT_EXTRAS},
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
