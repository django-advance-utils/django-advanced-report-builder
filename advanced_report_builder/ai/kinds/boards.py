"""What a kanban and a calendar share: their items are lanes or sets of entries, each with its own report type,
filters, heading, lines, link and colour, and no query of their own. Each kind's module gives what differs: a
calendar's view and dates, a kanban lane's order and date split."""

from django.db.models import Q

from advanced_report_builder.ai.common import (
    MAX_CARDS,
    MAX_ENTRIES,
    MAX_LANES,
    MAX_SPLIT,
    _catalogue_for,
    _columns,
    _link,
    _text,
)
from advanced_report_builder.ai.rules import _rules
from advanced_report_builder.models import DashboardReport


def resolve_board(report, module, resolved, catalogue, where, errors, catalogues=None):
    """A kanban's lanes or a calendar's sets of entries, each with everything it draws: its report type, its
    whole query, its heading, lines, link and colour, a kanban lane's order and date split, a set's dates."""
    kind = module.KIND
    catalogues = {} if catalogues is None else catalogues
    catalogues.setdefault(catalogue.report_type.slug, catalogue)
    items = report.get('items') or []
    if not items:
        if kind == 'kanban':
            errors.append(f'{where}: a kanban needs at least one entry in items, one per lane.')
        # A calendar given no sets is one: the report itself.
        items = [{'label': resolved['name']}]
    if len(items) > MAX_LANES:
        errors.append(f'{where}: at most {MAX_LANES} items.')
    # The other kind's settings would be accepted and quietly not built -- and the summary would describe them.
    for key in module.OTHER_SETTINGS:
        if report.get(key) not in (None, '', [], False):
            errors.append(f'{where}: {key} is not for a {kind}.')
        for number, item in enumerate(items[:MAX_LANES], start=1):
            if isinstance(item, dict) and item.get(key) not in (None, '', [], False):
                errors.append(f'{where} item {number}: {key} is not for a {kind}.')
    module.resolve_own(report, resolved, where, errors)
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
            for key in module.LANE_SETTINGS
            if item.get(key) not in (None, '', []) or (key == 'columns' and item.get(key) == [])
        }
        inherited = {key: report[key] for key in module.LANE_SETTINGS if report.get(key) not in (None, '', [])}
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
        module.resolve_lane(lane, item, settings, own, here, at, errors)
        _check_lane_size(kind, lane, here, errors)
        lanes.append(lane)
    resolved['items'] = lanes


def _check_lane_size(kind, lane, where, errors):
    """Refuse a lane, or a set of entries, too full to draw: neither pages, so all of it is drawn at once."""
    limit, noun = (MAX_CARDS, 'cards') if kind == 'kanban' else (MAX_ENTRIES, 'entries')
    catalogue = lane['catalogue']
    query = {'condition': 'AND', 'valid': True, 'rules': lane['rules']}
    split = lane.get('split')
    if split and len(split['windows']) > MAX_SPLIT:
        # Already refused as too wide: counting every one of its lanes would be work for nothing.
        return
    try:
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


def read_board(report, module):
    """A kanban or calendar in the plan's shape, to build its successor from with replaces. Each item's
    stored_filter is its whole query as saved; its rules give a filter's filter_id (as id), operator and value."""
    typed = getattr(report, report.instance_type)
    described = {
        'report_id': report.pk,
        'kind': module.KIND,
        'name': report.name,
        'report_type': report.report_type.slug if report.report_type else None,
        'changeable': 'no -- build a new one with replaces, giving every item again',
        'dashboards': list(
            DashboardReport.objects.filter(report=report).values_list('dashboard__name', flat=True).distinct()
        ),
    }
    described.update(module.read(report, typed))
    if losses := module.losses(report):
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
