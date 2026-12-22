"""A line chart: a line per series over time -- each counting its rows, or adding up a number field, per day, week,
month... of a date field -- with the targets it is measured against drawn as lines of their own."""

from advanced_report_builder.ai.common import PERIODS
from advanced_report_builder.ai.kinds.base import PERIOD_NAMES, SPLIT_SCHEMA, _save_queries
from advanced_report_builder.ai.kinds.chart import LABELS_SCHEMA, VALUE_SCHEMA, ChartKind, _flag, _text, chart_targets
from advanced_report_builder.models import LineChartReport


class LineKind(ChartKind):
    kind = 'line'
    instance_type = 'linechartreport'
    label = 'a line chart'
    plural = 'line charts'
    description = 'a line per series over time, counted or added up, with targets drawn as lines'
    colour_key = 'line_colour'
    splits = True
    item_schema = {**ChartKind.item_schema, **SPLIT_SCHEMA}
    items_use = 'one per line.'
    schema = {
        **VALUE_SCHEMA,
        'date_field': {'type': ['string', 'null'], 'description': 'the date each point is counted by.'},
        'period': {'type': ['string', 'null'], 'enum': [*PERIODS, None], 'description': 'a point per what.'},
        **LABELS_SCHEMA,
        'targets': {
            'type': ['array', 'null'],
            'items': {'type': 'string'},
            'description': (
                'monthly targets drawn as lines, by their slugs from list_targets ([] for none). Needs period month.'
            ),
        },
    }

    def resolve(self, report, resolved, catalogue, where, errors, catalogues=None):
        super().resolve(report, resolved, catalogue, where, errors, catalogues)
        date_field = report.get('date_field')
        if date_field not in catalogue.date_fields:
            errors.append(
                f'{where}: date_field "{date_field}" is not a date field of {catalogue.report_type.name}. '
                'Search for one.'
            )
        resolved.update(
            date_field=date_field, period=self.choice(report.get('period') or 'month', PERIODS, 'period', where, errors)
        )
        self._settings(report, resolved, where, errors)
        self._monthly(resolved['targets'], resolved['period'], where, errors)

    def resolve_own_change(self, report, existing, resolved, catalogue, where, errors):
        super().resolve_own_change(report, existing, resolved, catalogue, where, errors)
        resolved.update(
            date_field=self.field(
                report.get('date_field'), catalogue.date_fields, 'date_field', 'a date field', catalogue, where, errors
            ),
            period=self.choice(report.get('period'), PERIODS, 'period', where, errors),
        )
        self._settings(report, resolved, where, errors)
        typed = existing.linechartreport
        targets = (
            resolved['targets'] if resolved['targets'] is not None else (typed.has_targets and typed.targets.exists())
        )
        self._monthly(targets, resolved['period'] or typed.axis_scale, where, errors)

    @staticmethod
    def _monthly(targets, period, where, errors):
        """A target is drawn a month at a time: against a line by the month."""
        if targets and period != PERIODS['month']:
            errors.append(f'{where}: targets are monthly; a line with targets needs period month.')

    def _settings(self, report, resolved, where, errors):
        resolved['show_totals'] = _flag(report, 'show_totals', where, errors)
        for key in ('x_label', 'y_label'):
            resolved[key] = _text(report, key, where, errors)
        resolved['targets'] = chart_targets(report.get('targets'), where, errors)

    def build(self, spec, name, note, number=0):
        report = LineChartReport.objects.create(
            name=name,
            report_type=spec['catalogue'].report_type,
            notes=note,
            axis_scale=spec['period'],
            date_field=spec['date_field'],
            axis_value_type=spec['value'],
            fields=self.series(spec),
            x_label=spec['x_label'] or None,
            y_label=spec['y_label'] or None,
            show_totals=bool(spec['show_totals']),
            has_targets=bool(spec['targets']),
        )
        if spec['targets']:
            report.targets.set(spec['targets'])
        _save_queries(report, spec)
        return report

    def edit(self, spec, typed):
        super().edit(spec, typed)
        for key in ('date_field', 'show_totals'):
            if spec[key] is not None:
                setattr(typed, key, spec[key])
        if spec['period'] is not None:
            typed.axis_scale = spec['period']
        for key in ('x_label', 'y_label'):
            if spec[key] is not None:
                setattr(typed, key, spec[key] or None)
        if spec['targets'] is not None:
            typed.has_targets = bool(spec['targets'])
            typed.targets.set(spec['targets'])

    def read(self, report, typed):
        return {
            **super().read(report, typed),
            'date_field': typed.date_field,
            'period': PERIOD_NAMES.get(typed.axis_scale),
            'x_label': typed.x_label or '',
            'y_label': typed.y_label or '',
            'show_totals': typed.show_totals,
            'targets': [target.slug for target in typed.targets.order_by('name')] if typed.has_targets else [],
        }
