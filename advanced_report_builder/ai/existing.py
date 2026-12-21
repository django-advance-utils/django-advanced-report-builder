"""Reports and dashboards that already exist: finding them, reading them, and changing them safely.

The assistant can add reports to a dashboard someone already has, and change a table, bar chart or
doughnut in place. It reads a report in the plan's own shape, but its filters exactly as stored --
the rules a person built in the editor are never re-encoded, only kept or replaced.

A change to an existing report is a change for everyone who uses it, so each one is snapshotted
first (the host's :meth:`~.host.ReportAssistantHost.snapshot`) and can be undone; the dashboard slots
pinned to its queries are kept.
"""

import hashlib
import html
import json
import re

from django.db.models import Prefetch

from advanced_report_builder.ai.host import get_host
from advanced_report_builder.models import CalendarReport, CalendarReportDataSet, DashboardReport, Report
from advanced_report_builder.utils import decode_attribute, split_attr
from advanced_report_builder.variable_date import VariableDate

#: What can be changed in place. A tile report is one query per tile, each with its own dashboard
#: slot; changing its queries would drop those slots, so tiles are added rather than edited.
EDITABLE = {'tablereport': 'table', 'barchartreport': 'bar', 'piechartreport': 'pie'}
#: What each kind of report is called in a plan. Kanbans and calendars are built new, never changed in place.
KINDS = {**EDITABLE, 'singlevaluereport': 'tiles', 'kanbanreport': 'kanban', 'calendarreport': 'calendar'}
PERIOD_NAMES = {5: 'day', 4: 'week', 3: 'month', 2: 'quarter', 1: 'year'}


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
            f'"{report.name}" is tiles: only its name, colour and text_colour can be changed. For anything '
            'else, add a new tile report.'
        )
    if report.instance_type not in EDITABLE and report.instance_type != TILES:
        raise ExistingError(
            f'"{report.name}" is a {KINDS.get(report.instance_type, report.instance_type)}, which cannot be changed '
            "in place. Build a new report instead (replaces puts it in the old one's place on a dashboard)."
        )
    return report


def read(user, report_id):
    """A report as the plan describes one, with its filters exactly as stored."""
    board = visible_reports(user).filter(pk=report_id, instance_type__in=BOARDS).first()
    if board is not None:
        return _read_board(board)
    report = editable_report(user, report_id)
    typed = getattr(report, report.instance_type)
    described = {
        'report_id': report.pk,
        'kind': EDITABLE[report.instance_type],
        'name': report.name,
        'report_type': report.report_type.slug if report.report_type else None,
        'stored_queries': [
            {'name': query.name, 'query': query.query} for query in report.reportquery_set.order_by('order', 'pk')
        ],
        'dashboards': list(
            DashboardReport.objects.filter(report=report).values_list('dashboard__name', flat=True).distinct()
        ),
    }
    if report.instance_type == 'tablereport':
        described.update(
            columns=[read_column(field) for field in typed.table_fields or []],
            pivots=[p['field'] for p in typed.pivot_fields or []],
            order_by=typed.order_by_field,
            descending=not typed.order_by_ascending,
            page_length=typed.page_length,
        )
    else:
        described['items'] = [
            {'label': f.get('title', ''), 'stored_filter': _series_filter(f)} for f in typed.fields or []
        ]
    if report.instance_type == 'barchartreport':
        described.update(
            date_field=typed.date_field,
            period=PERIOD_NAMES.get(typed.axis_scale),
            stacked=typed.stacked,
            columns=[{'column': f['field'], 'title': f.get('title', '')} for f in typed.breakdown_fields or []],
        )
    return described


#: Kanbans and calendars: read, never changed in place -- a change is a new one built with replaces.
BOARDS = ('kanbanreport', 'calendarreport')
SPLIT_NAMES = {1: 'day', 2: 'day', 3: 'week', 4: 'week', 5: 'month', 6: 'month'}  # KanbanReportLane.MULTIPLE_TYPE_*
VIEW_NAMES = {1: 'month', 2: 'week', 3: 'list', 4: 'day', 5: 'year'}  # CALENDAR_VIEW_TYPE_*
#: One line of the card text the builder writes: "Title: {{ field }}".
CARD_LINE = re.compile(r'^(?P<title>.*?): \{\{ (?P<field>[\w]+) \}\}$')


def _card_columns(description, as_html=True):
    """The columns a lane's or a set's card text shows, read back from the text the builder writes for them: a
    kanban card's titles escaped (``as_html``), a calendar entry's as plain text. A description written by hand in
    the editor is not that shape, and is given as its text instead -- a rebuild could not keep it."""
    if description is None:
        return {'columns': []}
    lines = re.split(r'<br>|\n', description.description or '')
    matched = [CARD_LINE.match(line.strip()) for line in lines if line.strip()]
    if matched and all(matched):
        return {
            'columns': [
                {'column': m['field'], 'title': html.unescape(m['title']) if as_html else m['title']} for m in matched
            ]
        }
    return {'columns': [], 'card_text': description.description}


def rebuild_losses(report):
    """What building a kanban's or calendar's successor from ``read`` would lose: settings a plan cannot give,
    made in the report editor. [] when a successor can carry everything over."""
    losses = []
    if report.instance_type == 'kanbanreport':
        for lane in report.kanbanreport.kanbanreportlane_set.select_related('kanban_report_description'):
            if 'card_text' in _card_columns(lane.kanban_report_description):
                losses.append(f'lane "{lane.name}" has card text written in the report editor')
            if lane.heading_colour_field:
                losses.append(f'lane "{lane.name}" colours its headings')
            if not plan_expressible(lane.query_data):
                losses.append(f'lane "{lane.name}" has filters a plan cannot give (alternatives across fields)')
    elif report.instance_type == 'calendarreport':
        calendar = report.calendarreport
        if calendar.height != CalendarReport._meta.get_field('height').default:
            losses.append(f'it is {calendar.height} pixels tall')
        for entries in calendar.calendarreportdataset_set.select_related('calendar_report_description'):
            if 'card_text' in _card_columns(entries.calendar_report_description, as_html=False):
                losses.append(f'set "{entries.name}" has entry text written in the report editor')
            if entries.end_date_type != CalendarReportDataSet.END_DATE_TYPE_FIELD:
                losses.append(f'set "{entries.name}" ends its entries after a duration')
            if entries.display_type == CalendarReportDataSet.DISPLAY_TYPE_DESCRIPTION_ONLY:
                losses.append(f'set "{entries.name}" shows its description without a heading')
            if (
                entries.display_type == CalendarReportDataSet.DISPLAY_TYPE_HEADING_ONLY
                and entries.calendar_report_description_id
            ):
                # A successor would show the description this set keeps hidden.
                losses.append(f'set "{entries.name}" hides its description')
            if not plan_expressible(entries.query_data):
                losses.append(f'set "{entries.name}" has filters a plan cannot give (alternatives across fields)')
    return losses


def plan_expressible(query):
    """Whether a stored query can be given again as a plan's filters, which are all to be met: each rule a
    filter, or a group of one filter's alternatives ("any of" -- or, negated, "none of") on one operator, as
    plan.filter_rule makes from a list. Alternatives across fields, or deeper groups, cannot; nor can a rule
    comparing two fields, which the catalogue does not offer as a filter."""

    def a_filter(rule):
        return bool(rule.get('id')) and not rule['id'].endswith('__field_vs_field')

    if not query:
        return True
    if query.get('not') or query.get('condition', 'AND') != 'AND':
        return False
    for rule in query.get('rules') or []:
        if 'rules' not in rule:
            if not a_filter(rule):
                return False
            continue
        inner = rule['rules']
        if rule.get('not') or not inner or any('rules' in nested or not a_filter(nested) for nested in inner):
            return False
        if len({(nested['id'], nested.get('operator')) for nested in inner}) != 1:
            return False
        negative = inner[0].get('operator', '').startswith('not_')
        if rule.get('condition', 'AND') != ('AND' if negative else 'OR'):
            return False
    return True


def _range_name(range_type):
    return dict(VariableDate.RANGE_TYPE_CHOICES).get(range_type, range_type)


def _read_board(report):
    """A kanban or calendar in the plan's shape, to build its successor from with replaces. Each item's
    stored_filter is its whole query as saved; its rules give a filter's filter_id (as id), operator and value."""
    typed = getattr(report, report.instance_type)
    described = {
        'report_id': report.pk,
        'kind': KINDS[report.instance_type],
        'name': report.name,
        'report_type': report.report_type.slug if report.report_type else None,
        'changeable': 'no -- build a new one with replaces, giving every item again',
        'dashboards': list(
            DashboardReport.objects.filter(report=report).values_list('dashboard__name', flat=True).distinct()
        ),
    }
    items = []
    if report.instance_type == 'kanbanreport':
        lanes = typed.kanbanreportlane_set.select_related('report_type', 'kanban_report_description')
        for lane in lanes.order_by('order'):
            item = {
                'label': lane.name,
                'report_type': lane.report_type.slug if lane.report_type else None,
                'heading': lane.heading_field,
                **_card_columns(lane.kanban_report_description),
                'link': lane.link_field,
                'colour_field': lane.background_colour_field,
                'order_by': lane.order_by_field,
                'descending': not lane.order_by_ascending,
                'stored_filter': lane.query_data,
            }
            if lane.multiple_type in SPLIT_NAMES:
                item['split'] = {
                    'by': SPLIT_NAMES[lane.multiple_type],
                    'date_field': lane.multiple_type_date_field,
                    'end_date_field': lane.multiple_type_end_date_field,
                    'from': _range_name(lane.multiple_start_period),
                    'to': _range_name(lane.multiple_end_period),
                    'label': lane.multiple_type_label or '',
                }
            items.append(item)
    else:
        described['view'] = VIEW_NAMES.get(typed.view_type, 'month')
        sets = typed.calendarreportdataset_set.select_related('report_type', 'calendar_report_description')
        for entries in sets.order_by('order'):
            items.append(
                {
                    'label': entries.name,
                    'report_type': entries.report_type.slug if entries.report_type else None,
                    'heading': entries.heading_field,
                    **_card_columns(entries.calendar_report_description, as_html=False),
                    'link': entries.link_field,
                    'colour_field': entries.background_colour_field,
                    'date_field': entries.start_date_field,
                    # The builder gives a one-day entry its start again as its end.
                    'end_date_field': None
                    if entries.end_date_field == entries.start_date_field
                    else entries.end_date_field,
                    'stored_filter': entries.query_data,
                }
            )
    described['items'] = items
    if losses := rebuild_losses(report):
        # A successor would drop these, so it cannot be built: plan.py refuses replaces of this report.
        described['changeable'] = (
            f'no -- not even by replacing it: {"; ".join(losses)}. Change it in the report editor.'
        )
    return described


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
    if number('decimal_places'):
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


def _series_filter(field):
    """A chart series' own filter, read back out of its data_attr the report builder's own way."""
    encoded = split_attr(field).get('filter')
    if not encoded:
        return None
    try:
        return json.loads(decode_attribute(encoded))
    except ValueError:
        return None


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
