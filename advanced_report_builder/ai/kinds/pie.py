"""A pie, drawn as a doughnut: one filtered count per slice."""

from advanced_report_builder.ai.kinds.base import COUNT, SeriesKind, _save_queries, _series
from advanced_report_builder.models import PieChartReport


class PieKind(SeriesKind):
    kind = 'pie'
    instance_type = 'piechartreport'
    label = 'a pie'
    plural = 'pies'
    description = 'one count per slice (a doughnut)'
    colour_key = 'pie_colour'
    items_use = 'one per slice.'
    #: A doughnut has no click-through columns.
    has_columns = False

    def build(self, spec, name, note, number=0):
        # A pie plots every row of every series, so it has to collapse to one row: counts, one filtered series per
        # slice.
        report = PieChartReport(
            name=name,
            report_type=spec['catalogue'].report_type,
            notes=note,
            axis_value_type=COUNT,
            style=PieChartReport.PieChartStyle.DOUGHNUT,
            fields=_series(spec, self.colour_key),
        )
        report.save()
        _save_queries(report, spec)
        return report
