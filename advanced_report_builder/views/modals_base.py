import copy
import json

from crispy_forms.layout import HTML
from django.conf import settings
from django.db import transaction
from django.forms import BooleanField, JSONField
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from django_modals.modals import ModelFormModal
from django_modals.widgets.select2 import Select2
from django_modals.widgets.widgets import Toggle

from advanced_report_builder.column_types import NUMBER_FIELDS
from advanced_report_builder.field_types import FieldTypes
from advanced_report_builder.field_utils import ReportBuilderFieldUtils
from advanced_report_builder.globals import DashboardTheme, FieldType
from advanced_report_builder.models import Dashboard, DashboardReport, ReportQuery, ReportType
from advanced_report_builder.permissions import EditReportsPermissionMixin
from advanced_report_builder.utils import (
    get_forced_theme,
    get_report_builder_class,
    get_template_type_class,
    get_view_type_class,
)


class QueryBuilderModalBaseMixin(EditReportsPermissionMixin, ReportBuilderFieldUtils):
    @staticmethod
    def get_report_builder_class(report_type_id):
        if not report_type_id:
            return None, None

        report_type = get_object_or_404(ReportType, pk=report_type_id)
        base_model = report_type.content_type.model_class()
        report_builder_class = get_report_builder_class(model=base_model, report_type=report_type)
        return report_builder_class, base_model

    def get_query_builder_report_type_field(self, report_type_id):
        report_builder_class, base_model = self.get_report_builder_class(report_type_id=report_type_id)
        if report_builder_class is None:
            # noinspection PyUnresolvedReferences
            return self.command_response()
        return self.get_query_builder_fields(base_model=base_model, report_builder_class=report_builder_class)

    def get_query_builder_fields(self, base_model, report_builder_class):
        """The query builder's filters for a report builder, each field once.

        A field can be offered twice (its own and again through an include of the same model), and the query
        builder refuses a list with an id in it twice and draws nothing.
        """
        query_builder_filters = []
        self._get_query_builder_fields(
            base_model=base_model,
            query_builder_filters=query_builder_filters,
            report_builder_class=report_builder_class,
        )

        seen_ids = set()
        unique_filters = []
        for f in query_builder_filters:
            if f['id'] not in seen_ids:
                seen_ids.add(f['id'])
                unique_filters.append(f)
        return unique_filters

    def _get_query_builder_fields(
        self,
        base_model,
        query_builder_filters,
        report_builder_class,
    ):
        field_types = FieldTypes()
        field_results = []
        field_results_types = {
            FieldType.NULL_FIELD: {},
            FieldType.ABSTRACT_USER: {},
            FieldType.FILTER_FOREIGN_KEY: {},
            FieldType.STRING: {},
            FieldType.NUMBER: {},
            FieldType.BOOLEAN: {},
            FieldType.DATE: {},
            FieldType.MANY_TO_MANY: {},
        }
        field_types.get_field_types(
            field_results=field_results,
            field_results_types=field_results_types,
            base_model=base_model,
            report_builder_class=report_builder_class,
        )

        field_types.get_filters(
            fields=field_results, query_builder_filters=query_builder_filters, field_results_types=field_results_types
        )

    def ajax_get_fields(self, **kwargs):
        report_type_id = kwargs['report_type']
        report_builder_class, base_model = self.get_report_builder_class(report_type_id=report_type_id)
        fields = []
        tables = []
        self._get_fields(
            base_model=base_model,
            fields=fields,
            tables=tables,
            report_builder_class=report_builder_class,
            field_types=NUMBER_FIELDS,
            extra_fields=report_builder_class.extra_chart_field,
        )
        return self.command_response('report_fields', data=json.dumps({'fields': fields, 'tables': tables}))

    def get_fields_for_select2(self, field_type, report_type, search_string):
        fields = []
        if report_type != '':
            report_builder_fields, base_model = self.get_report_builder_class(report_type_id=report_type)
            fields = []
            if field_type == 'date':
                self._get_date_fields(
                    base_model=base_model,
                    fields=fields,
                    report_builder_class=report_builder_fields,
                    search_string=search_string,
                )
            elif field_type == 'number':
                self._get_number_fields(
                    base_model=base_model,
                    fields=fields,
                    report_builder_class=report_builder_fields,
                    search_string=search_string,
                )
            elif field_type == 'link':
                self._get_column_link_fields(
                    base_model=base_model,
                    fields=fields,
                    report_builder_class=report_builder_fields,
                    search_string=search_string,
                )
            elif field_type == 'colour':
                self._get_colour_fields(
                    base_model=base_model,
                    fields=fields,
                    report_builder_class=report_builder_fields,
                    search_string=search_string,
                )
            elif field_type == 'all':
                self._get_fields(
                    base_model=base_model,
                    fields=fields,
                    report_builder_class=report_builder_fields,
                    for_select2=True,
                    search_string=search_string,
                )
            elif field_type in ('order', 'django_order'):
                self._get_fields(
                    base_model=base_model,
                    fields=fields,
                    report_builder_class=report_builder_fields,
                    for_select2=True,
                    search_string=search_string,
                    show_order_by_fields=True,
                    must_have_django_field=field_type == 'django_order',
                )
            elif field_type == 'include_names':
                self._get_include_names(
                    base_model=base_model,
                    fields=fields,
                    report_builder_class=report_builder_fields,
                    search_string=search_string,
                )

        return JsonResponse({'results': fields})

    def setup_field(self, field_type, form, field_name, selected_field_id, report_type):
        _fields = []
        if selected_field_id:
            form.fields[field_name].initial = selected_field_id
            base_model = report_type.content_type.model_class()
            report_builder_class = get_report_builder_class(model=base_model, report_type=report_type)
            self.get_field_display_value(
                field_type=field_type,
                fields_values=_fields,
                base_model=base_model,
                report_builder_class=report_builder_class,
                selected_field_value=selected_field_id,
                for_select2=True,
            )

        form.fields[field_name].widget = Select2(attrs={'ajax': True})
        form.fields[field_name].widget.select_data = _fields


class ReportPreviewMixin:
    """A live preview beside a report's editor (report_preview.html): the report drawn by its own view from what is in
    the form now, without saving it, redrawn a moment after each change. A report that hasn't been saved yet has one
    too: it's saved for the preview inside a transaction that's rolled back, so its view has a report to draw.

    It goes first in a report modal's bases, beside DashboardReportFlowMixin."""

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        form_setup = kwargs.get('form_setup')

        def setup_with_preview(form, *args, **setup_kwargs):
            layout = form_setup(form, *args, **setup_kwargs) if form_setup else None
            if layout is None:
                return layout
            versions = []
            if form.instance.pk:
                versions = list(ReportQuery.objects.filter(report_id=form.instance.pk).order_by('order', 'pk'))
            html = render_to_string('advanced_report_builder/report_preview.html', {'versions': versions})
            return [HTML(html), *layout]

        kwargs['form_setup'] = setup_with_preview
        return kwargs

    def ajax_preview(self, preview_version=None, **_kwargs):
        """Posted by report_preview.html with the form as it is (and the version chosen beside it): the preview, and its
        state line back to normal."""
        # arb_preview (report_preview.html): its libraries loaded first, then the preview drawn.
        self.add_command('arb_preview', selector='#arb-report-preview-body', html=self.preview_html(preview_version))
        self.add_command('html', selector='#arb-report-preview-state', html='as it will look, from the form')
        return self.command_response()

    def preview_html(self, version_id=None):
        """The report's own view, given the form's unsaved report: nothing is written."""
        form = self.get_form()
        if 'name' in form.fields:
            # Drawn as it will look, name or not: a report is named when it's saved, not to be previewed.
            form.fields['name'].required = False
        if not form.is_valid():
            problems = '; '.join(f'{name}: {" ".join(errors)}' for name, errors in form.errors.items())
            return format_html(
                '<p class="text-muted">The preview shows once the form has no errors ({}).</p>', problems
            )
        report = form.save(commit=False)
        request = copy.copy(self.request)
        request.method = 'GET'
        try:
            with transaction.atomic():
                if not report.pk:
                    # A new report: saved only so that its view has a report to draw (its id, slug and type), and
                    # rolled back with everything else below. Not announced (model_report_save): it isn't saved.
                    report._current_user = self.request.user
                    report._preview_only = True
                    name = report.name
                    report.name = name or 'preview'  # its slug is made from its name
                    report.save()
                    report.name = name
                    form.save_m2m()
                html = self.render_preview(request, report, version_id)
                transaction.set_rollback(True)  # in case anything the view does would write
        except Exception as e:  # a preview never gets in the way of editing
            return format_html('<p class="text-muted">No preview: {}</p>', getattr(e, 'value', None) or e)
        if html is None:
            return ''
        return format_html('<div class="arb-report-page {}">{}</div>', self.preview_theme_class(), mark_safe(html))

    def render_preview(self, request, report, version_id):
        # Every report view reaches its report through the parent's link to it (report.barchartreport): point that
        # link at this unsaved copy, rather than the saved one it would load.
        setattr(report, report.instance_type, report)
        view = get_view_type_class().views.get(report.instance_type)
        if view is None:
            return None
        template = get_template_type_class().get_template_name_from_instance_type(
            instance_type=report.instance_type, template_style=report.template_style
        )
        return view.as_view()(
            request,
            slug=self.preview_slug(report, version_id),
            report=report,
            enable_links=False,
            output_type_template=template,
            preview=True,
        ).rendered_content

    @staticmethod
    def preview_slug(report, version_id):
        """The slug its view reads the version from, as its Version menu sets it: query<report>-<version>. Only one of
        its own versions; any other, or none, leaves the view to its first."""
        slug = f'pk-{report.slug}'
        ours = str(version_id or '').isdigit() and ReportQuery.objects.filter(report_id=report.pk, pk=int(version_id))
        if ours and ours.exists():
            slug += f'-query{report.pk}-{int(version_id)}'
        return slug

    def preview_theme_class(self):
        """The theme it will be seen in: its dashboard's, opened from one; else the one every page has, if any."""
        dashboard_id = self.slug.get('dashboard')
        dashboard = Dashboard.objects.filter(pk=dashboard_id).first() if dashboard_id else None
        theme = dashboard.effective_theme(self.request) if dashboard else get_forced_theme(self.request)
        return DashboardTheme.css_class(theme) if theme else ''


class DashboardReportFlowMixin:
    """A report's modal opened from a dashboard (its slug has dashboard-<id>): Add Report there, or Edit report.

    - It offers Shared, off for a new report: whether it's also in the list of reports. Opened anywhere else it doesn't,
      and a new report is shared (the model's default).
    - A new report goes onto the dashboard, and saving it reloads the dashboard rather than going to the report's page.
    - The dashboard goes along when the modal reopens itself on a new report for its next step.

    The report modals save in their own ways, so it works at the steps they all pass through: the form's clean (before
    any of them saves) sets Shared, and the command each gives once it has saved (reopen itself, go to the report's
    page, reload) puts a new report on the dashboard.
    """

    @property
    def dashboard_id(self):
        return self.slug.get('dashboard')

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        if not self.dashboard_id:
            return kwargs
        form_setup = kwargs.get('form_setup')

        def setup_with_shared(form, *args, **setup_kwargs):
            layout = form_setup(form, *args, **setup_kwargs) if form_setup else None
            warning = self.used_elsewhere_warning(form.instance)
            if warning and layout is not None:
                layout = [HTML(warning), *layout]
            if not self.shared_option_allowed(form.instance):
                return layout
            form.fields['shared'] = BooleanField(
                required=False,
                initial=bool(form.instance.pk and form.instance.shared),
                label='Shared',
                help_text='Also in the list of reports. Not shared, it is only on its dashboards.',
                widget=Toggle(attrs={'data-onstyle': 'success', 'data-on': 'YES', 'data-off': 'NO'}),
            )
            if layout is None:
                return None  # the form lays out all its fields itself, Shared among them
            return [*layout, 'shared']

        kwargs['form_setup'] = setup_with_shared

        clean = kwargs.get('clean')

        def clean_with_shared(form, cleaned_data):
            if clean:
                clean(form, cleaned_data)
            if 'shared' in cleaned_data:
                form.instance.shared = bool(cleaned_data['shared'])

        kwargs['clean'] = clean_with_shared
        return kwargs

    def used_elsewhere_warning(self, report):
        """Editing a report from a dashboard changes it wherever else it's used: say where, at the top."""
        if not report.pk:
            return None
        other_dashboards = list(
            Dashboard.objects.filter(dashboardreport__report_id=report.pk)
            .exclude(id=self.dashboard_id)
            .distinct()
            .values_list('name', flat=True)
        )
        places = []
        if report.shared:
            places.append('the list of reports')
        if other_dashboards:
            shown = ', '.join(f'“{name}”' for name in other_dashboards[:5])
            more = f' and {len(other_dashboards) - 5} more' if len(other_dashboards) > 5 else ''
            places.append(f'{"dashboard" if len(other_dashboards) == 1 else "dashboards"} {shown}{more}')
        if not places:
            return None
        return format_html(
            '<div class="alert alert-warning" role="alert"><i class="fas fa-exclamation-triangle mr-1"></i>'
            '<strong>This report is also in {}.</strong> Changes here change it there too. To change it only for '
            'this dashboard, use its settings on the dashboard (Edit) instead.</div>',
            ' and '.join(places),
        )

    def shared_option_allowed(self, report):
        """Shared is offered for a new report, or one only on this dashboard (any number of times, say with different
        versions). Not for one on another dashboard too: it can't be on two dashboards and in neither's list of
        reports alone, so it stays as it is."""
        if not report.pk:
            return True
        return not DashboardReport.objects.filter(report_id=report.pk).exclude(dashboard_id=self.dashboard_id).exists()

    def add_to_dashboard(self):
        """Once the report is saved: on the dashboard it was made from, if it isn't already."""
        report = getattr(self, 'object', None)
        if not (self.dashboard_id and report is not None and report.pk):
            return
        if not DashboardReport.objects.filter(dashboard_id=self.dashboard_id, report_id=report.pk).exists():
            DashboardReport.objects.create(dashboard_id=self.dashboard_id, report_id=report.pk)

    def modal_redirect(self, modal_name, slug='-'):
        self.add_to_dashboard()
        if self.dashboard_id and f'dashboard-{self.dashboard_id}' not in slug:
            slug = f'{slug}-dashboard-{self.dashboard_id}' if slug != '-' else f'dashboard-{self.dashboard_id}'
        return super().modal_redirect(modal_name, slug=slug)

    def add_command(self, function_name, **kwargs):
        # From a dashboard, finishing a new report goes back to the dashboard, not to the report's page.
        # (command_response goes through here too.)
        if self.dashboard_id and function_name in ('redirect', 'reload'):
            self.add_to_dashboard()
        if self.dashboard_id and function_name == 'redirect':
            return super().add_command('reload')
        return super().add_command(function_name, **kwargs)


class QueryBuilderModalBase(QueryBuilderModalBaseMixin, ModelFormModal):
    size = 'xl'

    def __init__(self, *args, **kwargs):
        self.report_query = None
        self.show_query_name = False
        super().__init__(*args, **kwargs)

    def ajax_get_query_builder_fields(self, **kwargs):
        report_type_id = kwargs['report_type']

        field_auto_id = kwargs['field_auto_id']
        if report_type_id:
            query_builder_filters = self.get_query_builder_report_type_field(report_type_id=report_type_id)

            return self.command_response(f'query_builder_{field_auto_id}', data=json.dumps(query_builder_filters))
        else:
            return self.command_response()

    def add_query_data(self, form):
        form.fields['extra_query_data'] = JSONField(required=False, label='Numerator filter')
        if self.object.id:
            query_id = self.slug.get('query_id')
            if query_id:
                self.report_query = get_object_or_404(ReportQuery, id=query_id)
            else:
                self.report_query = self.object.reportquery_set.first()
            if self.report_query:
                form.fields['extra_query_data'].initial = self.report_query.extra_query

    def form_valid(self, form):
        org_id = self.object.id if hasattr(self, 'object') else None
        chart_report = form.save(commit=False)
        chart_report._current_user = self.request.user
        chart_report.save()
        form.save_m2m()

        self.post_save(created=org_id is None, form=form)
        if not self.response_commands:
            url_name = getattr(settings, 'REPORT_BUILDER_DETAIL_URL_NAME', '')
            if org_id is None and url_name:
                url = reverse(url_name, kwargs={'slug': chart_report.slug})
                self.add_command('redirect', url=url)
            else:
                self.add_command('reload')
        return self.command_response()
