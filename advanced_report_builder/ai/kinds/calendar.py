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
DISPLAYS = {
    'both': CalendarReportDataSet.DISPLAY_TYPE_NAME_AND_DESCRIPTION,
    'lines': CalendarReportDataSet.DISPLAY_TYPE_DESCRIPTION_ONLY,
    'heading': CalendarReportDataSet.DISPLAY_TYPE_HEADING_ONLY,
}
DISPLAY_NAMES = {number: name for name, number in DISPLAYS.items()}
#: Each entry lasts an hour where its duration is missing: the calendar's own default, in seconds.
MAX_DURATION_MINUTES = 60 * 24 * 366


# --- Checking a plan --------------------------------------------------------------------------------
# --- Building ---------------------------------------------------------------------------------------
# --- Reading back -----------------------------------------------------------------------------------


DATES = {
    'date_field': {'type': ['string', 'null'], 'description': 'where each entry starts, a date field.'},
    'end_date_field': {
        'type': ['string', 'null'],
        'description': 'where each entry ends, a date field. Leave out for one-day entries.',
    },
    'duration_minutes': {
        'type': ['integer', 'null'],
        'description': 'instead of end_date_field: each entry lasts this many minutes from its start.',
    },
    'duration_field': {
        'type': ['string', 'null'],
        'description': 'instead of end_date_field: a number_field holding how many seconds each entry lasts.',
    },
    'display': {
        'type': ['string', 'null'],
        'enum': [*DISPLAYS, None],
        'description': 'what each entry shows: its heading and lines (both), the lines only, or the heading only.',
    },
}
#: The tallest and shortest a calendar can be, in pixels.
HEIGHTS = (200, 3000)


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
    lane_settings = (
        *BoardKind.lane_settings, 'date_field', 'end_date_field', 'duration_minutes', 'duration_field', 'display'
    )  # fmt: skip
    html_cards = False
    schema = {
        **BoardKind.schema,
        **DATES,
        'view': {
            'type': ['string', 'null'],
            'enum': [*VIEWS, None],
            'description': 'what it opens on (default month).',
        },
        'height': {
            'type': ['integer', 'null'],
            'description': f'how tall it is, in pixels ({HEIGHTS[0]} to {HEIGHTS[1]}).',
        },
    }
    item_schema = {**BoardKind.item_schema, **DATES}

    def resolve_own(self, report, resolved, where, errors):
        """What it opens on."""
        view = report.get('view') or 'month'
        if view not in VIEWS:
            errors.append(f'{where}: view must be one of {", ".join(VIEWS)}.')
        resolved['view'] = VIEWS.get(view, VIEWS['month'])
        height = report.get('height')
        if height is not None and (not isinstance(height, int) or not HEIGHTS[0] <= height <= HEIGHTS[1]):
            errors.append(f'{where}: height must be a number of pixels from {HEIGHTS[0]} to {HEIGHTS[1]}.')
            height = None
        resolved['height'] = height

    def resolve_lane(self, lane, item, settings, own, here, at, errors):
        """A set's dates: where each entry starts, and ends."""
        for key in ('date_field', 'end_date_field'):
            value = settings.get(key)
            if value or key == 'date_field':
                _check_single_date(value, key, own, at.get(key, here), errors)
            lane[key] = value
        minutes, field, display = (settings.get(key) for key in ('duration_minutes', 'duration_field', 'display'))
        if sum(bool(value) for value in (settings.get('end_date_field'), minutes, field)) > 1:
            errors.append(f'{here}: an entry ends by end_date_field, duration_minutes or duration_field: give one.')
        if minutes is not None and (not isinstance(minutes, int) or not 1 <= minutes <= MAX_DURATION_MINUTES):
            errors.append(f'{at.get("duration_minutes", here)}: duration_minutes must be a whole number of minutes.')
            minutes = None
        if field and field not in own.number_fields:
            errors.append(
                f'{at.get("duration_field", here)}: duration_field "{field}" is not a number field of '
                f'{own.report_type.name}.'
            )
            field = None
        if display is not None and display not in DISPLAYS:
            errors.append(f'{at.get("display", here)}: display must be one of {", ".join(DISPLAYS)}.')
            display = None
        if display == 'lines' and not (lane['columns'] or lane.get('card_text')):
            errors.append(f'{at.get("display", here)}: display lines needs columns or card_text to show.')
        lane.update(duration_minutes=minutes, duration_field=field, display=display)

    def build(self, spec, name, note, number=0):
        """One set of entries per item, each from its start date to its end date (the start again when it has none)."""
        report = CalendarReport.objects.create(
            name=name,
            report_type=spec['catalogue'].report_type,
            notes=note,
            view_type=spec['view'],
            **({'height': spec['height']} if spec.get('height') else {}),
        )
        # An entry's description is set as text (innerText): newlines, and titles not escaped.
        description = _descriptions(CalendarReportDescription, {'calendar_report': report}, 'Entry', as_html=False)
        for lane in spec['items']:
            lines = description(lane)
            display = DISPLAYS[lane['display']] if lane.get('display') else None
            if lines is None:
                # Nothing to show under the heading. Lines kept hidden (display heading) are kept, as the editor does.
                display = DISPLAYS['heading']
            if lane.get('duration_minutes'):
                end = {'end_date_type': CalendarReportDataSet.END_DATE_TYPE_DURATION_FIXED,
                       'end_duration': lane['duration_minutes'] * 60}  # fmt: skip
            elif lane.get('duration_field'):
                end = {'end_date_type': CalendarReportDataSet.END_DATE_TYPE_DURATION_FIELD,
                       'end_duration_field': lane['duration_field']}  # fmt: skip
            else:
                end = {'end_date_type': CalendarReportDataSet.END_DATE_TYPE_FIELD,
                       'end_date_field': lane['end_date_field'] or lane['date_field']}  # fmt: skip
            CalendarReportDataSet.objects.create(
                calendar_report=report,
                name=lane['label'],
                report_type=lane['catalogue'].report_type,
                heading_field=lane['heading'],
                display_type=display or DISPLAYS['both'],
                calendar_report_description=lines,
                start_date_field=lane['date_field'],
                **end,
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
                    if entries.end_date_type != CalendarReportDataSet.END_DATE_TYPE_FIELD
                    or entries.end_date_field == entries.start_date_field
                    else entries.end_date_field,
                    'display': DISPLAY_NAMES.get(entries.display_type, 'both'),
                    'stored_filter': entries.query_data,
                }
            )
            if entries.end_date_type == CalendarReportDataSet.END_DATE_TYPE_DURATION_FIXED:
                items[-1]['duration_minutes'] = max(1, (entries.end_duration or 3600) // 60)
            elif entries.end_date_type == CalendarReportDataSet.END_DATE_TYPE_DURATION_FIELD:
                items[-1]['duration_field'] = entries.end_duration_field
        return {'view': VIEW_NAMES.get(typed.view_type, 'month'), 'height': typed.height, 'items': items}

    def losses(self, report):
        """What building its successor from ``read`` would lose: settings made in the report editor."""
        losses = []
        calendar = report.calendarreport
        if not HEIGHTS[0] <= calendar.height <= HEIGHTS[1]:
            losses.append(f'it is {calendar.height} pixels tall')
        for entries in calendar.calendarreportdataset_set.select_related('calendar_report_description'):
            if 'card_template' in _card_columns(entries.calendar_report_description, as_html=False):
                losses.append(f'set "{entries.name}" has entry text with template tags written in the report editor')
            if not plan_expressible(entries.query_data):
                losses.append(f'set "{entries.name}" has filters a plan cannot give (alternatives across fields)')
        return losses
