"""Tests for the dashboard features: themes (and REPORT_BUILDER_THEME), font size, a single value's colour, fill,
icon and styles, adding reports from a dashboard (Other, Shared), and editing a report from its dashboard Edit.

They run on Django's own test database: python manage.py test report_builder_examples
"""

import io
import json
import re
from types import SimpleNamespace

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from advanced_report_builder.duplicate import DuplicateReport
from advanced_report_builder.globals import (
    ANNOTATION_CHOICE_COUNT,
    ANNOTATION_VALUE_MONTH,
    CALENDAR_VIEW_TYPE_MONTH,
    NEW_REPORT_TYPES,
    DashboardLayout,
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
    FunnelChartReport,
    LineChartReport,
    PieChartReport,
    Report,
    ReportOption,
    ReportQuery,
    ReportType,
    SingleValueReport,
    TableReport,
)
from advanced_report_builder.utils import (
    contrast_ratio,
    get_forced_theme,
    get_single_value_icons,
    parse_hex_colour,
    target_bar_colour,
    tile_text_colours,
)
from advanced_report_builder.variable_date import VariableDate
from advanced_report_builder.views.dashboard import DashboardModal
from advanced_report_builder.views.draft import DraftFlowMixin
from advanced_report_builder.views.modals_base import DashboardReportFlowMixin
from advanced_report_builder.views.query_modal.mixin import MultiQueryModalMixin
from advanced_report_builder.views.single_values import SingleValueModal
from report_builder_examples.import_data import import_report_types
from report_builder_examples.management.commands.create_sample_dashboard import temperature_is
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


def deny_edit_reports(request, kind, name, obj=None):
    """A DJANGO_ADVANCED_PERMISSION_CHECK for someone who may look at reports and lay out dashboards, not edit
    reports: refuses the one name for every report editor."""
    return not (kind == 'modal' and name == 'advanced_report_builder:edit_reports')


def deny_lanes_and_bar_charts(request, kind, name, obj=None):
    """A DJANGO_ADVANCED_PERMISSION_CHECK that refuses three editors, by name: a kanban's lanes, a bar chart, and
    a version."""
    return not (
        kind == 'modal'
        and name
        in {
            'advanced_report_builder:kanban_lane_modal',
            'advanced_report_builder:bar_chart_modal',
            'advanced_report_builder:query_modal',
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

    def test_the_text_shows_up_on_any_colour_unless_one_is_chosen(self):
        dashboard = self.dashboard()
        dashboard_report = self.on(dashboard, self.single_value(), options={'tile_colour': '23527c'})
        # Dark: white text on it, and the number in the colour itself on its pale wash.
        self.assertIn('--arb-tile-text: #ffffff; --arb-tile-ink: #23527c;', self.tile_style(dashboard))
        # White: dark text on it, and the number in a grey that reads on the wash (not white on white).
        dashboard_report.options = {'tile_colour': 'ffffff'}
        dashboard_report.save()
        style = self.tile_style(dashboard)
        self.assertIn('--arb-tile-text: #26222b;', style)
        self.assertNotIn('--arb-tile-ink: #ffffff', style)
        dashboard_report.options = {'tile_colour': 'ffffff', 'tile_text_colour': 'aa0000'}
        dashboard_report.save()
        self.assertIn('--arb-tile-text: #aa0000; --arb-tile-ink: #aa0000;', self.tile_style(dashboard))

    def test_a_shade_too_light_to_read_is_darkened_until_it_can_be(self):
        white = (255, 255, 255)
        for colour in ('ffffff', 'ffeb3b', '8bc34a', '23527c', '000000'):
            text, ink = tile_text_colours(colour)
            self.assertGreaterEqual(contrast_ratio(parse_hex_colour(ink), white), 4.5, colour)
            self.assertGreaterEqual(contrast_ratio(parse_hex_colour(text), parse_hex_colour(colour)), 3, colour)
        self.assertEqual(tile_text_colours('23527c'), ('ffffff', '23527c'))
        # Mid-tones keep their white text (3:1 or more, as large text); only light colours get dark.
        for colour in ('28a745', '17a2b8', '2196f3', 'dc3545'):
            self.assertEqual(tile_text_colours(colour)[0], 'ffffff', colour)
        # Orange fd7e14 is lighter than it looks: white on it is 2.6:1.
        for colour in ('ffffff', 'ffeb3b', '8bc34a', 'ffc107', 'fd7e14'):
            self.assertEqual(tile_text_colours(colour)[0], '26222b', colour)
        self.assertEqual(tile_text_colours('nonsense'), ('ffffff', '26222b'))
        # Only hex: not signed pairs that int() would take.
        for odd in ('-f-f-f', '+f+f+f', 'ffffff80', ' 0x0f0 '):
            self.assertIsNone(parse_hex_colour(odd), odd)
        self.assertEqual(parse_hex_colour(' #FFF '), (255, 255, 255))

    def test_a_target_bar_is_seen_on_its_tile(self):
        # The target's colour where it shows: green on a blue tile, or the tile's own colour on its pale wash.
        self.assertEqual(target_bar_colour('008000', '23527c', 'solid', 'ffffff'), '008000')
        self.assertEqual(target_bar_colour('23527c', '23527c', 'pale', 'ffffff'), '23527c')
        # The tile's own colour on a solid tile (a full bar looked empty, an outline): its text colour instead.
        self.assertEqual(target_bar_colour('2d5f8b', '23527c', 'solid', 'ffffff'), 'ffffff')
        self.assertEqual(target_bar_colour('ffca28', 'ffc107', 'solid', '26222b'), '26222b')
        # Too light for a pale tile's wash: a darker shade of it. A red target on a blue tile keeps its red.
        shade = target_bar_colour('ffeb3b', '23527c', 'pale', 'ffffff')
        self.assertGreaterEqual(contrast_ratio(parse_hex_colour(shade), (255, 255, 255)), 3)
        self.assertEqual(target_bar_colour('dc3545', '23527c', 'solid', 'ffffff'), 'dc3545')
        self.assertEqual(target_bar_colour('nonsense', '23527c', 'solid', 'ffffff'), 'nonsense')

    def test_a_light_text_colour_chosen_is_darkened_for_a_pale_tile(self):
        # White chosen for a dark solid tile: white text on it, but a grey that reads on its pale wash.
        text, ink = tile_text_colours('23527c', 'ffffff')
        self.assertEqual(text, 'ffffff')
        self.assertGreaterEqual(contrast_ratio(parse_hex_colour(ink), (255, 255, 255)), 4.5)
        self.assertEqual(tile_text_colours('ffffff', 'aa0000'), ('aa0000', 'aa0000'))

    def test_the_text_colour_is_in_the_dashboard_report_editor_and_kept_only_if_chosen(self):
        dashboard_report = self.on(self.dashboard(), self.single_value())
        form = SimpleNamespace(fields={}, cleaned_data={'tile_colour': '', 'tile_text_colour': '#AA0000'})
        dashboard_report.report.singlevaluereport.dashboard_fields(form, dashboard_report, layout=[])
        self.assertIn('tile_text_colour', form.fields)
        dashboard_report.report.singlevaluereport.save_extra_dashboard_fields(form, dashboard_report)
        self.assertEqual(dashboard_report.options, {'tile_text_colour': 'AA0000'})
        form.cleaned_data['tile_text_colour'] = ''
        dashboard_report.report.singlevaluereport.save_extra_dashboard_fields(form, dashboard_report)
        self.assertEqual(dashboard_report.options, {})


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


class DeleteFromTheDashboardTests(DashboardTestData):
    def post(self, dashboard_report, button):
        url = reverse('advanced_report_builder:dashboard_report_modal', kwargs={'slug': f'pk-{dashboard_report.pk}'})
        response = self.client.post(url, {'button': button}, **AJAX)
        self.assertEqual(response.status_code, 200)
        return json.dumps(response.json())

    def delete(self, dashboard_report):
        """The question asked, then the answer Yes: the question back."""
        question = self.post(dashboard_report, 'delete')
        self.post(dashboard_report, 'confirm_delete')
        self.assertFalse(DashboardReport.objects.filter(pk=dashboard_report.pk).exists())
        return question

    def test_an_unshared_report_off_its_last_dashboard_is_deleted_with_its_versions(self):
        report = self.single_value(shared=False)
        question = self.delete(self.on(self.dashboard(), report))
        self.assertIn('deletes it completely', question)
        self.assertFalse(Report.objects.filter(pk=report.pk).exists())
        self.assertFalse(ReportQuery.objects.filter(report_id=report.pk).exists())

    def test_a_shared_report_is_only_taken_off(self):
        report = self.single_value(shared=True)
        question = self.delete(self.on(self.dashboard(), report))
        self.assertIn('The report itself is kept', question)
        self.assertTrue(Report.objects.filter(pk=report.pk).exists())

    def test_an_unshared_report_still_on_a_dashboard_is_only_taken_off(self):
        report = self.single_value(shared=False)
        board = self.dashboard()
        for other in (self.on(self.dashboard('Other'), report), self.on(board, report)):  # elsewhere, or here again
            question = self.delete(self.on(board, report))
            self.assertIn('The report itself is kept', question)
            self.assertTrue(Report.objects.filter(pk=report.pk).exists())
            other.delete()

    @override_settings(
        DJANGO_ADVANCED_PERMISSION_CHECK='report_builder_examples.test_dashboard_features.deny_report_editors'
    )
    def test_someone_who_may_not_edit_the_report_only_takes_it_off(self):
        report = self.single_value(shared=False)
        question = self.delete(self.on(self.dashboard(), report))
        self.assertIn('The report itself is kept', question)
        self.assertTrue(Report.objects.filter(pk=report.pk).exists())

    def test_it_is_decided_again_as_it_is_deleted(self):
        report = self.single_value(shared=False)
        dashboard_report = self.on(self.dashboard(), report)
        self.assertIn('deletes it completely', self.post(dashboard_report, 'delete'))
        Report.objects.filter(pk=report.pk).update(shared=True)  # made shared since the question
        self.post(dashboard_report, 'confirm_delete')
        self.assertTrue(Report.objects.filter(pk=report.pk).exists())

    def test_a_multi_value_report_with_its_own_default_style_is_deleted(self):
        from advanced_report_builder.models import MultiCellStyle, MultiValueReport

        report = MultiValueReport.objects.create(name='grid', report_type=self.contract_type, rows=1, columns=1)
        style = MultiCellStyle.objects.create(multi_value_report=report, name='plain')
        MultiValueReport.objects.filter(pk=report.pk).update(default_multi_cell_style=style)
        report = MultiValueReport.objects.get(pk=report.pk)
        report.shared = False
        report.save()
        self.delete(self.on(self.dashboard(), report))
        self.assertFalse(Report.objects.filter(pk=report.pk).exists())

    def test_cancel_keeps_both(self):
        report = self.single_value(shared=False)
        dashboard_report = self.on(self.dashboard(), report)
        self.post(dashboard_report, 'delete')
        self.assertTrue(DashboardReport.objects.filter(pk=dashboard_report.pk).exists())
        self.assertTrue(Report.objects.filter(pk=report.pk).exists())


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


# ---- a bar chart by a field, and a card's link ----


def chart_rows(html):
    """The rows a bar chart draws from (its table's data, in the page): [[label, value], ...]."""
    match = re.search(r'"data": (\[\[.*?\]\]), "targets"', html)
    return json.loads(match.group(1)) if match else []


class BarChartByFieldTests(DashboardTestData):
    """Contracts: temperature Hot 2, Warm 1, Cold 1; company Acme 2, Birch Ltd 1, Cedar & Co 1; valid Yes 2, No 2."""

    def chart(self, category_field='temperature', **fields):
        fields = {
            'axis_scale': ANNOTATION_VALUE_MONTH,
            'date_field': '',
            'show_blank_dates': False,
            'axis_type': BarChartReport.AxisType.FIELD,
            **fields,
        }
        report = BarChartReport.objects.create(
            name='By a field',
            report_type=self.contract_type,
            category_field=category_field,
            axis_value_type=ANNOTATION_CHOICE_COUNT,
            fields=[{'field': 'currency_amount', 'title': 'Contracts'}],
            **fields,
        )
        ReportQuery.objects.create(report=report, name='Standard', order=1)
        return report

    def rows(self, report):
        response = self.client.get(reverse('report_builder_examples:view_report', args=[report.slug]))
        self.assertEqual(response.status_code, 200)
        return chart_rows(response.content.decode())

    def test_one_bar_for_each_choice_counted(self):
        self.assertEqual(self.rows(self.chart()), [['Cold', '1'], ['Warm', '1'], ['Hot', '2']])

    def test_one_bar_for_each_related_record_by_its_name(self):
        # A name is data in the page's script, not markup: it can't end the script early.
        Company.objects.filter(name='Birch Ltd').update(name='Birch</script><b>x')
        self.assertNotIn(
            '</script><b>x',
            self.client.get(
                reverse('report_builder_examples:view_report', args=[self.chart('company').slug])
            ).content.decode(),
        )
        Company.objects.filter(name__startswith='Birch').update(name='Birch Ltd')
        self.assertEqual(
            sorted(self.rows(self.chart('company'))), [['Acme', '2'], ['Birch Ltd', '1'], ['Cedar & Co', '1']]
        )

    def test_yes_and_no_for_a_yes_no_field(self):
        self.assertEqual(sorted(self.rows(self.chart('valid'))), [['No', '2'], ['Yes', '2']])

    def test_no_value_has_a_bar_that_says_so(self):
        from advanced_report_builder.views.bar_charts import NO_CATEGORY_LABEL, BarChartView

        for name, value, expected in (('temperature', 2, 'Hot'), ('company', None, NO_CATEGORY_LABEL)):
            view = BarChartView()
            view.chart_report = SimpleNamespace(category_field=name)
            columns = []
            view.get_category_field(columns, Contract)
            label = columns[0].lambda_function
            self.assertEqual(label(value), expected)
            self.assertEqual(label(None), NO_CATEGORY_LABEL)
            self.assertEqual(label(''), NO_CATEGORY_LABEL)

    def test_a_chart_saved_with_date_settings_on_still_draws_its_fields_bars(self):
        report = self.chart(show_blank_dates=True, show_breakdown=True)
        response = self.client.get(reverse('report_builder_examples:view_report', args=[report.slug]))
        html = response.content.decode()
        self.assertEqual(chart_rows(html), [['Cold', '1'], ['Warm', '1'], ['Hot', '2']])
        self.assertNotIn("type: 'time'", html)
        self.assertNotIn('bar_chart_show_breakdown', html)
        report.refresh_from_db()
        self.assertTrue(report.show_breakdown)

    def test_a_field_that_is_not_there_says_so(self):
        report = self.chart('no_such_field')
        response = self.client.get(reverse('report_builder_examples:view_report', args=[report.slug]))
        self.assertIn('The field the bars are for (no_such_field) is not on', response.content.decode())

    def test_date_charts_are_as_before(self):
        report = self.chart(category_field=None, axis_type=BarChartReport.AxisType.DATE, date_field='start_date')
        rows = self.rows(report)
        self.assertEqual(sum(int(v) for _label, v in rows), 4)
        self.assertNotIn('Hot', json.dumps(rows))

    # ---- the editor ----

    def post(self, slug, **changes):
        data = {
            'name': 'Made in the editor',
            'report_type': self.contract_type.pk,
            'bar_chart_orientation': BarChartReport.BarChartOrientation.VERTICAL,
            'axis_value_type': ANNOTATION_CHOICE_COUNT,
            'axis_type': BarChartReport.AxisType.FIELD,
            'category_field': 'temperature',
            'axis_scale': '',
            'date_field_type': BarChartReport.DATE_FIELD_SINGLE,
            'date_field': '',
            'fields': json.dumps([{'field': 'currency_amount', 'title': 'Contracts'}]),
            **changes,
        }
        url = reverse('advanced_report_builder:bar_chart_modal', kwargs={'slug': slug})
        return self.client.post(url, data, **AJAX)

    def test_a_new_chart_can_be_by_a_field_without_a_date(self):
        response = self.post('-')
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('is-invalid', response.content.decode())
        report = BarChartReport.objects.get(name='Made in the editor')
        self.assertEqual((report.axis_type, report.category_field), (BarChartReport.AxisType.FIELD, 'temperature'))
        self.assertFalse(report.show_breakdown)

    def test_by_a_field_needs_its_field(self):
        self.post('-', category_field='')
        self.assertFalse(BarChartReport.objects.filter(name='Made in the editor').exists())

    def test_by_dates_still_needs_a_date_and_a_scale(self):
        self.post('-', axis_type=BarChartReport.AxisType.DATE)
        self.assertFalse(BarChartReport.objects.filter(name='Made in the editor').exists())
        self.post(
            '-', axis_type=BarChartReport.AxisType.DATE, date_field='start_date', axis_scale=ANNOTATION_VALUE_MONTH
        )
        self.assertTrue(BarChartReport.objects.filter(name='Made in the editor').exists())

    def test_the_field_list_is_for_the_report_type_chosen(self):
        url = reverse('advanced_report_builder:bar_chart_modal', kwargs={'slug': '-'})
        for report_type, present, absent in (
            (self.contract_type, 'temperature', 'date'),
            (self.payment_type, 'company', 'temperature'),
        ):
            body = {'select2': 'category_field', 'report_type': str(report_type.pk), 'search': ''}
            response = self.client.post(url, json.dumps(body), content_type='application/json', **AJAX)
            names = [r['id'] for r in response.json()['results']]
            self.assertIn(present, names)
            self.assertNotIn(absent, names)

    def test_only_fields_the_report_type_offers(self):
        from advanced_report_builder.views.bar_charts import category_field_choices

        # Company's builder class shows its category as a column of its own, not the field.
        company_type = ReportType.objects.get(content_type__model='company')
        names = [name for name, _label in category_field_choices(company_type)]
        self.assertIn('active', names)
        self.assertNotIn('company_category', names)
        # A chart's own field is kept, so its editor still shows it and can save it.
        names = [name for name, _label in category_field_choices(company_type, keep='company_category')]
        self.assertIn('company_category', names)
        chart = BarChartReport.objects.create(
            name='by category',
            report_type=company_type,
            axis_type=BarChartReport.AxisType.FIELD,
            category_field='company_category',
            axis_value_type=ANNOTATION_CHOICE_COUNT,
            axis_scale=ANNOTATION_VALUE_MONTH,
            date_field='',
            fields=[],
        )
        html = self.modal_html('advanced_report_builder:bar_chart_modal', f'pk-{chart.pk}')
        self.assertIn('"id": "company_category", "text": "Company%20category"', html)

    def test_a_saved_fields_label_reaches_the_editor_quoted(self):
        from unittest import mock

        report = self.chart()
        label = '50% "hot" `now` ${x} </script>'
        with mock.patch(
            'advanced_report_builder.views.bar_charts.category_field_choices', return_value=[('temperature', label)]
        ):
            html = self.modal_html('advanced_report_builder:bar_chart_modal', f'pk-{report.pk}')
        self.assertIn('50%25%20%22hot%22%20%60now%60%20$%7Bx%7D%20%3C/script%3E', html)
        self.assertNotIn(label, html)


class CardLinkTests(DashboardTestData):
    def test_a_card_with_text_and_an_address_has_the_link_at_its_foot(self):
        board = self.dashboard()
        self.on(board, self.single_value('linked'), order=1, link_text='Open <the> board', link_url='/report/x/')
        self.on(board, self.single_value('text only'), order=2, link_text='No address')
        html = self.dashboard_html(board)
        self.assertIn('<a href="/report/x/">Open &lt;the&gt; board', html)
        self.assertEqual(html.count('class="arb-card-link"'), 1)
        self.assertNotIn('No address', html)
        # Its script puts it in the report's own card: the last .report-card (a pivot table's filters come first),
        # or a top tile. That it lands there in a browser is checked by tests/test_dashboard_theme.py.
        self.assertIn('querySelectorAll(".card.report-card")', html)

    def test_an_address_saved_without_the_check_is_not_shown(self):
        board = self.dashboard()
        self.on(board, self.single_value(), order=1, link_text='Click me', link_url='javascript:alert(1)')
        html = self.dashboard_html(board)
        self.assertNotIn('Click me', html)
        self.assertNotIn('javascript:alert', html)

    def test_half_a_link_is_an_error_in_the_editor(self):
        board = self.dashboard()
        card = self.on(board, self.single_value(), order=1)
        url = reverse('advanced_report_builder:dashboard_report_modal', kwargs={'slug': f'pk-{card.pk}'})
        for data, field in (({'link_text': 'Open'}, 'link_url'), ({'link_url': '/x/'}, 'link_text')):
            response = self.client.post(url, {'size': card.size, 'display_option': card.display_option, **data}, **AJAX)
            self.assertIn(f'div_id_{field}', response.content.decode())
            card.refresh_from_db()
            self.assertEqual((card.link_text, card.link_url), ('', ''))

    def test_only_a_page_here_or_a_web_address(self):
        field = DashboardReport._meta.get_field('link_url')
        for good in ('', '/report/x/', 'https://example.com/a', 'http://example.com'):
            field.run_validators(good)
        for bad in (
            'javascript:alert(1)',
            '//evil.example.com',
            '/\\evil.example.com',
            '/a b',
            'report/x',
            'ftp://x.com',
        ):
            with self.assertRaises(ValidationError):
                field.run_validators(bad)

    def test_its_settings_are_in_the_card_editor(self):
        board = self.dashboard()
        card = self.on(board, self.single_value(), order=1)
        html = self.modal_html('advanced_report_builder:dashboard_report_modal', f'pk-{card.pk}')
        self.assertIn('id_link_text', html)
        self.assertIn('id_link_url', html)

    def test_the_every_report_type_sample_builds_and_links_its_chart_to_the_board(self):
        call_command('create_report_types_dashboard', stdout=io.StringIO())
        board = Dashboard.objects.get(name='Every report type')
        self.assertEqual(board.dashboardreport_set.count(), 11)
        # One of every kind the report builder can duplicate, a custom report too.
        self.assertEqual(
            {dashboard_report.report.instance_type for dashboard_report in board.dashboardreport_set.all()},
            set(DuplicateReport.duplicate_methods),
        )
        html = self.dashboard_html(board)
        self.assertIn('Open the contracts board', html)
        self.assertIn('<th>Company name</th>', html)  # the custom report, drawn by the project's own template


# ---- a Grid dashboard ----


class DashboardGridTests(DashboardTestData):
    def grid_board(self, **fields):
        board = self.dashboard(layout=DashboardLayout.GRID, display_option=DisplayOption.TWO_PER_ROW, **fields)
        self.top = self.on(board, self.single_value('top'), order=1, top=True)
        self.first = self.on(board, self.single_value('first'), order=1)
        self.large = self.on(board, self.single_value('large'), order=2, size=DisplaySizeOption.LARGE)
        self.third = self.on(board, self.single_value('third'), order=3)
        return board

    def boxes(self, html):
        """Each box on the page: {dashboard report id: (x, y, w, h)}."""
        found = re.findall(r'gs-id="(\d+)" gs-x="(\d+)" gs-y="(\d+)"\s+gs-w="(\d+)" gs-h="(\d+)"', html)
        return {int(i): tuple(int(v) for v in rest) for i, *rest in found}

    def save(self, board, items, edit=True):
        name = 'edit_dashboard' if edit else 'view_dashboard'
        url = reverse(f'report_builder_examples:{name}', args=[board.slug])
        body = {'ajax': 'save_grid', 'items': items}
        return self.client.post(url, json.dumps(body), content_type='application/json', **AJAX)

    def test_rows_is_the_default_and_draws_no_grid(self):
        board = self.dashboard()
        self.on(board, self.single_value(), order=1)
        self.assertEqual(board.layout, DashboardLayout.ROWS)
        html = self.dashboard_html(board)
        self.assertNotIn('grid-stack-item', html)
        self.assertIn('dashboard_item', html)

    def test_a_new_grid_is_laid_out_as_its_rows_were(self):
        board = self.grid_board()
        boxes = self.boxes(self.dashboard_html(board))
        self.assertEqual(boxes[self.top.pk], (0, 0, 12, 2))
        self.assertEqual(boxes[self.first.pk], (0, 2, 6, 2))
        # Large is double: a whole row of two per row, so it starts the next row.
        self.assertEqual(boxes[self.large.pk], (0, 4, 12, 2))
        self.assertEqual(boxes[self.third.pk], (0, 6, 6, 2))

    def test_a_box_moved_or_resized_keeps_its_place_and_the_rest_go_below(self):
        board = self.grid_board()
        DashboardReport.objects.filter(pk=self.third.pk).update(grid_x=3, grid_y=0, grid_w=9, grid_h=4)
        boxes = self.boxes(self.dashboard_html(board))
        self.assertEqual(boxes[self.third.pk], (3, 0, 9, 4))
        self.assertEqual(boxes[self.top.pk], (0, 4, 12, 2))

    def test_edit_mode_saves_where_the_boxes_are_kept_within_the_grid(self):
        board = self.grid_board()
        other = self.on(self.dashboard('other'), self.single_value('elsewhere'), order=1)
        items = [
            {'id': self.first.pk, 'x': 6, 'y': 1, 'w': 6, 'h': 3},
            {'id': self.large.pk, 'x': 10, 'y': -4, 'w': 40, 'h': 999},
            {'id': other.pk, 'x': 1, 'y': 1, 'w': 1, 'h': 1},
            {'id': 'nonsense'},
        ]
        self.assertEqual(self.save(board, items).status_code, 200)
        self.first.refresh_from_db()
        self.large.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual((self.first.grid_x, self.first.grid_y, self.first.grid_w, self.first.grid_h), (6, 1, 6, 3))
        self.assertEqual((self.large.grid_x, self.large.grid_y, self.large.grid_w, self.large.grid_h), (0, 0, 12, 50))
        self.assertIsNone(other.grid_w)

    def test_a_report_this_user_may_not_see_is_given_a_box_too(self):
        from report_builder_examples.models import ReportPermission

        board = self.grid_board()
        ReportPermission.objects.create(report=self.large.report, requires_superuser=True)
        DashboardReport.objects.filter(pk=self.third.pk).update(grid_x=0, grid_y=0, grid_w=4, grid_h=3)
        self.client.force_login(UserProfile.objects.create_user('plain', 'plain@example.com', 'secret'))
        html = self.dashboard_html(board)
        self.assertIn('No permission to view', html)
        boxes = self.boxes(html)
        self.assertEqual(len(boxes), 4)
        self.assertEqual(boxes[self.large.pk][2:], (12, 2))  # its own box, found by its id

    def test_a_single_value_not_sized_by_hand_grows_to_fit_and_nothing_else_does(self):
        board = self.grid_board()
        chart = self.on(board, BarChartByFieldTests.chart(self), order=4)
        DashboardReport.objects.filter(pk=self.third.pk).update(grid_x=0, grid_y=0, grid_w=6, grid_h=2)
        html = self.dashboard_html(board)
        fits = {int(i) for i in re.findall(r'gs-id="(\d+)"[^>]*data-arb-fit="1"', html)}
        # dashboard.js makes these as tall as their tiles need; a chart fills its box, and one sized by hand keeps it.
        self.assertEqual(fits, {self.top.pk, self.first.pk, self.large.pk})
        # Saved after another box is moved, one still fitting is sent with no height: it's kept so, and goes on
        # fitting. A chart can't be: it gets a row.
        items = [
            {'id': self.first.pk, 'x': 6, 'y': 2, 'w': 6, 'h': 0},
            {'id': chart.pk, 'x': 0, 'y': 8, 'w': 6, 'h': 0},
        ]
        self.save(board, items)
        self.first.refresh_from_db()
        chart.refresh_from_db()
        self.assertEqual((self.first.grid_w, self.first.grid_h, chart.grid_h), (6, 0, 1))
        html = self.dashboard_html(board)
        self.assertEqual(self.boxes(html)[self.first.pk], (6, 2, 6, 2))
        self.assertIn(self.first.pk, {int(i) for i in re.findall(r'gs-id="(\d+)"[^>]*data-arb-fit="1"', html)})

    def test_odd_saves_are_ignored(self):
        board = self.grid_board()
        for items in (5, 'x', [5], [{'id': self.first.pk, 'x': 1e999}]):
            self.assertEqual(self.save(board, items).status_code, 200)
        self.first.refresh_from_db()
        self.assertIsNone(self.first.grid_w)

    def test_view_mode_saves_nothing(self):
        board = self.grid_board()
        self.save(board, [{'id': self.first.pk, 'x': 6, 'y': 1, 'w': 6, 'h': 3}], edit=False)
        self.first.refresh_from_db()
        self.assertIsNone(self.first.grid_w)

    def test_layout_is_in_the_dashboards_editor(self):
        self.assertIn('layout', dashboard_modal_fields())

    def test_a_grid_has_no_top_every_single_value_is_a_tile_and_the_rest_keep_their_cards(self):
        board = self.grid_board()
        chart = self.on(board, BarChartByFieldTests.chart(self), order=4, top=True)
        self.assertTrue(self.first.shown_as_tile())
        self.assertTrue(self.top.shown_as_tile())
        self.assertFalse(chart.shown_as_tile())
        html = self.dashboard_html(board)
        self.assertEqual(html.count('<div class="card report-card">'), 1)
        self.assertNotIn('id="top_reports"', html)

        rows = self.dashboard('rows')
        self.assertTrue(self.on(rows, self.single_value('a top one'), order=1, top=True).shown_as_tile())
        self.assertFalse(self.on(rows, self.single_value('in a row'), order=1).shown_as_tile())

    def test_a_grids_report_editor_has_no_top_switch(self):
        from advanced_report_builder.views.dashboard import DashboardReportModal

        def fields(dashboard_report):
            modal = DashboardReportModal()
            modal.object = dashboard_report
            return modal.form_fields

        self.grid_board()
        self.assertNotIn('top', fields(self.first))
        self.assertIn('top', fields(self.on(self.dashboard('rows'), self.single_value('in a row'), order=1)))

    def test_back_to_rows_keeps_the_grid_for_next_time(self):
        board = self.grid_board()
        self.save(board, [{'id': self.first.pk, 'x': 6, 'y': 1, 'w': 6, 'h': 3}])
        Dashboard.objects.filter(pk=board.pk).update(layout=DashboardLayout.ROWS)
        self.assertNotIn('grid-stack-item', self.dashboard_html(Dashboard.objects.get(pk=board.pk)))
        self.first.refresh_from_db()
        self.assertEqual(self.first.grid_w, 6)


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


# ---- the icon: one chooser ----


class IconChooserTests(DashboardTestData):
    def setUp(self):
        self.client.force_login(self.user)

    def saved(self, name, **changes):
        post_new_single_value(self, name=name, **changes)
        return SingleValueReport.objects.get(name=name)

    def test_picking_an_icon_is_all_it_takes(self):
        report = self.saved('Truck', icon_choice='icon:truck')
        self.assertEqual((report.icon_type, report.icon_name), (SingleValueReport.IconType.LIST, 'truck'))

    def test_none_and_automatic_are_in_the_same_list(self):
        self.assertEqual(self.saved('Auto', icon_choice='auto').icon_type, SingleValueReport.IconType.AUTOMATIC)
        self.assertEqual(self.saved('Plain', icon_choice='none').icon_type, SingleValueReport.IconType.NONE)
        # Cleared with the chooser's x: no icon, whatever the hidden fields still say.
        cleared = self.saved('Cleared', icon_choice='', icon_type=SingleValueReport.IconType.LIST, icon_name='truck')
        self.assertEqual(cleared.icon_type, SingleValueReport.IconType.NONE)

    def test_an_image_still_needs_one(self):
        self.assertIn('Please choose an image', post_new_single_value(self, name='No image', icon_choice='image'))

    def test_an_icon_not_in_the_list_is_refused(self):
        self.assertIn('Select a valid choice', post_new_single_value(self, name='Odd', icon_choice='icon:nope'))

    def test_the_editor_opens_on_the_reports_own_icon(self):
        listed = self.single_value('listed', icon_type=SingleValueReport.IconType.LIST, icon_name='truck')
        html = self.modal_html('advanced_report_builder:single_value_modal', f'pk-{listed.pk}')
        self.assertRegex(html, r'<option value="icon:truck"[^>]*selected')
        self.assertNotIn('Choose icon', html)
        self.assertIn('type="hidden" name="icon_type" value="2"', html)
        auto = self.single_value('auto', icon_type=SingleValueReport.IconType.AUTOMATIC)
        html = self.modal_html('advanced_report_builder:single_value_modal', f'pk-{auto.pk}')
        self.assertRegex(html, r'<option value="auto"[^>]*selected')
        # Font Awesome classes are offered only to a report that already has them.
        self.assertNotIn('value="custom"', html)
        own = self.single_value('own', icon_type=SingleValueReport.IconType.CUSTOM, icon='fas fa-truck')
        html = self.modal_html('advanced_report_builder:single_value_modal', f'pk-{own.pk}')
        self.assertRegex(html, r'<option value="custom"[^>]*selected')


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

    def test_a_draft_is_marked_until_its_save_and_one_left_a_day_is_deleted(self):
        from advanced_report_builder.views.draft import delete_abandoned_drafts

        post_new_single_value(self, name='Drafted', button='add_query')
        report = Report.objects.get(name='Drafted')
        self.assertTrue(report.draft)
        draft = MultiQueryModalMixin.draft_check(report.pk, self.user.pk)
        post_new_single_value(self, slug=f'pk-{report.pk}-new-True-draft-{draft}', name='Drafted')
        report.refresh_from_db()
        self.assertFalse(report.draft)  # its Save keeps it
        # Drafts left a day go as a new one's made; one newer, a kept report, and one used on two dashboards stay.
        old = timezone.now() - timezone.timedelta(days=2)
        left = self.single_value('left')
        newer = self.single_value('newer')
        used = self.single_value('used')
        kept = self.single_value('kept')
        Report.objects.filter(pk__in=[left.pk, used.pk]).update(draft=True, created=old)
        Report.objects.filter(pk=newer.pk).update(draft=True)
        Report.objects.filter(pk=kept.pk).update(created=old)
        self.on(self.dashboard('One'), used)
        self.on(self.dashboard('Two'), used)
        post_new_single_value(self, name='Another', button='add_query')
        self.assertEqual(
            set(Report.objects.values_list('name', flat=True)), {'Drafted', 'newer', 'used', 'kept', 'Another'}
        )
        self.assertEqual(delete_abandoned_drafts(), 0)
        Report.objects.filter(name='Another').update(created=old)
        out = io.StringIO()
        call_command('delete_abandoned_drafts', stdout=out)
        self.assertIn('Deleted 1 ', out.getvalue())

    def test_a_draft_put_on_a_dashboard_is_kept_and_a_multi_values_style_lets_it_go(self):
        from advanced_report_builder.models import MultiCellStyle, MultiValueReport
        from advanced_report_builder.views.draft import delete_abandoned_drafts

        old = timezone.now() - timezone.timedelta(days=2)
        # Left as a draft in the reports area, then put on a dashboard with Add Report: put to use.
        used = self.single_value('used')
        Report.objects.filter(pk=used.pk).update(draft=True, created=old)
        dashboard = self.dashboard()
        url = reverse('advanced_report_builder:add_dashboard_report', kwargs={'slug': str(dashboard.pk)})
        self.client.post(url, {'report': str(used.pk)}, **AJAX)
        # A multi value draft with a default cell style (protected): deleted all the same.
        multi = MultiValueReport.objects.create(name='multi', rows=1, columns=1)
        style = MultiCellStyle.objects.create(multi_value_report=multi, name='style')
        MultiValueReport.objects.filter(pk=multi.pk).update(default_multi_cell_style=style)
        Report.objects.filter(pk=multi.pk).update(draft=True, created=old)
        self.assertEqual(delete_abandoned_drafts(), 1)
        self.assertEqual(list(Report.objects.values_list('name', flat=True)), ['used'])

    def test_a_copy_of_a_draft_is_not_one(self):
        report = self.single_value('a draft')
        Report.objects.filter(pk=report.pk).update(draft=True)
        url = reverse('advanced_report_builder:duplicate_report_modal', kwargs={'slug': f'pk-{report.pk}'})
        self.client.post(url, {'button': 'duplicate'}, **AJAX)
        self.assertFalse(Report.objects.exclude(pk=report.pk).get().draft)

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


class NewReportWithPartsTests(DashboardTestData):
    """Kanban, calendar and multi value: their parts (lanes, data sets, cell styles...) added before the first Save,
    each saving the report as a draft first; or one Save that finishes."""

    EDITORS = {
        'kanban': ('advanced_report_builder:kanban_modal', {}, ('add_lane', 'add_description')),
        'calendar': (
            'advanced_report_builder:calendar_modal',
            {'height': 600, 'view_type': CALENDAR_VIEW_TYPE_MONTH},
            ('add_data_set', 'add_description'),
        ),
        'multi value': (
            'advanced_report_builder:multi_value_modal',
            {'rows': 2, 'columns': 2},
            ('add_cell_style', 'add_held_query', 'edit_cells'),
        ),
    }

    def post(self, url_name, slug='-', **data):
        url = reverse(url_name, kwargs={'slug': slug})
        response = self.client.post(url, {'notes': '', **data}, **AJAX)
        self.assertEqual(response.status_code, 200)
        return json.dumps(response.json())

    def test_a_new_one_offers_its_parts_and_one_save_finishes_on_its_page(self):
        for kind, (url_name, fields, buttons) in self.EDITORS.items():
            with self.subTest(kind):
                html = json.dumps(self.modal_html(url_name, '-'))
                for button in buttons:
                    self.assertIn(f'\\"button\\": \\"{button}\\"', html)
                commands = self.post(url_name, name=f'one save {kind}', **fields)
                report = Report.objects.get(name=f'one save {kind}')
                self.assertIn(reverse('report_builder_examples:view_report', args=[report.slug]), commands)

    def test_adding_a_part_saves_a_draft_and_opens_the_parts_editor(self):
        for kind, (url_name, fields, buttons) in self.EDITORS.items():
            for button in buttons:
                with self.subTest(kind=kind, button=button):
                    commands = self.post(url_name, name='', button=button, **fields)
                    report = Report.objects.order_by('-pk').first()
                    self.assertTrue(report.name.startswith('New '), report.name)
                    draft = DraftFlowMixin.draft_check(report.pk, self.user.pk)
                    slug = f'pk-{report.pk}-new-True-draft-{draft}'
                    self.assertIn(f'{slug}-then-{button}', commands)
                    # Reopened as a draft: Cancel throws it away, and it posts the button to open the part's editor.
                    html = self.modal_html(url_name, f'{slug}-then-{button}')
                    self.assertIn('arb-draft-marker', html)
                    self.assertIn(f'\\"button\\": \\"{button}\\"', json.dumps(html))
                    # Posted on the saved draft: the part's editor, for this report.
                    self.assertIn(f'_report_id-{report.pk}/', self.post(url_name, slug, button=button, **fields))
                    self.post(url_name, slug, button='discard_draft', **fields)
                    self.assertFalse(Report.objects.filter(pk=report.pk).exists())

    def test_save_on_a_draft_keeps_it_and_goes_to_its_page(self):
        url_name, fields, _buttons = self.EDITORS['kanban']
        self.post(url_name, name='kept', button='add_lane', **fields)
        report = Report.objects.get(name='kept')
        draft = DraftFlowMixin.draft_check(report.pk, self.user.pk)
        commands = self.post(url_name, f'pk-{report.pk}-new-True-draft-{draft}', name='kept', **fields)
        self.assertIn(reverse('report_builder_examples:view_report', args=[report.slug]), commands)
        self.assertTrue(Report.objects.filter(pk=report.pk).exists())


class EditReportsPermissionTests(DashboardTestData):
    """Someone the app's permission check refuses advanced_report_builder:edit_reports keeps the dashboard's quick
    edits, and is neither offered nor let into anything that makes or changes a report."""

    DENIED = 'You do not have permission to do this.'

    def tile_url(self, dashboard_report):
        return reverse('advanced_report_builder:dashboard_report_modal', kwargs={'slug': f'pk-{dashboard_report.pk}'})

    @override_settings(
        DJANGO_ADVANCED_PERMISSION_CHECK='report_builder_examples.test_dashboard_features.deny_edit_reports'
    )
    def test_the_quick_edits_stay_open(self):
        dashboard = self.dashboard()
        dashboard_report = self.on(dashboard, self.single_value(shared=True))
        html = self.client.get(self.tile_url(dashboard_report), **AJAX).content.decode()
        self.assertIn('id_name_override', html)
        self.assertNotIn(self.DENIED, html)
        self.assertNotIn('Edit the report', html)
        dashboard_html = self.modal_html('advanced_report_builder:dashboard_modal', str(dashboard.pk))
        self.assertNotIn(self.DENIED, dashboard_html)
        # Add Report: a report already made, yes; Other…, a new one, no.
        html = self.modal_html('advanced_report_builder:add_dashboard_report', str(dashboard.pk))
        self.assertIn('contracts', html)
        self.assertNotIn('Other…', html)
        url = reverse('advanced_report_builder:add_dashboard_report', kwargs={'slug': str(dashboard.pk)})
        self.assertEqual(self.client.post(url, {'button': 'new_report'}, **AJAX).status_code, 403)

    @override_settings(
        DJANGO_ADVANCED_PERMISSION_CHECK='report_builder_examples.test_dashboard_features.deny_edit_reports'
    )
    def test_every_report_editor_is_refused(self):
        dashboard = self.dashboard()
        report = self.single_value()
        dashboard_report = self.on(dashboard, report)
        self.assertEqual(
            self.client.post(self.tile_url(dashboard_report), {'button': 'edit_report'}, **AJAX).status_code, 403
        )
        query = report.reportquery_set.get()
        for url_name, slug in (
            ('advanced_report_builder:dashboard_new_report', f'pk-{dashboard.pk}'),
            ('advanced_report_builder:single_value_modal', f'pk-{report.pk}'),
            ('advanced_report_builder:query_modal', f'pk-{query.pk}'),
            ('advanced_report_builder:duplicate_report_modal', f'pk-{report.pk}'),
            *((url_name, '-') for _, url_name, _ in NEW_REPORT_TYPES),
        ):
            with self.subTest(url_name):
                self.assertIn(self.DENIED, self.modal_html(url_name, slug))
        # Refused on a post as well, and nothing made.
        reports = Report.objects.count()
        url = reverse('advanced_report_builder:kanban_modal', kwargs={'slug': '-'})
        self.client.post(url, {'name': 'not made', 'notes': '', 'button': 'add_lane'}, **AJAX)
        self.assertEqual(Report.objects.count(), reports)

    # The modals that don't make or change a report: the dashboard's quick edits, a breakdown, picking an option.
    # Targets are kept apart from reports (their own page), so ask their own names.
    NOT_EDITORS = {
        'DashboardModal',
        'DashboardReportModal',
        'DashboardAddReportModal',
        'BarChartShowBreakdownModal',
        'MultiValueShowBreakdownModal',
        'SingleValueShowBreakdownModal',
        'SelectOptionModal',
        'TargetModal',
        'TargetColourModal',
    }

    def test_every_modal_but_the_quick_edits_asks_it(self):
        from advanced_report_builder.urls import urlpatterns

        views = {getattr(pattern.callback, 'view_class', None) for pattern in urlpatterns}
        modals = {view for view in views if hasattr(view, 'modal_permission')}
        self.assertGreater(len(modals), 30)
        for modal in modals:
            with self.subTest(modal.__name__):
                self.assertEqual(getattr(modal, 'edits_reports', False), modal.__name__ not in self.NOT_EDITORS)

    @override_settings(
        DJANGO_ADVANCED_PERMISSION_CHECK='report_builder_examples.test_dashboard_features.deny_edit_reports'
    )
    def test_the_quick_edits_save(self):
        dashboard = self.dashboard()
        report = self.single_value(shared=False)
        dashboard_report = self.on(dashboard, report)
        response = self.client.post(
            self.tile_url(dashboard_report),
            {
                'name_override': 'Renamed',
                'size': str(dashboard_report.size),
                'display_option': str(dashboard_report.display_option),
            },
            **AJAX,
        )
        self.assertEqual(response.status_code, 200)
        dashboard_report.refresh_from_db()
        self.assertEqual(dashboard_report.name_override, 'Renamed')
        url = reverse('advanced_report_builder:add_dashboard_report', kwargs={'slug': str(dashboard.pk)})
        self.client.post(url, {'report': str(report.pk)}, **AJAX)
        self.assertEqual(DashboardReport.objects.filter(dashboard=dashboard, report=report).count(), 2)
        # Taken off: only taken off, even unshared and off its last dashboard, by someone who may not edit reports.
        DashboardReport.objects.filter(dashboard=dashboard, report=report).exclude(pk=dashboard_report.pk).delete()
        self.client.post(self.tile_url(dashboard_report), {'button': 'delete'}, **AJAX)
        self.client.post(self.tile_url(dashboard_report), {'button': 'confirm_delete'}, **AJAX)
        self.assertFalse(DashboardReport.objects.filter(pk=dashboard_report.pk).exists())
        self.assertTrue(Report.objects.filter(pk=report.pk).exists())

    @override_settings(
        DJANGO_ADVANCED_PERMISSION_CHECK='report_builder_examples.test_dashboard_features.deny_lanes_and_bar_charts'
    )
    def test_an_editor_refused_by_name_is_not_offered(self):
        dashboard = self.dashboard()
        url = reverse('advanced_report_builder:dashboard_new_report', kwargs={'slug': f'pk-{dashboard.pk}'})
        html = self.client.get(url, **AJAX).content.decode()
        self.assertNotIn('Bar Chart', html)
        self.assertIn('Line Chart', html)
        index = [label for label, _, _ in NEW_REPORT_TYPES].index('Bar Chart')
        self.assertEqual(self.client.post(url, {'button': 'make', 'report_type': str(index)}, **AJAX).status_code, 403)
        # A new kanban: Add Description, not Add Lane; and Add Lane posted anyway makes no draft.
        html = json.dumps(self.modal_html('advanced_report_builder:kanban_modal', '-'))
        self.assertNotIn('\\"button\\": \\"add_lane\\"', html)
        self.assertIn('\\"button\\": \\"add_description\\"', html)
        reports = Report.objects.count()
        url = reverse('advanced_report_builder:kanban_modal', kwargs={'slug': '-'})
        response = self.client.post(url, {'name': '', 'notes': '', 'button': 'add_lane'}, **AJAX)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Report.objects.count(), reports)
        # Add Query Version on a new line chart, with versions refused: no draft either.
        url = reverse('advanced_report_builder:line_chart_modal', kwargs={'slug': '-'})
        response = self.client.post(url, {'name': '', 'notes': '', 'button': 'add_query'}, **AJAX)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Report.objects.count(), reports)


class DuplicateOnTheDashboardTests(DashboardTestData):
    """A report's dashboard settings offer Duplicate: a copy of the report, the dashboard's own, right after it."""

    def url(self, dashboard_report, page=''):
        url = reverse('advanced_report_builder:dashboard_report_modal', kwargs={'slug': f'pk-{dashboard_report.pk}'})
        return url + (f'?modal_page_url={page}' if page else '')

    def test_it_asks_then_puts_a_copy_right_after_it(self):
        board = self.dashboard()
        report = self.single_value('contracts', shared=True)
        first = self.on(board, report, size=DisplaySizeOption.LARGE, name_override='Signed', grid_w=6, grid_x=6)
        last = self.on(board, self.single_value('last'))
        html = self.client.get(self.url(first), **AJAX).content.decode()
        # At the modal's foot, with its own buttons: after Submit and Delete, before Cancel.
        top, foot = html.split('form-buttons', 1)
        self.assertNotIn('duplicate_report', top)
        self.assertLess(foot.index('Delete'), foot.index('duplicate_report'))
        self.assertLess(foot.index('duplicate_report'), foot.index('Cancel'))
        # Opened to view (or view then edit): django_modals' own buttons for that, no Submit, Duplicate still there.
        for mode, own in (('view', None), ('viewedit', 'make_edit')):
            url = reverse(
                'advanced_report_builder:dashboard_report_modal', kwargs={'slug': f'pk-{first.pk}-modal-{mode}'}
            )
            foot = self.client.get(url, **AJAX).content.decode().split('form-buttons', 1)[1]
            self.assertNotIn('Submit', foot)
            self.assertLess(foot.index('duplicate_report'), foot.index('Cancel'))
            if own:
                self.assertLess(foot.index(own), foot.index('duplicate_report'))
        question = self.client.post(self.url(first), {'button': 'duplicate_report'}, **AJAX)
        self.assertIn('confirm_duplicate_report', json.dumps(question.json()))
        response = self.client.post(
            self.url(first, '/dashboards/edit/board/'), {'button': 'confirm_duplicate_report'}, **AJAX
        )
        self.assertIn('/dashboards/edit/board/', json.dumps(response.json()))
        order = list(board.dashboardreport_set.order_by('order'))
        self.assertEqual(len(order), 3)
        self.assertEqual((order[0].pk, order[2].pk), (first.pk, last.pk))
        copy = order[1]
        self.assertNotEqual(copy.report_id, report.pk)
        self.assertEqual(copy.report.name, 'Copy contracts')
        self.assertFalse(copy.report.shared)  # the dashboard's own
        self.assertEqual((copy.size, copy.name_override, copy.grid_w), (DisplaySizeOption.LARGE, 'Copy Signed', None))
        self.assertEqual(copy.report.reportquery_set.count(), 1)

    def test_the_version_shown_is_the_copys_own(self):
        report = self.single_value()
        query = report.reportquery_set.get()
        dashboard_report = self.on(self.dashboard(), report, report_query=query)
        self.client.post(self.url(dashboard_report), {'button': 'confirm_duplicate_report'}, **AJAX)
        copy = DashboardReport.objects.exclude(pk=dashboard_report.pk).get()
        self.assertEqual(copy.report_query.report_id, copy.report_id)
        self.assertEqual(copy.report_query.name, query.name)

    def test_a_multi_value_copy_has_its_own_default_style_and_the_original_can_go(self):
        from advanced_report_builder.models import MultiCellStyle, MultiValueReport, MultiValueReportCell

        original = MultiValueReport.objects.create(
            name='grid', report_type=self.contract_type, rows=1, columns=1, shared=False
        )
        style = MultiCellStyle.objects.create(multi_value_report=original, name='plain')
        MultiValueReport.objects.filter(pk=original.pk).update(default_multi_cell_style=style)
        MultiValueReportCell.objects.create(multi_value_report=original, row=1, column=1)  # no style of its own
        dashboard_report = self.on(self.dashboard(), Report.objects.get(pk=original.pk), options={'option9': 3})
        self.client.post(self.url(dashboard_report), {'button': 'confirm_duplicate_report'}, **AJAX)
        copy = DashboardReport.objects.exclude(pk=dashboard_report.pk).get()
        copy_style = MultiValueReport.objects.get(pk=copy.report_id).default_multi_cell_style
        self.assertEqual(copy_style.multi_value_report_id, copy.report_id)
        self.assertFalse(copy.options)  # the original's option, which the copy hasn't got, left behind
        # The original, off its last dashboard, deleted: its style isn't held by the copy.
        self.client.post(self.url(dashboard_report), {'button': 'confirm_delete'}, **AJAX)
        self.assertFalse(Report.objects.filter(pk=original.pk).exists())
        self.assertTrue(MultiCellStyle.objects.filter(pk=copy_style.pk).exists())

    def test_a_long_name_stays_within_its_field(self):
        dashboard_report = self.on(self.dashboard(), self.single_value('n' * 200), name_override='o' * 200)
        self.client.post(self.url(dashboard_report), {'button': 'confirm_duplicate_report'}, **AJAX)
        copy = DashboardReport.objects.exclude(pk=dashboard_report.pk).get()
        self.assertEqual(len(copy.name_override), 200)
        self.assertTrue(copy.report.name.startswith('Copy n'))

    @override_settings(
        DJANGO_ADVANCED_PERMISSION_CHECK='report_builder_examples.test_dashboard_features.deny_edit_reports'
    )
    def test_not_for_someone_who_may_not_edit_reports(self):
        dashboard_report = self.on(self.dashboard(), self.single_value())
        self.assertNotIn('Duplicate', self.client.get(self.url(dashboard_report), **AJAX).content.decode())
        for button in ('duplicate_report', 'confirm_duplicate_report'):
            response = self.client.post(self.url(dashboard_report), {'button': button}, **AJAX)
            self.assertEqual(response.status_code, 403)
        self.assertEqual(Report.objects.count(), 1)


class DuplicateReportOptionsTests(DashboardTestData):
    """A duplicated report keeps its options bar's options, its own copies of them; an option picked on a dashboard
    is picked on the copy too."""

    def with_options(self, report):
        from django.contrib.contenttypes.models import ContentType

        from advanced_report_builder.models import ReportOption

        content_type = ContentType.objects.get_for_model(Company)
        return [
            ReportOption.objects.create(
                report=report, name=name, field=field, content_type=content_type, report_builder_class_name='Report'
            )
            for name, field in (('Company', 'company'), ('Again', 'company'))
        ]

    def test_the_reports_lists_duplicate_copies_them(self):
        report = self.single_value('contracts')
        originals = self.with_options(report)
        url = reverse('advanced_report_builder:duplicate_report_modal', kwargs={'slug': f'pk-{report.pk}'})
        self.assertEqual(self.client.post(url, {'button': 'duplicate'}, **AJAX).status_code, 200)
        copy = Report.objects.exclude(pk=report.pk).get()
        copied = list(copy.reportoption_set.order_by('order'))
        self.assertEqual(
            [(option.name, option.field) for option in copied], [('Company', 'company'), ('Again', 'company')]
        )
        self.assertFalse({option.pk for option in copied} & {option.pk for option in originals})
        self.assertEqual(report.reportoption_set.count(), 2)  # the original's kept

    def test_an_option_picked_on_a_dashboard_is_picked_on_the_copy(self):
        report = self.single_value('contracts')
        first, second = self.with_options(report)
        options = {f'option{first.pk}': 7, f'option{second.pk}': 0, 'option999999': 3, 'font_size': 20}
        dashboard_report = self.on(self.dashboard(), report, options=options)
        url = reverse('advanced_report_builder:dashboard_report_modal', kwargs={'slug': f'pk-{dashboard_report.pk}'})
        self.client.post(url, {'button': 'confirm_duplicate_report'}, **AJAX)
        copy = DashboardReport.objects.exclude(pk=dashboard_report.pk).get()
        new_first = copy.report.reportoption_set.get(name='Company')
        new_second = copy.report.reportoption_set.get(name='Again')
        # The copy's own options, with what was picked; one the report hasn't got left behind; the rest kept.
        self.assertEqual(copy.options, {f'option{new_first.pk}': 7, f'option{new_second.pk}': 0, 'font_size': 20})
        dashboard_report.refresh_from_db()
        self.assertEqual(dashboard_report.options, options)  # the original's untouched


class ReportOptionsInEveryEditorTests(DashboardTestData):
    """Every editor of a report on one report type sets up its options (a field to narrow it by), as a single value's
    did: a table and the charts too. A kanban, calendar, multiple values or custom report hasn't got one type."""

    editors = {
        TableReport: 'table_modal',
        BarChartReport: 'bar_chart_modal',
        LineChartReport: 'line_chart_modal',
        PieChartReport: 'pie_chart_modal',
        FunnelChartReport: 'funnel_chart_modal',
        SingleValueReport: 'single_value_modal',
    }

    def report(self, model):
        fields = {'axis_value_type': ANNOTATION_CHOICE_COUNT}
        if model in (BarChartReport, LineChartReport):
            fields.update(axis_scale=ANNOTATION_VALUE_MONTH, date_field='start_date')
        if model in (TableReport, SingleValueReport):
            fields = {}
        report = model.objects.create(name=f'A {model.__name__}', report_type=self.contract_type, **fields)
        ReportQuery.objects.create(report=report, name='Standard', order=1)
        ReportOption.objects.create(
            report=report,
            name='Which company',
            field='company',
            content_type=ContentType.objects.get_for_model(Company),
            report_builder_class_name='ReportBuilder',
        )
        return report

    def test_each_editor_lists_its_options_and_adds_one(self):
        for model, editor in self.editors.items():
            with self.subTest(model.__name__):
                report = self.report(model)
                html = self.modal_html(f'advanced_report_builder:{editor}', f'pk-{report.pk}')
                self.assertIn('Add Option', html)
                self.assertIn('Which company', html)
                url = reverse(f'advanced_report_builder:{editor}', kwargs={'slug': f'pk-{report.pk}'})
                response = self.client.post(url, {'button': 'add_option', 'report_type': self.contract_type.pk}, **AJAX)
                self.assertEqual(response.status_code, 200)
                option_editor = f'/report/option/modal/report_id-{report.pk}-report_type-{self.contract_type.pk}-'
                self.assertIn(option_editor, json.dumps(response.json()))

    def test_an_option_opens_in_its_editor_under_either_name(self):
        option = self.report(BarChartReport).reportoption_set.get()
        for name in ('report_option_modal', 'single_value_option_modal'):
            html = self.modal_html(
                f'advanced_report_builder:{name}', f'pk-{option.pk}-report_type-{self.contract_type.pk}'
            )
            self.assertIn('Which company', html)

    def test_add_option_on_a_new_chart_saves_it_as_a_draft_first(self):
        url = reverse('advanced_report_builder:pie_chart_modal', kwargs={'slug': '-'})
        data = {
            'name': 'Pie',
            'report_type': self.contract_type.pk,
            'axis_value_type': ANNOTATION_CHOICE_COUNT,
            'style': PieChartReport.PieChartStyle.PIE,
            'fields': json.dumps([{'field': 'currency_amount', 'title': 'Contracts'}]),
            'button': 'add_option',
        }
        response = self.client.post(url, data, **AJAX)
        self.assertEqual(response.status_code, 200)
        report = PieChartReport.objects.get(name='Pie')
        self.assertIn(f'pk-{report.pk}-new-True-draft-', json.dumps(response.json()))
        self.assertIn('then-add_option', json.dumps(response.json()))

    def test_an_options_field_list_is_its_reports_types(self):
        # Its form has no report type for the list to send (it used to fail: "could not be loaded").
        report = self.report(TableReport)
        url = reverse(
            'advanced_report_builder:report_option_modal',
            kwargs={'slug': f'report_id-{report.pk}-report_type-{self.contract_type.pk}'},
        )
        body = {'select2': 'field', 'search': ''}
        response = self.client.post(url, json.dumps(body), content_type='application/json', **AJAX)
        self.assertEqual(response.status_code, 200)
        self.assertIn('company', [result['id'] for result in response.json()['results']])

    def test_an_option_picked_narrows_a_version_with_no_rules(self):
        # The "Standard" version, with nothing in it: the option alone filters (it used to be left out).
        from django.db.models import Q

        from advanced_report_builder.filter_query import FilterQueryMixin

        acme = Company.objects.get(name='Acme')
        query = FilterQueryMixin().process_query_filters(
            query=Contract.objects.all(), search_filter_data=None, extra_filter=Q(company_id=acme.pk)
        )
        self.assertEqual(query.count(), 2)
        unfiltered = FilterQueryMixin().process_query_filters(
            query=Contract.objects.all(), search_filter_data=None, extra_filter=Q()
        )
        self.assertEqual(unfiltered.count(), 4)
        # An OR version's rules: the option still narrows them, not one more way in.
        either = {
            'condition': 'OR',
            'rules': [temperature_is(2), temperature_is(1)],
            'valid': True,
        }
        query = FilterQueryMixin().process_query_filters(
            query=Contract.objects.all(), search_filter_data=either, extra_filter=Q(company_id=acme.pk)
        )
        self.assertEqual(query.count(), 1)  # Acme's hot one, not its cold one

    def test_a_kanban_editor_offers_no_options(self):
        self.assertNotIn('Add Option', self.modal_html('advanced_report_builder:kanban_modal', '-'))


class ResetLayoutTests(DashboardTestData):
    """A Grid dashboard's settings offer Reset layout once a box has been moved or resized: every box back where Rows
    would have it."""

    def url(self, dashboard):
        return reverse('advanced_report_builder:dashboard_modal', kwargs={'slug': str(dashboard.pk)})

    def test_it_is_offered_only_on_a_grid_with_a_box_moved(self):
        grid = self.dashboard(layout=DashboardLayout.GRID)
        dashboard_report = self.on(grid, self.single_value())
        self.assertNotIn('Reset layout', self.modal_html('advanced_report_builder:dashboard_modal', str(grid.pk)))
        DashboardReport.objects.filter(pk=dashboard_report.pk).update(grid_x=3, grid_y=2, grid_w=4, grid_h=3)
        self.assertIn('Reset layout', self.modal_html('advanced_report_builder:dashboard_modal', str(grid.pk)))
        rows = self.dashboard('Rows')
        self.on(rows, self.single_value(), grid_x=3, grid_y=2, grid_w=4, grid_h=3)
        self.assertNotIn('Reset layout', self.modal_html('advanced_report_builder:dashboard_modal', str(rows.pk)))

    def test_it_asks_then_puts_every_box_back(self):
        grid = self.dashboard(layout=DashboardLayout.GRID)
        moved = [self.on(grid, self.single_value(), grid_x=6, grid_y=4, grid_w=6, grid_h=5) for _ in range(2)]
        other = self.on(self.dashboard('Other', layout=DashboardLayout.GRID), self.single_value(), grid_w=6)
        question = self.client.post(self.url(grid), {'button': 'reset_layout'}, **AJAX)
        self.assertIn('confirm_reset_layout', json.dumps(question.json()))
        self.assertTrue(DashboardReport.objects.filter(pk=moved[0].pk, grid_w=6).exists())  # not yet
        # Asked from on top of the settings: back to the dashboard's page (where it was asked from), reloaded.
        url = self.url(grid) + '?modal_page_url=/dashboards/edit/board/&modal_querystring=%3Fquery1%3D2'
        response = self.client.post(url, {'button': 'confirm_reset_layout'}, **AJAX)
        self.assertIn('"redirect"', json.dumps(response.json()))
        self.assertIn('/dashboards/edit/board/?query1=2', json.dumps(response.json()))
        response = self.client.post(
            self.url(grid) + '?modal_page_url=https://elsewhere.example/', {'button': 'confirm_reset_layout'}, **AJAX
        )
        self.assertNotIn('elsewhere', json.dumps(response.json()))
        for dashboard_report in moved:
            dashboard_report.refresh_from_db()
            self.assertEqual(
                (dashboard_report.grid_x, dashboard_report.grid_y, dashboard_report.grid_w, dashboard_report.grid_h),
                (None, None, None, None),
            )
        other.refresh_from_db()
        self.assertEqual(other.grid_w, 6)  # another dashboard's left alone


class CalendarDuplicateTests(DashboardTestData):
    """A calendar is duplicated with its descriptions and data sets, each data set on the copy's own description: from
    the Reports list's Duplicate, and offered on a dashboard."""

    FILTER = {'condition': 'AND', 'rules': [{'id': 'name', 'operator': 'equal', 'value': 'x'}], 'valid': True}

    def calendar(self):
        from advanced_report_builder.models import (
            CalendarReport,
            CalendarReportDataSet,
            CalendarReportDescription,
            ReportTag,
        )

        report = CalendarReport.objects.create(
            name='diary', report_type=self.contract_type, height=600, view_type=CALENDAR_VIEW_TYPE_MONTH
        )
        description = CalendarReportDescription.objects.create(
            calendar_report=report, name='notes', report_type=self.contract_type, order=1
        )
        CalendarReportDataSet.objects.create(
            calendar_report=report,
            order=1,
            report_type=self.contract_type,
            name='starts',
            start_date_field='start_date',
            calendar_report_description=description,
            query_data=self.FILTER,
        )
        CalendarReportDataSet.objects.create(
            calendar_report=report, order=2, report_type=self.contract_type, name='plain', start_date_field='start_date'
        )
        report.report_tags.add(ReportTag.objects.create(name='team', slug='team'))
        return report

    def test_the_reports_lists_duplicate_copies_it(self):
        from advanced_report_builder.models import CalendarReport

        report = self.calendar()
        url = reverse('advanced_report_builder:duplicate_report_modal', kwargs={'slug': f'pk-{report.pk}'})
        response = self.client.post(url, {'button': 'duplicate'}, **AJAX)
        self.assertEqual(response.status_code, 200)
        copy = CalendarReport.objects.exclude(pk=report.pk).get()
        self.assertEqual(copy.name, 'Copy diary')
        description = copy.calendarreportdescription_set.get()
        data_sets = list(copy.calendarreportdataset_set.order_by('order'))
        self.assertEqual([data_set.name for data_set in data_sets], ['starts', 'plain'])
        self.assertEqual(data_sets[0].calendar_report_description, description)
        self.assertIsNone(data_sets[1].calendar_report_description)
        self.assertEqual(data_sets[0].query_data, self.FILTER)  # its filter comes with it
        self.assertEqual([tag.name for tag in copy.report_tags.all()], ['team'])
        self.assertEqual(report.calendarreportdataset_set.count(), 2)  # the original's kept

    def test_it_is_offered_on_a_dashboard(self):
        dashboard_report = self.on(self.dashboard(), self.calendar())
        url = reverse('advanced_report_builder:dashboard_report_modal', kwargs={'slug': f'pk-{dashboard_report.pk}'})
        self.assertIn('duplicate_report', self.client.get(url, **AJAX).content.decode())
        response = self.client.post(url, {'button': 'confirm_duplicate_report'}, **AJAX)
        self.assertEqual(response.status_code, 200)
        copy = DashboardReport.objects.exclude(pk=dashboard_report.pk).get()
        self.assertEqual(copy.dashboard, dashboard_report.dashboard)
        self.assertNotEqual(copy.report_id, dashboard_report.report_id)  # the tile's on a new report, not the original
        new_report = copy.report.calendarreport
        self.assertEqual(new_report.calendarreportdataset_set.count(), 2)
        self.assertEqual(
            new_report.calendarreportdataset_set.get(name='starts').calendar_report_description,
            new_report.calendarreportdescription_set.get(),
        )
