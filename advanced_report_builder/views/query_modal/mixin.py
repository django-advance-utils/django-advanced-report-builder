from crispy_forms.layout import HTML, Div
from django.conf import settings
from django.forms import CharField
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django_datatables.columns import MenuColumn
from django_datatables.widgets import DataTableReorderWidget
from django_menus.menu import HtmlMenu, MenuItem

from advanced_report_builder.models import DashboardReport, ReportQuery
from advanced_report_builder.utils import get_query_js


class MultiQueryModalMixin:
    show_order_by = True
    show_target = False

    ajax_commands = ['datatable', 'button', 'ajax']

    def datatable_sort(self, **kwargs):
        form = self.get_form()
        widget = form.fields[kwargs['table_id'][3:]].widget
        _model = widget.attrs['table_model']
        current_sort = dict(_model.objects.filter(report_id=self.object.id).values_list('id', 'order'))
        for s in kwargs['sort']:
            if current_sort[s[1]] != s[0]:
                o = _model.objects.get(id=s[1])
                o.order = s[0]
                o.save()
        return self.command_response('null')

    def get_query_slug(self, slug, **_kwargs):
        report_type = self.get_report_type(**_kwargs)
        show_order_by = 1 if self.show_order_by else 0
        show_target = 1 if self.show_target else 0
        slug += f'-report_type-{report_type}-show_order_by-{show_order_by}-show_target-{show_target}'
        return slug

    def get_report_type(self, **_kwargs):
        return _kwargs['report_type']

    def button_duplicate_query(self, **_kwargs):
        query_id = _kwargs['query_id'][1:]
        report_query = ReportQuery.objects.get(pk=query_id)
        report_query_orders = report_query.reportqueryorder_set.all()
        report_query.slug = None
        report_query.pk = None
        report_query.order = None
        report_query.save()

        for report_query_order in report_query_orders:
            report_query_order.pk = None
            report_query_order.report_query = report_query
            report_query_order.save()

        report_type = self.get_report_type(**_kwargs)
        url = reverse(
            'advanced_report_builder:query_modal',
            kwargs={'slug': f'pk-{report_query.id}-report_type-{report_type}'},
        )
        return self.command_response('show_modal', modal=url)

    def button_add_query(self, **_kwargs):
        if not self.object.id:
            return self.save_then_add_query()
        slug = self.get_query_slug(f'report_id-{self.object.id}', **_kwargs)
        url = reverse(
            'advanced_report_builder:query_modal',
            kwargs={'slug': slug},
        )
        return self.command_response('show_modal', modal=url)

    # ---- A new report: versions added before it's saved, and one Save ----
    # A version (or a single value's option) belongs to a saved report. So on a new report, Add Query Version saves it
    # first, just as Save would (its form checked, its errors shown if it has any), as a draft: the editor reopens on
    # it (draft-<check> in its slug) and opens the version's editor on top (then-add_query). Save there keeps it; Cancel
    # or the x throws the draft away (button_discard_draft), as if it had never been started. Save on a new report
    # that has had nothing added finishes in one go.

    then_buttons = ('add_query',)

    def save_then(self, button):
        form = self.get_form()
        # A name isn't needed yet: a draft not given one is called "New <its type>" (shown as it reopens, to change).
        if 'name' in form.fields:
            form.fields['name'].required = False
        if not form.is_valid():
            return self.form_invalid(form)
        if 'name' in form.fields and not form.cleaned_data.get('name'):
            form.instance.name = f'New {form.instance.report_type_label}'
        self._then = button
        return self.form_valid(form)

    def save_then_add_query(self):
        return self.save_then('add_query')

    # How long a draft can be thrown away for: a draft's editor is open for minutes, not days.
    draft_lifetime = timezone.timedelta(days=1)

    @staticmethod
    def draft_check(report_id, user_id):
        """In a draft's slug: only the user who made the draft can throw it away, not a slug made up for any
        report."""
        return salted_hmac('advanced_report_builder.draft', f'{report_id}:{user_id}').hexdigest()[:20]

    def is_draft(self):
        report_id = getattr(getattr(self, 'object', None), 'id', None)
        draft = self.slug.get('draft')
        return bool(report_id and draft) and constant_time_compare(
            draft, self.draft_check(report_id, self.request.user.pk)
        )

    def may_discard_draft(self):
        """Still a draft: made by this user (is_draft), lately, and on no dashboard but the one it was made from. Not a
        report since saved and put to use, whose old draft slug turns up again (say from the browser's history)."""
        if not self.is_draft():
            return False
        created = getattr(self.object, 'created', None)
        if created and created < timezone.now() - self.draft_lifetime:
            return False
        elsewhere = DashboardReport.objects.filter(report_id=self.object.id)
        if self.slug.get('dashboard'):
            elsewhere = elsewhere.exclude(dashboard_id=self.slug['dashboard'])
        return not elsewhere.exists()

    def modal_redirect(self, modal_name, slug='-'):
        then = getattr(self, '_then', None)
        if then and self.object.id and 'draft-' not in slug:
            extra = f'draft-{self.draft_check(self.object.id, self.request.user.pk)}-then-{then}'
            slug = f'{slug}-{extra}' if slug != '-' else extra
        return super().modal_redirect(modal_name, slug=slug)

    def get_page_commands(self):
        commands = super().get_page_commands()
        # Only as it first opens: not when it's redrawn by a post of its own.
        if self.request.method == 'GET' and self.is_draft() and self.slug.get('then') in self.then_buttons:
            commands.append({'function': 'post_modal', 'button': {'button': self.slug['then']}})
        return commands

    def draft_script(self):
        """Cancel and the x on a draft's editor throw it away, before the editor closes (its only ways to close). Its
        script finds the editor by the marker beside it: jQuery runs a modal's scripts from the page's head.

        Reloading or leaving the page while a draft's editor is open would keep the draft without a word: the browser
        asks first (beforeunload), until its Save, Cancel or x is clicked. A failed Save redraws the form, marker and
        all, so the question is asked again after it."""
        return HTML(
            '<span class="arb-draft-marker d-none"></span><script>(function () {'
            "var marker = $('.arb-draft-marker').last();"
            "var modal = marker.closest('.modal');"
            'if (!window.arbDraftLeaveWarning) {'
            'window.arbDraftLeaveWarning = true;'
            "window.addEventListener('beforeunload', function (e) {"
            "var open = $('.arb-draft-marker').filter(function () { return !$(this).data('leaving'); });"
            "if (open.length) { e.preventDefault(); e.returnValue = ''; }"
            '});'
            '}'
            "modal.find('.modal-submit').on('click', function () { marker.data('leaving', true); });"
            # Cancel closes by its onclick, the x by data-dismiss: both taken off, so that it closes once discarded.
            "modal.find('.modal-cancel, [data-dismiss=\"modal\"]').removeAttr('onclick').removeAttr('data-dismiss')"
            ".on('click', function (e) {"
            'e.preventDefault();'
            "marker.data('leaving', true);"
            "django_modal.process_commands_lock([{function: 'post_modal', button: {button: 'discard_draft'}}]);"
            '});'
            '})();</script>'
        )

    def button_discard_draft(self, **_kwargs):
        if self.may_discard_draft():
            self.object.delete()
            if self.slug.get('dashboard'):
                return self.command_response('reload')
        return self.command_response('close')

    def button_edit_query(self, **_kwargs):
        query_id = _kwargs['query_id'][1:]
        slug = self.get_query_slug(f'pk-{query_id}', **_kwargs)
        url = reverse(
            'advanced_report_builder:query_modal',
            kwargs={'slug': slug},
        )
        return self.command_response('show_modal', modal=url)

    def query_menu(self):
        edit_query_js = get_query_js('edit_query', 'query_id')
        duplicate_query_js = get_query_js('duplicate_query', 'query_id')

        description_edit_menu_items = [
            MenuItem(
                duplicate_query_js.replace('"', '&quot;'),
                menu_display='Duplicate',
                css_classes='btn btn-sm btn-outline-dark',
                font_awesome='fas fa-clone',
                link_type=MenuItem.HREF,
            ),
            MenuItem(
                edit_query_js.replace('"', '&quot;'),
                menu_display='Edit',
                css_classes='btn btn-sm btn-outline-dark',
                font_awesome='fas fa-pencil',
                link_type=MenuItem.HREF,
            ),
        ]
        return description_edit_menu_items

    def add_extra_queries(self, form, fields):
        add_query_js = (
            'django_modal.process_commands_lock([{"function": "post_modal", "button": {"button": "add_query"}}])'
        )

        description_add_menu_items = [
            MenuItem(
                add_query_js.replace('"', '&quot;'),
                menu_display='Add Query Version',
                css_classes='btn btn-primary',
                font_awesome='fas fa-pencil',
                link_type=MenuItem.HREF,
            )
        ]

        menu = HtmlMenu(self.request, 'advanced_report_builder/datatables/onclick_menu.html').add_items(
            *description_add_menu_items
        )

        fields.append(Div(HTML(menu.render()), css_class='form-buttons'))
        if self.is_draft():
            fields.append(self.draft_script())
        if not self.object.id:
            # Not saved yet: no versions to list. Adding one saves it first (save_then_add_query).
            return
        description_edit_menu_items = self.query_menu()

        form.fields['queries'] = CharField(
            required=False,
            label='Queries Versions',
            widget=DataTableReorderWidget(
                model=ReportQuery,
                order_field='order',
                fields=[
                    '_.index',
                    '.id',
                    *self.query_fields(),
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
        fields.append('queries')

    def query_fields(self):
        return ['name']

    def post_save(self, created, form):
        url_name = getattr(settings, 'REPORT_BUILDER_DETAIL_URL_NAME', '')
        if created and getattr(self, '_then', None):
            # Saved so that a version can be added: reopened on it, as a draft (save_then).
            self.modal_redirect(
                self.request.resolver_match.view_name,
                # report_type too where the editor reads it from its slug (a custom report's).
                slug=f'pk-{self.object.id}-new-True'
                + (f'-report_type-{self.slug["report_type"]}' if 'report_type' in self.slug else ''),
            )
        elif url_name and (created or self.slug.get('new')):
            # Finished (one Save on a new report, or Save on a draft): on to the report's page.
            url = reverse(url_name, kwargs={'slug': self.object.slug})
            self.command_response('redirect', url=url)
