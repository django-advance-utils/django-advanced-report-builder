"""A pie, or a doughnut: one filtered count per slice, or a number field added up."""

from advanced_report_builder.ai.kinds.base import SPLIT_SCHEMA, _save_queries
from advanced_report_builder.ai.kinds.chart import VALUE_SCHEMA, ChartKind
from advanced_report_builder.models import PieChartReport

STYLES = {'doughnut': PieChartReport.PieChartStyle.DOUGHNUT, 'pie': PieChartReport.PieChartStyle.PIE}
STYLE_NAMES = {number: name for name, number in STYLES.items()}


class PieKind(ChartKind):
    kind = 'pie'
    instance_type = 'piechartreport'
    label = 'a pie'
    plural = 'pies'
    description = 'one slice each, counted or added up (a doughnut, or a whole pie)'
    colour_key = 'pie_colour'
    splits = True
    item_schema = {**ChartKind.item_schema, **SPLIT_SCHEMA}
    items_use = 'one per slice.'
    schema = {
        **VALUE_SCHEMA,
        'style': {
            'type': ['string', 'null'],
            'enum': [*STYLES, None],
            'description': 'a doughnut (the default) or a whole pie.',
        },
    }

    def resolve(self, report, resolved, catalogue, where, errors, catalogues=None):
        super().resolve(report, resolved, catalogue, where, errors, catalogues)
        resolved['style'] = self.choice(report.get('style'), STYLES, 'style', where, errors, STYLES['doughnut'])

    def resolve_own_change(self, report, existing, resolved, catalogue, where, errors):
        super().resolve_own_change(report, existing, resolved, catalogue, where, errors)
        resolved['style'] = self.choice(report.get('style'), STYLES, 'style', where, errors)

    def build(self, spec, name, note, number=0):
        # A pie plots every row of every series, so it has to collapse to one row: one filtered series per slice.
        report = PieChartReport(
            name=name,
            report_type=spec['catalogue'].report_type,
            notes=note,
            axis_value_type=spec['value'],
            style=spec['style'],
            fields=self.series(spec),
        )
        report.save()
        _save_queries(report, spec)
        return report

    def edit(self, spec, typed):
        super().edit(spec, typed)
        if spec['style'] is not None:
            typed.style = spec['style']

    def read(self, report, typed):
        return {**super().read(report, typed), 'style': STYLE_NAMES.get(typed.style, 'pie')}
