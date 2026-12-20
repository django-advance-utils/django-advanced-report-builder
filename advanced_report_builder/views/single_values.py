import base64
import json

from crispy_forms.layout import HTML, Div
from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.contrib.humanize.templatetags.humanize import intcomma
from django.core.exceptions import FieldDoesNotExist, FieldError, ValidationError
from django.db.models import BooleanField, Count
from django.forms import CharField, ChoiceField, FileField, ModelChoiceField
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils.safestring import mark_safe
from django_datatables.columns import MenuColumn
from django_datatables.datatables import DatatableTable
from django_datatables.widgets import DataTableReorderWidget
from django_menus.menu import HtmlMenu, MenuItem
from django_modals.fields import FieldEx
from django_modals.form_helpers import HorizontalNoEnterHelper
from django_modals.helper import show_modal
from django_modals.modals import Modal, ModelFormModal
from django_modals.processes import PERMISSION_OFF, PROCESS_EDIT_DELETE
from django_modals.widgets.select2 import Select2, Select2Multiple
from django_modals.widgets.widgets import Toggle

from advanced_report_builder.columns import ReportBuilderNumberColumn
from advanced_report_builder.exceptions import ReportError
from advanced_report_builder.globals import (
    ANNOTATION_CHOICE_AVERAGE_SUM_FROM_COUNT,
    ANNOTATION_CHOICE_SUM,
    PREFIX_TYPE_CUSTOM,
    SINGLE_VALUE_IMAGE_MAX_BYTES,
    SINGLE_VALUE_IMAGE_TYPES,
    DashboardTheme,
    TileFill,
)
from advanced_report_builder.models import ReportOption, ReportQuery, ReportType, SingleValueReport, Target
from advanced_report_builder.record_nav import RecordNavPlugin
from advanced_report_builder.restrict import restricted
from advanced_report_builder.utils import (
    get_forced_theme,
    get_query_js,
    get_report_builder_class,
    get_single_value_icons,
    get_template_type_class,
    target_bar_colour,
    tile_text_colours,
)
from advanced_report_builder.variable_date import VariableDate
from advanced_report_builder.views.datatables.modal import (
    TableFieldForm,
    TableFieldModal,
)
from advanced_report_builder.views.datatables.utils import TableUtilsMixin
from advanced_report_builder.views.helpers import BreakdownModalSizeMixin, QueryBuilderModelForm
from advanced_report_builder.views.modals_base import (
    DashboardReportFlowMixin,
    QueryBuilderModalBase,
    QueryBuilderModalBaseMixin,
    ReportPreviewMixin,
)
from advanced_report_builder.views.query_modal.mixin import MultiQueryModalMixin
from advanced_report_builder.views.targets.utils import TargetUtils
from advanced_report_builder.views.value_base import ValueBaseView


class SingleValueView(ValueBaseView):
    number_field = ReportBuilderNumberColumn
    template_name = 'advanced_report_builder/single_values/report.html'

    def dispatch(self, request, *args, **kwargs):
        self.report = kwargs.get('report')
        self.chart_report = self.report.singlevaluereport
        return super().dispatch(request, *args, **kwargs)

    def report_builder_class(self, base_model):
        report_builder_class = get_report_builder_class(model=base_model, report_type=self.chart_report.report_type)
        return report_builder_class

    def process_query_results(self, base_model, table):
        single_value_type = self.chart_report.single_value_type
        fields = []
        base_model = self.chart_report.get_base_model()
        report_builder_class = self.report_builder_class(base_model)
        if single_value_type == SingleValueReport.SingleValueType.COUNT:
            self._get_count(fields=fields)
        elif single_value_type == SingleValueReport.SingleValueType.SUM:
            self._process_aggregations(
                field=self.chart_report.field,
                report_builder_class=report_builder_class,
                base_model=base_model,
                decimal_places=self.chart_report.decimal_places,
                fields=fields,
                aggregations_type=ANNOTATION_CHOICE_SUM,
            )
        elif single_value_type == SingleValueReport.SingleValueType.COUNT_AND_SUM:
            self._get_count(fields=fields)
            self._process_aggregations(
                field=self.chart_report.field,
                report_builder_class=report_builder_class,
                base_model=base_model,
                decimal_places=self.chart_report.decimal_places,
                fields=fields,
                aggregations_type=ANNOTATION_CHOICE_SUM,
            )
        elif single_value_type == SingleValueReport.SingleValueType.AVERAGE_SUM_FROM_COUNT:
            self._process_aggregations(
                field=self.chart_report.field,
                report_builder_class=report_builder_class,
                base_model=base_model,
                decimal_places=self.chart_report.decimal_places,
                fields=fields,
                aggregations_type=ANNOTATION_CHOICE_AVERAGE_SUM_FROM_COUNT,
            )
        elif single_value_type in [
            SingleValueReport.SingleValueType.AVERAGE_SUM_OVER_TIME,
            SingleValueReport.SingleValueType.AVERAGE_SUM_OVER_TIME_EXCLUDING_WEEKENDS,
        ]:
            exclude_weekdays = None
            if single_value_type == SingleValueReport.SingleValueType.AVERAGE_SUM_OVER_TIME_EXCLUDING_WEEKENDS:
                exclude_weekdays = [1, 7]

            divider = self.get_period_divider(
                annotation_value_choice=self.chart_report.average_scale,
                start_date_type=self.chart_report.average_start_period,
                end_date_type=self.chart_report.average_end_period,
                exclude_weekdays=exclude_weekdays,
            )
            self._process_aggregations(
                field=self.chart_report.field,
                report_builder_class=report_builder_class,
                base_model=base_model,
                decimal_places=self.chart_report.decimal_places,
                fields=fields,
                aggregations_type=ANNOTATION_CHOICE_SUM,
                divider=divider,
            )
        elif single_value_type == SingleValueReport.SingleValueType.PERCENT:
            numerator_filter = None
            denominator_filter = None
            report_query = self.get_report_query(report=self.chart_report)
            if report_query:
                numerator_filter = self.process_filters(search_filter_data=report_query.extra_query, model=base_model)
                denominator_filter = self.process_filters(
                    search_filter_data=report_query.denominator_query, model=base_model
                )

            self._process_percentage(
                numerator_filter=numerator_filter,
                denominator_field=self.chart_report.field,
                numerator_field=self.chart_report.numerator,
                report_builder_class=report_builder_class,
                decimal_places=self.chart_report.decimal_places,
                base_model=base_model,
                fields=fields,
                denominator_filter=denominator_filter,
            )
        elif single_value_type == SingleValueReport.SingleValueType.PERCENT_FROM_COUNT:
            report_query = self.get_report_query(report=self.chart_report)

            numerator_filter = None
            if report_query:
                numerator_filter = self.process_filters(search_filter_data=report_query.extra_query, model=base_model)

            self._process_percentage_from_count(
                numerator_filter=numerator_filter, decimal_places=self.chart_report.decimal_places, fields=fields
            )
        return fields

    def _is_currency_field(self):
        from advanced_report_builder.column_types import CURRENCY_COLUMNS

        field_name = self.chart_report.field
        if not field_name:
            return False
        base_model = self.chart_report.get_base_model()
        report_builder_class = self.report_builder_class(base_model)
        _, col_type_override, _, _ = self.get_field_details(
            base_model=base_model,
            field=field_name,
            report_builder_class=report_builder_class,
        )
        return isinstance(col_type_override, CURRENCY_COLUMNS)

    def get_resolved_prefix(self):
        from advanced_report_builder.globals import PREFIX_TYPE_CUSTOM, PREFIX_TYPE_NONE

        prefix_type = self.chart_report.prefix_type
        if prefix_type == PREFIX_TYPE_NONE:
            return ''
        elif prefix_type == PREFIX_TYPE_CUSTOM:
            return mark_safe(self.chart_report.prefix) if self.chart_report.prefix else ''
        else:
            if self._is_currency_field():
                return self.get_currency_prefix()
            return ''

    def set_prefix(self):
        self.table.prefix = self.get_resolved_prefix()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        self.set_prefix()
        self.table.single_value = self.chart_report
        self.table.enable_links = self.kwargs.get('enable_links')
        self.table.target_data = self.get_target_data()
        self.table.datatable_template = self.get_report_template()
        self.table.breakdown_url = self.get_breakdown_url()
        context['single_value_report'] = self.chart_report
        # A tile (a top report, or any single value on a Grid dashboard) on a dashboard being edited is drawn as it is
        # viewed, its buttons in its corner, so that editing does not change what the dashboard looks like.
        context['tile_edit'] = bool(
            self.enable_edit and self.dashboard_report and self.dashboard_report.shown_as_tile()
        )
        context['tile_colour'], context['tile_fill'] = self.get_tile_colour_and_fill()
        context['tile_text'], context['tile_ink'] = tile_text_colours(
            context['tile_colour'], text_colour=self.get_tile_text_colour()
        )
        target_data = self.table.target_data
        if target_data:
            # Seen on the tile, whatever its colour: not the tile's own colour on a solid one.
            # The bar's own (middle.html); a gauge keeps the target's colour, or none for its red/amber/green.
            target_data['bar_colour'] = target_bar_colour(
                target_data.get('colour') or '008000',
                context['tile_colour'],
                context['tile_fill'],
                context['tile_text'],
            )
        context['tile_icon'] = self.get_tile_icon()
        context['tile_style'] = self.chart_report.template_style or ''
        context['tile_extras'] = self.get_style_extras(context['tile_style'])
        return context

    # ---- the styles beyond Standard and Gauge (template_types.py), drawn by single_values/style_extras.html ----

    def get_style_records(self):
        """The records the tile's value is worked out from: its version's query, its options and the user's
        restrictions, as extra_filters gives the table."""
        base_model = self.chart_report.get_base_model()
        return self.extra_filters(base_model.objects.all()) if base_model else None

    def get_style_extras(self, style):
        try:
            if style == 'progress':
                return self.get_progress_extras()
            if style == 'segments':
                return self.get_segment_extras()
            if style == 'icon_badge':
                return self.get_icon_badge_extras()
        except (FieldError, FieldDoesNotExist, ValueError) as e:
            # A field the style was set up with has gone (or never fitted): show the tile without the extras.
            return {'problem': str(e)}
        return {}

    def get_progress_extras(self):
        """How many out of how many: a Percent from Count's numerator out of all its records, shown as the
        number. Otherwise the tile's own target bar does the job, with the description as its caption."""
        report = self.chart_report
        if report.single_value_type != SingleValueReport.SingleValueType.PERCENT_FROM_COUNT:
            return {'caption': report.description}
        records = self.get_style_records()
        total = records.count()
        report_query = self.get_report_query(report=report)
        numerator_filter = None
        if report_query and report_query.extra_query:
            numerator_filter = self.process_filters(
                search_filter_data=report_query.extra_query, model=report.get_base_model()
            )
        count = records.filter(numerator_filter).count() if numerator_filter else total
        caption = f'{intcomma(count)} of {intcomma(total)}'
        if report.description:
            caption += f' {report.description}'
        return {
            'value': intcomma(count),
            'bar_percentage': round(count * 100 / total, 1) if total else 0,
            'caption': caption,
        }

    # How deep each segment's shade of the tile colour is, first to last.
    SEGMENT_SHADES = (100, 72, 50, 34, 22, 14)

    def get_segment_extras(self):
        """The records split by segment_field: each part's label and count, as a bar and a caption."""
        report = self.chart_report
        if not report.segment_field:
            return {}
        model = report.get_base_model()
        field = model._meta.get_field(report.segment_field)
        counts = self.get_style_records().order_by().values_list(field.attname).annotate(n=Count('pk'))
        counts = {value: n for value, n in counts}
        if field.choices:
            labels = [(value, label) for value, label in field.flatchoices if value in counts]
        elif field.is_relation:
            related = field.related_model.objects.in_bulk([value for value in counts if value is not None])
            labels = [(value, str(related[value])) for value in counts if value in related]
        elif isinstance(field, BooleanField):
            labels = [(value, label) for value, label in ((True, 'Yes'), (False, 'No')) if value in counts]
        else:
            labels = [(value, str(value)) for value in sorted(v for v in counts if v is not None)]
        total = sum(counts[value] for value, _ in labels)
        segments = [
            {
                'label': label,
                'count': counts[value],
                'percentage': round(counts[value] * 100 / total, 2) if total else 0,
                'shade': self.SEGMENT_SHADES[min(index, len(self.SEGMENT_SHADES) - 1)],
            }
            for index, (value, label) in enumerate(labels)
        ]
        caption = ' · '.join(f'{intcomma(seg["count"])} {seg["label"]}' for seg in segments)
        return {'segments': segments, 'caption': caption, 'description': report.description}

    def get_icon_badge_extras(self):
        """The description under the title, and the first record's item_field: "Little Yellow Cottage +30"."""
        report = self.chart_report
        extras = {'description': report.description}
        if report.item_field:
            model = report.get_base_model()
            field = model._meta.get_field(report.item_field)
            records = self.get_style_records()
            if report.item_order_field:
                model._meta.get_field(report.item_order_field)
                order = report.item_order_field if report.item_order_ascending else f'-{report.item_order_field}'
                records = records.order_by(order, 'pk')
            first = records.select_related(*([field.name] if field.is_relation else [])).first()
            if first is not None:
                # A field with choices shows its label, not its stored value.
                display = getattr(first, f'get_{field.name}_display', None) if field.choices else None
                item = display() if display else getattr(first, field.name)
                others = records.count() - 1
                extras['item'] = f'{item} +{intcomma(others)}' if others > 0 else str(item)
        return extras

    # Automatic icons for money, by the currency sign in the value's prefix: names in SINGLE_VALUE_ICONS.
    CURRENCY_ICONS = {'£': 'money_pound', '$': 'money_dollar', '€': 'money_euro'}

    def get_tile_icon(self):
        """The tile's icon: {'classes': Font Awesome classes} or {'image': a data URL}, or None."""
        report = self.chart_report
        icon_type = SingleValueReport.IconType
        if report.icon_type == icon_type.IMAGE:
            return {'image': report.icon_image} if report.icon_image else None
        if report.icon_type == icon_type.CUSTOM:
            return {'classes': report.icon} if report.icon else None
        if report.icon_type == icon_type.LIST:
            name = report.icon_name
        elif report.icon_type == icon_type.AUTOMATIC:
            name = self.automatic_icon_name()
        else:
            return None
        icon = get_single_value_icons().get(name)
        return {'classes': icon[1]} if icon else None

    def automatic_icon_name(self):
        """An icon by what the value is: the currency's for money, then percent, average, count, or a calculator."""
        report = self.chart_report
        prefix = getattr(self.table, 'prefix', None) or ''
        for sign, name in self.CURRENCY_ICONS.items():
            if sign in prefix:
                return name
        value_type = SingleValueReport.SingleValueType
        if report.is_percentage():
            return 'percent'
        if report.single_value_type in (
            value_type.AVERAGE_SUM_FROM_COUNT,
            value_type.AVERAGE_SUM_OVER_TIME,
            value_type.AVERAGE_SUM_OVER_TIME_EXCLUDING_WEEKENDS,
        ):
            return 'trend'
        if report.single_value_type == value_type.COUNT:
            return 'number'
        return 'calculator'

    def get_tile_colour_and_fill(self):
        """The tile's colour: the dashboard's for it, else its showing version's, else its own. And its fill: 'pale'
        (a wash of the colour, the number in it) or 'solid' (the colour, the number in white), as the dashboard says
        or its theme does: Modern is pale, Classic solid."""
        options = (self.dashboard_report.options if self.dashboard_report else None) or {}
        report_query = self.get_report_query(report=self.chart_report)
        colour = (
            options.get('tile_colour')
            or (report_query.colour if report_query is not None else None)
            or self.chart_report.tile_colour
            or '23527c'
        )
        fill = options.get('tile_fill', TileFill.THEME)
        if fill == TileFill.THEME:
            if self.dashboard_report is not None:
                theme = self.dashboard_report.dashboard.effective_theme(self.request)
            else:  # on its own page: the theme every page has, if there is one
                theme = get_forced_theme(self.request)
            fill = TileFill.PALE if theme == DashboardTheme.MODERN else TileFill.SOLID
        return colour, 'pale' if fill == TileFill.PALE else 'solid'

    def get_tile_text_colour(self):
        """The text colour chosen for the tile on this dashboard, if one was: else it's worked out from the tile's
        colour (utils.tile_text_colours), so that it shows up on it."""
        options = (self.dashboard_report.options if self.dashboard_report else None) or {}
        return options.get('tile_text_colour')

    def get_target_data(self):
        report_query = self.get_report_query(report=self.chart_report)
        if report_query is None or report_query.target is None:
            return None

        data = self.table.get_table_array(self.kwargs.get('request'), self.table.get_query())
        if len(data) == 0 or len(data[0]) == 0:
            return None

        target = report_query.target
        target_utils = TargetUtils()
        target_value = target_utils.get_target_value(period_data=self.period_data, target=target)
        if target_value is None:
            return None

        try:
            raw_value = data[0][0]
            value = raw_value if isinstance(raw_value, (float, int)) else float(raw_value.replace(',', ''))
        except (ValueError, TypeError, AttributeError, IndexError):
            return None

        percentage = (value / float(target_value)) * 100
        bar_percentage = min(percentage, 100)

        if target.target_type == Target.TargetType.MONEY:
            prefix = self.get_resolved_prefix()
            target_value = intcomma(f'{float(target_value):.2f}')
            target_value = f'{prefix}{target_value}'
        else:
            if float(target_value).is_integer():
                target_value = str(int(float(target_value)))
            else:
                target_value = f'{float(target_value):.2f}'

        return {
            'target_value': target_value,
            'colour': target.get_colour_from_percentage(percentage=percentage),
            'percentage': percentage,
            'bar_percentage': bar_percentage,
        }

    def get_breakdown_slug(self):
        query_id = self.slug.get(f'query{self.report.pk}')
        if query_id is None and self.dashboard_report is not None:
            query_id = self.slug.get(f'query{self.report.pk}_{self.dashboard_report.pk}')
            if query_id is None:
                query_id = self.dashboard_report.report_query_id
        slug = f'pk-{self.table.single_value.id}-enable_links-{self.table.enable_links}'
        if query_id is not None:
            slug += f'-query{self.report.pk}-{query_id}'

        report_options_data = self.get_report_options_data()
        report_options_dict = report_options_data['report_options_dict']
        for key, value in report_options_dict.items():
            slug += f'-option{key}-{value}'
        return slug

    def get_breakdown_url(self):
        if self.table.single_value.show_breakdown:
            slug = self.get_breakdown_slug()
            return show_modal(
                'advanced_report_builder:single_value_show_breakdown_modal',
                slug,
                href=True,
            )
        return None

    def pod_dashboard_view_menu(self):
        return []

    def edit_report_menu(self, request, chart_report_id, slug_str):
        return [
            MenuItem(
                f'advanced_report_builder:single_value_modal,pk-{chart_report_id}{slug_str}',
                menu_display='Edit',
                font_awesome='fas fa-pencil-alt',
                css_classes=['btn-primary'],
            ),
            *self.duplicate_menu(request=request, report_id=chart_report_id),
        ]


class SingleValueModal(ReportPreviewMixin, DashboardReportFlowMixin, MultiQueryModalMixin, QueryBuilderModalBase):
    then_buttons = ('add_query', 'add_option')
    then_editors = {
        'add_query': 'advanced_report_builder:query_modal',
        'add_option': 'advanced_report_builder:single_value_option_modal',
    }
    template_name = 'advanced_report_builder/single_values/modal.html'
    process = PROCESS_EDIT_DELETE
    permission_delete = PERMISSION_OFF
    model = SingleValueReport
    show_order_by = False
    show_target = True

    widgets = {
        'report_tags': Select2Multiple,
        'show_breakdown': Toggle(attrs={'data-onstyle': 'success', 'data-on': 'YES', 'data-off': 'NO'}),
    }

    def __init__(self, *args, **kwargs):
        self._template_styles = None
        super().__init__(*args, **kwargs)

    @property
    def form_fields(self):
        form_fields = ['name']
        template_styles = self.get_template_styles()
        if len(template_styles) > 1:
            form_fields.append('template_style')

        form_fields += [
            'notes',
            'report_type',
            'report_tags',
            ('single_value_type', {'label': 'Value type'}),
            ('numerator', {'label': 'Numerator field'}),
            'average_scale',
            'average_start_period',
            'average_end_period',
            'field',
            'prefix_type',
            'prefix',
            'tile_colour',
            'font_colour',
            'icon_type',
            'icon_name',
            'icon',
            'description',
            'segment_field',
            'item_field',
            'item_order_field',
            (
                'item_order_ascending',
                {'widget': Toggle(attrs={'data-onstyle': 'success', 'data-on': 'YES', 'data-off': 'NO'})},
            ),
            ('decimal_places', {'field_class': 'col-md-5 col-lg-3 input-group-sm'}),
            'show_breakdown',
            'breakdown_fields',
            ('breakdown_order_by_field', {'label': 'Breakdown order by'}),
            (
                'breakdown_order_by_ascending',
                {
                    'label': 'Breakdown ascending',
                    'widget': Toggle(attrs={'data-onstyle': 'success', 'data-on': 'YES', 'data-off': 'NO'}),
                },
            ),
            ('record_nav', {'widget': Toggle(attrs={'data-onstyle': 'success', 'data-on': 'YES', 'data-off': 'NO'})}),
        ]
        return form_fields

    def get_template_styles(self):
        if self._template_styles is None:
            template_type_class = get_template_type_class()
            self._template_styles = template_type_class.get_template_style_choices(instance_type='singlevaluereport')
        return self._template_styles

    def form_setup(self, form, *_args, **_kwargs):
        if not form.instance.pk:
            form.fields['record_nav'].initial = getattr(settings, 'REPORT_BUILDER_RECORD_NAV_DEFAULT', True)

        template_styles = self.get_template_styles()

        form.add_trigger(
            'single_value_type',
            'onchange',
            [
                {
                    'selector': '#div_id_field',
                    'values': {
                        SingleValueReport.SingleValueType.COUNT: 'hide',
                        SingleValueReport.SingleValueType.PERCENT_FROM_COUNT: 'hide',
                    },
                    'default': 'show',
                },
                {
                    'selector': '#div_id_prefix_type',
                    'values': {
                        SingleValueReport.SingleValueType.COUNT: 'hide',
                        SingleValueReport.SingleValueType.PERCENT_FROM_COUNT: 'hide',
                    },
                    'default': 'show',
                },
                {
                    'selector': '#div_id_numerator',
                    'values': {SingleValueReport.SingleValueType.PERCENT: 'show'},
                    'default': 'hide',
                },
                {
                    'selector': 'label[for=id_field]',
                    'values': {
                        SingleValueReport.SingleValueType.PERCENT: (
                            'html',
                            'Denominator field',
                        )
                    },
                    'default': ('html', 'Field'),
                },
                {
                    'selector': '#div_id_average_scale',
                    'values': {
                        SingleValueReport.SingleValueType.AVERAGE_SUM_OVER_TIME: 'show',
                        SingleValueReport.SingleValueType.AVERAGE_SUM_OVER_TIME_EXCLUDING_WEEKENDS: 'show',
                    },
                    'default': 'hide',
                },
                {
                    'selector': '#div_id_average_start_period',
                    'values': {
                        SingleValueReport.SingleValueType.AVERAGE_SUM_OVER_TIME: 'show',
                        SingleValueReport.SingleValueType.AVERAGE_SUM_OVER_TIME_EXCLUDING_WEEKENDS: 'show',
                    },
                    'default': 'hide',
                },
                {
                    'selector': '#div_id_average_end_period',
                    'values': {
                        SingleValueReport.SingleValueType.AVERAGE_SUM_OVER_TIME: 'show',
                        SingleValueReport.SingleValueType.AVERAGE_SUM_OVER_TIME_EXCLUDING_WEEKENDS: 'show',
                    },
                    'default': 'hide',
                },
            ],
        )

        form.add_trigger(
            'prefix_type',
            'onchange',
            [
                {
                    'selector': '#div_id_prefix',
                    'values': {PREFIX_TYPE_CUSTOM: 'show'},
                    'default': 'hide',
                }
            ],
        )

        self.setup_icon_fields(form)
        self.setup_style_fields(form)

        form.add_trigger(
            'show_breakdown',
            'onchange',
            [
                {
                    'selector': '#div_id_breakdown_fields',
                    'values': {'checked': 'show'},
                    'default': 'hide',
                },
                {
                    'selector': '#div_id_breakdown_order_by_field',
                    'values': {'checked': 'show'},
                    'default': 'hide',
                },
                {
                    'selector': '#div_id_breakdown_order_by_ascending',
                    'values': {'checked': 'show'},
                    'default': 'hide',
                },
                {
                    'selector': '#div_id_record_nav',
                    'values': {'checked': 'show'},
                    'default': 'hide',
                },
            ],
        )

        if 'data' in _kwargs and len(_kwargs['data']) > 0:
            field = _kwargs['data'].get('field')
            numerator = _kwargs['data'].get('numerator')
            report_type_id = _kwargs['data'].get('report_type')
            report_type = get_object_or_404(ReportType, id=report_type_id)
            breakdown_order_by_field = _kwargs['data'].get('breakdown_order_by_field')
        else:
            field = form.instance.field
            report_type = form.instance.report_type
            numerator = form.instance.numerator
            breakdown_order_by_field = form.instance.breakdown_order_by_field

        self.setup_field(
            field_type='number',
            form=form,
            field_name='field',
            selected_field_id=field,
            report_type=report_type,
        )

        self.setup_field(
            field_type='number',
            form=form,
            field_name='numerator',
            selected_field_id=numerator,
            report_type=report_type,
        )

        self.setup_field(
            field_type='order',
            form=form,
            field_name='breakdown_order_by_field',
            selected_field_id=breakdown_order_by_field,
            report_type=report_type,
        )

        form.fields['notes'].widget.attrs['rows'] = 3
        url = reverse(
            'advanced_report_builder:single_value_field_modal',
            kwargs={'slug': 'selector-99999-data-FIELD_INFO-report_type_id-REPORT_TYPE_ID'},
        )

        range_type_choices = VariableDate.RANGE_TYPE_CHOICES
        form.fields['average_start_period'] = ChoiceField(required=False, choices=range_type_choices)
        form.fields['average_end_period'] = ChoiceField(required=False, choices=range_type_choices)
        fields = ['name']

        if len(template_styles) > 1:
            form.fields['template_style'] = ChoiceField(choices=template_styles, required=False)
            fields.append('template_style')

        fields += [
            'notes',
            'report_type',
            'report_tags',
            'single_value_type',
            'numerator',
            'field',
            'average_scale',
            'average_start_period',
            'average_end_period',
            'prefix_type',
            'prefix',
            'tile_colour',
            'font_colour',
            'icon_type',
            'icon_name',
            HTML(self.icon_preview_html()),
            'icon',
            'icon_upload',
            'description',
            'segment_field',
            'item_field',
            'item_order_field',
            'item_order_ascending',
            'decimal_places',
            'show_breakdown',
            FieldEx(
                'breakdown_fields',
                template='advanced_report_builder/select_column.html',
                extra_context={'select_column_url': url, 'command_prefix': ''},
            ),
            'breakdown_order_by_field',
            FieldEx(
                'breakdown_order_by_ascending',
                template='django_modals/fields/label_checkbox.html',
            ),
            FieldEx(
                'record_nav',
                template='django_modals/fields/label_checkbox.html',
            ),
        ]
        self.add_extra_queries(form=form, fields=fields)
        self.add_options(form=form, fields=fields)
        if self.object.id:
            if self.object.single_value_type in [
                SingleValueReport.SingleValueType.PERCENT,
                SingleValueReport.SingleValueType.PERCENT_FROM_COUNT,
            ]:
                self.add_page_command('set_css', selector='.btn-query-edit', prop='display', val='none')
            else:
                self.add_page_command(
                    'set_css',
                    selector='.btn-query-numerator-edit',
                    prop='display',
                    val='none',
                )
        return fields

    def select2_field(self, **kwargs):
        return self.get_fields_for_select2(
            field_type='number',
            report_type=kwargs['report_type'],
            search_string=kwargs.get('search'),
        )

    def select2_numerator(self, **kwargs):
        return self.get_fields_for_select2(
            field_type='number',
            report_type=kwargs['report_type'],
            search_string=kwargs.get('search'),
        )

    def select2_breakdown_order_by_field(self, **kwargs):
        return self.get_fields_for_select2(
            field_type='order',
            report_type=kwargs['report_type'],
            search_string=kwargs.get('search'),
        )

    # noinspection PyUnusedLocal
    def setup_icon_fields(self, form):
        """The icon: a choice from the list (by name), or an image uploaded into the database. Each choice shows only
        the field it needs."""
        icons = get_single_value_icons()
        # Typing Font Awesome's own classes isn't offered: few people know them (an icon the list lacks goes in the
        # REPORT_BUILDER_ICONS setting). A report that already has some keeps the choice, so it still shows its icon.
        if form.instance.icon_type != SingleValueReport.IconType.CUSTOM:
            form.fields['icon_type'].choices = [
                choice for choice in form.fields['icon_type'].choices if choice[0] != SingleValueReport.IconType.CUSTOM
            ]
        # Each choice drawn with its icon, in the list and once chosen (Select2 with the icons as its data).
        icon_list = Select2(attrs={'html_template': self.ICON_OPTION_TEMPLATE})
        icon_list.select_data = [{'id': '', 'text': '-'}] + [
            {'id': name, 'text': label, 'icon': classes} for name, (label, classes) in icons.items()
        ]
        form.fields['icon_name'] = ChoiceField(
            required=False,
            choices=[('', '-'), *[(name, label) for name, (label, _) in icons.items()]],
            label='Choose icon',
            widget=icon_list,
        )
        image = form.instance.icon_image if form.instance.pk else None
        form.fields['icon_upload'] = FileField(
            required=False,
            label='Image',
            help_text=(
                'PNG, JPEG, GIF or WebP, up to 256 KB.' + (' Leave empty to keep the one it has.' if image else '')
            ),
        )
        icon_type = SingleValueReport.IconType
        form.add_trigger(
            'icon_type',
            'onchange',
            [
                {'selector': '#div_id_icon_name', 'values': {icon_type.LIST: 'show'}, 'default': 'hide'},
                {'selector': '#arb_icon_preview', 'values': {icon_type.LIST: 'show'}, 'default': 'hide'},
                {'selector': '#div_id_icon', 'values': {icon_type.CUSTOM: 'show'}, 'default': 'hide'},
                {'selector': '#div_id_icon_upload', 'values': {icon_type.IMAGE: 'show'}, 'default': 'hide'},
            ],
        )

    def setup_style_fields(self, form):
        """The fields of the styles beyond Standard and Gauge, each shown only for the style that uses it. The field
        lists come from the report's model: a new report gets them once it's saved with a report type."""
        model = form.instance.get_base_model() if form.instance.report_type_id else None
        fields = [f for f in model._meta.get_fields() if f.concrete and not f.many_to_many] if model else []

        def label(field):
            return str(field.verbose_name).capitalize()

        split_by = [f for f in fields if f.choices or f.many_to_one or f.get_internal_type() == 'BooleanField']
        shown = [f for f in fields if not f.primary_key]
        form.fields['segment_field'] = ChoiceField(
            required=False, choices=[('', '-'), *[(f.name, label(f)) for f in split_by]], label='Split by'
        )
        form.fields['item_field'] = ChoiceField(
            required=False, choices=[('', '-'), *[(f.name, label(f)) for f in shown]], label='First item'
        )
        form.fields['item_order_field'] = ChoiceField(
            required=False, choices=[('', '-'), *[(f.name, label(f)) for f in shown]], label='First by'
        )
        form.fields[
            'description'
        ].help_text = 'Icon with badge: a line under the title. Progress and Segments: the caption under the bar.'
        form.fields['item_field'].help_text = 'Shown with how many more there are, e.g. "Little Yellow Cottage +30".'
        if 'template_style' in form.fields:
            form.add_trigger(
                'template_style',
                'onchange',
                [
                    {
                        'selector': '#div_id_description',
                        'values': {'icon_badge': 'show', 'progress': 'show', 'segments': 'show'},
                        'default': 'hide',
                    },
                    {'selector': '#div_id_segment_field', 'values': {'segments': 'show'}, 'default': 'hide'},
                    {'selector': '#div_id_item_field', 'values': {'icon_badge': 'show'}, 'default': 'hide'},
                    {'selector': '#div_id_item_order_field', 'values': {'icon_badge': 'show'}, 'default': 'hide'},
                    {'selector': '#div_id_item_order_ascending', 'values': {'icon_badge': 'show'}, 'default': 'hide'},
                ],
            )

    # Select2's template for an icon choice: its icon, then its name (built as elements, so the name isn't markup).
    ICON_OPTION_TEMPLATE = (
        "function (item) { return $('<span>').append("
        "$('<i>').addClass(item.icon || '').css({width: '1.6em', textAlign: 'center', marginRight: '.4em'}), "
        'document.createTextNode(item.text)); }'
    )

    @staticmethod
    def icon_preview_html():
        """The chosen icon from the list, drawn beside it as it changes; and the image the report has, if any."""
        classes = {name: icon_classes for name, (_, icon_classes) in get_single_value_icons().items()}
        return (
            '<div id="arb_icon_preview" class="form-group row"><div class="col-sm-3"></div>'
            '<div class="col-sm-9"><i style="font-size: 2.5rem; color: #62235f;"></i></div></div>'
            '<script>(function () {'
            f'var icons = {json.dumps(classes)};'
            'function show() { $("#arb_icon_preview i").attr("class", icons[$("#id_icon_name").val()] || ""); }'
            '$("#id_icon_name").on("change", show); show();'
            '})();</script>'
        )

    # What an image's first bytes say it is: only these are kept, whatever the browser called the file.
    IMAGE_SIGNATURES = (
        (b'\x89PNG\r\n\x1a\n', 'image/png'),
        (b'\xff\xd8\xff', 'image/jpeg'),
        (b'GIF87a', 'image/gif'),
        (b'GIF89a', 'image/gif'),
    )

    @classmethod
    def image_type(cls, data):
        for signature, content_type in cls.IMAGE_SIGNATURES:
            if data.startswith(signature):
                return content_type
        if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
            return 'image/webp'
        return None

    def clean_icon(self, form, cleaned_data):
        icon_type = SingleValueReport.IconType
        chosen = int(cleaned_data.get('icon_type') or icon_type.NONE)
        upload = cleaned_data.get('icon_upload')
        if upload:
            if upload.size > SINGLE_VALUE_IMAGE_MAX_BYTES:
                form.add_error('icon_upload', 'That image is over 256 KB: please use a smaller one.')
                return
            data = upload.read()
            content_type = self.image_type(data)
            if content_type not in SINGLE_VALUE_IMAGE_TYPES:
                form.add_error('icon_upload', 'Please use a PNG, JPEG, GIF or WebP image.')
                return
            form.instance.icon_image = f'data:{content_type};base64,{base64.b64encode(data).decode()}'
        if chosen == icon_type.IMAGE and not (upload or form.instance.icon_image):
            form.add_error('icon_upload', 'Please choose an image.')
        elif chosen == icon_type.LIST and not cleaned_data.get('icon_name'):
            form.add_error('icon_name', 'Please choose an icon.')
        elif chosen == icon_type.CUSTOM and not cleaned_data.get('icon'):
            form.add_error('icon', 'Please give the Font Awesome classes, e.g. "fas fa-truck".')

    def clean(self, form, cleaned_data):
        self.clean_icon(form, cleaned_data)
        single_value_type = cleaned_data['single_value_type']
        if (
            single_value_type
            not in [
                SingleValueReport.SingleValueType.COUNT,
                SingleValueReport.SingleValueType.PERCENT_FROM_COUNT,
            ]
            and not cleaned_data['field']
        ):
            raise ValidationError('Please select a field')

        if single_value_type == SingleValueReport.SingleValueType.AVERAGE_SUM_OVER_TIME:
            if cleaned_data['average_scale'] is None:
                form.add_error('average_scale', 'Please select a time scale')
            if cleaned_data['average_start_period'] is None:
                form.add_error('average_start_period', 'Please select a start period')
            if cleaned_data['average_end_period'] is None:
                form.add_error('average_end_period', 'Please select a end period')

    def ajax_get_fields(self, **kwargs):
        report_type_id = kwargs['report_type']
        report_builder_fields, base_model = self.get_report_builder_class(report_type_id=report_type_id)
        fields = []
        tables = []
        self._get_fields(
            base_model=base_model,
            fields=fields,
            tables=tables,
            report_builder_class=report_builder_fields,
        )
        return self.command_response('report_fields', data=json.dumps({'fields': fields, 'tables': tables}))

    def add_options(self, form, fields):
        add_query_js = (
            'django_modal.process_commands_lock([{"function": "post_modal", "button": {"button": "add_option"}}])'
        )

        description_add_menu_items = [
            MenuItem(
                add_query_js.replace('"', '&quot;'),
                menu_display='Add Option',
                css_classes='btn btn-primary',
                font_awesome='fas fa-pencil',
                link_type=MenuItem.HREF,
            )
        ]

        menu = HtmlMenu(self.request, 'advanced_report_builder/datatables/onclick_menu.html').add_items(
            *description_add_menu_items
        )
        fields.append(Div(HTML(menu.render()), css_class='form-buttons'))
        if not self.object.id:
            # Not saved yet: no options to list. Adding one saves it first (MultiQueryModalMixin.save_then).
            return
        description_edit_menu_items = self.query_option_menu()

        form.fields['options'] = CharField(
            required=False,
            label='Options',
            widget=DataTableReorderWidget(
                model=ReportOption,
                order_field='order',
                fields=[
                    '_.index',
                    '.id',
                    'name',
                    MenuColumn(
                        column_name='menu',
                        field='id',
                        column_defs={'orderable': False, 'className': 'dt-right'},
                        menu=HtmlMenu(
                            self.request,
                            'advanced_report_builder/datatables/onclick_menu.html',
                        ).add_items(*description_edit_menu_items),
                    ),
                ],
                attrs={'filter': {'report__id': self.object.id}},
            ),
        )
        fields.append('options')

    def button_add_option(self, **_kwargs):
        if not self.object.id:
            return self.save_then('add_option')
        slug = self.get_query_slug(f'report_id-{self.object.id}', **_kwargs)
        url = reverse(
            'advanced_report_builder:single_value_option_modal',
            kwargs={'slug': slug},
        )
        return self.command_response('show_modal', modal=url)

    def button_edit_option(self, **_kwargs):
        query_id = _kwargs['query_id'][1:]
        slug = self.get_query_slug(f'pk-{query_id}', **_kwargs)
        url = reverse(
            'advanced_report_builder:single_value_option_modal',
            kwargs={'slug': slug},
        )
        return self.command_response('show_modal', modal=url)

    @staticmethod
    def query_option_menu():
        edit_query_js = get_query_js('edit_option', 'query_id')

        description_edit_menu_items = [
            MenuItem(
                edit_query_js.replace('"', '&quot;'),
                menu_display='Edit',
                css_classes='btn btn-sm btn-outline-dark',
                font_awesome='fas fa-pencil',
                link_type=MenuItem.HREF,
            ),
        ]
        return description_edit_menu_items

    def button_add_query(self, **_kwargs):
        if not self.object.id:
            return self.save_then_add_query()
        single_value_type = _kwargs['single_value_type']
        if single_value_type == '' or int(single_value_type) not in [
            SingleValueReport.SingleValueType.PERCENT,
            SingleValueReport.SingleValueType.PERCENT_FROM_COUNT,
        ]:
            return super().button_add_query(**_kwargs)
        else:
            slug = self.get_query_slug(f'report_id-{self.object.id}', **_kwargs)
            url = reverse(
                'advanced_report_builder:single_value_numerator_modal',
                kwargs={'slug': slug},
            )
            return self.command_response('show_modal', modal=url)

    def button_edit_query(self, **_kwargs):
        single_value_type = _kwargs['single_value_type']
        if single_value_type == '' or int(single_value_type) not in [
            SingleValueReport.SingleValueType.PERCENT,
            SingleValueReport.SingleValueType.PERCENT_FROM_COUNT,
        ]:
            return super().button_edit_query(**_kwargs)
        else:
            query_id = _kwargs['query_id'][1:]
            slug = self.get_query_slug(f'pk-{query_id}', **_kwargs)
            url = reverse(
                'advanced_report_builder:single_value_numerator_modal',
                kwargs={'slug': slug},
            )
            return self.command_response('show_modal', modal=url)

    def query_fields(self):
        return ['name', ('target__name', {'title': 'Target Name'})]

    def form_valid(self, form):
        org_id = self.object.pk if hasattr(self, 'object') else None
        created = org_id is None
        instance = form.save(commit=False)
        instance._current_user = self.request.user
        instance.save()

        url_name = getattr(settings, 'REPORT_BUILDER_DETAIL_URL_NAME', '')
        if created and getattr(self, '_then', None):
            # Saved so that a version or an option can be added: reopened on it, as a draft (save_then).
            self.modal_redirect(
                self.request.resolver_match.view_name,
                slug=f'pk-{self.object.id}-new-True',
            )
        elif url_name and (created or self.slug.get('new')):
            url = reverse(url_name, kwargs={'slug': self.object.slug})
            self.add_command('redirect', url=url)
        if not self.response_commands:
            self.add_command('reload')

        return self.command_response()


class SingleValueShowBreakdownModal(BreakdownModalSizeMixin, TableUtilsMixin, Modal):
    button_container_class = 'text-center'
    breakdown_size_setting = 'REPORT_BUILDER_SINGLE_VALUE_BREAKDOWN_MODAL_SIZE'

    def modal_title(self):
        return self.table_report.name

    def add_table(self, base_model):
        return DatatableTable(view=self, model=base_model)

    def setup_table(self):
        single_value_report = get_object_or_404(SingleValueReport, pk=self.slug['pk'])
        self.kwargs['enable_links'] = self.slug['enable_links'] == 'True'
        self.table_report = single_value_report
        self.report = single_value_report
        base_model = single_value_report.get_base_model()
        table = self.add_table(base_model=base_model)
        table.extra_filters = restricted(self, self.extra_filters)
        table_fields = single_value_report.breakdown_fields
        report_builder_class = get_report_builder_class(model=base_model, report_type=self.table_report.report_type)
        fields_used = set()
        fields_map = {}
        try:
            self.process_query_results(
                report_builder_class=report_builder_class,
                table=table,
                base_model=base_model,
                fields_used=fields_used,
                fields_map=fields_map,
                table_fields=table_fields,
            )
        except (FieldError, FieldDoesNotExist) as e:
            raise ReportError(e)
        self.apply_order_by(
            table=table,
            order_by_field=single_value_report.breakdown_order_by_field,
            ascending=single_value_report.breakdown_order_by_ascending,
            fields_used=fields_used,
            fields_map=fields_map,
            base_model=base_model,
            report_builder_class=report_builder_class,
        )
        table.ajax_data = False
        table.table_options['pageLength'] = 25
        table.table_options['bStateSave'] = False
        if single_value_report.record_nav:
            table.add_plugin(RecordNavPlugin, self.modal_title())
        return table

    def modal_content(self):
        table = self.setup_table()
        return table.render()


class SingleValueTableFieldForm(TableFieldForm):
    cancel_class = 'btn-secondary modal-cancel'


class SingleValueTableFieldModal(TableFieldModal):
    form_class = SingleValueTableFieldForm


class QueryNumeratorForm(QueryBuilderModelForm):
    cancel_class = 'btn-secondary modal-cancel'

    class Meta:
        model = ReportQuery
        fields = ['name', 'query', 'extra_query', 'target']

    def setup_modal(self, *args, **kwargs):
        self.fields['extra_query'].label = 'Numerator'
        self.fields['target'] = ModelChoiceField(queryset=Target.objects.all(), widget=Select2, required=False)
        super().setup_modal(*args, **kwargs)


class QueryNumeratorModal(QueryBuilderModalBaseMixin, ModelFormModal):
    model = ReportQuery
    process = PROCESS_EDIT_DELETE
    permission_delete = PERMISSION_OFF
    form_class = QueryNumeratorForm
    helper_class = HorizontalNoEnterHelper
    ajax_commands = ['datatable', 'button']

    template_name = 'advanced_report_builder/extra_query_modal.html'
    no_header_x = True

    def __init__(self, *args, **kwargs):
        self._base_and_class = None
        super().__init__(*args, **kwargs)

    def post_save(self, created, form):
        self.add_command({'function': 'save_query_builder_id_extra_query'})
        return self.command_response('close')

    def form_setup(self, form, *_args, **_kwargs):
        fields = [
            'name',
            'target',
            FieldEx('query', template='advanced_report_builder/query_builder.html'),
            FieldEx('extra_query', template='advanced_report_builder/query_builder.html'),
        ]

        return fields

    def ajax_get_query_builder_fields(self, **kwargs):
        field_auto_id = kwargs['field_auto_id']
        report_type_id = self.slug['report_type']
        query_builder_filters = self.get_query_builder_report_type_field(report_type_id=report_type_id)
        return self.command_response(f'query_builder_{field_auto_id}', data=json.dumps(query_builder_filters))

    def get_report_builder_base_and_class(self):
        if self._base_and_class is None:
            self._base_and_class = self.get_report_builder_class(report_type_id=self.slug['report_type'])
        return self._base_and_class

    def get_report_type(self):
        return self.slug['report_type']

    def form_valid(self, form):
        org_id = self.object.pk if hasattr(self, 'object') else None
        instance = form.save(commit=False)
        instance._current_user = self.request.user
        instance.save()
        self.post_save(created=org_id is None, form=form)
        if not self.response_commands:
            self.add_command('reload')
        return self.command_response()


class SingleValueOptionModal(QueryBuilderModalBaseMixin, ModelFormModal):
    model = ReportOption
    form_fields = ['name', 'field']
    process = PROCESS_EDIT_DELETE
    permission_delete = PERMISSION_OFF

    def form_setup(self, form, *_args, **_kwargs):
        self.setup_field(
            field_type='include_names',
            form=form,
            field_name='field',
            selected_field_id=self.object.field,
            report_type=self.object.report.report_type,
        )

    def select2_field(self, **kwargs):
        return self.get_fields_for_select2(
            field_type='include_names',
            report_type=kwargs['report_type'],
            search_string=kwargs.get('search'),
        )

    def form_valid(self, form):
        org_id = self.object.pk if hasattr(self, 'object') else None
        instance = form.save(commit=False)
        report_type = self.object.report.report_type
        base_model = report_type.content_type.model_class()
        report_builder_class = get_report_builder_class(model=base_model, report_type=report_type)
        _fields = []
        self.get_field_display_value(
            field_type='include_names',
            fields_values=_fields,
            base_model=base_model,
            report_builder_class=report_builder_class,
            selected_field_value=instance.field,
            for_select2=False,
        )
        data = _fields[0]
        app_label, model_name, report_builder_class_name = data['include']['model'].split('.')

        content_type = ContentType.objects.get(app_label=app_label, model=model_name.lower())
        instance.content_type = content_type
        instance.report_builder_class_name = report_builder_class_name
        instance.save()
        self.post_save(created=org_id is None, form=form)
        if not self.response_commands:
            self.add_command('reload')
        return self.command_response()
