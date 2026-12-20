"""A report's options: a field its reports can be narrowed by, picked from the report's toolbar or a dashboard card's
settings (a company, a salesperson). They're set up in a report's editor, under its versions, for every kind whose
data comes from one report type: a table, a single value and the charts (ReportOptionsMixin)."""

from crispy_forms.layout import HTML, Div
from django.contrib.contenttypes.models import ContentType
from django.forms import CharField
from django.urls import reverse
from django_datatables.columns import MenuColumn
from django_datatables.widgets import DataTableReorderWidget
from django_menus.menu import HtmlMenu, MenuItem
from django_modals.modals import ModelFormModal
from django_modals.processes import PERMISSION_OFF, PROCESS_EDIT_DELETE

from advanced_report_builder.models import ReportOption
from advanced_report_builder.utils import get_query_js, get_report_builder_class
from advanced_report_builder.views.modals_base import QueryBuilderModalBaseMixin


class ReportOptionsMixin:
    """For a report's editor (before MultiQueryModalMixin): its options listed under its versions, with Add Option.
    add_extra_queries lists them. On a new report, Add Option saves it first as a draft, as Add Query Version does."""

    then_buttons = ('add_query', 'add_option')
    then_editors = {
        'add_query': 'advanced_report_builder:query_modal',
        'add_option': 'advanced_report_builder:report_option_modal',
    }

    def add_extra_queries(self, form, fields):
        super().add_extra_queries(form=form, fields=fields)
        self.add_options(form=form, fields=fields)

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
            'advanced_report_builder:report_option_modal',
            kwargs={'slug': slug},
        )
        return self.command_response('show_modal', modal=url)

    def button_edit_option(self, **_kwargs):
        query_id = _kwargs['query_id'][1:]
        slug = self.get_query_slug(f'pk-{query_id}', **_kwargs)
        url = reverse(
            'advanced_report_builder:report_option_modal',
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


class ReportOptionModal(QueryBuilderModalBaseMixin, ModelFormModal):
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
        # The report's type: this form hasn't got a report type field for the picker to send, as an editor has.
        return self.get_fields_for_select2(
            field_type='include_names',
            report_type=self.object.report.report_type_id,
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


# Its name before every kind of report had options.
SingleValueOptionModal = ReportOptionModal
