"""A calendar: records on a calendar by their dates, in one or more sets of entries, each on its own filters. Built
new, never changed in place: a change is a new one built with replaces."""

from advanced_report_builder.ai.common import MAX_ENTRIES, _check_single_date
from advanced_report_builder.ai.kinds.base import _card_columns, _descriptions, _lane_query
from advanced_report_builder.ai.kinds.boards import BoardKind, plan_expressible
from advanced_report_builder.models import (
    CalendarReport,
    CalendarReportDataSet,
    CalendarReportDescription,
    Report,
)

VIEWS = {'month': 1, 'week': 2, 'list': 3, 'day': 4, 'year': 5}  # CALENDAR_VIEW_TYPE_*
VIEW_NAMES = {number: name for name, number in VIEWS.items()}


# --- Checking a plan --------------------------------------------------------------------------------
# --- Building ---------------------------------------------------------------------------------------
# --- Reading back -----------------------------------------------------------------------------------


DATES = {
    'date_field': {'type': ['string', 'null'], 'description': 'where each entry starts, a date field.'},
    'end_date_field': {
        'type': ['string', 'null'],
        'description': 'where each entry ends, a date field. Leave out for one-day entries.',
    },
}


class CalendarKind(BoardKind):
    """Records on a calendar by their dates, in one or more sets of entries, each on its own filters."""

    kind = 'calendar'
    instance_type = 'calendarreport'
    label = 'a calendar'
    plural = 'calendars'
    description = 'records on a calendar by their dates'
    item_noun = 'set of entries'
    max_rows = MAX_ENTRIES
    row_noun = 'entries'
    items_use = 'optional sets of entries (each its own filters); none means one set, the report itself.'
    lane_settings = (*BoardKind.lane_settings, 'date_field', 'end_date_field')
    schema = {
        **BoardKind.schema,
        **DATES,
        'view': {
            'type': ['string', 'null'],
            'enum': [*VIEWS, None],
            'description': 'what it opens on (default month).',
        },
    }
    item_schema = {**BoardKind.item_schema, **DATES}

    def resolve_own(self, report, resolved, where, errors):
        """What it opens on."""
        view = report.get('view') or 'month'
        if view not in VIEWS:
            errors.append(f'{where}: view must be one of {", ".join(VIEWS)}.')
        resolved['view'] = VIEWS.get(view, VIEWS['month'])

    def resolve_lane(self, lane, item, settings, own, here, at, errors):
        """A set's dates: where each entry starts, and ends."""
        for key in ('date_field', 'end_date_field'):
            value = settings.get(key)
            if value or key == 'date_field':
                _check_single_date(value, key, own, at.get(key, here), errors)
            lane[key] = value

    def build(self, spec, name, note, number=0):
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

    def read(self, report, typed):
        items = []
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
        return {'view': VIEW_NAMES.get(typed.view_type, 'month'), 'items': items}

    def losses(self, report):
        """What building its successor from ``read`` would lose: settings made in the report editor."""
        losses = []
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
