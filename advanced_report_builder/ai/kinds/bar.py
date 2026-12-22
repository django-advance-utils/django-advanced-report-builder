"""A bar chart: one coloured series per item, stacked or side by side, upright or on its side. Its bars are for
dates -- a bar per day, week, month... of a date field -- or for the values of a field (each stage, each company,
yes and no). Each series counts its rows or adds up a number field; clicking a bar for dates lists its columns."""

from advanced_report_builder.ai.common import PERIODS
from advanced_report_builder.ai.kinds.base import PERIOD_NAMES, SPLIT_SCHEMA, _save_queries
from advanced_report_builder.ai.kinds.chart import LABELS_SCHEMA, VALUE_SCHEMA, ChartKind, _flag, _text
from advanced_report_builder.ai.kinds.table import (
    COLUMN_CHANGES_SCHEMA,
    BreakdownColumns,
    changed_columns,
    has_column_changes,
    new_columns,
    read_column,
    with_currency_totals,
)
from advanced_report_builder.models import BarChartReport

ORIENTATIONS = {
    'vertical': BarChartReport.BarChartOrientation.VERTICAL,
    'horizontal': BarChartReport.BarChartOrientation.HORIZONTAL,
}
ORIENTATION_NAMES = {number: name for name, number in ORIENTATIONS.items()}

#: What only bars for dates take.
DATE_SETTINGS = ('date_field', 'period', 'end_date_field', 'show_blank_dates')


class BarKind(BreakdownColumns, ChartKind):
    kind = 'bar'
    instance_type = 'barchartreport'
    flags = ('record_nav',)
    label = 'a bar chart'
    plural = 'bar charts'
    description = 'a bar per date period, or per value of a field; one coloured series each, counted or added up'
    colour_key = 'positive_bar_colour'
    negative_key = 'negative_bar_colour'
    splits = True
    item_schema = {
        **ChartKind.item_schema,
        **SPLIT_SCHEMA,
        'negative_colour': {'type': ['string', 'null'], 'description': "this series' colour below zero, as #RRGGBB."},
        'negative_colour_field': {
            'type': ['string', 'null'],
            'description': 'a split series: each takes its colour below zero from this colour_field.',
        },
    }
    has_columns = True
    columns_use = 'what clicking through lists (bars for dates only).'
    items_use = 'one per series.'
    schema = {
        **COLUMN_CHANGES_SCHEMA,
        **VALUE_SCHEMA,
        'date_field': {'type': ['string', 'null'], 'description': 'a date field the bars are counted by.'},
        'period': {'type': ['string', 'null'], 'enum': [*PERIODS, None], 'description': 'one bar per what.'},
        'end_date_field': {
            'type': ['string', 'null'],
            'description': 'a date field where each row ends: it counts in every period from date_field to it.',
        },
        'category_field': {
            'type': ['string', 'null'],
            'description': (
                "a bar per value of this field instead of per date -- one of the type's bar_fields (choices, "
                'what a row belongs to, yes/no). No date_field, period or columns then.'
            ),
        },
        'stacked': {'type': ['boolean', 'null'], 'description': 'the series stacked (the default) or side by side.'},
        'orientation': {
            'type': ['string', 'null'],
            'enum': [*ORIENTATIONS, None],
            'description': 'vertical bars (the default), or horizontal ones.',
        },
        **LABELS_SCHEMA,
        'show_blank_dates': {
            'type': ['boolean', 'null'],
            'description': 'a bar for each period with nothing in it too (the default).',
        },
    }

    # --- Checking -------------------------------------------------------------------------------------
    def resolve(self, report, resolved, catalogue, where, errors, catalogues=None):
        super().resolve(report, resolved, catalogue, where, errors, catalogues)
        resolved['column_options'] = with_currency_totals(resolved['column_options'], report.get('columns'), catalogue)
        category = self._category(report, catalogue, where, errors)
        if report.get('category_field'):
            self._no_dates(report, resolved['columns'], where, errors)
            resolved.update(category_field=category, date_field=None, period=None, end_date_field=None)
        else:
            date_field = report.get('date_field')
            if date_field not in catalogue.date_fields:
                errors.append(
                    f'{where}: date_field "{date_field}" is not a date field of {catalogue.report_type.name}. '
                    'Search for one.'
                )
            resolved.update(
                category_field=None,
                date_field=date_field,
                period=self.choice(report.get('period') or 'week', PERIODS, 'period', where, errors),
                end_date_field=self._end_date(report, catalogue, where, errors),
            )
        self._settings(report, resolved, where, errors)
        for key, default in (('stacked', True), ('show_totals', True), ('show_blank_dates', True)):
            if resolved[key] is None:
                resolved[key] = default
        if resolved['orientation'] is None:
            resolved['orientation'] = ORIENTATIONS['vertical']

    def resolve_own_change(self, report, existing, resolved, catalogue, where, errors):
        super().resolve_own_change(report, existing, resolved, catalogue, where, errors)
        typed = existing.barchartreport
        self.breakdown_change(report, typed.breakdown_fields, catalogue, resolved, where, errors)
        category = self._category(report, catalogue, where, errors)
        date_field = self.field(
            report.get('date_field'), catalogue.date_fields, 'date_field', 'a date field', catalogue, where, errors
        )
        if report.get('category_field'):
            # Bars for a field from here on: what only dates have goes.
            self._no_dates(report, resolved['columns'], where, errors)
        elif typed.is_by_field() and not report.get('date_field'):
            given = [key for key in DATE_SETTINGS if report.get(key) not in (None, '')]
            if given or resolved['columns'] or resolved['add_columns']:
                errors.append(
                    f"{where}: this chart's bars are for a field; give date_field to make them dates "
                    f'({", ".join(given or ["columns"])} need dates).'
                )
        resolved.update(
            category_field=category,
            date_field=date_field,
            period=self.choice(report.get('period'), PERIODS, 'period', where, errors),
            end_date_field=self._end_date(report, catalogue, where, errors),
        )
        self._settings(report, resolved, where, errors)

    def _category(self, report, catalogue, where, errors):
        return self.field(
            report.get('category_field'), catalogue.bar_fields, 'category_field', 'a field bars can be for',
            catalogue, where, errors, 'Use one of its bar_fields.',
        )  # fmt: skip

    @staticmethod
    def _no_dates(report, columns, where, errors):
        given = [key for key in DATE_SETTINGS if report.get(key) not in (None, '', True)]
        if given:
            errors.append(f'{where}: bars for a field have no dates; leave out {", ".join(given)}.')
        if columns:
            errors.append(f'{where}: bars for a field have no columns to click through to.')

    def _end_date(self, report, catalogue, where, errors):
        """The date field each row ends on; '' to stop counting rows over a range."""
        if report.get('end_date_field') == '':
            return ''
        return self.field(
            report.get('end_date_field'), catalogue.date_fields, 'end_date_field', 'a date field', catalogue, where,
            errors,
        )  # fmt: skip

    def _settings(self, report, resolved, where, errors):
        resolved['orientation'] = self.choice(report.get('orientation'), ORIENTATIONS, 'orientation', where, errors)
        for key in ('stacked', 'show_totals', 'show_blank_dates'):
            resolved[key] = _flag(report, key, where, errors)
        for key in ('x_label', 'y_label'):
            resolved[key] = _text(report, key, where, errors)

    # --- Building and changing ------------------------------------------------------------------------
    def build(self, spec, name, note, number=0):
        columns = new_columns(spec)
        by_field = bool(spec['category_field'])
        ranged = bool(spec['end_date_field'])
        report = BarChartReport(
            name=name,
            report_type=spec['catalogue'].report_type,
            notes=note,
            axis_type=BarChartReport.AxisType.FIELD if by_field else BarChartReport.AxisType.DATE,
            category_field=spec['category_field'],
            # A field's bars have no period, but the column must hold one: the editor's default.
            axis_scale=spec['period'] or PERIODS['week'],
            date_field=spec['date_field'] or '',
            date_field_type=BarChartReport.DATE_FIELD_RANGE if ranged else BarChartReport.DATE_FIELD_SINGLE,
            end_date_field=spec['end_date_field'] or None,
            axis_value_type=spec['value'],
            fields=self.series(spec),
            stacked=spec['stacked'],
            bar_chart_orientation=spec['orientation'],
            x_label=spec['x_label'] or None,
            y_label=spec['y_label'] or None,
            show_totals=spec['show_totals'],
            show_blank_dates=spec['show_blank_dates'] and not by_field,
            show_breakdown=bool(columns) and not by_field,
            breakdown_fields=columns or None,
        )
        report.save()
        _save_queries(report, spec)
        return report

    def edit(self, spec, typed):
        super().edit(spec, typed)
        if spec['category_field']:
            typed.axis_type = BarChartReport.AxisType.FIELD
            typed.category_field = spec['category_field']
            typed.date_field_type = BarChartReport.DATE_FIELD_SINGLE
            typed.end_date_field = None
            typed.show_blank_dates = False
            typed.show_breakdown = False
        elif spec['date_field']:
            if typed.is_by_field() and spec['show_blank_dates'] is None:
                # Back to dates: a bar for each period, as a new chart has, which bars for a field turned off.
                typed.show_blank_dates = True
            typed.axis_type = BarChartReport.AxisType.DATE
            typed.category_field = None
            typed.date_field = spec['date_field']
        if has_column_changes(spec) and not typed.is_by_field():
            typed.breakdown_fields = changed_columns(spec, typed.breakdown_fields) or None
            typed.show_breakdown = bool(typed.breakdown_fields)
        if spec['period'] is not None:
            typed.axis_scale = spec['period']
        if spec['end_date_field'] is not None:
            typed.end_date_field = spec['end_date_field'] or None
            typed.date_field_type = (
                BarChartReport.DATE_FIELD_RANGE if spec['end_date_field'] else BarChartReport.DATE_FIELD_SINGLE
            )
        if spec['orientation'] is not None:
            typed.bar_chart_orientation = spec['orientation']
        for key in ('stacked', 'show_totals', 'show_blank_dates'):
            if spec[key] is not None:
                setattr(typed, key, spec[key])
        for key in ('x_label', 'y_label'):
            if spec[key] is not None:
                setattr(typed, key, spec[key] or None)

    # --- Reading back ---------------------------------------------------------------------------------
    def read(self, report, typed):
        read = {
            **super().read(report, typed),
            'orientation': ORIENTATION_NAMES.get(typed.bar_chart_orientation, 'vertical'),
            'stacked': typed.stacked,
            'x_label': typed.x_label or '',
            'y_label': typed.y_label or '',
            'show_totals': typed.show_totals,
        }
        if typed.is_by_field():
            read['category_field'] = typed.category_field
            return read
        ranged = typed.date_field_type == BarChartReport.DATE_FIELD_RANGE and typed.end_date_field
        return {
            **read,
            'date_field': typed.date_field,
            'period': PERIOD_NAMES.get(typed.axis_scale),
            'end_date_field': typed.end_date_field if ranged else None,
            'show_blank_dates': typed.show_blank_dates,
            'columns': [read_column(field) for field in typed.breakdown_fields or []],
        }
