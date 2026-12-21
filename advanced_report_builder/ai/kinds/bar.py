"""A bar chart: counts over time, one coloured series per item, stacked or side by side; clicking through lists
its columns."""

from advanced_report_builder.ai.common import MAX_SERIES, PERIODS, series_items
from advanced_report_builder.ai.kinds.base import (
    COUNT,
    PERIOD_NAMES,
    _save_queries,
    _series,
    _series_filter,
    stored_columns,
)
from advanced_report_builder.models import BarChartReport

KIND = 'bar'
INSTANCE_TYPE = 'barchartreport'
EDITABLE = True
LINKS = False
SCHEMA = {}


# --- Checking a plan --------------------------------------------------------------------------------
def resolve(report, resolved, catalogue, where, errors, catalogues=None):
    resolved['items'] = series_items(report, catalogue, where, errors, MAX_SERIES)
    date_field = report.get('date_field')
    if date_field not in catalogue.date_fields:
        errors.append(
            f'{where}: date_field "{date_field}" is not a date field of {catalogue.report_type.name}. Search for one.'
        )
    period = report.get('period') or 'week'
    if period not in PERIODS:
        errors.append(f'{where}: period must be one of {", ".join(PERIODS)}.')
    resolved.update(date_field=date_field, period=PERIODS.get(period), stacked=report.get('stacked', True))


def resolve_edit(report, existing, resolved, catalogue, where, errors):
    resolved['items'] = series_items(report, catalogue, where, errors, MAX_SERIES) if report.get('items') else None
    date_field = report.get('date_field')
    if date_field and date_field not in catalogue.date_fields:
        errors.append(f'{where}: date_field "{date_field}" is not a date field of {catalogue.report_type.name}.')
    period = report.get('period')
    if period and period not in PERIODS:
        errors.append(f'{where}: period must be one of {", ".join(PERIODS)}.')
    resolved.update(date_field=date_field, period=PERIODS.get(period), stacked=report.get('stacked'))


# --- Building ---------------------------------------------------------------------------------------
def build(spec, name, note, number=0):
    columns = stored_columns(spec)
    report = BarChartReport(
        name=name,
        report_type=spec['catalogue'].report_type,
        notes=note,
        axis_scale=spec['period'],
        date_field=spec['date_field'],
        axis_value_type=COUNT,
        fields=_series(spec, 'positive_bar_colour'),
        stacked=spec['stacked'],
        show_totals=True,
        show_blank_dates=True,
        show_breakdown=bool(columns),
        breakdown_fields=columns or None,
    )
    report.save()
    _save_queries(report, spec)
    return report


def edit(spec, typed):
    if spec['items'] is not None:
        typed.fields = _series(spec, 'positive_bar_colour')
    if spec['columns'] is not None:
        typed.breakdown_fields = stored_columns(spec) or None
        typed.show_breakdown = bool(spec['columns'])
    for field in ('date_field', 'stacked'):
        if spec[field] is not None:
            setattr(typed, field, spec[field])
    if spec['period'] is not None:
        typed.axis_scale = spec['period']


# --- Reading back -----------------------------------------------------------------------------------
def read(report, typed):
    return {
        'items': [{'label': f.get('title', ''), 'stored_filter': _series_filter(f)} for f in typed.fields or []],
        'date_field': typed.date_field,
        'period': PERIOD_NAMES.get(typed.axis_scale),
        'stacked': typed.stacked,
        'columns': [{'column': f['field'], 'title': f.get('title', '')} for f in typed.breakdown_fields or []],
    }
