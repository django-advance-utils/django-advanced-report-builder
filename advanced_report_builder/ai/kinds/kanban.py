"""A kanban: a board of cards, one lane per item, each lane on its own filters -- or one lane per day, week or month
of a date range, side by side. Built new, never changed in place: a change is a new one built with replaces."""

from advanced_report_builder.ai.catalogue import financial_month
from advanced_report_builder.ai.common import MAX_CARDS, MAX_LABEL, MAX_SPLIT, _check_single_date, range_type
from advanced_report_builder.ai.kinds.base import _card_columns, _descriptions, _lane_query, _range_name
from advanced_report_builder.ai.kinds.boards import BoardKind, plan_expressible
from advanced_report_builder.models import KanbanReport, KanbanReportDescription, KanbanReportLane, Report
from advanced_report_builder.views.kanban import KanbanView

SPLIT_NAMES = {1: 'day', 2: 'day', 3: 'week', 4: 'week', 5: 'month', 6: 'month'}  # KanbanReportLane.MULTIPLE_TYPE_*


# --- Checking a plan --------------------------------------------------------------------------------
SPLITS = {'day': 1, 'week': 3, 'month': 5}  # KanbanReportLane.MULTIPLE_TYPE_*; one more is "within two dates"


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
    start = range_type(split.get('from', ''), where, 'split from', errors)
    end = range_type(split.get('to', ''), where, 'split to', errors)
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


# --- Building ---------------------------------------------------------------------------------------
# --- Reading back -----------------------------------------------------------------------------------


ORDER = {
    'order_by': {'type': ['string', 'null'], 'description': 'a column each lane is sorted by.'},
    'descending': {'type': 'boolean', 'description': 'order_by highest first.'},
    'heading_colour_field': {
        'type': ['string', 'null'],
        'description': "a colour_field each card's heading is coloured by (its background by colour_field).",
    },
}
SPLIT = {
    'type': ['object', 'null'],
    'description': (
        'draw this lane as one lane per day, week or month over a date range, side by side -- "deliveries by week '
        'for the next 6 weeks". by: day/week/month. date_field: the date each card falls on; end_date_field too for '
        'cards that span two dates (in a lane while it overlaps). from / to: date ranges by name -- the lanes start '
        'where "from" starts and end where "to" ends, e.g. from "This week" to "6 weeks time". label: put before '
        'each lane\'s date, e.g. "Week".'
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
}


class KanbanKind(BoardKind):
    """A board of cards, one lane per item, each lane on its own filters -- or one lane per day, week or month of a
    date range, side by side."""

    kind = 'kanban'
    instance_type = 'kanbanreport'
    label = 'a kanban'
    plural = 'kanbans'
    description = 'a board of cards, one lane per item'
    item_noun = 'lane'
    max_rows = MAX_CARDS
    row_noun = 'cards'
    needs_items = True
    items_use = 'one per lane, left to right.'
    lane_settings = (*BoardKind.lane_settings, 'order_by', 'descending', 'heading_colour_field')
    schema = {**BoardKind.schema, **ORDER}
    item_schema = {**BoardKind.item_schema, **ORDER, 'split': SPLIT}

    def resolve_lane(self, lane, item, settings, own, here, at, errors):
        """A lane's order, and its date split."""
        order_by = settings.get('order_by')
        if order_by and order_by not in own.order_fields:
            errors.append(
                f'{at["order_by"]}: a lane cannot be sorted by "{order_by}". Choose a plain column, such as a date.'
            )
            order_by = None
        heading_colour = settings.get('heading_colour_field')
        if heading_colour and heading_colour not in own.colour_fields:
            errors.append(
                f'{at["heading_colour_field"]}: heading_colour_field "{heading_colour}" is not a colour field of '
                f'{own.report_type.name}. Search for one.'
            )
            heading_colour = None
        lane.update(
            heading_colour_field=heading_colour,
            order_by=order_by,
            descending=bool(settings.get('descending')),
            split=_split(item.get('split'), own, here, errors),
        )

    def build(self, spec, name, note, number=0):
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
                heading_colour_field=lane['heading_colour_field'],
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

    def read(self, report, typed):
        items = []
        lanes = typed.kanbanreportlane_set.select_related('report_type', 'kanban_report_description')
        for lane in lanes.order_by('order'):
            item = {
                'label': lane.name,
                'report_type': lane.report_type.slug if lane.report_type else None,
                'heading': lane.heading_field,
                **_card_columns(lane.kanban_report_description),
                'link': lane.link_field,
                'colour_field': lane.background_colour_field,
                'heading_colour_field': lane.heading_colour_field,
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
        return {'items': items}

    def losses(self, report):
        """What building its successor from ``read`` would lose: settings made in the report editor."""
        losses = []
        for lane in report.kanbanreport.kanbanreportlane_set.select_related('kanban_report_description'):
            if 'card_template' in _card_columns(lane.kanban_report_description):
                losses.append(f'lane "{lane.name}" has card text with template tags written in the report editor')
            if not plan_expressible(lane.query_data):
                losses.append(f'lane "{lane.name}" has filters a plan cannot give (alternatives across fields)')
        return losses
