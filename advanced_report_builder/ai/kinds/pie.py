"""A pie, drawn as a doughnut: one filtered count per slice."""

from advanced_report_builder.ai.common import MAX_SERIES, series_items
from advanced_report_builder.ai.kinds.base import COUNT, _save_queries, _series, _series_filter
from advanced_report_builder.models import PieChartReport

KIND = 'pie'
INSTANCE_TYPE = 'piechartreport'
EDITABLE = True
LINKS = False
#: A doughnut has no click-through columns to change.
HAS_COLUMNS = False
SCHEMA = {}


# --- Checking a plan --------------------------------------------------------------------------------
def resolve(report, resolved, catalogue, where, errors, catalogues=None):
    resolved['items'] = series_items(report, catalogue, where, errors, MAX_SERIES)


def resolve_edit(report, existing, resolved, catalogue, where, errors):
    resolved['items'] = series_items(report, catalogue, where, errors, MAX_SERIES) if report.get('items') else None


# --- Building ---------------------------------------------------------------------------------------
def build(spec, name, note, number=0):
    # A pie plots every row of every series, so it has to collapse to one row: counts, one filtered
    # series per slice.
    report = PieChartReport(
        name=name,
        report_type=spec['catalogue'].report_type,
        notes=note,
        axis_value_type=COUNT,
        style=PieChartReport.PieChartStyle.DOUGHNUT,
        fields=_series(spec, 'pie_colour'),
    )
    report.save()
    _save_queries(report, spec)
    return report


def edit(spec, typed):
    if spec['items'] is not None:
        typed.fields = _series(spec, 'pie_colour')


# --- Reading back -----------------------------------------------------------------------------------
def read(report, typed):
    return {'items': [{'label': f.get('title', ''), 'stored_filter': _series_filter(f)} for f in typed.fields or []]}
