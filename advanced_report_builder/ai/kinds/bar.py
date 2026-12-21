"""A bar chart: counts over time, one coloured series per item, stacked or side by side; clicking through lists
its columns."""

from advanced_report_builder.ai.common import PERIODS
from advanced_report_builder.ai.kinds.base import (
    COUNT,
    PERIOD_NAMES,
    SeriesKind,
    _save_queries,
    _series,
    stored_columns,
)
from advanced_report_builder.models import BarChartReport


class BarKind(SeriesKind):
    kind = 'bar'
    instance_type = 'barchartreport'
    label = 'a bar chart'
    plural = 'bar charts'
    description = 'counts over time, one coloured series each'
    colour_key = 'positive_bar_colour'
    columns_use = 'what clicking through lists.'
    items_use = 'one per series.'
    schema = {
        'date_field': {'type': ['string', 'null'], 'description': 'a date field the bars are counted by.'},
        'period': {'type': ['string', 'null'], 'enum': [*PERIODS, None], 'description': 'one bar per what.'},
        'stacked': {'type': 'boolean', 'description': 'the series stacked (the default) or side by side.'},
    }

    def resolve(self, report, resolved, catalogue, where, errors, catalogues=None):
        super().resolve(report, resolved, catalogue, where, errors, catalogues)
        date_field = report.get('date_field')
        if date_field not in catalogue.date_fields:
            errors.append(
                f'{where}: date_field "{date_field}" is not a date field of {catalogue.report_type.name}. '
                'Search for one.'
            )
        period = self.choice(report.get('period') or 'week', PERIODS, 'period', where, errors)
        resolved.update(date_field=date_field, period=period, stacked=report.get('stacked') is not False)

    def resolve_own_change(self, report, existing, resolved, catalogue, where, errors):
        super().resolve_own_change(report, existing, resolved, catalogue, where, errors)
        date_field = self.field(
            report.get('date_field'), catalogue.date_fields, 'date_field', 'a date field', catalogue, where, errors
        )
        period = self.choice(report.get('period'), PERIODS, 'period', where, errors)
        resolved.update(date_field=date_field, period=period, stacked=report.get('stacked'))

    def build(self, spec, name, note, number=0):
        columns = stored_columns(spec)
        report = BarChartReport(
            name=name,
            report_type=spec['catalogue'].report_type,
            notes=note,
            axis_scale=spec['period'],
            date_field=spec['date_field'],
            axis_value_type=COUNT,
            fields=_series(spec, self.colour_key),
            stacked=spec['stacked'],
            show_totals=True,
            show_blank_dates=True,
            show_breakdown=bool(columns),
            breakdown_fields=columns or None,
        )
        report.save()
        _save_queries(report, spec)
        return report

    def edit(self, spec, typed):
        super().edit(spec, typed)
        if spec['columns'] is not None:
            typed.breakdown_fields = stored_columns(spec) or None
            typed.show_breakdown = bool(spec['columns'])
        for field in ('date_field', 'stacked'):
            if spec[field] is not None:
                setattr(typed, field, spec[field])
        if spec['period'] is not None:
            typed.axis_scale = spec['period']

    def read(self, report, typed):
        return {
            **super().read(report, typed),
            'date_field': typed.date_field,
            'period': PERIOD_NAMES.get(typed.axis_scale),
            'stacked': typed.stacked,
            'columns': [{'column': f['field'], 'title': f.get('title', '')} for f in typed.breakdown_fields or []],
        }
