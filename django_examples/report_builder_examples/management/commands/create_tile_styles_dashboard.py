"""Make two sample dashboards showing every single value style, from the example data: "Tile styles" (Modern) and
"Tile styles (Classic)", with the same tiles.

    python manage.py create_tile_styles_dashboard

Run it again to rebuild them: only the dashboards and reports this command made are replaced, so the
"Sales & Traffic" sample (create_sample_dashboard) is left as it is.
"""

from django.contrib.contenttypes.models import ContentType
from django.core.management.base import BaseCommand
from django.db import transaction

from advanced_report_builder.globals import DashboardTheme, DisplayOption
from advanced_report_builder.models import (
    Dashboard,
    DashboardReport,
    Report,
    ReportQuery,
    ReportType,
    SingleValueReport,
)

from .create_sample_dashboard import OCHRE, PLUM, RUST, SLATE, is_true, temperature_is

DASHBOARDS = (('Tile styles', DashboardTheme.MODERN), ('Tile styles (Classic)', DashboardTheme.CLASSIC))
# Every report this command makes carries this note, so the next run can find and replace them.
NOTE = 'Made by create_tile_styles_dashboard.'


class Command(BaseCommand):
    help = 'Make sample dashboards showing every single value style'

    @staticmethod
    def report_type(model):
        content_type = ContentType.objects.get(app_label='report_builder_examples', model=model)
        report_type = ReportType.objects.filter(content_type=content_type).first()
        if report_type is None:
            raise SystemExit('No report types yet: run "python manage.py import_report_builder" first.')
        return report_type

    @staticmethod
    def tile(name, query=None, extra_query=None, **fields):
        report = SingleValueReport.objects.create(name=name, notes=NOTE, **fields)
        ReportQuery.objects.create(report=report, name='Standard', query=query, extra_query=extra_query, order=1)
        return report

    @transaction.atomic
    def handle(self, *args, **options):
        Dashboard.objects.filter(name__in=[name for name, _ in DASHBOARDS]).delete()
        Report.objects.filter(notes=NOTE).delete()

        contract = self.report_type('contract')
        payment = self.report_type('payment')
        value_type = SingleValueReport.SingleValueType
        icon_type = SingleValueReport.IconType

        def where(*rules):
            return {'condition': 'AND', 'rules': list(rules), 'valid': True}

        tiles = [
            # Icon with badge, like "Not yet invoiced": the count on the icon, and the oldest one by name.
            self.tile(
                'Not signed yet',
                query=where({**is_true('valid'), 'operator': 'not_equal'}),
                report_type=contract,
                single_value_type=value_type.COUNT,
                template_style='icon_badge',
                tile_colour=OCHRE,
                icon_type=icon_type.LIST,
                icon_name='contract',
                description='Contracts waiting to be signed, oldest first',
                item_field='company',
                item_order_field='start_date',
            ),
            # Progress, like "330 quotes out": how many of the hot contracts are signed.
            self.tile(
                'hot contracts signed',
                query=where(temperature_is(2)),
                extra_query=where(is_true('valid')),
                report_type=contract,
                single_value_type=value_type.PERCENT_FROM_COUNT,
                template_style='progress',
                tile_colour=SLATE,
                description='hot contracts are signed',
            ),
            # Segments, like "10 open leads": all contracts, split by temperature.
            self.tile(
                'contracts',
                report_type=contract,
                single_value_type=value_type.COUNT,
                template_style='segments',
                tile_colour=PLUM,
                segment_field='temperature',
            ),
            # Standard, with an icon from the list.
            self.tile(
                'in payments',
                report_type=payment,
                single_value_type=value_type.SUM,
                field='currency_amount',
                prefix='£',
                prefix_type=2,  # PREFIX_TYPE_CUSTOM
                tile_colour=RUST,
                icon_type=icon_type.LIST,
                icon_name='coins',
            ),
        ]

        for name, theme in DASHBOARDS:
            dashboard = Dashboard.objects.create(name=name, display_option=DisplayOption.TWO_PER_ROW, theme=theme)
            for report in tiles:
                DashboardReport.objects.create(dashboard=dashboard, report=report, top=True)
            self.stdout.write(self.style.SUCCESS(f'Made the dashboard "{name}": /dashboards/{dashboard.slug}/'))
