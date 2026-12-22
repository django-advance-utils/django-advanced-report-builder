"""What every chart -- bar, line, pie, funnel -- shares besides its series: what each series adds up (a count of the
rows, or the sum, average, maximum or minimum of a number field), its axis labels and its totals.

A series is a field of the chart's ``fields``: ``id`` for a count, else the number field it adds up, with the
chart's ``axis_value_type`` saying how. Each series can add up a field of its own -- invoiced and paid on one chart.
"""

from advanced_report_builder.ai.kinds.base import COUNT, SERIES_SCHEMA, SeriesKind
from advanced_report_builder.globals import PeriodType
from advanced_report_builder.models import Target
from advanced_report_builder.utils import split_attr

#: What a series adds up, as a plan names it: ANNOTATION_CHOICE_*.
VALUES = {'count': COUNT, 'sum': 1, 'average': 5, 'max': 2, 'min': 3}
VALUE_NAMES = {number: name for name, number in VALUES.items()}

#: The longest axis label the report builder keeps (x_label, y_label).
MAX_LABEL = 200

VALUE_SCHEMA = {
    'value': {
        'type': ['string', 'null'],
        'enum': [*VALUES, None],
        'description': 'what each series adds up (default count, of the rows): sum, average, max or min of field.',
    },
    'field': {
        'type': ['string', 'null'],
        'description': "sum, average, max or min: the number field added up -- one of the type's number_fields.",
    },
}

ITEM_VALUE_SCHEMA = {
    'field': {
        'type': ['string', 'null'],
        'description': "this series' own number field, where it adds up another than the chart's field.",
    }
}

LABELS_SCHEMA = {
    'x_label': {'type': ['string', 'null'], 'description': 'the label under the bottom axis.'},
    'y_label': {'type': ['string', 'null'], 'description': 'the label beside the side axis.'},
    'show_totals': {'type': ['boolean', 'null'], 'description': 'a total of the series over each point.'},
}


def _text(report, key, where, errors, limit=MAX_LABEL):
    """A short text setting (an axis label) as given: None when not given, '' to clear it."""
    value = report.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        errors.append(f'{where}: {key} must be text.')
        return None
    value = value.strip()
    if len(value) > limit:
        errors.append(f'{where}: {key} can be at most {limit} characters.')
    return value[:limit]


def _flag(report, key, where, errors):
    """A yes/no setting as given: None when not given."""
    value = report.get(key)
    if value is None:
        return None
    if not isinstance(value, bool):
        errors.append(f'{where}: {key} must be true or false.')
        return None
    return value


def chart_targets(given, where, errors):
    """The targets a chart draws as lines, by their slugs or names from list_targets. A chart adds up counts and
    money, so a percentage target is no line on it, and it draws a target month by month, so only a monthly one."""
    if given is None:
        return None
    if not isinstance(given, list):
        errors.append(f'{where}: targets must be a list of target slugs.')
        return None
    found = []
    for slug in given:
        slug = str(slug)
        target = Target.objects.filter(slug=slug).first() or Target.objects.filter(name__iexact=slug).first()
        if target is None:
            errors.append(f'{where}: there is no target "{slug}". Use list_targets.')
        elif target.target_type == Target.TargetType.PERCENTAGE:
            errors.append(f'{where}: target "{target.name}" is a percentage; a chart draws counts and money.')
        elif target.period_type != PeriodType.MONTHLY:
            errors.append(
                f'{where}: target "{target.name}" is {target.get_period_type_display().lower()}; a chart draws '
                'monthly targets only.'
            )
        elif target not in found:
            found.append(target)
    return found


class ChartKind(SeriesKind):
    """A chart whose series each add up their rows: a count, or a number field summed, averaged or its largest or
    smallest. ``schema`` and ``item_schema`` hold the value and field; a chart adds its own settings to them."""

    has_columns = False
    schema = VALUE_SCHEMA
    item_schema = {**ITEM_VALUE_SCHEMA, **SERIES_SCHEMA}

    # --- Checking -------------------------------------------------------------------------------------
    def resolve(self, report, resolved, catalogue, where, errors, catalogues=None):
        super().resolve(report, resolved, catalogue, where, errors, catalogues)
        value = self.choice(report.get('value'), VALUES, 'value', where, errors, default=COUNT)
        resolved['value'] = value
        resolved['value_field'] = self._chart_field(report, value, catalogue, where, errors)
        self._item_fields(report, resolved, value, resolved['value_field'], catalogue, where, errors)

    def resolve_own_change(self, report, existing, resolved, catalogue, where, errors):
        super().resolve_own_change(report, existing, resolved, catalogue, where, errors)
        typed = getattr(existing, existing.instance_type)
        value = self.choice(report.get('value'), VALUES, 'value', where, errors)
        final = value if value is not None else (typed.axis_value_type or COUNT)
        chart_field = self._chart_field(report, final, catalogue, where, errors)
        resolved['value'] = value
        resolved['value_field'] = chart_field
        if resolved['items'] is not None:
            # New series: each adds up the field given, its own or the chart's -- else the one the chart adds up
            # now, where every series adds up the same.
            stored = {series['field'] for series in typed.fields or []} - {'id'}
            default = chart_field or (stored.pop() if len(stored) == 1 else None)
            self._item_fields(report, resolved, final, default, catalogue, where, errors)
        elif final != COUNT and not chart_field and any(series.get('field') == 'id' for series in typed.fields or []):
            # The series it has, adding up another way: each needs a field to add up.
            errors.append(
                f"{where}: a {VALUE_NAMES[final]} needs field: one of the type's number_fields. Its series "
                'count rows now.'
            )

    def _chart_field(self, report, value, catalogue, where, errors):
        chart_field = self.field(
            report.get('field'), catalogue.number_fields, 'field', 'a number field', catalogue, where, errors,
            "Use one of its number_fields.",
        )  # fmt: skip
        if value == COUNT and report.get('field'):
            errors.append(f'{where}: field is for a sum, average, max or min; a count counts the rows.')
            return None
        return chart_field

    def _item_fields(self, report, resolved, value, default, catalogue, where, errors):
        """Each series' field: id for a count, else its own number field or ``default``."""
        given = [item if isinstance(item, dict) else {} for item in report.get('items') or []]
        for number, (item, entry) in enumerate(zip(resolved['items'], given, strict=False), start=1):
            here = f'{where} item {number}'
            own = self.field(
                entry.get('field'), catalogue.number_fields, 'field', 'a number field', catalogue, here, errors,
                "Use one of its number_fields.",
            )  # fmt: skip
            if value == COUNT:
                if entry.get('field'):
                    errors.append(f'{here}: field is for a sum, average, max or min; a count counts the rows.')
                item['field'] = 'id'
            elif own or default:
                item['field'] = own or default
            else:
                item['field'] = None
                errors.append(f"{here}: a {VALUE_NAMES[value]} needs field: one of the type's number_fields.")

    # --- Building and changing ------------------------------------------------------------------------
    def edit(self, spec, typed):
        super().edit(spec, typed)
        if spec['value'] is not None:
            typed.axis_value_type = spec['value']
        if spec['items'] is None and (spec['value'] is not None or spec['value_field']):
            # The series it has, adding up the new way: their labels, filters and colours stay as they are.
            fields = []
            for series in typed.fields or []:
                series = dict(series)
                if typed.axis_value_type == COUNT:
                    series['field'] = 'id'
                elif spec['value_field']:
                    series['field'] = spec['value_field']
                fields.append(series)
            typed.fields = fields

    # --- Reading back ---------------------------------------------------------------------------------
    def read(self, report, typed):
        read = super().read(report, typed)
        value = VALUE_NAMES.get(typed.axis_value_type, 'count')
        read['value'] = value
        if value != 'count':
            fields = [series.get('field') for series in typed.fields or []]
            for item, field in zip(read['items'], fields, strict=False):
                item['field'] = field
            if len(set(fields)) == 1:
                read['field'] = fields[0]
        return read

    def losses(self, report):
        """Series set up in the report editor in ways a plan cannot give."""
        typed = getattr(report, report.instance_type)
        losses = []
        for series in typed.fields or []:
            title = series.get('title', '')
            attributes = split_attr(series)
            if self.splits:
                continue  # A bar or line chart's plan gives its splits and their colours.
            if attributes.get('multiple_columns') == '1':
                split = attributes.get('multiple_column_field')
                losses.append(f'series "{title}" is split into one series per {split}')
            if attributes.get('positive_colour_field') or attributes.get('negative_colour_field'):
                losses.append(f'series "{title}" takes its colour from a field')
        return losses
