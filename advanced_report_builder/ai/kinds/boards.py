"""What a kanban and a calendar share: their items are lanes or sets of entries, each with its own report type,
filters, heading, lines, link and colour, and no query of their own. Each kind gives what differs: a
calendar's view and dates, a kanban lane's order and date split."""

from django.db import transaction
from django.db.models import Q

from advanced_report_builder.ai.common import (
    _COLUMN,
    MAX_LANES,
    MAX_SPLIT,
    _catalogue_for,
    _columns,
    _link,
    _text,
)
from advanced_report_builder.ai.kinds.base import ReportKind, card_template
from advanced_report_builder.ai.rules import _rules
from advanced_report_builder.models import DashboardReport

#: What every board's items take: each falls back to the report's own when it is on the report's own type.
BOARD_ITEM_SCHEMA = {
    'report_type': {
        'type': ['string', 'null'],
        'description': (
            "this lane or set's own report type, when it is not the report's -- e.g. payments beside contracts' end "
            "dates. It then takes none of the report's filters or settings: give its own heading, columns, dates and "
            'link, as ids of its type.'
        ),
    },
    'heading': {'type': ['string', 'null'], 'description': "the column it is titled with, else the report's."},
    'columns': {'type': 'array', 'items': _COLUMN, 'description': "its lines, else the report's; [] for none."},
    'link': {'type': ['string', 'null'], 'description': "the record it opens, else the report's."},
    'colour_field': {'type': ['string', 'null'], 'description': "what it is coloured by, else the report's."},
    'card_text': {
        'type': ['string', 'null'],
        'description': (
            'instead of columns: the text under each heading, written out, each {column} put in as its value -- '
            '"Due {end_date}, for {company__name}". New lines start new lines.'
        ),
    },
}
#: What every board takes on the report, for each of its items that does not give its own.
BOARD_SCHEMA = {
    'heading': {'type': ['string', 'null'], 'description': 'the column each card or entry is titled with.'},
    'link': {
        'type': ['string', 'null'],
        'description': 'a link_field from search_report_type -- the record a card or entry opens, e.g. its company.',
    },
    'colour_field': {
        'type': ['string', 'null'],
        'description': (
            "a colour_field from search_report_type each card or entry is coloured by (a company's colour). Records "
            "with no colour keep the board's own."
        ),
    },
    'card_text': {
        'type': ['string', 'null'],
        'description': (
            'instead of columns: the text under each heading, written out, each {column} put in as its value -- '
            '"Due {end_date}, for {company__name}". New lines start new lines.'
        ),
    },
}


class BoardKind(ReportKind):
    """A report whose items are boards of their own -- a kanban's lanes, a calendar's sets of entries -- each with its
    own report type, filters, heading, lines, link and colour, and no query of the report's. Built new, never
    changed in place: a change is a new one built with replaces."""

    board = True
    editable = False
    has_versions = False
    has_options = False
    links = True
    #: Each item's settings it can give for itself, else take from the report's.
    lane_settings = ('heading', 'columns', 'link', 'colour_field', 'card_text')
    #: Whether its cards show their text as HTML (a kanban's) or as plain text (a calendar's).
    html_cards = True
    #: An item: "lane", "set". The most rows one can hold, and what they are called: neither pages.
    item_noun = 'item'
    max_rows = 500
    row_noun = 'rows'
    #: A new one needs items: else the report itself is its one item.
    needs_items = False
    columns_use = 'the lines under each card or entry heading.'
    schema = BOARD_SCHEMA
    item_schema = BOARD_ITEM_SCHEMA

    def resolve(self, report, resolved, catalogue, where, errors, catalogues=None):
        resolve_board(report, self, resolved, catalogue, where, errors, catalogues)

    def resolve_own(self, report, resolved, where, errors):
        """Its own settings beyond its items. Nothing by default."""

    def resolve_lane(self, lane, item, settings, own, here, at, errors):
        """An item's own settings beyond those every board's items have, into ``lane``. Nothing by default."""

    def describe(self, report):
        return read_board(report, self)


def resolve_board(report, kind, resolved, catalogue, where, errors, catalogues=None):
    """A kanban's lanes or a calendar's sets of entries, each with everything it draws: its report type, its
    whole query, its heading, lines, link and colour, and the kind's own (a lane's order and split, a set's dates)."""
    catalogues = {} if catalogues is None else catalogues
    catalogues.setdefault(catalogue.report_type.slug, catalogue)
    items = report.get('items') or []
    if not items:
        if kind.needs_items:
            errors.append(f'{where}: {kind.label} needs at least one entry in items, one per {kind.item_noun}.')
        # Else one given none is one: the report itself.
        items = [{'label': resolved['name']}]
    if len(items) > MAX_LANES:
        errors.append(f'{where}: at most {MAX_LANES} items.')
    kind.resolve_own(report, resolved, where, errors)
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
            for key in kind.lane_settings
            if item.get(key) not in (None, '', []) or (key == 'columns' and item.get(key) == [])
        }
        inherited = {key: report[key] for key in kind.lane_settings if report.get(key) not in (None, '', [])}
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
        if settings.get('card_text'):
            if 'columns' in given and given['columns']:
                errors.append(f'{here}: give columns or card_text, not both.')
            lane['card_text'] = card_template(
                settings['card_text'], own, at.get('card_text', here), errors, as_html=kind.html_cards
            )
            lane['columns'] = []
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
        kind.resolve_lane(lane, item, settings, own, here, at, errors)
        _check_lane_size(kind, lane, here, errors)
        lanes.append(lane)
    resolved['items'] = lanes


def _check_lane_size(kind, lane, where, errors):
    """Refuse a lane, or a set of entries, too full to draw: neither pages, so all of it is drawn at once."""
    limit, noun = kind.max_rows, kind.row_noun
    catalogue = lane['catalogue']
    query = {'condition': 'AND', 'valid': True, 'rules': lane['rules']}
    split = lane.get('split')
    if split and len(split['windows']) > MAX_SPLIT:
        # Already refused as too wide: counting every one of its lanes would be work for nothing.
        return
    try:
        # In a savepoint: a query the database refuses would otherwise leave the caller's transaction aborted.
        with transaction.atomic():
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


def read_board(report, kind):
    """A kanban or calendar in the plan's shape, to build its successor from with replaces. Each item's
    stored_filter is its whole query as saved; its rules give a filter's filter_id (as id), operator and value."""
    typed = getattr(report, report.instance_type)
    described = {
        'report_id': report.pk,
        'kind': kind.kind,
        'name': report.name,
        'report_type': report.report_type.slug if report.report_type else None,
        'changeable': 'no -- build a new one with replaces, giving every item again',
        'dashboards': list(
            DashboardReport.objects.filter(report=report).values_list('dashboard__name', flat=True).distinct()
        ),
    }
    described.update(kind.read(report, typed))
    if losses := kind.losses(report):
        # A successor would drop these, so it cannot be built: plan.py refuses replaces of this report.
        described['changeable'] = (
            f'no -- not even by replacing it: {"; ".join(losses)}. Change it in the report editor.'
        )
    return described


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
