"""Make a sample dashboard in the Modern theme from the example data: contracts, payments and traffic tallies.

    python manage.py create_sample_dashboard

Run it again to rebuild it: the dashboard and the reports it made last time are replaced.
"""

from django.contrib.contenttypes.models import ContentType
from django.core.management.base import BaseCommand
from django.db import transaction

from advanced_report_builder.globals import (
    ANNOTATION_CHOICE_SUM,
    ANNOTATION_VALUE_MONTH,
    ANNOTATION_VALUE_YEAR,
    PREFIX_TYPE_CUSTOM,
    DashboardTheme,
    DisplayOption,
    DisplaySizeOption,
    FontSize,
    TileFill,
)
from advanced_report_builder.models import (
    BarChartReport,
    Dashboard,
    DashboardReport,
    Report,
    ReportQuery,
    ReportType,
    SingleValueReport,
    Target,
)

DASHBOARD_NAME = 'Sales & Traffic'
# Every report this command makes carries this note, so the next run can find and replace them.
NOTE = 'Made by create_sample_dashboard.'
TARGET_NAME = 'Sample: contracts signed'

# The palette of the Modern theme.
PLUM = '62235F'
RUST = 'A73426'
OCHRE = 'A86426'
MAUVE = 'C4A5C4'
HEATHER = '93608F'
SLATE = '2D5F8B'


def rule(field, value, field_type='string', operator='equal', input_type='text'):
    """A rule as the query builder saves it, so a query made here opens in it as it would had someone made it there:
    its field, type, input and operator must be ones the builder offers for that field."""
    return {'id': field, 'field': field, 'type': field_type, 'input': input_type, 'operator': operator, 'value': value}


def is_true(field):
    return rule(field, '1', input_type='select')


def temperature_is(value):
    return rule('temperature', [value], field_type='integer', operator='in', input_type='select')


def query(*rules):
    return {'condition': 'AND', 'rules': list(rules), 'valid': True}


def colours(colour):
    return f'positive_bar_colour-{colour}-negative_bar_colour-{colour}'


class Command(BaseCommand):
    help = 'Make a sample dashboard in the Modern theme from the example data'

    def report_type(self, model):
        content_type = ContentType.objects.get(app_label='report_builder_examples', model=model)
        report_type = ReportType.objects.filter(content_type=content_type).first()
        if report_type is None:
            raise SystemExit('No report types yet: run "python manage.py import_report_builder" first.')
        return report_type

    @staticmethod
    def add_query(report, rules=None, target=None, name='Standard', order=1, colour=None):
        return ReportQuery.objects.create(
            report=report,
            name=name,
            query=query(*rules) if rules else None,
            target=target,
            order=order,
            colour=colour,
        )

    @transaction.atomic
    def handle(self, *args, **options):
        Dashboard.objects.filter(name=DASHBOARD_NAME).delete()
        Report.objects.filter(notes=NOTE).delete()

        contract = self.report_type('contract')
        payment = self.report_type('payment')
        tally = self.report_type('tally')

        target, _ = Target.objects.update_or_create(
            name=TARGET_NAME,
            defaults={
                'target_type': Target.TargetType.COUNT,
                'period_type': 0,  # PeriodType.NO_PERIOD: one figure, not per month
                'default_value': 120,
                'default_colour': SLATE,
            },
        )

        # ---- the tiles along the top ----
        signed = SingleValueReport.objects.create(
            name='contracts signed',
            notes=NOTE,
            report_type=contract,
            single_value_type=SingleValueReport.SingleValueType.COUNT,
            icon_type=SingleValueReport.IconType.CUSTOM,
            icon='fas fa-file-signature',
            tile_colour=SLATE,
        )
        self.add_query(signed, [is_true('valid')], target=target)

        # One version per temperature, each with its own colour: the dashboard shows the Hot one.
        temperature = SingleValueReport.objects.create(
            name='contracts by temperature',
            notes=NOTE,
            report_type=contract,
            single_value_type=SingleValueReport.SingleValueType.COUNT,
            icon_type=SingleValueReport.IconType.CUSTOM,
            icon='fas fa-fire',
        )
        hot = self.add_query(temperature, [temperature_is(2)], name='Hot', colour=RUST)
        self.add_query(temperature, [temperature_is(1)], name='Warm', order=2, colour=OCHRE)
        self.add_query(temperature, [temperature_is(0)], name='Cold', order=3, colour=SLATE)

        value = SingleValueReport.objects.create(
            name='in payments',
            notes=NOTE,
            report_type=payment,
            single_value_type=SingleValueReport.SingleValueType.SUM,
            icon_type=SingleValueReport.IconType.AUTOMATIC,
            field='currency_amount',
            tile_colour=RUST,
            prefix='£',
            prefix_type=PREFIX_TYPE_CUSTOM,
        )
        self.add_query(value)

        # ---- the charts ----
        payments = BarChartReport.objects.create(
            name='Payments, month by month',
            notes=NOTE,
            report_type=payment,
            axis_scale=ANNOTATION_VALUE_MONTH,
            date_field='date',
            axis_value_type=ANNOTATION_CHOICE_SUM,
            fields=[{'field': 'currency_amount', 'title': 'Paid', 'data_attr': colours(PLUM)}],
            show_blank_dates=False,
        )
        # Versions: the dashboard shows a menu to switch between them.
        self.add_query(payments, name='All payments')
        self.add_query(
            payments,
            [rule('quantity', 10, field_type='integer', operator='greater_or_equal', input_type='number')],
            name='Large orders (10 or more)',
            order=2,
        )
        self.add_query(
            payments,
            [rule('quantity', 5, field_type='integer', operator='less', input_type='number')],
            name='Small orders (under 5)',
            order=3,
        )

        traffic = BarChartReport.objects.create(
            name='Vehicles counted, by year',
            notes=NOTE,
            report_type=tally,
            axis_scale=ANNOTATION_VALUE_YEAR,
            date_field='date',
            axis_value_type=ANNOTATION_CHOICE_SUM,
            bar_chart_orientation=BarChartReport.BarChartOrientation.HORIZONTAL,
            stacked=True,
            fields=[
                {'field': 'cars', 'title': 'Cars', 'data_attr': colours(MAUVE)},
                {'field': 'vans', 'title': 'Vans', 'data_attr': colours(HEATHER)},
                {'field': 'lorries', 'title': 'Lorries', 'data_attr': colours(PLUM)},
            ],
            show_blank_dates=False,
        )
        self.add_query(traffic)

        dashboard = Dashboard.objects.create(
            name=DASHBOARD_NAME,
            display_option=DisplayOption.THREE_PER_ROW,
            theme=DashboardTheme.MODERN,
            font_size_type=FontSize.SMALL,
        )
        DashboardReport.objects.create(dashboard=dashboard, report=signed, top=True)
        DashboardReport.objects.create(
            dashboard=dashboard, report=temperature, top=True, name_override='hot contracts', report_query=hot
        )
        # On this dashboard the payments tile is filled with its colour, and in plum rather than its own rust.
        DashboardReport.objects.create(
            dashboard=dashboard,
            report=value,
            top=True,
            options={'tile_colour': PLUM, 'tile_fill': TileFill.SOLID.value},
        )
        DashboardReport.objects.create(dashboard=dashboard, report=payments, size=DisplaySizeOption.LARGE)
        DashboardReport.objects.create(dashboard=dashboard, report=traffic)

        self.stdout.write(self.style.SUCCESS(f'Made the dashboard "{dashboard.name}": /dashboards/{dashboard.slug}/'))
