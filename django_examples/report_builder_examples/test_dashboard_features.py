"""Tests for the dashboard features: themes (and REPORT_BUILDER_THEME), font size, a single value's colour, fill,
icon and styles, adding reports from a dashboard (Other, Shared), and editing a report from its dashboard Edit.

They run on Django's own test database: python manage.py test report_builder_examples
"""

import io
import json
from types import SimpleNamespace

from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from advanced_report_builder.globals import (
    NEW_REPORT_TYPES,
    DashboardTheme,
    FontSize,
    TileFill,
)
from advanced_report_builder.models import (
    Dashboard,
    DashboardReport,
    Report,
    ReportQuery,
    ReportType,
    SingleValueReport,
)
from advanced_report_builder.utils import get_forced_theme, get_single_value_icons
from advanced_report_builder.variable_date import VariableDate
from advanced_report_builder.views.dashboard import DashboardModal
from advanced_report_builder.views.modals_base import DashboardReportFlowMixin
from advanced_report_builder.views.query_modal.mixin import MultiQueryModalMixin
from advanced_report_builder.views.single_values import SingleValueModal
from report_builder_examples.import_data import import_report_types
from report_builder_examples.models import Company, Contract, Payment, UserProfile

AJAX = {'HTTP_X_REQUESTED_WITH': 'XMLHttpRequest'}


# ---- used by the settings below, by their dotted paths ----


def modern_for_staff(request):
    """A REPORT_BUILDER_THEME function: Modern for staff, each dashboard's own for everyone else."""
    return 'modern' if request is not None and request.user.is_staff else None


def deny_report_editors(request, kind, name, obj=None):
    """A DJANGO_ADVANCED_PERMISSION_CHECK that refuses every report's own editor."""
    return not (
        kind == 'modal'
        and name
        in {
            'advanced_report_builder:single_value_modal',
            'advanced_report_builder:bar_chart_modal',
        }
    )


class DashboardTestData(TestCase):
    """Contracts (2 hot, 1 warm, 1 cold; 2 signed, both hot) for 3 companies, payments, and the report types."""

    @classmethod
    def setUpTestData(cls):
        import_report_types()
        cls.user = UserProfile.objects.create_superuser('tester', 'tester@example.com', 'secret')
        cls.contract_type = ReportType.objects.get(content_type__model='contract')
        cls.payment_type = ReportType.objects.get(content_type__model='payment')
        companies = [Company.objects.create(name=name) for name in ('Acme', 'Birch Ltd', 'Cedar & Co')]
        for company, temperature, valid, start in (
            (companies[0], 2, True, '2024-03-01'),
            (companies[1], 2, True, '2024-01-01'),
            (companies[2], 1, False, '2023-06-01'),
            (companies[0], 0, False, '2024-05-01'),
        ):
            Contract.objects.create(
                company=company, notes='', amount=1000, temperature=temperature, valid=valid, start_date=start
            )
        for amount in (1250, 2500):
            Payment.objects.create(company=companies[0], date='2026-01-01', amount=amount, quantity=1)

    def setUp(self):
        self.client.force_login(self.user)

    def single_value(self, name='contracts', query=None, extra_query=None, **fields):
        fields.setdefault('report_type', self.contract_type)
        report = SingleValueReport.objects.create(name=name, **fields)
        ReportQuery.objects.create(report=report, name='Standard', query=query, extra_query=extra_query, order=1)
        return report

    def dashboard(self, name='Board', **fields):
        return Dashboard.objects.create(name=name, **fields)

    def on(self, dashboard, report, **fields):
        return DashboardReport.objects.create(dashboard=dashboard, report=report, **fields)

    def dashboard_html(self, dashboard):
        response = self.client.get(reverse('report_builder_examples:view_dashboard', args=[dashboard.slug]))
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def modal_html(self, url_name, slug):
        response = self.client.get(reverse(url_name, kwargs={'slug': slug}), **AJAX)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()


def dashboard_modal_fields():
    """The fields the dashboard modal offers (it reads the request for a theme function: here there is none)."""
    modal = DashboardModal()
    modal.request = None
    return modal.form_fields


def save_font_size(dashboard_report, cleaned_data):
    from advanced_report_builder.views.dashboard import DashboardReportModal

    DashboardReportModal.save_font_size(SimpleNamespace(cleaned_data=cleaned_data), dashboard_report)


def rule(field, value, operator='equal', field_type='string', input_type='select'):
    return {'id': field, 'field': field, 'type': field_type, 'input': input_type, 'operator': operator, 'value': value}


def query(*rules):
    return {'condition': 'AND', 'rules': list(rules), 'valid': True}


# ---- themes ----


class ThemeTests(DashboardTestData):
    def test_a_dashboard_is_classic_unless_it_says_otherwise(self):
        dashboard = self.dashboard()
        self.assertEqual(dashboard.theme, DashboardTheme.CLASSIC)
        self.assertIn('arb-dashboard arb-theme-classic', self.dashboard_html(dashboard))

    def test_a_modern_dashboard_has_the_modern_class(self):
        self.assertIn(
            'arb-dashboard arb-theme-modern', self.dashboard_html(self.dashboard(theme=DashboardTheme.MODERN))
        )

    @override_settings(REPORT_BUILDER_THEME=None)
    def test_with_no_setting_each_dashboard_chooses(self):
        self.assertIsNone(get_forced_theme())
        self.assertIn('theme', dashboard_modal_fields())

    @override_settings(REPORT_BUILDER_THEME='modern')
    def test_a_fixed_theme_is_every_dashboards_and_they_lose_the_choice(self):
        self.assertEqual(get_forced_theme(), DashboardTheme.MODERN)
        self.assertIn('arb-theme-modern', self.dashboard_html(self.dashboard(theme=DashboardTheme.CLASSIC)))
        self.assertNotIn('theme', dashboard_modal_fields())

    @override_settings(REPORT_BUILDER_THEME='modern')
    def test_a_fixed_theme_reaches_a_reports_own_page(self):
        report = self.single_value()
        html = self.client.get(reverse('report_builder_examples:view_report', args=[report.slug])).content.decode()
        self.assertIn('arb-report-page arb-theme-modern', html)
        self.assertIn('arb-tile-pale', html)  # a single value takes the theme's fill

    @override_settings(REPORT_BUILDER_THEME='report_builder_examples.test_dashboard_features.modern_for_staff')
    def test_a_theme_function_decides_for_each_request(self):
        staff = SimpleNamespace(user=SimpleNamespace(is_staff=True))
        others = SimpleNamespace(user=SimpleNamespace(is_staff=False))
        self.assertEqual(get_forced_theme(staff), DashboardTheme.MODERN)
        self.assertIsNone(get_forced_theme(others))
        self.assertIn('arb-theme-modern', self.dashboard_html(self.dashboard()))  # the tester is staff

    @override_settings(REPORT_BUILDER_THEME='purple')
    def test_a_theme_that_is_not_one_is_refused_by_name(self):
        with self.assertRaisesMessage(ImproperlyConfigured, "'purple'"):
            get_forced_theme()


# ---- font size ----


class FontSizeTests(DashboardTestData):
    def test_each_size_is_its_percentage(self):
        self.assertEqual(
            [FontSize.percentage(size) for size in (1, 2, 3, 4, 5)],
            [60, 80, 100, 125, 150],
        )
        self.assertEqual(FontSize.percentage(FontSize.CUSTOM, custom=90), 90)

    def test_a_report_follows_its_dashboard_unless_it_has_its_own(self):
        dashboard = self.dashboard(font_size_type=FontSize.LARGE)
        follows = self.on(dashboard, self.single_value('a'))
        own = self.on(dashboard, self.single_value('b'), options={'font_size_type': FontSize.CUSTOM, 'font_size': 70})
        self.assertEqual(follows.font_size(), 125)
        self.assertEqual(own.font_size(), 70)

    def test_only_a_report_not_at_standard_is_scaled(self):
        dashboard = self.dashboard()
        self.on(dashboard, self.single_value('a'))
        self.on(dashboard, self.single_value('b'), options={'font_size_type': FontSize.SMALL})
        html = self.dashboard_html(dashboard)
        self.assertIn('class="arb-report" style="--arb-font-scale: 1;"', html)
        self.assertIn('class="arb-report arb-font-scaled" style="--arb-font-scale: 0.8;"', html)

    def test_a_reports_own_size_is_kept_when_saved_and_dropped_when_it_follows_again(self):
        dashboard_report = self.on(self.dashboard(), self.single_value(), options={'tile_colour': '112233'})
        save_font_size(dashboard_report, {'font_size_type': str(FontSize.CUSTOM), 'font_size': 110})
        self.assertEqual(dashboard_report.options, {'tile_colour': '112233', 'font_size_type': 6, 'font_size': 110})
        save_font_size(dashboard_report, {'font_size_type': '0', 'font_size': None})
        self.assertEqual(dashboard_report.options, {'tile_colour': '112233'})


# ---- a single value's colour, fill and icon ----


class TileColourAndFillTests(DashboardTestData):
    def tile_style(self, dashboard):
        html = self.dashboard_html(dashboard)
        start = html.index('class="dashboard-tile detail')
        return html[start : html.index('>', start)]

    def test_the_dashboards_colour_beats_the_versions_which_beats_the_reports(self):
        report = self.single_value(tile_colour='111111')
        dashboard = self.dashboard()
        dashboard_report = self.on(dashboard, report)
        self.assertIn('--arb-tile-colour: #111111', self.tile_style(dashboard))
        report.reportquery_set.update(colour='222222')
        self.assertIn('--arb-tile-colour: #222222', self.tile_style(dashboard))
        dashboard_report.options = {'tile_colour': '333333'}
        dashboard_report.save()
        self.assertIn('--arb-tile-colour: #333333', self.tile_style(dashboard))

    def test_the_fill_is_the_themes_unless_the_dashboard_chooses(self):
        report = self.single_value()
        classic, modern = self.dashboard('c'), self.dashboard('m', theme=DashboardTheme.MODERN)
        self.on(classic, report)
        modern_report = self.on(modern, report)
        self.assertIn('arb-tile-solid', self.tile_style(classic))
        self.assertIn('arb-tile-pale', self.tile_style(modern))
        modern_report.options = {'tile_fill': TileFill.SOLID.value}
        modern_report.save()
        self.assertIn('arb-tile-solid', self.tile_style(modern))


class IconTests(DashboardTestData):
    def icon(self, report):
        dashboard = self.dashboard()
        self.on(dashboard, report)
        html = self.dashboard_html(dashboard)
        if 'class="arb-tile-icon"' not in html:
            return None
        start = html.index('class="arb-tile-icon"')
        return html[start : html.index('</div>', start)]

    def test_no_icon_unless_asked_for(self):
        self.assertIsNone(self.icon(self.single_value()))

    def test_automatic_picks_by_what_the_value_is(self):
        icon = SingleValueReport.IconType.AUTOMATIC
        money = self.single_value(
            'paid',
            report_type=self.payment_type,
            single_value_type=SingleValueReport.SingleValueType.SUM,
            field='currency_amount',
            prefix='£',
            prefix_type=2,
            icon_type=icon,
        )
        self.assertIn('fa-pound-sign', self.icon(money))
        self.assertIn('fa-hashtag', self.icon(self.single_value('counted', icon_type=icon)))

    def test_one_from_the_list_is_saved_by_name_and_drawn_by_its_classes(self):
        report = self.single_value(icon_type=SingleValueReport.IconType.LIST, icon_name='truck')
        self.assertIn('fas fa-truck', self.icon(report))

    @override_settings(REPORT_BUILDER_ICONS={'truck': 'fa-solid fa-truck-fast', 'van': 'fa-solid fa-van-shuttle'})
    def test_the_setting_changes_an_icons_classes_or_adds_one(self):
        icons = get_single_value_icons()
        self.assertEqual(icons['truck'], ('Truck', 'fa-solid fa-truck-fast'))
        self.assertEqual(icons['van'], ('Van', 'fa-solid fa-van-shuttle'))
        report = self.single_value(icon_type=SingleValueReport.IconType.LIST, icon_name='truck')
        self.assertIn('fa-solid fa-truck-fast', self.icon(report))

    def test_an_image_is_drawn_from_the_database(self):
        report = self.single_value(icon_type=SingleValueReport.IconType.IMAGE, icon_image='data:image/png;base64,AAAA')
        self.assertIn('<img src="data:image/png;base64,AAAA"', self.icon(report))

    def test_font_awesome_classes_are_only_kept_for_a_report_that_has_them(self):
        offered = 'Font Awesome classes</option>'
        plain = self.single_value('plain', icon_type=SingleValueReport.IconType.LIST, icon_name='truck')
        self.assertNotIn(offered, self.modal_html('advanced_report_builder:single_value_modal', f'pk-{plain.pk}'))
        own = self.single_value('own', icon_type=SingleValueReport.IconType.CUSTOM, icon='fas fa-truck')
        self.assertIn(offered, self.modal_html('advanced_report_builder:single_value_modal', f'pk-{own.pk}'))

    def test_an_image_is_known_by_its_first_bytes_not_its_name(self):
        image_type = SingleValueModal.image_type
        self.assertEqual(image_type(b'\x89PNG\r\n\x1a\n...'), 'image/png')
        self.assertEqual(image_type(b'\xff\xd8\xff\xe0...'), 'image/jpeg')
        self.assertEqual(image_type(b'GIF89a...'), 'image/gif')
        self.assertEqual(image_type(b'RIFF\x00\x00\x00\x00WEBPVP8 '), 'image/webp')
        self.assertIsNone(image_type(b'<svg onload=alert(1)>'))


# ---- a single value's styles ----


class TileStyleTests(DashboardTestData):
    def html(self, report):
        dashboard = self.dashboard()
        self.on(dashboard, report)
        return self.dashboard_html(dashboard)

    def test_progress_shows_how_many_out_of_how_many(self):
        report = self.single_value(
            'hot signed',
            query=query(rule('temperature', [2], operator='in', field_type='integer')),
            extra_query=query(rule('valid', '1')),
            single_value_type=SingleValueReport.SingleValueType.PERCENT_FROM_COUNT,
            template_style='progress',
            description='hot contracts are signed',
        )
        html = self.html(report)
        self.assertIn('<h1 class="arb-tile-value">2</h1>', html)
        self.assertIn('2 of 2 hot contracts are signed', html)
        self.assertIn('width: 100.0%', html)

    def test_segments_split_by_a_field_with_choices_in_its_order(self):
        report = self.single_value(template_style='segments', segment_field='temperature')
        html = self.html(report)
        self.assertIn('1 Cold · 1 Warm · 2 Hot', html)
        self.assertEqual(html.count('--arb-seg:'), 3)

    def test_icon_with_badge_names_the_first_and_counts_the_rest(self):
        report = self.single_value(
            template_style='icon_badge',
            icon_type=SingleValueReport.IconType.LIST,
            icon_name='contract',
            description='oldest first',
            item_field='company',
            item_order_field='start_date',
        )
        html = self.html(report)
        self.assertIn('<div class="arb-tile-item">Cedar &amp; Co +3</div>', html)
        self.assertIn('oldest first', html)

    def test_a_style_set_up_with_a_field_that_has_gone_still_shows_the_tile(self):
        report = self.single_value(template_style='segments', segment_field='no_such_field')
        html = self.html(report)
        self.assertIn('arb-style-segments', html)
        self.assertNotIn('class="arb-tile-bar arb-tile-segments"', html)  # the tile, without its bar


# ---- adding reports from a dashboard, and Shared ----


class AddReportTests(DashboardTestData):
    def test_other_offers_shared_reports_and_this_dashboards_own(self):
        here, elsewhere = self.dashboard('here'), self.dashboard('elsewhere')
        self.single_value('shared one')
        self.on(here, self.single_value('only here', shared=False))
        self.on(elsewhere, self.single_value('only elsewhere', shared=False))
        html = self.modal_html('advanced_report_builder:add_dashboard_report', str(here.pk))
        self.assertIn('shared one', html)
        self.assertIn('only here', html)
        self.assertNotIn('only elsewhere', html)
        self.assertIn('Other…', html)

    def test_other_lists_every_kind_and_opens_its_editor_for_the_dashboard(self):
        dashboard = self.dashboard()
        url = reverse('advanced_report_builder:dashboard_new_report', kwargs={'slug': f'pk-{dashboard.pk}'})
        html = self.client.get(url, **AJAX).content.decode()
        for label, _, _ in NEW_REPORT_TYPES:
            self.assertIn(label, html)
        index = [label for label, _, _ in NEW_REPORT_TYPES].index('Bar Chart')
        response = self.client.post(url, {'button': 'make', 'report_type': str(index)}, **AJAX)
        commands = json.dumps(response.json())
        self.assertIn(
            reverse('advanced_report_builder:bar_chart_modal', kwargs={'slug': f'dashboard-{dashboard.pk}'}), commands
        )
        self.assertEqual(self.client.post(url, {'button': 'make', 'report_type': '99'}, **AJAX).status_code, 404)

    def test_shared_is_offered_only_from_a_dashboard(self):
        dashboard = self.dashboard()
        self.assertIn(
            'id_shared', self.modal_html('advanced_report_builder:single_value_modal', f'dashboard-{dashboard.pk}')
        )
        self.assertNotIn('id_shared', self.modal_html('advanced_report_builder:single_value_modal', '-'))

    def test_shared_is_offered_for_a_report_on_one_dashboard_however_many_times(self):
        here, elsewhere = self.dashboard('here'), self.dashboard('elsewhere')
        report = self.single_value(shared=False)
        self.on(here, report)
        self.on(here, report)
        slug = f'pk-{report.pk}-dashboard-{here.pk}'
        self.assertIn('id_shared', self.modal_html('advanced_report_builder:single_value_modal', slug))
        self.on(elsewhere, report)
        self.assertNotIn('id_shared', self.modal_html('advanced_report_builder:single_value_modal', slug))

    def test_editing_a_report_used_elsewhere_warns_where(self):
        here, elsewhere = self.dashboard('Here'), self.dashboard('Elsewhere')
        report = self.single_value()
        self.on(here, report)
        self.on(elsewhere, report)
        html = self.modal_html('advanced_report_builder:single_value_modal', f'pk-{report.pk}-dashboard-{here.pk}')
        self.assertIn('This report is also in the list of reports and dashboard “Elsewhere”.', html)
        alone = self.single_value('alone', shared=False)
        self.on(here, alone)
        html = self.modal_html('advanced_report_builder:single_value_modal', f'pk-{alone.pk}-dashboard-{here.pk}')
        self.assertNotIn('This report is also in', html)


class FlowRecorder:
    """Stands in for a report modal under DashboardReportFlowMixin: records what it was asked to do."""

    def __init__(self, slug, report):
        self.slug, self.object, self.commands, self.redirects = slug, report, [], []

    def add_command(self, function_name, **kwargs):
        self.commands.append(function_name)

    def modal_redirect(self, modal_name, slug='-'):
        self.redirects.append((modal_name, slug))


class Flow(DashboardReportFlowMixin, FlowRecorder):
    pass


class DashboardReportFlowTests(DashboardTestData):
    def test_a_new_report_goes_onto_its_dashboard_and_finishing_stays_there(self):
        dashboard, report = self.dashboard(), self.single_value()
        flow = Flow({'dashboard': str(dashboard.pk)}, report)
        flow.modal_redirect('advanced_report_builder:single_value_modal', slug=f'pk-{report.pk}-new-True')
        self.assertEqual(flow.redirects[-1][1], f'pk-{report.pk}-new-True-dashboard-{dashboard.pk}')
        flow.add_command('redirect', url='/report/x/')
        self.assertEqual(flow.commands, ['reload'])
        self.assertEqual(DashboardReport.objects.filter(dashboard=dashboard, report=report).count(), 1)

    def test_anywhere_else_it_does_nothing_of_the_sort(self):
        report = self.single_value()
        flow = Flow({}, report)
        flow.add_command('redirect', url='/report/x/')
        self.assertEqual(flow.commands, ['redirect'])
        self.assertFalse(DashboardReport.objects.filter(report=report).exists())


# ---- editing the report from its dashboard Edit ----


class EditTheReportTests(DashboardTestData):
    def url(self, dashboard_report):
        return reverse('advanced_report_builder:dashboard_report_modal', kwargs={'slug': f'pk-{dashboard_report.pk}'})

    def test_it_is_offered_and_opens_the_reports_editor_with_the_dashboard(self):
        dashboard_report = self.on(self.dashboard(), self.single_value())
        self.assertIn('Edit the report', self.client.get(self.url(dashboard_report), **AJAX).content.decode())
        response = self.client.post(self.url(dashboard_report), {'button': 'edit_report'}, **AJAX)
        slug = f'pk-{dashboard_report.report_id}-dashboard-{dashboard_report.dashboard_id}'
        self.assertIn(
            reverse('advanced_report_builder:single_value_modal', kwargs={'slug': slug}), json.dumps(response.json())
        )

    @override_settings(
        DJANGO_ADVANCED_PERMISSION_CHECK='report_builder_examples.test_dashboard_features.deny_report_editors'
    )
    def test_not_to_someone_who_may_not_open_that_editor(self):
        dashboard_report = self.on(self.dashboard(), self.single_value())
        self.assertNotIn('Edit the report', self.client.get(self.url(dashboard_report), **AJAX).content.decode())
        response = self.client.post(self.url(dashboard_report), {'button': 'edit_report'}, **AJAX)
        self.assertEqual(response.status_code, 403)


# ---- the sample commands ----


class SampleCommandTests(DashboardTestData):
    def test_the_samples_build_and_rebuild_without_touching_each_other(self):
        call_command('create_sample_dashboard', stdout=io.StringIO())
        call_command('create_tile_styles_dashboard', stdout=io.StringIO())
        sample = Dashboard.objects.get(name='Sales & Traffic')
        self.assertEqual(sample.theme, DashboardTheme.MODERN)
        styles = {r.template_style for r in SingleValueReport.objects.filter(notes__startswith='Made by create_tile')}
        self.assertEqual(styles, {'icon_badge', 'progress', 'segments', None})
        call_command('create_tile_styles_dashboard', stdout=io.StringIO())
        self.assertTrue(Dashboard.objects.filter(pk=sample.pk).exists())
        self.assertEqual(Dashboard.objects.filter(name__startswith='Tile styles').count(), 2)
        for dashboard in Dashboard.objects.all():
            self.dashboard_html(dashboard)
        self.assertEqual(Report.objects.filter(notes__startswith='Made by create_tile').count(), 4)


# ---- the live preview beside a report's editor ----


def post_new_single_value(test, slug='-', **changes):
    """The editor of a new single value posted with the form filled in: its commands back, as text."""
    data = {
        'name': 'brand new',
        'report_type': test.contract_type.pk,
        'single_value_type': SingleValueReport.SingleValueType.COUNT,
        'prefix_type': 1,
        'prefix': '',
        'tile_colour': '',
        'decimal_places': 0,
        'icon_type': SingleValueReport.IconType.NONE,
        'record_nav': 'on',
        'item_order_ascending': 'on',
        # As the browser posts them: its selects always have one chosen.
        'average_start_period': VariableDate.RANGE_TYPE_CHOICES[0][0],
        'average_end_period': VariableDate.RANGE_TYPE_CHOICES[0][0],
        **changes,
    }
    url = reverse('advanced_report_builder:single_value_modal', kwargs={'slug': slug})
    response = test.client.post(url, data, **AJAX)
    test.assertEqual(response.status_code, 200)
    return json.dumps(response.json())


class ReportPreviewTests(DashboardTestData):
    def post_preview(self, report, **changes):
        data = {
            'name': report.name,
            'report_type': report.report_type_id,
            'single_value_type': report.single_value_type,
            'prefix_type': report.prefix_type,
            'prefix': report.prefix or '',
            'tile_colour': report.tile_colour or '',
            'decimal_places': report.decimal_places,
            'icon_type': report.icon_type,
            'record_nav': 'on',
            'item_order_ascending': 'on',
            'ajax': 'preview',
            **changes,
        }
        url = reverse('advanced_report_builder:single_value_modal', kwargs={'slug': f'pk-{report.pk}'})
        response = self.client.post(url, data, **AJAX)
        self.assertEqual(response.status_code, 200)
        return json.dumps(response.json())

    def test_the_editor_has_a_preview_saved_or_new(self):
        report = self.single_value()
        self.assertIn(
            'arb-report-preview', self.modal_html('advanced_report_builder:single_value_modal', f'pk-{report.pk}')
        )
        self.assertIn('arb-report-preview', self.modal_html('advanced_report_builder:single_value_modal', '-'))

    def test_it_draws_the_form_as_it_is_and_saves_nothing(self):
        report = self.single_value(tile_colour='111111')
        commands = self.post_preview(report, name='Renamed in the form', tile_colour='2D8B57')
        self.assertIn('Renamed in the form', commands)
        self.assertIn('--arb-tile-colour: #2D8B57', commands)
        report.refresh_from_db()
        self.assertEqual((report.name, report.tile_colour), ('contracts', '111111'))

    def test_a_new_report_is_drawn_from_its_form_and_nothing_is_kept(self):
        reports = Report.objects.count()
        commands = post_new_single_value(self, ajax='preview', name='Not saved yet')
        self.assertIn('Not saved yet', commands)
        self.assertIn('arb-report-page', commands)
        self.assertEqual(Report.objects.count(), reports)

    def test_a_form_with_errors_says_so_instead(self):
        report = self.single_value()
        commands = self.post_preview(report, decimal_places='lots')
        self.assertIn('The preview shows once the form has no errors (decimal_places', commands)

    def test_it_needs_no_name(self):
        reports = Report.objects.count()
        for commands in (
            post_new_single_value(self, ajax='preview', name=''),
            self.post_preview(self.single_value(), name=''),
        ):
            self.assertIn('arb-report-page', commands)
            self.assertNotIn('no errors', commands)
        self.assertEqual(Report.objects.count(), reports + 1)  # only the saved one made above
        # Saving still needs one.
        self.assertIn('This field is required', post_new_single_value(self, name=''))

    @override_settings(REPORT_BUILDER_THEME='modern')
    def test_it_is_drawn_in_the_theme_it_will_be_seen_in(self):
        self.assertIn('arb-report-page arb-theme-modern', self.post_preview(self.single_value()))

    def test_it_draws_the_version_chosen_beside_it(self):
        report = self.single_value(query=query(rule('valid', '1')))
        ReportQuery.objects.filter(report=report).update(name='Signed')
        unsigned = ReportQuery.objects.create(
            report=report, name='Unsigned', order=2, query=query({**rule('valid', '1'), 'operator': 'not_equal'})
        )
        self.assertIn(
            'arb-report-preview-version',
            self.modal_html('advanced_report_builder:single_value_modal', f'pk-{report.pk}'),
        )
        self.assertIn('contracts (Signed)', self.post_preview(report))
        self.assertIn('contracts (Unsigned)', self.post_preview(report, preview_version=str(unsigned.pk)))
        # A version that isn't the report's own is ignored.
        other = ReportQuery.objects.create(report=self.single_value('other'), name='Elsewhere', order=1)
        self.assertIn('contracts (Signed)', self.post_preview(report, preview_version=str(other.pk)))


# ---- a new report: versions added before it's saved, and one Save ----


class NewReportFlowTests(DashboardTestData):
    def test_one_save_finishes_on_the_reports_page(self):
        commands = post_new_single_value(self, name='Saved once')
        report = Report.objects.get(name='Saved once')
        self.assertIn(reverse('report_builder_examples:view_report', args=[report.slug]), commands)
        self.assertNotIn('show_modal', commands)

    def test_add_query_version_saves_it_as_a_draft_and_opens_the_versions_editor(self):
        commands = post_new_single_value(self, name='With a version', button='add_query')
        report = Report.objects.get(name='With a version')
        draft = MultiQueryModalMixin.draft_check(report.pk, self.user.pk)
        self.assertIn(f'pk-{report.pk}-new-True-draft-{draft}-then-add_query', commands)
        html = self.modal_html(
            'advanced_report_builder:single_value_modal', f'pk-{report.pk}-new-True-draft-{draft}-then-add_query'
        )
        self.assertIn('arb-draft-marker', html)
        self.assertIn('\\"button\\": \\"add_query\\"', json.dumps(html))

    def test_a_form_with_errors_is_not_saved_for_a_version(self):
        reports = Report.objects.count()
        post_new_single_value(self, decimal_places='lots', button='add_query')
        self.assertEqual(Report.objects.count(), reports)

    def test_a_version_needs_no_name_on_the_report_yet(self):
        commands = post_new_single_value(self, name='', button='add_query')
        report = Report.objects.get(name='New Single Value')
        self.assertIn(f'pk-{report.pk}-new-True-draft-', commands)
        # Shown as it reopens, to be changed.
        draft = MultiQueryModalMixin.draft_check(report.pk, self.user.pk)
        html = self.modal_html('advanced_report_builder:single_value_modal', f'pk-{report.pk}-new-True-draft-{draft}')
        self.assertIn('value="New Single Value"', html)

    def test_cancel_throws_a_draft_away_but_not_a_report_given_a_made_up_draft(self):
        report = self.single_value('a draft')
        ReportQuery.objects.filter(report=report).update(name='its version')
        url = reverse(
            'advanced_report_builder:single_value_modal',
            kwargs={'slug': f'pk-{report.pk}-new-True-draft-0123456789abcdef0123'},
        )
        self.client.post(url, {'button': 'discard_draft'}, **AJAX)
        self.assertTrue(Report.objects.filter(pk=report.pk).exists())
        draft = MultiQueryModalMixin.draft_check(report.pk, self.user.pk)
        url = reverse(
            'advanced_report_builder:single_value_modal', kwargs={'slug': f'pk-{report.pk}-new-True-draft-{draft}'}
        )
        self.client.post(url, {'button': 'discard_draft'}, **AJAX)
        self.assertFalse(Report.objects.filter(pk=report.pk).exists())
        self.assertFalse(ReportQuery.objects.filter(name='its version').exists())

    def test_an_old_draft_slug_cannot_throw_away_a_report_since_put_to_use(self):
        def discard(report, user=None, extra=''):
            draft = MultiQueryModalMixin.draft_check(report.pk, (user or self.user).pk)
            slug = f'pk-{report.pk}-new-True-draft-{draft}{extra}'
            url = reverse('advanced_report_builder:single_value_modal', kwargs={'slug': slug})
            self.client.post(url, {'button': 'discard_draft'}, **AJAX)
            return Report.objects.filter(pk=report.pk).exists()

        # Another user's draft check.
        other = UserProfile.objects.create_superuser('other', 'other@example.com', 'secret')
        self.assertTrue(discard(self.single_value('theirs'), user=other))
        # Made more than a day ago.
        old = self.single_value('old')
        Report.objects.filter(pk=old.pk).update(created=timezone.now() - timezone.timedelta(days=2))
        self.assertTrue(discard(old))
        # On another dashboard since.
        used = self.single_value('used')
        board = self.dashboard()
        self.on(self.dashboard('Elsewhere'), used)
        self.on(board, used)
        self.assertTrue(discard(used, extra=f'-dashboard-{board.pk}'))
        # Only on the dashboard it was made from: still a draft.
        fresh = self.single_value('fresh')
        self.on(board, fresh)
        self.assertFalse(discard(fresh, extra=f'-dashboard-{board.pk}'))

    def test_save_on_a_draft_keeps_it_and_goes_to_its_page(self):
        commands = post_new_single_value(self, name='Kept', button='add_query')
        report = Report.objects.get(name='Kept')
        draft = MultiQueryModalMixin.draft_check(report.pk, self.user.pk)
        commands = post_new_single_value(self, slug=f'pk-{report.pk}-new-True-draft-{draft}', name='Kept')
        self.assertIn(reverse('report_builder_examples:view_report', args=[report.slug]), commands)
        self.assertTrue(Report.objects.filter(pk=report.pk).exists())
