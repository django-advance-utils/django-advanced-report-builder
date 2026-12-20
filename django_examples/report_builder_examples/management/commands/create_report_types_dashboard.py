"""Make a sample dashboard with one report of every kind, from the example data: "Every report type".

    python manage.py create_report_types_dashboard

Open any of its reports to see that kind's editor (and its live preview). Run it again to rebuild it: only the
dashboard and reports this command made are replaced.
"""

from django.contrib.contenttypes.models import ContentType
from django.core.management.base import BaseCommand
from django.db import transaction
from django.urls import reverse

from advanced_report_builder.globals import (
    ANNOTATION_CHOICE_COUNT,
    ANNOTATION_CHOICE_SUM,
    ANNOTATION_VALUE_MONTH,
    DashboardTheme,
    DisplayOption,
    DisplaySizeOption,
)
from advanced_report_builder.models import (
    BarChartReport,
    CalendarReport,
    CalendarReportDataSet,
    CalendarReportDescription,
    CustomReport,
    Dashboard,
    DashboardReport,
    FunnelChartReport,
    KanbanReport,
    KanbanReportDescription,
    KanbanReportLane,
    LineChartReport,
    MultiValueReport,
    MultiValueReportCell,
    MultiValueReportColumn,
    PieChartReport,
    Report,
    ReportQuery,
    ReportType,
    SingleValueReport,
    TableReport,
)

from .create_sample_dashboard import HEATHER, MAUVE, PLUM, RUST, SLATE, colours, rule, temperature_is

DASHBOARD_NAME = 'Every report type'
# Every report this command makes carries this note, so the next run can find and replace them.
NOTE = 'Made by create_report_types_dashboard.'


def query(*rules):
    return {'condition': 'AND', 'rules': list(rules), 'valid': True}


class Command(BaseCommand):
    help = 'Make a sample dashboard with one report of every kind'

    @staticmethod
    def report_type(model):
        content_type = ContentType.objects.get(app_label='report_builder_examples', model=model)
        report_type = ReportType.objects.filter(content_type=content_type).first()
        if report_type is None:
            raise SystemExit('No report types yet: run "python manage.py import_report_builder" first.')
        return report_type

    @staticmethod
    def make(model, **fields):
        report = model.objects.create(notes=NOTE, **fields)
        if model not in (KanbanReport, CalendarReport, MultiValueReport):
            ReportQuery.objects.create(report=report, name='Standard', order=1)
        return report

    @transaction.atomic
    def handle(self, *args, **options):
        Dashboard.objects.filter(name=DASHBOARD_NAME).delete()
        Report.objects.filter(notes=NOTE).delete()
        contract, payment, tally = self.report_type('contract'), self.report_type('payment'), self.report_type('tally')
        vehicles = [
            {'field': 'cars', 'title': 'Cars', 'data_attr': colours(MAUVE)},
            {'field': 'vans', 'title': 'Vans', 'data_attr': colours(HEATHER)},
            {'field': 'lorries', 'title': 'Lorries', 'data_attr': colours(PLUM)},
        ]

        reports = [
            (
                self.make(
                    SingleValueReport,
                    name='contracts',
                    report_type=contract,
                    single_value_type=SingleValueReport.SingleValueType.COUNT,
                    tile_colour=SLATE,
                ),
                {'top': True},
            ),
            (
                self.make(
                    BarChartReport,
                    name='Payments by month',
                    report_type=payment,
                    axis_scale=ANNOTATION_VALUE_MONTH,
                    date_field='date',
                    axis_value_type=ANNOTATION_CHOICE_SUM,
                    fields=[{'field': 'currency_amount', 'title': 'Paid', 'data_attr': colours(PLUM)}],
                    show_blank_dates=False,
                ),
                {'size': DisplaySizeOption.LARGE},
            ),
            (
                self.make(
                    BarChartReport,
                    name='Contracts by temperature',
                    report_type=contract,
                    axis_type=BarChartReport.AxisType.FIELD,
                    category_field='temperature',
                    axis_scale=ANNOTATION_VALUE_MONTH,
                    date_field='',
                    axis_value_type=ANNOTATION_CHOICE_COUNT,
                    bar_chart_orientation=BarChartReport.BarChartOrientation.HORIZONTAL,
                    fields=[{'field': 'currency_amount', 'title': 'Contracts', 'data_attr': colours(RUST)}],
                    show_blank_dates=False,
                ),
                {},
            ),
            (
                self.make(
                    LineChartReport,
                    name='Payments over time',
                    report_type=payment,
                    axis_scale=ANNOTATION_VALUE_MONTH,
                    date_field='date',
                    axis_value_type=ANNOTATION_CHOICE_SUM,
                    fields=[{'field': 'currency_amount', 'title': 'Paid'}],
                ),
                {},
            ),
            (
                self.make(
                    PieChartReport,
                    name='Vehicle mix',
                    report_type=tally,
                    axis_value_type=ANNOTATION_CHOICE_SUM,
                    fields=vehicles,
                ),
                {},
            ),
            (
                self.make(
                    FunnelChartReport,
                    name='Vehicles, most to fewest',
                    report_type=tally,
                    axis_value_type=ANNOTATION_CHOICE_SUM,
                    fields=vehicles,
                ),
                {},
            ),
            (
                self.make(
                    TableReport,
                    name='Contracts',
                    report_type=contract,
                    table_fields=[
                        {'field': 'temperature', 'title': 'Temperature'},
                        {'field': 'valid', 'title': 'Signed'},
                        {'field': 'currency_amount', 'title': 'Amount'},
                    ],
                    page_length=10,
                ),
                {'size': DisplaySizeOption.LARGE},
            ),
        ]

        # A kanban: a lane for each temperature.
        kanban = self.make(KanbanReport, name='Contracts, by temperature')
        # Each lane's cards are described by a description (the editor requires one): the contract's amount.
        card = KanbanReportDescription.objects.create(
            kanban_report=kanban, name='Amount', report_type=contract, description='{{ currency_amount }}', order=1
        )
        for order, (name, value) in enumerate((('Cold', 0), ('Warm', 1), ('Hot', 2)), 1):
            KanbanReportLane.objects.create(
                kanban_report=kanban,
                name=name,
                order=order,
                report_type=contract,
                heading_field='currency_amount',
                kanban_report_description=card,
                query_data=query(temperature_is(value)),
            )
        reports.append((kanban, {'size': DisplaySizeOption.LARGE}))

        # A calendar: contracts on their start dates.
        calendar = self.make(
            CalendarReport, name='Contracts starting', view_type=CalendarReport.view_type.field.default
        )
        entry = CalendarReportDescription.objects.create(
            calendar_report=calendar, name='Amount', report_type=contract, description='{{ currency_amount }}', order=1
        )
        CalendarReportDataSet.objects.create(
            calendar_report=calendar,
            calendar_report_description=entry,
            order=1,
            report_type=contract,
            name='Contract',
            display_type=CalendarReportDataSet.DISPLAY_TYPE_HEADING_ONLY,
            heading_field='currency_amount',
            start_date_field='start_date',
            end_date_type=CalendarReportDataSet.END_DATE_TYPE_FIELD,
            end_date_field='end_date',
        )
        reports.append((calendar, {'size': DisplaySizeOption.LARGE}))

        # Multiple values: a row of counts, one per temperature, under their names.
        multi = self.make(MultiValueReport, name='Contracts at a glance', rows=2, columns=3)
        for column, (name, value) in enumerate((('Cold', 0), ('Warm', 1), ('Hot', 2)), 1):
            MultiValueReportColumn.objects.create(multi_value_report=multi, column=column, width=33)
            MultiValueReportCell.objects.create(
                multi_value_report=multi, row=1, column=column, text=name, report_type=contract
            )
            MultiValueReportCell.objects.create(
                multi_value_report=multi,
                row=2,
                column=column,
                report_type=contract,
                multi_value_type=MultiValueReportCell.MultiValueType.COUNT,
                query_data=query(temperature_is(value)),
            )
        reports.append((multi, {}))

        # A custom report: the project's own view and template (views/custom.py, CustomWithQuery: its companies, in
        # a table), with the versions and filters any report has: here, the companies whose name begins "M".
        custom = self.make(CustomReport, name='Companies, our own way', view_name='custom_with_query')
        ReportQuery.objects.filter(report=custom).update(query=query(rule('name', 'M', operator='begins_with')))
        reports.append((custom, {}))

        dashboard = Dashboard.objects.create(
            name=DASHBOARD_NAME, display_option=DisplayOption.TWO_PER_ROW, theme=DashboardTheme.MODERN
        )
        # The temperature chart's card links to the board those contracts are on.
        board = {
            'link_text': 'Open the contracts board',
            'link_url': reverse('report_builder_examples:view_report', args=[kanban.slug]),
        }
        for report, fields in reports:
            if report.name == 'Contracts by temperature':
                fields = {**fields, **board}
            DashboardReport.objects.create(dashboard=dashboard, report=report, **fields)
        self.stdout.write(self.style.SUCCESS(f'Made the dashboard "{dashboard.name}": /dashboards/{dashboard.slug}/'))
