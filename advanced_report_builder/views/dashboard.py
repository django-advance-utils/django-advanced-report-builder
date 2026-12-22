import copy

from ajax_helpers.mixins import AjaxHelpers
from crispy_forms.layout import HTML, Div, Fieldset
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import F, Q
from django.forms import ChoiceField, IntegerField, ModelChoiceField
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils.html import format_html
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.generic import TemplateView
from django_datatables.columns import ColumnNameError
from django_menus.menu import MenuMixin
from django_modals.forms import CrispyForm
from django_modals.helper import modal_button, modal_button_method
from django_modals.modals import FormModal, Modal, ModelFormModal
from django_modals.processes import (
    PERMISSION_DISABLE,
    PERMISSION_OFF,
    PROCESS_DELETE,
    PROCESS_EDIT_DELETE,
)
from django_modals.widgets.select2 import Select2
from django_modals.widgets.widgets import Toggle

from advanced_report_builder.duplicate import DuplicateReport
from advanced_report_builder.exceptions import ReportError
from advanced_report_builder.form_utils import PercentageWidget
from advanced_report_builder.globals import (
    FONT_SIZE_MAX,
    FONT_SIZE_MIN,
    GRID_COLUMNS,
    GRID_DEFAULT_HEIGHT,
    GRID_DEFAULT_HEIGHTS,
    GRID_FIT_TYPES,
    NEW_REPORT_TYPES,
    REPORT_EDIT_MODALS,
    DashboardLayout,
    DisplayOption,
    DisplaySizeOption,
    FontSize,
)
from advanced_report_builder.models import (
    Dashboard,
    DashboardReport,
    MultiValueReport,
    Report,
    ReportQuery,
)
from advanced_report_builder.permissions import EditReportsPermissionMixin, may_edit_reports, modal_permitted
from advanced_report_builder.restrict import restrict_queryset
from advanced_report_builder.utils import (
    get_forced_theme,
    get_report_builder_class,
    get_template_type_class,
    get_view_type_class,
    split_slug,
    try_int,
)


class ViewDashboardBase(AjaxHelpers, MenuMixin, TemplateView):
    model = Dashboard
    enable_edit = True
    enable_links = True
    custom_views = {}
    views_overrides = {}
    ajax_commands = ['button', 'select2', 'ajax']

    def __init__(self, *args, **kwargs):
        self.dashboard = None
        self._view_type_class = None
        super().__init__(*args, **kwargs)

    def redirect_url(self, dashboard):
        """used if the slug changes"""
        raise Http404

    def dashboard_not_found(self):
        raise Http404

    def get_dashboard(self):
        slug = split_slug(self.kwargs['slug'])
        dashboard = self.model.objects.filter(slug=slug['pk']).first()
        if dashboard is None:
            dashboard = self.model.objects.filter(slug_alias=slug['pk']).first()
            if dashboard is None:
                return {'redirect': self.dashboard_not_found()}
            else:
                redirect_url = self.redirect_url(dashboard=dashboard)
                if redirect_url:
                    return {'redirect': redirect_url}
        return {'dashboard': dashboard}

    def dispatch(self, request, *args, **kwargs):
        dashboard_data = self.get_dashboard()
        if 'redirect' in dashboard_data:
            return dashboard_data['redirect']
        else:
            self.dashboard = dashboard_data.get('dashboard')
        return super().dispatch(request, *args, **kwargs)

    def get_view_types_class(self):
        if self._view_type_class is None:
            self._view_type_class = get_view_type_class()
        return self._view_type_class

    @staticmethod
    def get_top_report_class(reports):
        count = len(reports)

        # Choose a sensible default layout based on count
        # Try 3 per row if evenly divisible, otherwise 4
        per_row, remainder = divmod(count, 3)
        if remainder == 0:
            display_value = DisplayOption.THREE_PER_ROW.value
        elif count % 4 == 0:
            display_value = DisplayOption.FOUR_PER_ROW.value
        elif count == 2:
            display_value = DisplayOption.TWO_PER_ROW.value
        elif count == 1:
            display_value = DisplayOption.ONE_PER_ROW.value
        else:
            display_value = DisplayOption.THREE_PER_ROW.value  # default fallback

        return DisplayOption.css_class(display_value)

    def has_dashboard_permission(self):
        """You can over override this to check if the user has permission to view the dashboard.
        If return false 'dashboard_no_permission' will be called"""
        return True

    def dashboard_no_permission(self):
        raise Http404

    def has_report_got_permission(self, report):
        """You can over override this to check if the user has permission to view the report.
        If return false 'report_no_permission' will be called"""
        return True

    def report_no_permission(self, dashboard_report, reports):
        pass

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['dashboard'] = self.dashboard

        if not self.has_dashboard_permission():
            return self.dashboard_no_permission()

        top_reports = []
        reports = []
        for dashboard_report in self.dashboard.dashboardreport_set.all():
            if self.has_report_got_permission(report=dashboard_report.report):
                report_view = self.get_view(report=dashboard_report.report)
                extra_class_name = report_view().get_dashboard_class(report=dashboard_report.report)
                try:
                    report_data = self.call_view(
                        dashboard_report=dashboard_report, report_view=report_view
                    ).rendered_content
                    report = {
                        'render': report_data,
                        'name': dashboard_report.report.name,
                        'id': dashboard_report.id,
                        'class': dashboard_report.get_class(extra_class_name=extra_class_name),
                    }
                except (ReportError, ColumnNameError) as e:
                    report = self.call_error_view(
                        dashboard_report=dashboard_report, extra_class_name=extra_class_name, error_message=e.value
                    )
                report['render'] = self.wrap_report(dashboard_report=dashboard_report, render=report['render'])
                report['dashboard_report'] = dashboard_report
                if dashboard_report.top:
                    top_reports.append(report)
                else:
                    reports.append(report)

            else:
                self.report_no_permission(dashboard_report=dashboard_report, reports=reports)

        context['top_reports'] = top_reports
        context['top_reports_class'] = self.get_top_report_class(top_reports)

        context['reports'] = reports
        context['enable_edit'] = self.enable_edit
        # A Grid dashboard: one list, the top reports first, each with its box (dashboard/grid.html).
        context['dashboard_grid'] = self.dashboard.layout == DashboardLayout.GRID
        if context['dashboard_grid']:
            context['grid_reports'] = self.place_on_grid(top_reports=top_reports, reports=reports)
        # For the element around the dashboard's reports: dashboard/css/dashboard.css styles them by it.
        context['dashboard_theme_class'] = self.dashboard.theme_class(self.request)
        return context

    def place_on_grid(self, top_reports, reports):
        """Each report's box on the grid, as report['grid'] (x, y, w, h). One that has been moved or resized keeps its
        own; the rest are placed as they are in Rows (each its share of a row, Large double, reports that were along
        the top in a row first), after the ones with their own, each as tall as what it shows needs. gridstack moves
        boxes up to fill gaps, as in Rows."""
        top_class_width = {
            DisplayOption.css_class(value): GRID_COLUMNS // value
            for value in (
                DisplayOption.ONE_PER_ROW,
                DisplayOption.TWO_PER_ROW,
                DisplayOption.THREE_PER_ROW,
                DisplayOption.FOUR_PER_ROW,
            )
        }
        # A report this user may not see is shown by the host's report_no_permission, which may not have given its
        # entry the DashboardReport: found by its id if it has one; else it takes the default box.
        by_id = {dashboard_report.id: dashboard_report for dashboard_report in self.dashboard.dashboardreport_set.all()}
        for report in top_reports + reports:
            if report.get('dashboard_report') is None:
                report['dashboard_report'] = by_id.get(report.get('id'))
        sharing = [r for r in top_reports if not (r['dashboard_report'] and r['dashboard_report'].own_top_width())]
        top_width = top_class_width.get(self.get_top_report_class(sharing), 4)
        placed = [r for r in top_reports + reports if r['dashboard_report'] and r['dashboard_report'].grid_w]
        bottom = max(
            (
                (r['dashboard_report'].grid_y or 0) + (r['dashboard_report'].grid_h or GRID_DEFAULT_HEIGHT)
                for r in placed
            ),
            default=0,
        )
        x, y, row_height = 0, bottom, 0
        for report in top_reports + reports:
            dashboard_report = report['dashboard_report']
            if dashboard_report is None:
                width, height = GRID_COLUMNS // 2, GRID_DEFAULT_HEIGHT
                if x + width > GRID_COLUMNS:
                    x, y, row_height = 0, y + row_height, 0
                report['grid'] = {'x': x, 'y': y, 'w': width, 'h': height}
                x += width
                row_height = max(row_height, height)
                continue
            instance_type = dashboard_report.report.instance_type
            fits = instance_type in GRID_FIT_TYPES
            if dashboard_report.grid_w:
                # Moved but never sized by hand (no height, 0): a single value still fits its tile.
                report['grid'] = {
                    'x': dashboard_report.grid_x or 0,
                    'y': dashboard_report.grid_y or 0,
                    'w': dashboard_report.grid_w,
                    'h': dashboard_report.grid_h or GRID_DEFAULT_HEIGHTS.get(instance_type, GRID_DEFAULT_HEIGHT),
                    'fit': fits and not dashboard_report.grid_h,
                }
                continue
            if dashboard_report.top:
                width = dashboard_report.own_top_width() or top_width
            else:
                per_row = dashboard_report.display_option or self.dashboard.display_option
                width = GRID_COLUMNS // per_row if per_row else GRID_COLUMNS // 2
                if dashboard_report.size == DisplaySizeOption.LARGE:
                    width = min(GRID_COLUMNS, width * 2)
            height = GRID_DEFAULT_HEIGHTS.get(instance_type, GRID_DEFAULT_HEIGHT)
            if x + width > GRID_COLUMNS:
                x, y, row_height = 0, y + row_height, 0
            # A single value not sized by hand grows to fit what it shows (dashboard.js), its style's bar and caption,
            # a description or a bigger font, rather than need a scroll: its height is only a start.
            report['grid'] = {'x': x, 'y': y, 'w': width, 'h': height, 'fit': fits}
            x += width
            row_height = max(row_height, height)
        return top_reports + reports

    def ajax_save_grid(self, **kwargs):
        """Where a Grid dashboard's reports are, after one is moved or resized: [{id, x, y, w, h}]. Only in edit mode,
        and only this dashboard's own reports; each kept within the grid."""
        if not self.enable_edit:
            raise PermissionDenied
        items = {}
        given = kwargs.get('items')
        for item in given if isinstance(given, list) else []:
            try:
                items[int(item['id'])] = [int(item.get(key) or 0) for key in ('x', 'y', 'w', 'h')]
            except (AttributeError, KeyError, OverflowError, TypeError, ValueError):
                continue
        changed = []
        for dashboard_report in self.dashboard.dashboardreport_set.filter(id__in=items).select_related('report'):
            x, y, w, h = items[dashboard_report.id]
            w = min(max(w, 1), GRID_COLUMNS)
            dashboard_report.grid_x = min(max(x, 0), GRID_COLUMNS - w)
            dashboard_report.grid_y = min(max(y, 0), 1000)
            dashboard_report.grid_w = w
            # No height (0) for a single value still fitting its tile (dashboard.js): it goes on fitting.
            fits = h == 0 and dashboard_report.report.instance_type in GRID_FIT_TYPES
            dashboard_report.grid_h = 0 if fits else min(max(h, 1), 50)
            changed.append(dashboard_report)
        DashboardReport.objects.bulk_update(changed, ['grid_x', 'grid_y', 'grid_w', 'grid_h'])
        return self.command_response()

    @staticmethod
    def wrap_report(dashboard_report, render):
        """Put a report's render in an element that carries its font size (DashboardReport.font_size()), as
        --arb-font-scale: dashboard/css/dashboard.css sizes its text by it, and so does the dashboard's chart code."""
        size = dashboard_report.font_size()
        link = ''
        if dashboard_report.has_card_link():
            # The link goes in at the foot of the report's own card: the last .report-card (a pivot table's filter
            # panel is one too, before it), or a top tile, which has no card. Done from here, so no template needs it.
            link_id = f'arb-card-link-{dashboard_report.pk}'
            link = format_html(
                '<div class="arb-card-link" id="{}"><a href="{}">{} <span aria-hidden="true">&rarr;</span></a></div>'
                '<script>(function () {{ var l = document.getElementById("{}"); if (!l) return; '
                'var cards = l.parentElement.querySelectorAll(".card.report-card"), '
                'c = cards.length ? cards[cards.length - 1] : l.parentElement.querySelector(".dashboard-tile"); '
                'if (c) c.appendChild(l); }})();</script>',
                link_id,
                dashboard_report.link_url,
                dashboard_report.link_text,
                link_id,
            )
        return format_html(
            '<div class="arb-report{}" style="--arb-font-scale: {};">{}{}</div>',
            '' if size == 100 else ' arb-font-scaled',
            f'{size / 100:g}',
            render,
            link,
        )

    def call_error_view(self, dashboard_report, extra_class_name, error_message):
        view_types_class = self.get_view_types_class()
        error_view = (
            self.views_overrides.get('error')
            if 'error' in self.views_overrides
            else view_types_class.views.get('error')
        )
        report_data = self.call_view(
            dashboard_report=dashboard_report, report_view=error_view, extra_kwargs={'error_message': error_message}
        ).rendered_content
        report = {
            'render': report_data,
            'name': dashboard_report.report.name,
            'id': dashboard_report.id,
            'class': dashboard_report.get_class(extra_class_name=extra_class_name),
        }
        return report

    def get_view(self, report):
        view_types_class = self.get_view_types_class()
        if report.instance_type == 'customreport':
            view_name = report.customreport.view_name
            return self.custom_views.get(view_name, view_types_class.custom_views.get(view_name))
        elif report.instance_type in self.views_overrides:
            return self.views_overrides.get(report.instance_type)
        return view_types_class.views.get(report.instance_type)

    def call_view(self, dashboard_report, report_view=None, extra_kwargs=None):
        if report_view is None:
            report_view = self.get_view(report=dashboard_report.report)
        view_kwargs = copy.deepcopy(self.kwargs)
        view_kwargs['report'] = dashboard_report.report
        view_kwargs['dashboard_report'] = dashboard_report
        view_kwargs['enable_edit'] = self.enable_edit
        view_kwargs['enable_links'] = self.enable_links
        view_kwargs['output_type_template'] = self.get_report_template(dashboard_report=dashboard_report)
        view_kwargs['extra_kwargs'] = extra_kwargs
        return report_view.as_view()(self.request, *self.args, **view_kwargs)

    def get_report_template(self, dashboard_report):
        template_types = get_template_type_class()
        return template_types.get_template_name_from_instance_type(
            instance_type=dashboard_report.report.instance_type, template_style=dashboard_report.report.template_style
        )

    def post(self, request, *args, **kwargs):
        table_id = request.POST.get('table_id')
        if table_id:  # must be a datatable:
            dashboard_report_id = table_id.split('_')[1]
            if dashboard_report_id:
                dashboard_report = self.dashboard.dashboardreport_set.filter(id=dashboard_report_id).first()
                return self.call_view(dashboard_report=dashboard_report)

        return super().post(request, *args, **kwargs)

    def ajax_change_placement(self, **kwargs):
        """Reorder this dashboard's reports. Only while the page is in edit mode, which is the only time it
        offers the drag, and only the dashboard's own reports: an id from another dashboard is ignored."""
        if not self.enable_edit:
            raise PermissionDenied
        ids = [int(_id) for _id in kwargs['ids']]
        dashboard_reports = self.dashboard.dashboardreport_set.filter(id__in=ids)
        obj_dict = {obj.id: obj for obj in dashboard_reports}
        sorted_objects = [obj_dict[_id] for _id in ids if _id in obj_dict]

        for index, dashboard_report in enumerate(sorted_objects):
            if dashboard_report.order != index:
                dashboard_report.order = index
                dashboard_report.save()

        return self.command_response()


def add_font_size_trigger(form):
    """Show the Custom font size (%) field only when the font size is Custom."""
    form.add_trigger(
        'font_size_type',
        'onchange',
        [{'selector': '#div_id_font_size', 'values': {FontSize.CUSTOM: 'show'}, 'default': 'hide'}],
    )


def reload_page(modal):
    """The response that reloads the page a modal was opened on, from a question asked on top of another modal, where
    'reload' would only close the question: back to the page (its address and query, as django_modals sends them),
    if it's on this site."""
    page_url = modal.request.GET.get('modal_page_url', '')
    query = modal.request.GET.get('modal_querystring', '')
    if page_url and query.startswith('?'):
        page_url += query
    if page_url and url_has_allowed_host_and_scheme(page_url, allowed_hosts={modal.request.get_host()}):
        return modal.command_response('redirect', url=page_url)
    return modal.command_response('reload')


class DashboardModal(ModelFormModal):
    model = Dashboard

    @property
    def form_fields(self):
        # With a theme set for all of them (REPORT_BUILDER_THEME) a dashboard has no theme of its own to choose.
        theme = [] if get_forced_theme(self.request) else ['theme']
        return ['name', 'layout', 'display_option', *theme, 'font_size_type', 'font_size']

    widgets = {'font_size': PercentageWidget}
    process = PROCESS_EDIT_DELETE
    permission_delete = PERMISSION_OFF

    def form_setup(self, form, *_args, **_kwargs):
        add_font_size_trigger(form)
        layout = list(self.form_fields)
        if self.has_grid_layout_to_reset():
            layout.append(
                Div(
                    HTML(
                        modal_button_method(
                            'Reset layout', 'reset_layout', 'btn-outline-secondary btn-sm', font_awesome='fas fa-undo'
                        )
                    ),
                    HTML(
                        '<small class="text-muted ml-2">Put every report back where Rows would have it, '
                        'undoing moves and resizes.</small>'
                    ),
                    css_class='d-flex align-items-center',
                )
            )
        return layout

    # ---- Reset layout: a Grid dashboard's boxes back to where Rows would have them ----
    # A box that's been moved or resized keeps its own place (DashboardReport.grid_x...); one that hasn't is placed as
    # in Rows (DashboardView.place_on_grid). Clearing them all puts every box back.

    def has_grid_layout_to_reset(self):
        return bool(
            self.object.pk
            and self.object.layout == DashboardLayout.GRID
            and self.object.dashboardreport_set.filter(grid_w__isnull=False).exists()
        )

    def button_reset_layout(self, **_kwargs):
        return self.confirm(
            'Put every report back where Rows would have it? Where you’ve moved them and the sizes you’ve given them '
            'are lost.',
            'Reset layout',
            button_function='confirm_reset_layout',
            button_group_type='yes_cancel',
            size='md',
        )

    def button_confirm_reset_layout(self, **_kwargs):
        self.object.dashboardreport_set.update(grid_x=None, grid_y=None, grid_w=None, grid_h=None)
        return reload_page(self)

    def post_save(self, created, form):
        if created:
            url_name = getattr(settings, 'REPORT_BUILDER_DASHBOARD_URL_NAME', '')
            if url_name:
                url = reverse(url_name, kwargs={'slug': self.object.slug})
                self.add_command('redirect', url=url)


class DashboardReportModal(ModelFormModal):
    model = DashboardReport
    process = PROCESS_EDIT_DELETE
    permission_delete = PERMISSION_OFF
    permission_create = PERMISSION_DISABLE

    def __init__(self, *args, **kwargs):
        self._report_options = None
        super().__init__(*args, **kwargs)

    @property
    def form_fields(self):
        fields = ['name_override', 'top', 'display_option', 'size', 'link_text', 'link_url']
        if self.object.in_grid():
            # A Grid dashboard has no top: each report goes where it's dragged (DashboardReport.shown_as_tile).
            fields.remove('top')
        report_obj = getattr(self.object.report, self.object.report.instance_type)
        if report_obj.show_dashboard_query():
            fields += [
                'show_versions',
                'report_query',
            ]
        if report_obj.show_options() and len(self.get_report_options()) > 0:
            fields.append('show_options')
        return fields

    widgets = {
        'top': Toggle(attrs={'data-onstyle': 'success', 'data-on': 'YES', 'data-off': 'NO'}),
        'show_versions': Toggle(attrs={'data-onstyle': 'success', 'data-on': 'YES', 'data-off': 'NO'}),
        'show_options': Toggle(attrs={'data-onstyle': 'success', 'data-on': 'YES', 'data-off': 'NO'}),
    }

    # ---- Delete: takes the report off this dashboard, and an unshared one off its last dashboard deletes it ----
    # A report that isn't shared is only on its dashboards: not in the list of reports, not offered to another
    # dashboard's Add Report. Taken off the last of them, nothing could reach it again, so it goes too (its versions
    # and all). A shared one, or one still on a dashboard (this one, with another version, say), is only taken off;
    # so is one this user may not edit (its editor's permission), which isn't theirs to delete.

    def deletes_report(self, report=None):
        report = report or self.object.report
        if report.shared or DashboardReport.objects.filter(report=report).exclude(pk=self.object.pk).exists():
            return False
        if not may_edit_reports(self.request):
            return False  # any report, a custom one (with no editor of its own) too
        # A type with an editor: only someone who may open it. One without (a custom report) has no such check.
        return REPORT_EDIT_MODALS.get(report.instance_type) is None or self.report_edit_modal() is not None

    def button_delete(self, **_kwargs):
        if self.deletes_report():
            message = (
                'This report isn’t shared and isn’t on any other dashboard: deleting it here deletes it completely, '
                'with its versions. Are you sure?'
            )
        else:
            message = 'Take this report off the dashboard? The report itself is kept.'
        return self.confirm(
            message, self.delete_title, button_function='confirm_delete', button_group_type='yes_cancel', size='md'
        )

    def button_confirm_delete(self, **kwargs):
        with transaction.atomic():
            # Decided again as it's deleted, on the report locked: not on what the question said, which may be stale
            # (made shared, or put on another dashboard, since).
            report = Report.objects.select_for_update().get(pk=self.object.report_id)
            deletes_report = self.process in (PROCESS_DELETE, PROCESS_EDIT_DELETE) and self.deletes_report(report)
            response = super().button_confirm_delete(**kwargs)
            if deletes_report:
                # Its default cell style is one of its own, and protected: let go of it first.
                MultiValueReport.objects.filter(pk=report.pk).update(default_multi_cell_style=None)
                report.delete()
        return response

    def get_report_options(self):
        if self._report_options is None:
            self._report_options = self.object.report.reportoption_set.all()
        return self._report_options

    def report_edit_modal(self):
        """The url name of the report's own editor, if it has one and this user may open it: the same check a menu
        item to it makes (the modal's view_permission), so it's offered to whoever the report's page offers it to."""
        url_name = REPORT_EDIT_MODALS.get(self.object.report.instance_type)
        if url_name is None or not modal_permitted(self.request, url_name):
            return None
        return url_name

    # ---- Duplicate: a copy of the report, next to it on this dashboard ----
    # The copy is the dashboard's own (not shared), as a report made from the dashboard is, so trying another version
    # of a report doesn't add to the list of reports; its place here copies this one's (size, version, font, link...),
    # bar its box on a Grid, which it gets as an unmoved report does. It's making a report: for whoever may (the
    # Duplicate editor's permission, so edit_reports too).

    def may_duplicate_report(self):
        return DuplicateReport.can_duplicate(self.object.report) and modal_permitted(
            self.request, 'advanced_report_builder:duplicate_report_modal'
        )

    def button_duplicate_report(self, **_kwargs):
        if not self.may_duplicate_report():
            raise PermissionDenied
        return self.confirm(
            f'Make a copy of “{self.object.report.name}” next to it on this dashboard? Changes below that are not '
            'saved yet are lost.',
            'Duplicate',
            button_function='confirm_duplicate_report',
            button_group_type='yes_cancel',
            size='md',
        )

    def button_confirm_duplicate_report(self, **_kwargs):
        if not self.may_duplicate_report():
            raise PermissionDenied
        original = self.object
        with transaction.atomic():
            duplicate_report = DuplicateReport()
            report = duplicate_report.duplicate(report=original.report)
            Report.objects.filter(pk=report.pk).update(shared=False)
            copy = DashboardReport.objects.get(pk=original.pk)
            copy.pk = copy.id = None
            copy.report_id = report.pk
            if original.name_override:
                copy.name_override = f'Copy {original.name_override}'[
                    : DashboardReport._meta.get_field('name_override').max_length
                ]
            copy.options = self.copy_options(copy.options, duplicate_report.report_option_ids)
            copy.grid_x = copy.grid_y = copy.grid_w = copy.grid_h = None
            if original.report_query_id:
                # The copy's own version of the one shown here.
                copy.report_query = report.reportquery_set.filter(
                    name=original.report_query.name, order=original.report_query.order
                ).first()
            # Right after this one: the ones after it move along.
            DashboardReport.objects.filter(
                dashboard_id=original.dashboard_id, top=original.top, order__gt=original.order
            ).update(order=F('order') + 1)
            copy.order = original.order + 1
            copy.save()
        return reload_page(self)

    @staticmethod
    def copy_options(options, report_option_ids):
        """A dashboard report's options for its copy: an option picked here (option<id>) is the original report's, so
        it's moved onto the copy's own; one the copy hasn't got is left behind. The rest (font size...) are kept."""
        copied = {}
        for key, value in (options or {}).items():
            if key.startswith('option'):
                new_id = report_option_ids.get(try_int(key[len('option') :]))
                if new_id is None:
                    continue
                key = f'option{new_id}'
            copied[key] = value
        return copied

    def button_edit_report(self, **_kwargs):
        """Swap this for the report's own editor, which brings the dashboard along (DashboardReportFlowMixin): it
        offers Shared, and saving it reloads the dashboard."""
        url_name = self.report_edit_modal()
        if url_name is None:
            raise PermissionDenied
        return self.modal_redirect(url_name, slug=f'pk-{self.object.report_id}-dashboard-{self.object.dashboard_id}')

    def form_setup(self, form, *_args, **_kwargs):
        layout = [field for field in ('name_override', 'top', 'display_option', 'size') if field in form.fields]
        if self.report_edit_modal():
            # Its own settings for every dashboard and page it's on (fields, filters, style...), not just this one.
            layout.insert(
                0,
                Div(
                    HTML(
                        modal_button_method(
                            'Edit the report', 'edit_report', 'btn-outline-secondary btn-sm', font_awesome='fas fa-edit'
                        )
                    ),
                    HTML(
                        '<small class="text-muted ml-2">Its fields, filters and style, wherever it is shown. '
                        'Changes below that are not saved yet are lost.</small>'
                    ),
                    css_class='mb-3 d-flex align-items-center',
                ),
            )
        if self.may_duplicate_report():
            # A copy of the report, next to it on this dashboard only, to change without changing this one: among the
            # modal's own buttons at its foot, before the last (Cancel). They're the ones django_modals makes for this
            # modal's process (Submit and Delete, or Edit in view mode...); it asks first (duplicate_report).
            duplicate = form.button(
                'Duplicate',
                {'function': 'post_modal', 'button': 'duplicate_report'},
                'btn-outline-secondary',
                font_awesome='fas fa-copy',
            )
            append_buttons = form.append_buttons

            def with_duplicate(buttons):
                buttons = list(buttons)
                buttons.insert(max(len(buttons) - 1, 0), duplicate)
                append_buttons(buttons)

            form.append_buttons = with_duplicate
        if 'top' in form.fields:
            form.add_trigger(
                'top',
                'onchange',
                [
                    {
                        'selector': '#div_id_display_option',
                        'values': {'checked': 'hide'},
                        'default': 'show',
                    },
                ],
            )
        form.fields[
            'name_override'
        ].help_text = f'Original report name "{self.object.report.name}". Leave blank to keep this name.'
        self.add_font_size_fields(form=form, layout=layout)
        layout.append(Fieldset('Link at the foot of the card', 'link_text', 'link_url'))
        report_obj = getattr(self.object.report, self.object.report.instance_type)
        report_obj.dashboard_fields(form=form, dashboard_report=self.object, layout=layout)
        if report_obj.show_dashboard_query():
            layout += ['show_versions', 'report_query']
            report_queries = ReportQuery.objects.filter(report=form.instance.report)
            form.fields['report_query'] = ModelChoiceField(queryset=report_queries, widget=Select2, required=False)

        if report_obj.show_options() and len(report_options := self.get_report_options()) > 0:
            layout.append('show_options')
            options = []
            for report_option in report_options:
                field_id = f'option{report_option.id}'

                base_model = report_option.content_type.model_class()
                report_cls = get_report_builder_class(
                    model=base_model, class_name=report_option.report_builder_class_name
                )
                choices = [(0, 'N/A')]
                for _obj in restrict_queryset(base_model.objects.filter(report_cls.options_filter), self.request):
                    method = getattr(_obj, report_cls.option_label, None)
                    label = method() if callable(method) else _obj.__str__()
                    choices.append((_obj.id, label))
                initial = self.object.options.get(field_id) if self.object.options else None
                form.fields[field_id] = ChoiceField(
                    required=False, label=report_option.name, choices=choices, initial=initial
                )
                options.append(field_id)
            if options:
                layout.append(Fieldset('Options', *options))
        return layout

    def add_font_size_fields(self, form, layout):
        """The report's font size on this dashboard: the dashboard's, one of the sizes, or a custom percentage."""
        options = self.object.options or {}
        dashboard = self.object.dashboard
        dashboard_size = dashboard.get_font_size_type_display()
        if dashboard.font_size_type == FontSize.CUSTOM:
            dashboard_size += f' {dashboard.font_size}%'
        form.fields['font_size_type'] = ChoiceField(
            required=False,
            choices=[(0, f'Dashboard default ({dashboard_size})'), *FontSize.choices],
            initial=options.get('font_size_type', 0),
            label='Font size',
        )
        form.fields['font_size'] = IntegerField(
            required=False,
            min_value=FONT_SIZE_MIN,
            max_value=FONT_SIZE_MAX,
            initial=options.get('font_size'),
            label='Custom font size',
            widget=PercentageWidget,
            help_text='100 is Standard.',
        )
        add_font_size_trigger(form)
        layout += ['font_size_type', 'font_size']

    @staticmethod
    def save_font_size(form, instance):
        options = instance.options or {}
        size_type = int(form.cleaned_data.get('font_size_type') or 0)
        size = form.cleaned_data.get('font_size')
        options.pop('font_size_type', None)
        options.pop('font_size', None)
        if size_type == FontSize.CUSTOM and size:
            options['font_size_type'] = size_type
            options['font_size'] = size
        elif size_type and size_type != FontSize.CUSTOM:
            options['font_size_type'] = size_type
        instance.options = options

    def clean(self, form, cleaned_data):
        # The card's link shows only with both: say so, rather than save half of one that never shows.
        text, url = cleaned_data.get('link_text'), cleaned_data.get('link_url')
        if text and not url and 'link_url' not in form.errors:
            form.add_error('link_url', 'Add the address the link goes to, or clear its text.')
        elif url and not text:
            form.add_error('link_text', 'Add the text the link shows, or clear its address.')

    def form_valid(self, form):
        instance = form.save(commit=False)
        instance._current_user = self.request.user
        report_obj = getattr(self.object.report, self.object.report.instance_type)
        report_obj.save_extra_dashboard_fields(form=form, dashboard_report=instance)
        # After the report's own, which may replace the options outright (a calendar's does).
        self.save_font_size(form=form, instance=instance)
        report_options = self.get_report_options()
        if report_options:
            options = instance.options if instance.options else {}
            for report_option in report_options:
                field_id = f'option{report_option.id}'
                raw_value = form.cleaned_data.get(field_id)
                try:
                    value = int(raw_value or 0)
                except (TypeError, ValueError):
                    value = 0
                if value == 0:
                    if field_id in options:
                        del options[field_id]
                else:
                    options[field_id] = value
            instance.options = options
        instance.save()
        return self.command_response('reload')


def new_report_types(request):
    """The kinds of report (NEW_REPORT_TYPES) this user may make, as (index, (label, url name, icon)): none to someone
    who may not open Other… (DashboardNewReportModal) itself."""
    if not modal_permitted(request, 'advanced_report_builder:dashboard_new_report'):
        return []
    return [(index, kind) for index, kind in enumerate(NEW_REPORT_TYPES) if modal_permitted(request, kind[1])]


class DashboardAddReportModal(FormModal):
    form_class = CrispyForm
    modal_title = 'Add Report'

    def form_setup(self, form, *_args, **_kwargs):
        # Shared reports, and this dashboard's own unshared ones (to put one on again, say with another version). An
        # unshared report from another dashboard isn't offered: a report on two dashboards has to be shared.
        dashboard_id = self.slug['pk']
        reports = Report.objects.filter(Q(shared=True) | Q(dashboardreport__dashboard_id=dashboard_id)).distinct()
        grouped_choices = {}
        for report in reports:
            group_name = report.get_output_type_name()
            grouped_choices.setdefault(group_name, []).append((report.pk, report.name))

        form.fields['report'] = ChoiceField(
            choices=[(group_name, choices) for group_name, choices in grouped_choices.items()], widget=Select2
        )
        layout = ['report']
        if not new_report_types(self.request):
            return layout  # someone who may not make reports: only those already made
        return [
            *layout,
            # Or make a new one, of any kind, for this dashboard (DashboardNewReportModal).
            Div(
                HTML(
                    modal_button_method(
                        'Other…', 'new_report', 'btn-outline-secondary btn-sm', font_awesome='fas fa-plus'
                    )
                ),
                HTML('<small class="text-muted ml-2">A new report, of any kind, made for this dashboard.</small>'),
                css_class='d-flex align-items-center',
            ),
        ]

    def button_new_report(self, **_kwargs):
        if not new_report_types(self.request):
            raise PermissionDenied
        return self.modal_redirect('advanced_report_builder:dashboard_new_report', slug=f'pk-{self.slug["pk"]}')

    def form_valid(self, form):
        dashboard = get_object_or_404(Dashboard, id=self.slug['pk'])
        dashboard_report = DashboardReport(dashboard=dashboard)
        dashboard_report.report_id = form.cleaned_data['report']
        dashboard_report.save()
        # Put to use: kept, not deleted as an abandoned draft (delete_abandoned_drafts).
        Report.objects.filter(pk=dashboard_report.report_id, draft=True).update(draft=False)
        return self.command_response('reload')


class DashboardNewReportModal(EditReportsPermissionMixin, Modal):
    """Add Report's Other…: the kinds of report there are (NEW_REPORT_TYPES). Picking one opens its editor for this
    dashboard: the new report goes onto it, and may be Shared or not (DashboardReportFlowMixin)."""

    modal_title = 'New report'

    def modal_content(self):
        buttons = ''.join(
            modal_button_method(label, 'make', 'btn-outline-primary m-1', font_awesome=icon, report_type=index)
            for index, (label, _, icon) in new_report_types(self.request)
        )
        return f'<p>What kind of report?</p><div class="d-flex flex-wrap">{buttons}</div>'

    def get_modal_buttons(self):
        return [modal_button('Cancel', 'close', 'btn-secondary')]

    def button_make(self, report_type=None, **_kwargs):
        try:
            _, url_name, _ = NEW_REPORT_TYPES[int(report_type)]
        except (TypeError, ValueError, IndexError):
            raise Http404 from None
        if not modal_permitted(self.request, url_name):
            raise PermissionDenied
        return self.modal_redirect(url_name, slug=f'dashboard-{self.slug["pk"]}')
