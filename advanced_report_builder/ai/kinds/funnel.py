"""A funnel: one band per stage, each a filtered count of the rows -- or a number field added up -- narrowing
from the first stage to the last."""

from advanced_report_builder.ai.kinds.base import SPLIT_SCHEMA, _save_queries
from advanced_report_builder.ai.kinds.chart import ChartKind
from advanced_report_builder.models import FunnelChartReport


class FunnelKind(ChartKind):
    kind = 'funnel'
    instance_type = 'funnelchartreport'
    label = 'a funnel'
    plural = 'funnels'
    description = 'a band per stage, in order, each counted or added up (enquiries, quotes, orders)'
    colour_key = 'funnel_colour'
    splits = True
    item_schema = {**ChartKind.item_schema, **SPLIT_SCHEMA}
    items_use = 'one per stage, widest first.'

    def build(self, spec, name, note, number=0):
        report = FunnelChartReport.objects.create(
            name=name,
            report_type=spec['catalogue'].report_type,
            notes=note,
            axis_value_type=spec['value'],
            fields=self.series(spec),
        )
        _save_queries(report, spec)
        return report
