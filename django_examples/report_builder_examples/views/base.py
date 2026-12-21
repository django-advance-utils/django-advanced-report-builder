from ajax_helpers.mixins import AjaxHelpers
from django.urls import reverse
from django.utils.http import urlencode
from django_datatables.datatables import DatatableView
from django_menus.menu import MenuItem, MenuMixin

from report_builder_examples.themes import CHOICES, theme_for_request


class MainMenu(AjaxHelpers, MenuMixin):
    def setup_menu(self):
        # noinspection PyUnresolvedReferences
        self.add_menu('main_menu').add_items(
            ('report_builder_examples:index', 'Reports'),
            ('report_builder_examples:dashboards_index', 'Dashboard'),
            ('report_builder_examples:targets_index', 'Targets'),
            ('report_builder_examples:assistant', 'Assistant'),
            MenuItem(
                url='admin:index',
                menu_display='Admin',
                visible=self.request.user.is_superuser,
            ),
            self.theme_menu(),
        )

    def theme_menu(self):
        """The Theme dropdown: what the example's REPORT_BUILDER_THEME function (themes.py) gives every page."""
        current = theme_for_request(self.request) or ''
        back = urlencode({'next': self.request.get_full_path()})
        items = []
        for theme, label in CHOICES:
            url = (
                reverse('report_builder_examples:set_theme', args=[theme])
                if theme
                else reverse('report_builder_examples:set_theme_default')
            )
            items.append(MenuItem(f'{url}?{back}', ('✓ ' if theme == current else '') + label, link_type=MenuItem.HREF))
        return MenuItem(menu_display='Theme', dropdown=items, no_hover=True)


class MainIndices(MainMenu, DatatableView):
    template_name = 'report_builder_examples/indices.html'
    table_title = None
    show_pivot_table = False

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['table_title'] = self.table_title
        context['show_pivot_table'] = self.show_pivot_table
        return context
