"""The report assistant's helpers: the catalogue, the plan checks, the builder and the render check.

No model is called here, and none is needed: a plan is what a model would hand back, and everything from there --
checking it, building it and drawing what was built -- runs for real against the example app's report types.

They run on Django's own test database: python manage.py test report_builder_examples
"""

import copy
import datetime
import json
import re
from unittest import mock
from urllib.parse import urlencode

from django.db import transaction
from django.db.models import Avg, Count, Min, Sum
from django.test import RequestFactory, TestCase, override_settings
from django.urls import resolve, reverse
from django_datatables.columns import ColumnBase, CurrencyPenceColumn

from advanced_report_builder.ai import builder, common, dashboards, existing, kinds, plan, verify
from advanced_report_builder.ai.catalogue import CatalogueError, ReportTypeCatalogue, report_types, targets
from advanced_report_builder.ai.host import ReportAssistantHost, get_host, reset_host
from advanced_report_builder.ai.kinds.base import COUNT, PALETTE, SeriesKind, _save_queries, _series
from advanced_report_builder.ai.kinds.boards import plan_expressible
from advanced_report_builder.field_utils import related_column
from advanced_report_builder.globals import DashboardLayout
from advanced_report_builder.models import (
    BarChartReport,
    CalendarReport,
    CalendarReportDataSet,
    CalendarReportDescription,
    CustomReport,
    Dashboard,
    DashboardReport,
    FunnelChartReport,
    KanbanReportDescription,
    KanbanReportLane,
    LineChartReport,
    MultiValueReport,
    MultiValueReportCell,
    PieChartReport,
    Report,
    ReportOption,
    ReportQuery,
    ReportTag,
    ReportType,
    SingleValueReport,
    TableReport,
    Target,
    TargetColour,
)
from advanced_report_builder.utils import decode_attribute, encode_attribute, split_attr
from advanced_report_builder.views.calendar import CalendarView
from advanced_report_builder.views.datatables.datatables import TableView
from advanced_report_builder.views.kanban import KanbanView
from report_builder_examples.import_data import import_report_types
from report_builder_examples.models import (
    Company,
    CompanyInformation,
    Contract,
    Payment,
    Person,
    Sector,
    Tags,
    UserProfile,
)
from report_builder_examples.views.custom import CustomWithQuery

BROKEN_QUERY = {
    'condition': 'AND',
    'rules': [
        {'id': 'x', 'field': 'no_such_field', 'type': 'string', 'input': 'text', 'operator': 'equal', 'value': 'x'}
    ],
}


def begins(letter):
    return {'filter_id': 'name', 'operator': 'begins_with', 'value': letter}


def table(name='Companies', **extra):
    return {'kind': 'table', 'name': name, 'report_type': 'company', 'columns': ['name', 'active'], **extra}


def a_plan(*reports, **extra):
    return {'summary': 'A test.', 'reports': list(reports), **extra}


def only_companies_beginning_with_a(queryset, request):
    return queryset.filter(name__startswith='A') if queryset.model is Company else queryset


class OnlyOwnReports(ReportAssistantHost):
    """A host that lets nobody see a report named Private."""

    def visible_reports(self, user):
        return super().visible_reports(user).exclude(name='Private')


class StaffOnlyPage(ReportAssistantHost):
    """A host whose report page is the admin's, which sends anyone but staff to sign in."""

    def report_url(self, report, query=None):
        return '/admin/'


class LinksToTheCategory(ReportAssistantHost):
    """A host whose rows are best opened by something further off than the nearest link."""

    def default_link(self, links):
        return next((link for link in links if 'collink_2' in link), None) or super().default_link(links)


class AssistantTestBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        import_report_types()
        cls.user = UserProfile.objects.create_superuser('assistant', 'assistant@example.com', 'secret')
        for name in ('Acme', 'Apex', 'Birch Ltd', 'Cedar & Co'):
            Company.objects.create(name=name, active=name != 'Apex')

    def setUp(self):
        reset_host()
        self.addCleanup(reset_host)

    def resolve(self, *reports, **extra):
        return plan.resolve_plan(a_plan(*reports, **extra), user=self.user)

    def build(self, *reports, **extra):
        return builder.build(self.resolve(*reports, **extra), request_id='test')

    def errors(self, *reports, **extra):
        with self.assertRaises(plan.PlanErrors) as raised:
            self.resolve(*reports, **extra)
        return raised.exception.errors

    def draw(self, reports):
        # Inside a transaction, as a run draws what it has just built before keeping it.
        with transaction.atomic():
            return verify.check_reports(reports, user=self.user, host='testserver')


class CatalogueTests(AssistantTestBase):
    def test_every_report_type_with_a_report_builder_is_offered(self):
        self.assertIn('company', [entry['report_type'] for entry in report_types()])

    def test_a_report_type_lists_what_its_editor_offers(self):
        catalogue = ReportTypeCatalogue('company')
        self.assertIn('name', catalogue.columns)
        self.assertIn('date_created', catalogue.date_fields)
        self.assertIn('name', catalogue.filters)
        self.assertIn('background_colour_column', catalogue.colour_fields)
        self.assertIn('collink_1', catalogue.link_fields)

    def test_an_unknown_report_type_is_a_problem_for_the_model(self):
        with self.assertRaisesMessage(CatalogueError, 'There is no report type "nothing"'):
            ReportTypeCatalogue('nothing')

    def test_search_matches_every_word(self):
        found = ReportTypeCatalogue('company').search('date created')
        self.assertIn('date_created', found['date_fields'])
        self.assertNotIn('name', found['columns'])

    def test_counts_and_values_come_from_the_data(self):
        catalogue = ReportTypeCatalogue('company')
        self.assertEqual(catalogue.count_rows(), 4)
        query = plan.resolve_plan(a_plan(table(filters=[begins('A')])))['reports'][0]['query']
        self.assertEqual(catalogue.count_rows(query), 2)
        values = [entry['value'] for entry in catalogue.distinct_values('name')['values']]
        self.assertCountEqual(values, ['Acme', 'Apex', 'Birch Ltd', 'Cedar & Co'])

    @override_settings(
        ADVANCED_REPORT_BUILDER_RESTRICT_QUERYSET=(
            'report_builder_examples.test_report_assistant.only_companies_beginning_with_a'
        )
    )
    def test_the_data_is_narrowed_by_the_projects_restrict_hook(self):
        self.assertEqual(ReportTypeCatalogue('company').count_rows(), 2)

    @override_settings(FINANCIAL_YEAR_START_MONTH=4)
    def test_the_financial_year_is_the_projects(self):
        self.assertEqual(get_host().financial_month(), 4)


class FilterRuleTests(AssistantTestBase):
    def setUp(self):
        super().setUp()
        self.catalogue = ReportTypeCatalogue('company')

    def rule(self, **reference):
        return plan.filter_rule(self.catalogue, reference)

    def test_a_filter_is_the_rule_the_editor_saves(self):
        rule = self.rule(filter_id='name', operator='begins_with', value='A')
        self.assertEqual(
            {key: rule[key] for key in ('id', 'field', 'operator', 'value')},
            {'id': 'name', 'field': 'name', 'operator': 'begins_with', 'value': 'A'},
        )

    def test_an_amount_held_in_pence_says_so(self):
        filters = {f['filter_id']: f for f in ReportTypeCatalogue('contract').search('', limit=500)['filters']}
        self.assertIn('500.00 is given as 50000', filters['currency_amount']['unit'])
        self.assertEqual(
            [key for key, found in filters.items() if 'unit' in found],
            ['currency_amount', 'company__companyinformation__company_value'],
        )

    def test_a_listed_value_can_be_given_by_its_label(self):
        self.assertEqual(self.rule(filter_id='active', operator='equal', value='True')['value'], '1')

    def test_a_list_means_any_of_and_negated_none_of(self):
        self.assertEqual(self.rule(filter_id='name', operator='begins_with', value=['A', 'B'])['condition'], 'OR')
        self.assertEqual(self.rule(filter_id='name', operator='not_begins_with', value=['A', 'B'])['condition'], 'AND')

    def test_mistakes_are_explained(self):
        with self.assertRaisesMessage(CatalogueError, 'not "bigger"'):
            self.rule(filter_id='name', operator='bigger', value='A')
        with self.assertRaisesMessage(CatalogueError, 'has no value "Maybe"'):
            self.rule(filter_id='active', operator='equal', value='Maybe')
        with self.assertRaisesMessage(CatalogueError, 'is not a number'):
            self.rule(filter_id='importance', operator='equal', value='lots')
        with self.assertRaisesMessage(CatalogueError, 'needs a value'):
            self.rule(filter_id='name', operator='equal', value='')
        with self.assertRaisesMessage(CatalogueError, 'is not a filter of'):
            self.rule(filter_id='nothing', operator='equal', value='x')


class FilterGroupTests(AssistantTestBase):
    """Filters the query builder makes beyond a plain list: groups of alternatives, and a field against a field."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        day = datetime.date
        for name, notes, amount, temperature, start, end in (
            ('Acme', 'big', 900, 0, day(2026, 1, 1), day(2026, 2, 1)),
            ('Acme', 'hot', 100, 2, day(2026, 3, 1), day(2026, 1, 1)),
            ('Apex', 'small', 100, 0, day(2026, 1, 1), day(2026, 1, 1)),
            ('Apex', 'big and hot', 950, 2, day(2026, 1, 5), day(2026, 1, 1)),
        ):
            Contract.objects.create(
                company=Company.objects.get(name=name), notes=notes, amount=amount * 100, temperature=temperature,
                start_date=start, end_date=end,
            )  # fmt: skip

    BIG = {'filter_id': 'currency_amount', 'operator': 'greater', 'value': 50000}
    HOT = {'filter_id': 'temperature', 'operator': 'in', 'value': 'Hot'}
    APEX = {'filter_id': 'company__name', 'operator': 'equal', 'value': 'Apex'}

    def notes(self, *filters):
        catalogue = ReportTypeCatalogue('contract')
        query = {'condition': 'AND', 'rules': [plan.filter_rule(catalogue, reference) for reference in filters]}
        self.assertTrue(plan_expressible(query))
        return sorted(catalogue.queryset(query).values_list('notes', flat=True))

    def refused(self, message, **reference):
        with self.assertRaisesMessage(CatalogueError, message):
            plan.filter_rule(ReportTypeCatalogue('contract'), reference)

    def test_any_of_and_all_of(self):
        self.assertEqual(self.notes({'any_of': [self.BIG, self.HOT]}), ['big', 'big and hot', 'hot'])
        self.assertEqual(self.notes({'any_of': [self.BIG, self.HOT]}, self.APEX), ['big and hot'])
        both = {'all_of': [self.BIG, self.HOT]}
        small = {'filter_id': 'notes', 'operator': 'equal', 'value': 'small'}
        self.assertEqual(self.notes({'any_of': [both, small]}), ['big and hot', 'small'])

    def test_a_field_against_a_field(self):
        for left, right in (
            ('end_date', 'start_date'),
            # As search gives a date's filters, each a way of giving one.
            ('end_date__variable_date', 'start_date__variable_date'),
            ('end_date__field_vs_field', 'start_date'),
        ):
            late = {'filter_id': left, 'operator': 'less', 'value_field': right}
            self.assertEqual(self.notes(late), ['big and hot', 'hot'])
            self.assertEqual(self.notes({'any_of': [late, {**late, 'operator': 'equal'}]}), ['big and hot', 'hot', 'small'])  # fmt: skip

        # Given back as a stored one reads.
        stored = {'filter_id': 'end_date__field_vs_field', 'operator': 'less', 'value': 'start_date'}
        self.assertEqual(self.notes(stored), ['big and hot', 'hot'])
        self.refused('cannot be compared with', filter_id='end_date__field_vs_field', operator='less')
        found = ReportTypeCatalogue('contract').search('end date')['field_comparisons'][0]
        self.assertEqual((found['filter_id'], 'less' in found['operators']), ('end_date', True))
        self.assertIn('start_date', found['value_field'])

    def test_mistakes_are_explained(self):
        self.refused('any_of must be a list of filters', any_of=[])
        for missing in (None, 5, ''):
            self.refused('is not a filter of', filter_id=missing, operator='less', value_field='start_date')
        self.refused('on its own', any_of=[self.BIG], filter_id='notes')
        self.refused('a filter must be an object', any_of=['notes'])
        deep = self.BIG
        for _ in range(4):
            deep = {'any_of': [deep]}
        self.refused('at most 3 deep', **deep)
        self.refused('cannot be compared with "valid"', filter_id='end_date', operator='less', value_field='valid')
        self.refused('not "contains"', filter_id='end_date', operator='contains', value_field='start_date')
        self.refused('not both', filter_id='end_date', operator='less', value='x', value_field='start_date')

    def test_a_table_and_a_kanban_are_built_on_them_and_draw(self):
        either = {'any_of': [self.BIG, {'filter_id': 'end_date', 'operator': 'less', 'value_field': 'start_date'}]}
        made = self.build(
            table(report_type='contract', columns=['notes'], filters=[either]),
            {
                'kind': 'kanban', 'name': 'Board', 'report_type': 'contract', 'heading': 'notes',
                'items': [{'label': 'Either', 'filters': [either]}],
            },
        )['reports']  # fmt: skip
        self.assertEqual(self.draw(made), [])
        self.assertEqual(kinds.get('kanban').losses(made[1]), [])

    def test_a_version_cannot_take_the_place_of_one_of_several_alternatives(self):
        spec = table(
            report_type='contract',
            columns=['notes'],
            filters=[{'any_of': [self.BIG, self.APEX]}],
            versions=[{'name': 'Acme', 'filters': [{**self.APEX, 'value': 'Acme'}]}],
        )
        self.assertIn('is one of several alternatives ("any of")', '\n'.join(self.errors(spec)))
        # On another field, it narrows the alternatives.
        report = self.build({**spec, 'versions': [{'name': 'Hot', 'filters': [self.HOT]}]})['reports'][0]
        rows = ReportTypeCatalogue('contract').queryset(report.reportquery_set.get().query)
        self.assertEqual([row.notes for row in rows], ['big and hot'])

    def test_a_negated_group_still_cannot_be_given_again(self):
        self.assertFalse(plan_expressible({'condition': 'AND', 'not': True, 'rules': [{'id': 'notes'}]}))


class ResolvePlanTests(AssistantTestBase):
    def test_every_problem_is_listed_at_once(self):
        errors = self.errors(
            table(columns=['nothing']),
            {'kind': 'bar', 'name': 'Bar', 'report_type': 'company', 'date_field': 'nothing', 'items': []},
            {'kind': 'pie', 'name': 'Pie', 'report_type': 'nobody', 'items': [{'label': 'x'}]},
        )
        text = '\n'.join(errors)
        self.assertIn('"nothing" is not a column', text)
        self.assertIn('date_field "nothing" is not a date field', text)
        self.assertIn('needs at least one entry in items', text)
        self.assertIn('There is no report type "nobody"', text)

    def test_a_list_handed_over_as_json_text_is_read(self):
        resolved = plan.resolve_plan(
            {
                'summary': '',
                'reports': '[{"kind": "table", "name": "T", "report_type": "company", "columns": ["name"]}]',
            }
        )
        self.assertEqual(resolved['reports'][0]['name'], 'T')

    def test_a_tile_colour_on_a_table_is_pointed_out(self):
        self.assertIn('colour is for tiles only', '\n'.join(self.errors(table(colour='#FF0000'))))

    def test_a_dashboard_must_be_one_the_person_can_see(self):
        self.assertIn('There is no dashboard 999', '\n'.join(self.errors(table(), dashboard_id=999)))


class BuildAndDrawTests(AssistantTestBase):
    def test_every_kind_is_built_onto_a_new_dashboard_and_draws(self):
        made = self.build(
            table(filters=[begins('A')]),
            {
                'kind': 'tiles',
                'name': 'Counts',
                'report_type': 'company',
                'items': [
                    {'label': 'Active', 'filters': [{'filter_id': 'active', 'operator': 'equal', 'value': 1}]},
                    {'label': 'All', 'filters': []},
                ],
            },
            {
                'kind': 'bar',
                'name': 'Made',
                'report_type': 'company',
                'date_field': 'date_created',
                'period': 'month',
                'items': [{'label': 'All', 'filters': []}],
                'versions': [{'name': 'A', 'filters': [begins('A')]}, {'name': 'B', 'filters': [begins('B')]}],
            },
            {
                'kind': 'pie',
                'name': 'Active',
                'report_type': 'company',
                'items': [
                    {'label': 'Yes', 'filters': [{'filter_id': 'active', 'operator': 'equal', 'value': 1}]},
                    {'label': 'No', 'filters': [{'filter_id': 'active', 'operator': 'equal', 'value': 0}]},
                ],
            },
            {
                'kind': 'kanban',
                'name': 'Board',
                'report_type': 'company',
                'heading': 'name',
                'columns': ['active'],
                'items': [{'label': 'A', 'filters': [begins('A')]}, {'label': 'B', 'filters': [begins('B')]}],
            },
            {
                'kind': 'calendar',
                'name': 'Created',
                'report_type': 'company',
                'heading': 'name',
                'date_field': 'date_created',
            },
            dashboard_name='Made by the assistant',
        )
        reports = made['reports']
        self.assertEqual(
            [report.instance_type for report in reports],
            ['tablereport', 'singlevaluereport', 'barchartreport', 'piechartreport', 'kanbanreport', 'calendarreport'],
        )
        self.assertEqual(made['created_dashboard'].name, 'Made by the assistant')
        # One slot per report, but one per tile for the tiles.
        self.assertEqual(DashboardReport.objects.filter(dashboard=made['dashboard']).count(), 7)
        self.assertEqual(KanbanReportLane.objects.filter(kanban_report__report_ptr=reports[4]).count(), 2)
        bar = reports[2]
        self.assertEqual(list(bar.reportquery_set.values_list('name', flat=True)), ['A', 'B'])
        self.assertTrue(DashboardReport.objects.get(report=bar).show_versions)
        self.assertIn(builder.marker('test'), Report.objects.get(pk=reports[0].pk).notes)
        self.assertEqual(self.draw(reports), [])

    @override_settings(
        ADVANCED_REPORT_BUILDER_AI_HOST='report_builder_examples.test_report_assistant.LinksToTheCategory'
    )
    def test_the_host_chooses_the_link_a_plan_leaves_out(self):
        reset_host()
        self.assertEqual(self.resolve(table())['reports'][0]['columns'][0][0], 'collink_2')
        given = self.resolve(table(link='collink_1'))['reports'][0]
        self.assertEqual(given['columns'][0][0], 'collink_1')

    def test_a_table_links_to_its_record(self):
        spec = self.resolve(table())['reports'][0]
        self.assertEqual(spec['columns'][0][0], 'collink_1')

    def test_a_report_that_cannot_be_drawn_is_found(self):
        report = self.build(table())['reports'][0]
        ReportQuery.objects.filter(report=report).update(query=BROKEN_QUERY)
        problems = self.draw([report])
        self.assertEqual(len(problems), 1)
        self.assertIn('Companies', problems[0])

    def test_a_chart_whose_series_cannot_be_counted_is_found(self):
        bar = self.build(
            {
                'kind': 'bar',
                'name': 'Made',
                'report_type': 'company',
                'date_field': 'date_created',
                'items': [{'label': 'All', 'filters': []}],
            }
        )['reports'][0]
        BarChartReport.objects.filter(pk=bar.pk).update(date_field='no_such_date')
        self.assertTrue(self.draw([bar]))

    @override_settings(ADVANCED_REPORT_BUILDER_AI_HOST='report_builder_examples.test_report_assistant.StaffOnlyPage')
    def test_a_page_that_sends_the_person_to_sign_in_ends_the_check(self):
        reset_host()
        report = self.build(table())['reports'][0]
        plain = UserProfile.objects.create_user('plain', 'plain@example.com', 'secret')
        with self.assertRaises(verify.CannotCheck), transaction.atomic():
            verify.check_reports([report], user=plain, host='testserver')

    def test_discard_deletes_what_was_built_and_the_empty_dashboard_it_made(self):
        made = self.build(table(), dashboard_name='Temporary')
        builder.discard([report.pk for report in made['reports']], made['created_dashboard'].pk)
        self.assertFalse(Report.objects.filter(pk=made['reports'][0].pk).exists())
        self.assertFalse(Dashboard.objects.filter(pk=made['created_dashboard'].pk).exists())


class ExistingReportTests(AssistantTestBase):
    def setUp(self):
        super().setUp()
        made = self.build(table(filters=[begins('A')]), dashboard_name='Mine')
        self.report = made['reports'][0]
        self.dashboard = made['dashboard']

    def test_find_and_read_a_report(self):
        found = existing.find(self.user, 'companies')
        self.assertEqual([entry['report_id'] for entry in found['reports']], [self.report.pk])
        self.assertEqual(existing.find(self.user, 'mine')['dashboards'][0]['reports'][0]['report_id'], self.report.pk)
        read = existing.read(self.user, self.report.pk)
        self.assertEqual(read['kind'], 'table')
        self.assertEqual(read['stored_queries'][0]['query']['rules'][0]['value'], 'A')

    def test_a_change_is_undone_from_its_snapshot(self):
        made = self.build(
            {
                'report_id': self.report.pk,
                'name': 'Renamed',
                'keep_filters': False,
                'filters': [begins('B')],
                'kind': 'table',
            }
        )
        self.assertEqual(Report.objects.get(pk=self.report.pk).name, 'Renamed')
        builder.undo([], made['snapshots'], layout_changes=made['layout_changes'])
        report = Report.objects.get(pk=self.report.pk)
        self.assertEqual(report.name, 'Companies')
        self.assertEqual(report.reportquery_set.get().query['rules'][0]['value'], 'A')
        # Its query was put back as itself, so the dashboard still shows it.
        self.assertTrue(DashboardReport.objects.filter(dashboard=self.dashboard, report=report).exists())

    def test_versions_added_by_a_change_go_on_undo(self):
        made = self.build(
            {'report_id': self.report.pk, 'kind': 'table', 'versions': [{'name': 'Also B', 'filters': [begins('B')]}]}
        )
        self.assertEqual(self.report.reportquery_set.count(), 2)
        builder.undo([], made['snapshots'], layout_changes=made['layout_changes'])
        self.assertEqual(self.report.reportquery_set.count(), 1)

    def test_undo_refuses_once_someone_has_changed_it_again(self):
        made = self.build({'report_id': self.report.pk, 'name': 'Renamed', 'kind': 'table'})
        TableReport.objects.filter(pk=self.report.pk).update(page_length=50)
        with self.assertRaises(existing.UndoConflict):
            builder.undo([], made['snapshots'], layout_changes=made['layout_changes'])

    def test_a_replacement_takes_the_old_reports_place_and_its_tags(self):
        tag = ReportTag.objects.create(name='Sales')
        self.report.report_tags.add(tag)
        made = self.build(
            {
                'kind': 'pie',
                'name': 'Now a pie',
                'report_type': 'company',
                'replaces': self.report.pk,
                'items': [{'label': 'All', 'filters': []}],
            },
            dashboard_id=self.dashboard.pk,
        )
        pie = made['reports'][0]
        self.assertEqual(DashboardReport.objects.get(dashboard=self.dashboard).report_id, pie.pk)
        self.assertEqual(list(pie.report_tags.all()), [tag])

    def test_arrange_moves_a_report_after_another(self):
        made = self.build(table('Second'), dashboard_id=self.dashboard.pk)
        second = made['reports'][0]
        self.build(arrange=[{'report_id': self.report.pk, 'after': second.pk}], dashboard_id=self.dashboard.pk)
        order = list(
            DashboardReport.objects.filter(dashboard=self.dashboard)
            .order_by('order')
            .values_list('report_id', flat=True)
        )
        self.assertEqual(order, [second.pk, self.report.pk])

    @override_settings(ADVANCED_REPORT_BUILDER_AI_HOST='report_builder_examples.test_report_assistant.OnlyOwnReports')
    def test_the_host_decides_which_reports_can_be_seen(self):
        reset_host()
        Report.objects.filter(pk=self.report.pk).update(name='Private')
        self.assertEqual(existing.find(self.user, '')['reports'], [])
        self.assertIn('There is no report', '\n'.join(self.errors({'report_id': self.report.pk, 'name': 'X'})))


class VersionTests(AssistantTestBase):
    def test_a_versions_filter_takes_the_place_of_the_reports_on_that_field(self):
        catalogue = ReportTypeCatalogue('company')
        base = {'condition': 'AND', 'rules': [plan.filter_rule(catalogue, begins('A'))]}
        query = plan.with_rules(base, [plan.filter_rule(catalogue, begins('B'))])
        self.assertEqual([rule['value'] for rule in query['rules']], ['B'])

    def test_the_base_of_new_versions_is_what_every_version_shares(self):
        shared = {'id': 'active', 'field': 'active', 'operator': 'equal', 'value': '1'}
        a = {'condition': 'AND', 'rules': [shared, {'id': 'name', 'field': 'name', 'value': 'A'}]}
        b = {'condition': 'AND', 'rules': [shared, {'id': 'name', 'field': 'name', 'value': 'B'}]}
        self.assertEqual(plan.version_base([a, b])['rules'], [shared])


def payments(**extra):
    return {'kind': 'table', 'name': 'Payments', 'report_type': 'payment', **extra}


class TableColumnTests(AssistantTestBase):
    """Every column option the table editor has that a plan can give: sums and the rest, totals, dates by a period,
    decimals, prefixes, alignment and a column's own filter -- and adding and taking out columns of a table."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        acme, birch = Company.objects.get(name='Acme'), Company.objects.get(name='Birch Ltd')
        for company, day, amount in ((acme, 1, 1000), (acme, 2, 2500), (birch, 40, 700)):
            Payment.objects.create(
                company=company,
                date=datetime.date(2026, 1, 1) + datetime.timedelta(days=day),
                amount=amount,
                quantity=1,
            )

    def rows(self, report):
        url = get_host().report_url(report)
        response = self.client.post(
            url,
            urlencode({'datatable_data': 'true', 'table_id': f'table_{report.pk}'}),
            content_type='application/x-www-form-urlencoded',
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        return json.loads(response.content)['data']

    def attributes(self, report, column):
        table = TableReport.objects.get(pk=report.pk)
        return split_attr(next(field for field in table.table_fields if field['field'] == column))

    def test_a_sum_per_company_with_a_total_draws_one_row_per_company(self):
        self.client.force_login(self.user)
        report = self.build(
            payments(
                columns=[
                    'company__name',
                    {
                        'column': 'currency_amount',
                        'title': 'Paid',
                        'sum_by': 'sum',
                        'total': True,
                        'prefix': '$',
                        'align': 'right',
                    },
                ],
                page_length=50,
            )
        )['reports'][0]
        self.assertEqual(
            self.attributes(report, 'currency_amount'),
            {
                'annotations_type': '1',
                'alignment': '2',
                'show_totals': '1',
                'currency_prefix_type': '2',
                'currency_prefix': 'JA==',
            },
        )
        self.assertEqual(TableReport.objects.get(pk=report.pk).page_length, 50)
        self.assertEqual(self.draw([report]), [])
        self.assertEqual(len(self.rows(report)), 2)

    def test_a_date_by_month_with_a_count(self):
        report = self.build(
            payments(
                columns=[
                    {'column': 'date', 'title': 'Month', 'group_by': 'month'},
                    {'column': 'quantity', 'title': 'Payments', 'sum_by': 'count'},
                ]
            )
        )['reports'][0]
        self.assertEqual(self.attributes(report, 'date'), {'annotations_value': '3'})
        self.assertEqual(self.draw([report]), [])
        self.client.force_login(self.user)
        self.assertEqual(len(self.rows(report)), 2)  # January and February

    def test_a_columns_own_filter_needs_a_sum(self):
        received = {'filter_id': 'received', 'operator': 'equal', 'value': 1}
        errors = self.errors(payments(columns=[{'column': 'quantity', 'title': 'Q', 'filters': [received]}]))
        self.assertIn('need sum_by too', '\n'.join(errors))
        report = self.build(
            payments(
                columns=[
                    'company__name',
                    {'column': 'quantity', 'title': 'Received', 'sum_by': 'sum', 'filters': [received]},
                ]
            )
        )['reports'][0]
        self.assertEqual(self.attributes(report, 'quantity')['has_filter'], '1')
        self.assertEqual(self.draw([report]), [])

    def test_an_option_the_column_cannot_take_is_explained(self):
        text = '\n'.join(
            self.errors(
                payments(
                    columns=[
                        {'column': 'company__name', 'title': 'Company', 'sum_by': 'sum'},
                        {'column': 'quantity', 'title': 'Q', 'group_by': 'month'},
                        {'column': 'quantity', 'title': 'Q', 'prefix': '$'},
                    ]
                )
            )
        )
        self.assertIn('sum_by need a currency or number column; this one is other', text)
        self.assertIn('group_by need a date column; this one is number', text)
        self.assertIn('prefix need a currency column', text)

    def test_options_and_table_settings_are_for_tables_only(self):
        text = '\n'.join(
            self.errors(
                {
                    'kind': 'bar',
                    'name': 'Bar',
                    'report_type': 'payment',
                    'date_field': 'date',
                    'page_length': 50,
                    'columns': [{'column': 'quantity', 'title': 'Q', 'sum_by': 'sum'}],
                    'items': [{'label': 'All'}],
                }
            )
        )
        self.assertIn('a breakdown lists the rows, so it takes no sum_by', text)
        self.assertIn('page_length is for tables only', text)

    def test_columns_are_added_and_taken_out_of_an_existing_table(self):
        report = self.build(payments(columns=['company__name', 'date', 'quantity']))['reports'][0]
        # A sum added beside the date, the link and the quantity would leave a row per payment.
        text = '\n'.join(
            self.errors(
                {
                    'report_id': report.pk,
                    'add_columns': [{'column': 'currency_amount', 'title': 'Paid', 'sum_by': 'sum'}],
                }
            )
        )
        self.assertIn('"date" needs a group_by', text)
        self.assertIn('"quantity" needs a sum_by', text)
        self.assertIn('"company__collink_1" links to one record', text)
        self.build(
            {
                'report_id': report.pk,
                'remove_columns': ['date', 'company__collink_1'],
                'add_columns': [
                    {'column': 'currency_amount', 'title': 'Paid', 'sum_by': 'sum', 'after_column': 'company__name'},
                    {'column': 'quantity', 'title': 'Quantity', 'sum_by': 'sum'},
                    'received',
                ],
            }
        )
        table = TableReport.objects.get(pk=report.pk)
        self.assertEqual(
            [field['field'] for field in table.table_fields],
            ['company__name', 'currency_amount', 'quantity', 'received'],
        )
        self.assertEqual(
            self.attributes(report, 'currency_amount'),
            {'annotations_type': '1', 'show_totals': '1', 'currency_prefix_type': '0'},
        )
        self.assertEqual(self.draw([report]), [])

    def test_a_column_given_again_keeps_the_options_it_had(self):
        report = self.build(
            payments(columns=['company__name', {'column': 'quantity', 'title': 'Q', 'sum_by': 'sum', 'total': True}])
        )['reports'][0]
        read = existing.read(self.user, report.pk)
        self.assertEqual(read['columns'][1], {'column': 'quantity', 'title': 'Q', 'sum_by': 'sum', 'total': True})
        # Renamed, moved first, no options given: it keeps its sum and total.
        self.build({'report_id': report.pk, 'columns': [{'column': 'quantity', 'title': 'Quantity'}, 'company__name']})
        self.assertEqual(self.attributes(report, 'quantity'), {'annotations_type': '1', 'show_totals': '1'})
        self.assertEqual(TableReport.objects.get(pk=report.pk).table_fields[0]['title'], 'Quantity')

    def test_mistakes_in_a_column_change_are_explained(self):
        report = self.build(payments(columns=['company__name']))['reports'][0]
        text = '\n'.join(
            self.errors(
                {
                    'report_id': report.pk,
                    'remove_columns': ['company__collink_1', 'company__name', 'date'],
                    'add_columns': [{'column': 'quantity', 'title': 'Q', 'after_column': 'nothing'}],
                }
            )
        )
        self.assertIn('the table has no column "date"', text)
        self.assertIn('after_column "nothing" is not another column of the table', text)
        self.assertIn('would take them all out', text)


def tiles(name='Payments', items=None, **extra):
    return {
        'kind': 'tiles',
        'name': name,
        'report_type': 'payment',
        'items': items or [{'label': 'All'}],
        **extra,
    }


RECEIVED = {'filter_id': 'received', 'operator': 'equal', 'value': True}


class SingleValueTests(AssistantTestBase):
    """Everything the single value editor sets that a plan can give: what the value is, its field and numerator, a
    percentage's part, an average's period, prefix, decimals, icon, style and breakdown, and each tile's target and
    colour -- and changing them on an existing tile report."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        acme, birch = Company.objects.get(name='Acme'), Company.objects.get(name='Birch Ltd')
        for company, day, amount, received in ((acme, 1, 1000, True), (acme, 2, 2500, False), (birch, 40, 700, True)):
            Payment.objects.create(
                company=company,
                date=datetime.date(2026, 1, 1) + datetime.timedelta(days=day),
                amount=amount,
                quantity=2,
                received=received,
            )
        cls.share = Target.objects.create(
            slug='paid-share', name='Paid share', target_type=Target.TargetType.PERCENTAGE, default_percentage=80
        )
        cls.money = Target.objects.create(
            slug='takings', name='Takings', target_type=Target.TargetType.MONEY, default_value=5000
        )

    def value(self, report):
        """What the tile shows, as its page hands it to the script that draws it: one entry per value."""
        self.client.force_login(self.user)
        page = self.client.get(get_host().report_url(report)).content.decode()
        return json.loads(re.search(r'"data": (\[\[.*?\]\])', page).group(1))[0]

    def test_catalogue_offers_number_fields_style_fields_and_targets(self):
        found = ReportTypeCatalogue('payment').search('')
        self.assertIn('currency_amount', found['number_fields'])
        self.assertIn('received', found['split_fields'])
        self.assertIn('date', found['model_fields'])
        self.assertNotIn('date', found['split_fields'])
        self.assertEqual([target['target'] for target in targets()], ['paid-share', 'takings'])
        self.assertEqual(targets()[0]['type'], 'percentage')

    def test_a_sum_with_a_prefix_decimals_and_icon(self):
        report = self.build(
            tiles(value='sum', field='currency_amount', prefix='£', decimal_places=2, icon='coins', colour='#336699')
        )['reports'][0]
        typed = SingleValueReport.objects.get(pk=report.pk)
        self.assertEqual(typed.single_value_type, SingleValueReport.SingleValueType.SUM)
        self.assertEqual((typed.field, typed.prefix, typed.decimal_places), ('currency_amount', '£', 2))
        self.assertEqual((typed.icon_type, typed.icon_name), (SingleValueReport.IconType.LIST, 'coins'))
        self.assertEqual(typed.tile_colour, '336699')
        self.assertEqual(self.draw([report]), [])
        self.assertEqual(self.value(report), ['42.00'])  # pence, as currency

    def test_a_percentage_saves_its_part_on_every_tile(self):
        report = self.build(
            tiles(
                value='percent',
                field='currency_amount',
                numerator='currency_amount',
                part_filters=[RECEIVED],
                items=[{'label': 'All', 'target': 'paid-share', 'colour': '#AA0000'}, {'label': 'Acme', 'filters': []}],
            )
        )['reports'][0]
        queries = list(report.reportquery_set.order_by('order'))
        self.assertEqual([query.extra_query['rules'][0]['field'] for query in queries], ['received', 'received'])
        self.assertEqual((queries[0].target, queries[0].colour), (self.share, 'AA0000'))
        self.assertIsNone(queries[1].target)
        self.assertEqual(self.draw([report]), [])
        # 1,700 of 4,200 received.
        self.assertEqual(self.value(report), ['40'])

    def test_a_tile_can_have_a_part_of_its_own(self):
        acme = {'filter_id': 'company__name', 'operator': 'equal', 'value': 'Acme'}
        report = self.build(
            tiles(
                value='percent_of_count',
                part_filters=[RECEIVED],
                items=[{'label': 'Received'}, {'label': 'Acme', 'part_filters': [acme]}],
            )
        )['reports'][0]

        def parts():
            return {q.name: q.extra_query['rules'][0]['field'] for q in report.reportquery_set.all()}

        self.assertEqual(parts(), {'Received': 'received', 'Acme': 'company__name'})
        self.assertEqual(self.draw([report]), [])
        read = existing.read(self.user, report.pk)['items']
        self.assertEqual([tile['stored_part_filter']['rules'][0]['value'] for tile in read], ['1', 'Acme'])
        self.build({'report_id': report.pk, 'items': [{'label': 'Received', 'filters': [], 'part_filters': [acme]}]})
        self.assertEqual(parts(), {'Received': 'company__name', 'Acme': 'company__name'})
        # The report's own, given again, is every tile's.
        self.build({'report_id': report.pk, 'part_filters': [RECEIVED]})
        self.assertEqual(parts(), {'Received': 'received', 'Acme': 'received'})
        self.assertNotIn('stored_part_filter', existing.read(self.user, report.pk)['items'][0])
        self.assertIn(
            'part_filters are only for a percent or percent_of_count value',
            '\n'.join(self.errors(tiles(items=[{'label': 'All', 'part_filters': [RECEIVED]}]))),
        )
        self.assertIn(
            'percent_of_count needs part_filters',
            '\n'.join(
                self.errors(
                    tiles(value='percent_of_count', items=[{'label': 'All', 'part_filters': [acme]}, {'label': 'B'}])
                )
            ),
        )

    def test_a_change_to_a_share_needs_a_part_for_every_tile(self):
        two = [{'label': 'All'}, {'label': 'Acme'}]
        report = self.build(tiles(items=two))['reports'][0]
        change = {'report_id': report.pk, 'value': 'percent_of_count'}
        missing = 'There are none for '
        self.assertIn(f'{missing}All, Acme.', self.errors(change)[0])
        one = {'label': 'All', 'part_filters': [RECEIVED]}
        self.assertIn(f'{missing}Acme.', self.errors({**change, 'items': [one]})[0])
        self.assertIn(f'{missing}All, Acme.', self.errors({**change, 'part_filters': []})[0])
        # The tile without one goes, or every tile takes the report's.
        self.resolve({**change, 'items': [one, {'label': 'Acme', 'delete': True}]})
        self.build({**change, 'part_filters': [RECEIVED]})
        self.assertTrue(all(q.extra_query['rules'] for q in report.reportquery_set.all()))
        # It has them now: other changes need not give them, a new tile takes them, and they cannot be taken away.
        self.build({'report_id': report.pk, 'decimal_places': 1, 'items': [{'label': 'New', 'new': True}]})
        self.assertTrue(all(q.extra_query['rules'] for q in report.reportquery_set.all()))
        self.assertIn(f'{missing}All, Acme, New.', self.errors({'report_id': report.pk, 'part_filters': []})[0])

    def test_a_share_of_nothing_named_is_to_be_asked_about(self):
        """Told only that a part is needed, the model gave one every record matches, and the tile showed 100%."""
        report = self.build(tiles())['reports'][0]
        grid = {'kind': 'multi', 'name': 'Grid', 'report_type': 'payment', 'cells': [[{'value': 'percent_of_count'}]]}
        for spec in (
            tiles(value='percent_of_count'),
            tiles(value='percent_of_count', items=[{'label': 'All', 'part_filters': []}]),
            {'report_id': report.pk, 'value': 'percent_of_count'},
            grid,
        ):
            self.assertIn(common.ASK_WHICH_PART, '\n'.join(self.errors(spec)))
        # And in what it reads before it gives a plan.
        self.assertEqual(json.dumps(plan.plan_schema()).count(common.ASK_WHICH_PART), 2)

    def test_a_share_saved_without_a_part_can_still_be_changed(self):
        report = self.build(tiles(value='percent_of_count', part_filters=[RECEIVED]))['reports'][0]
        report.reportquery_set.update(extra_query=None)
        self.build({'report_id': report.pk, 'colour': '#336699'})
        self.assertEqual(SingleValueReport.objects.get(pk=report.pk).tile_colour, '336699')

    def test_a_share_of_the_records_and_an_average_over_time(self):
        made = self.build(
            tiles('Received', value='percent_of_count', part_filters=[RECEIVED], decimal_places=1),
            tiles(
                'Per month',
                value='average_over_working_days',
                field='quantity',
                average_per='month',
                average_from='Last 12 months',
                average_to='this month',
            ),
        )
        received, per_month = made['reports']
        typed = SingleValueReport.objects.get(pk=per_month.pk)
        self.assertEqual((typed.average_scale, typed.field), (3, 'quantity'))
        self.assertIsNotNone(typed.average_start_period)
        self.assertEqual(self.draw(made['reports']), [])
        self.assertEqual(self.value(received), ['66.7'])  # 2 of the 3

    def test_styles_take_their_own_fields(self):
        made = self.build(
            tiles('Split', style='segments', segment_field='received', description='Received or not'),
            tiles('Latest', style='icon_badge', first_item='company', first_by='date', first_descending=True),
            tiles('Breakdown', columns=['date', 'currency_amount'], breakdown_order_by='date'),
        )
        split, latest, breakdown = (SingleValueReport.objects.get(pk=r.pk) for r in made['reports'])
        self.assertEqual((split.template_style, split.segment_field), ('segments', 'received'))
        self.assertEqual(
            (latest.item_field, latest.item_order_field, latest.item_order_ascending), ('company', 'date', False)
        )
        self.assertEqual((breakdown.breakdown_order_by_field, breakdown.show_breakdown), ('date', True))
        self.assertEqual(self.draw(made['reports']), [])

    def test_mistakes_are_explained(self):
        text = '\n'.join(
            self.errors(
                tiles('A', field='currency_amount'),
                tiles('B', value='sum'),
                tiles('C', value='sum', field='date'),
                tiles('D', value='percent_of_count'),
                tiles('E', value='average_over_time', field='quantity'),
                tiles('F', style='segments', segment_field='date', first_item='date'),
                tiles('G', icon='no such icon', decimal_places=9),
                tiles('H', items=[{'label': 'All', 'target': 'paid-share'}]),
                tiles('I', value='sum', field='quantity', part_filters=[RECEIVED], breakdown_order_by='date'),
                table(value='sum', items=[{'label': 'x', 'target': 'takings'}]),
            )
        )
        for expected in (
            'Report 1 ("A"): field is not used by a count value',
            'Report 2 ("B"): a sum value needs a field',
            'Report 3 ("C"): field "date" is not a number field of Payment',
            'Report 4 ("D"): percent_of_count needs part_filters',
            'Report 5 ("E"): an average over time needs average_per',
            'Report 6 ("F"): first_item is not shown by the segments style',
            'segment_field "date" is not a field to split Payment by',
            'Report 7 ("G"): icon "no such icon" is not one of the icons',
            'decimal_places must be a whole number from 0 to 6',
            'target "Paid share" is a percentage target, which a count value is not measured against',
            'Report 9 ("I"): part_filters are only for a percent or percent_of_count value',
            'breakdown_order_by orders the columns clicking through lists: give columns',
            'Report 10 ("Companies"): value is for tiles, bar charts, line charts, pies and funnels only',
            'Report 10 ("Companies") item 1: target is for tiles only',
        ):
            self.assertIn(expected, text)

    def test_an_existing_tile_report_is_changed_in_place_and_undone(self):
        report = self.build(
            tiles(value='sum', field='currency_amount', items=[{'label': 'All'}, {'label': 'Acme'}]),
            dashboard_name='Takings',
        )['reports'][0]
        pks = list(report.reportquery_set.order_by('order').values_list('pk', flat=True))
        made = self.build(
            {
                'report_id': report.pk,
                'value': 'percent',
                'numerator': 'currency_amount',
                'part_filters': [RECEIVED],
                'decimal_places': 1,
                'items': [{'label': 'acme', 'target': 'paid-share', 'colour': '#00AA00'}],
            }
        )
        typed = SingleValueReport.objects.get(pk=report.pk)
        self.assertEqual(
            (typed.single_value_type, typed.numerator), (SingleValueReport.SingleValueType.PERCENT, 'currency_amount')
        )
        queries = list(report.reportquery_set.order_by('order'))
        # The same tiles, so their dashboard slots stay, each now with the part.
        self.assertEqual([query.pk for query in queries], pks)
        self.assertTrue(all(query.extra_query['rules'][0]['field'] == 'received' for query in queries))
        self.assertEqual((queries[1].target, queries[1].colour), (self.share, '00AA00'))
        read = existing.read(self.user, report.pk)
        self.assertEqual((read['kind'], read['value'], read['decimal_places']), ('tiles', 'percent', 1))
        self.assertEqual(read['items'][1]['target'], 'paid-share')
        self.assertEqual(read['stored_part_filter']['rules'][0]['field'], 'received')
        builder.undo([], made['snapshots'], layout_changes=made['layout_changes'])
        typed = SingleValueReport.objects.get(pk=report.pk)
        self.assertEqual((typed.single_value_type, typed.numerator), (SingleValueReport.SingleValueType.SUM, None))
        self.assertTrue(
            all(query.extra_query is None and query.target is None for query in report.reportquery_set.all())
        )

    def test_a_tile_not_there_is_not_added_unasked(self):
        report = self.build(tiles())['reports'][0]
        text = '\n'.join(
            self.errors(
                {'report_id': report.pk, 'items': [{'label': 'All', 'filters': [RECEIVED]}, {'label': 'Other'}]},
            )
        )
        self.assertIn('it has no tile "Other"', text)
        self.assertIn('To add one, give new: true', text)


class LineKind(SeriesKind):
    """A kind of a project's own, made only by inheriting: a line per series, counted by a date."""

    kind = 'line'
    instance_type = 'linechartreport'
    label = 'a line chart'
    plural = 'line charts'
    description = 'counts over time, a line per series'
    items_use = 'one per line.'
    colour_key = 'line_colour'
    has_columns = False
    schema = {'date_field': {'type': 'string', 'description': 'the date each line is counted by.'}}

    def resolve(self, report, resolved, catalogue, where, errors, catalogues=None):
        super().resolve(report, resolved, catalogue, where, errors, catalogues)
        resolved['date_field'] = self.field(
            report.get('date_field'), catalogue.date_fields, 'date_field', 'a date field', catalogue, where, errors
        )

    def build(self, spec, name, note, number=0):
        report = LineChartReport.objects.create(
            name=name,
            report_type=spec['catalogue'].report_type,
            notes=note,
            axis_scale=3,  # month
            date_field=spec['date_field'],
            axis_value_type=COUNT,
            fields=_series(spec, self.colour_key),
        )
        _save_queries(report, spec)
        return report


@override_settings(ADVANCED_REPORT_BUILDER_AI_KINDS=['report_builder_examples.test_report_assistant.LineKind'])
class OwnKindTests(AssistantTestBase):
    """A kind of a project's own, named in ADVANCED_REPORT_BUILDER_AI_KINDS, works throughout without anything else
    changing: in the plan schema, checked, built, drawn, found, read, versioned -- and its settings refused to
    other kinds."""

    def setUp(self):
        super().setUp()
        kinds.reset()
        self.addCleanup(kinds.reset)

    def line(self, **extra):
        return {'kind': 'line', 'name': 'Payments by month', 'report_type': 'payment', 'date_field': 'date', **extra}

    def test_it_is_offered_in_the_plan_schema(self):
        report = plan.plan_schema()['properties']['reports']['items']
        self.assertIn('line', report['properties']['kind']['enum'])
        self.assertIn('line = counts over time', report['properties']['kind']['description'])
        # date_field is a bar chart's and a calendar's too: each says what it is to it.
        self.assertIn(
            'line charts: the date each line is counted by.', report['properties']['date_field']['description']
        )

    def test_it_is_built_drawn_found_and_read(self):
        made = self.build(
            self.line(
                items=[{'label': 'Received', 'filters': [RECEIVED]}, {'label': 'All'}],
                versions=[
                    {'name': 'Acme', 'filters': [{'filter_id': 'company__name', 'operator': 'equal', 'value': 'Acme'}]}
                ],
            ),
            dashboard_name='Lines',
        )
        report = made['reports'][0]
        self.assertEqual(LineChartReport.objects.get(pk=report.pk).date_field, 'date')
        self.assertEqual(self.draw([report]), [])
        self.assertEqual(existing.find(self.user, 'payments by month')['reports'][0]['kind'], 'line')
        read = existing.read(self.user, report.pk)
        self.assertEqual([item['label'] for item in read['items']], ['Received', 'All'])
        # Changed in place with the generic change: a series list of its own.
        self.build({'report_id': report.pk, 'items': [{'label': 'Only received', 'filters': [RECEIVED]}]})
        self.assertEqual(existing.read(self.user, report.pk)['items'][0]['label'], 'Only received')

    def test_its_settings_are_checked_and_refused_elsewhere(self):
        text = '\n'.join(
            self.errors(
                self.line(date_field='no_such_date', columns=['date']),
                table(stacked=True, period='week'),
            )
        )
        self.assertIn('Report 1 ("Payments by month"): date_field "no_such_date" is not a date field of Payment', text)
        self.assertIn('Report 1 ("Payments by month"): a line chart has no columns', text)
        self.assertIn('Report 2 ("Companies"): period and stacked are for bar charts only', text)


class SharedColumnTests(AssistantTestBase):
    def test_looking_at_a_related_column_leaves_other_report_types_alone(self):
        """A column the report builder reaches on a related model is that model's own: looking at one must not change
        it for the next report type that reaches the same model."""
        ReportTypeCatalogue('company').column_kind('companyinformation__company_value')
        self.assertIn('company__companyinformation__company_value', ReportTypeCatalogue('contract').columns)

    IMPORTANCE = 'company__importance_choice'
    VALUE = 'company__companyinformation__company_value'

    def contracts(self):
        """Three contracts of two companies, whose importance runs against the order the contracts were made in."""
        for name, importance, value, contracts in (('Acme', 3, 1000, 2), ('Birch Ltd', 1, 2550, 1)):
            company = Company.objects.get(name=name)
            Company.objects.filter(pk=company.pk).update(importance=importance)
            CompanyInformation.objects.create(company=company, value=value, incorporated_date='2026-01-05')
            for _ in range(contracts):
                Contract.objects.create(company=company, notes='', amount=1, valid=True, temperature=1,
                                        start_date='2026-01-05', end_date='2026-02-05')  # fmt: skip

    def table_rows(self, *columns, **settings):
        """The titles of a table report's columns that show, its rows, and the table."""
        report = TableReport.objects.create(
            name='Related',
            report_type=ReportType.objects.get(name='Contract'),
            table_fields=[{'field': field, 'title': title, 'data_attr': attr} for field, title, attr in columns],
            **settings,
        )
        request = RequestFactory().get('/')
        request.user, request.session = self.user, self.client.session
        request.resolver_match = resolve(f'/report/{report.slug}/')
        view, kwargs = TableView(), {'slug': f'pk-{report.pk}', 'report': report.report_ptr}
        view.setup(request, **kwargs)
        view.dispatch(request, **kwargs).render()
        drawn = view.tables[f'table_{report.pk}']
        shown = [index for index, column in enumerate(drawn.columns) if not column.options.get('hidden')]
        rows = drawn.get_table_array(request, drawn.get_query())
        return [drawn.columns[i].title for i in shown], [[row[i] for i in shown] for row in rows], drawn

    def test_a_table_shows_a_related_column_with_a_name_of_its_own(self):
        self.contracts()
        name = ('company__name', 'Company', '')
        # Twice: the column belongs to every report type that reaches it, so drawing a table must not change it.
        for title in ('First', 'Second'):
            titles, rows, _ = self.table_rows(name, (self.IMPORTANCE, title, ''), (self.VALUE, 'Value', ''))
            self.assertEqual(titles, ['Company', title, 'Value'])
            self.assertEqual(sorted(rows), [['Acme', 'Low', '£10.00']] * 2 + [['Birch Ltd', 'High', '£25.50']])
        shared = Company.Datatable.importance_choice
        self.assertEqual((shared.column_name, shared.field, shared.model_path), ('importance_choice', 'importance', ''))
        # Added up over the contracts of each company.
        _, rows, _ = self.table_rows((*name[:2], 'annotation_label-1'), (self.VALUE, 'Value', 'annotations_type-1'))
        self.assertEqual(sorted(rows), [['Acme', '20.00'], ['Birch Ltd', '25.50']])

    def test_a_heading_switched_off_is_blank_whatever_the_column(self):
        self.contracts()
        fields = (
            ('currency_amount', ''),  # money, a number, a link, a list of related values, a choice and text
            ('currency_amount', '-annotations_type-1'),
            ('company__importance', ''),
            ('company__collink_1', ''),
            ('company__contract_notes', ''),
            ('company__total_contract_amount', ''),
            (self.IMPORTANCE, ''),
            ('company__name', ''),
        )
        for field, options in fields:
            with self.subTest(field=field, options=options):
                titles, _, _ = self.table_rows((field, 'Shown', f'display_heading-0{options}'))
                self.assertEqual(titles, [''])
                titles, _, _ = self.table_rows((field, 'Shown', f'display_heading-1{options}'))
                self.assertEqual(titles, ['Shown'])

    def test_a_table_is_sorted_and_pivoted_by_a_related_column_it_does_not_show(self):
        self.contracts()
        titles, rows, drawn = self.table_rows(('company__name', 'Company', ''), order_by_field=self.IMPORTANCE)
        self.assertEqual((titles, len(rows)), (['Company'], 3))
        self.assertEqual(drawn.columns[drawn.table_options['order'][0][0]].field, 'company__importance')
        titles, rows, drawn = self.table_rows(
            ('company__name', 'Company', ''), pivot_fields=[{'field': self.IMPORTANCE, 'title': 'Importance'}]
        )
        self.assertEqual((titles, len(rows)), (['Company'], 3))
        self.assertIn('company__importance', [column.field for column in drawn.columns])

    def test_a_related_column_worked_out_takes_its_path(self):
        people = ColumnBase(column_name='staff', annotations={'staff': Count('person__id', distinct=True)})
        own = related_column(people, 'company__staff')
        self.assertEqual((own.column_name, own.field), ('company__staff', 'company__staff'))
        self.contracts()
        acme = Company.objects.get(name='Acme')
        for first_name in ('Ann', 'Bob'):
            Person.objects.create(company=acme, first_name=first_name, surname='P', date_entered='2026-01-05')
        found = Contract.objects.annotate(**own.annotations).order_by('pk').values_list('company__staff', flat=True)
        self.assertEqual(list(found), [2, 2, 0])
        self.assertEqual((people.field, list(people.annotations)), ('staff', ['staff']))


class UndoKeepsPeoplesWorkTests(AssistantTestBase):
    """Undo throws nothing away that a person has done since: in a report's own rows, or in its dashboard slot."""

    def test_a_built_calendar_edited_since_is_not_discarded(self):
        made = self.build(
            {'kind': 'calendar', 'name': 'Created', 'report_type': 'company', 'heading': 'name',
             'date_field': 'date_created'},
            dashboard_name='Calendars',
        )  # fmt: skip
        calendar = made['reports'][0]
        fingerprints = {str(calendar.pk): existing.built_fingerprint(calendar)}
        # The data set's own editor saves only the data set, never the report.
        data_set = CalendarReportDataSet.objects.get(calendar_report__report_ptr=calendar)
        CalendarReportDataSet.objects.filter(pk=data_set.pk).update(display_type=data_set.display_type + 1)
        with self.assertRaises(existing.UndoConflict):
            builder.undo([calendar.pk], [], built_fingerprints=fingerprints, dashboard_id=made['dashboard'].pk)
        self.assertTrue(Report.objects.filter(pk=calendar.pk).exists())

    def test_a_card_link_added_to_a_built_report_keeps_it(self):
        made = self.build(table(), dashboard_name='Linked')
        report = made['reports'][0]
        fingerprints = {str(report.pk): existing.built_fingerprint(report)}
        DashboardReport.objects.filter(report=report).update(link_text='Open it', link_url='/somewhere/')
        with self.assertRaises(existing.UndoConflict):
            builder.undo([report.pk], [], built_fingerprints=fingerprints, dashboard_id=made['dashboard'].pk)

    def test_a_slot_taken_off_comes_back_with_its_grid_place_and_link(self):
        made = self.build(table(), table('Other'), dashboard_name='Board')
        dashboard, (kept, _other) = made['dashboard'], made['reports']
        DashboardReport.objects.filter(report=kept).update(
            grid_x=3, grid_y=2, grid_w=6, grid_h=4, link_text='Open it', link_url='/somewhere/'
        )
        removed = self.build(dashboard_id=dashboard.pk, remove=[kept.pk])
        self.assertFalse(DashboardReport.objects.filter(report=kept).exists())
        builder.undo([], [], layout_changes=removed['layout_changes'])
        slot = DashboardReport.objects.get(report=kept)
        self.assertEqual(
            (slot.grid_x, slot.grid_y, slot.grid_w, slot.grid_h, slot.link_text, slot.link_url),
            (3, 2, 6, 4, 'Open it', '/somewhere/'),
        )


class SavedMoneyFilterTests(AssistantTestBase):
    """A saved filter on an amount held in pence says so when it is read, wherever in a report it is."""

    BIG = {'filter_id': 'currency_amount', 'operator': 'greater', 'value': 5000}
    MANY = {'filter_id': 'quantity', 'operator': 'greater', 'value': 5000}

    def units(self, report):
        """{(filter id, value): its unit} for every filter read, however deep it is."""
        found = {}

        def look(value):
            if isinstance(value, list):
                [look(item) for item in value]
            elif isinstance(value, dict):
                if 'operator' in value:
                    found[value['id'], value['value']] = value.get('unit')
                [look(item) for item in value.values()]

        look(existing.read(self.user, report.pk))
        return found

    @override_settings(REPORT_BUILDER_UNOFFERED_FIELD_PATHS=lambda model, path, kind: True)
    def test_a_relative_date_is_read_where_the_host_lets_unoffered_paths_through(self):
        """A filter's id for a way of giving a date is no column, whatever the host says of paths it doesn't offer."""
        recent = {'filter_id': 'date__variable_date', 'operator': 'equal', 'value': 'Last 28 days'}
        report = self.build(tiles(filters=[recent], items=[{'label': 'Big', 'filters': [self.BIG]}]))['reports'][0]
        units = self.units(report)
        self.assertEqual(units['currency_amount', 5000], 'pence (or cents): 5000 is 50.00')
        self.assertEqual([unit for (filter_id, _), unit in units.items() if 'date' in filter_id], [None])
        filters = ReportTypeCatalogue('payment').search('date')['filters']
        self.assertIn('date__variable_date', [found['filter_id'] for found in filters])

    @override_settings(REPORT_BUILDER_UNOFFERED_FIELD_PATHS=lambda model, path, kind: True)
    def test_an_amount_no_longer_offered_is_still_in_pence(self):
        catalogue = ReportTypeCatalogue('payment')
        del catalogue._all_filters['currency_amount']
        self.assertTrue(catalogue.in_pence('currency_amount'))
        self.assertFalse(catalogue.in_pence('quantity'))
        for way in ('variable_date', 'financial_variable_year', 'variable_day'):
            catalogue._all_filters.pop(f'date__{way}', None)
            self.assertFalse(catalogue.in_pence(f'date__{way}'))

    def test_only_an_amount_in_pence_has_a_unit(self):
        pence = 'pence (or cents): 5000 is 50.00'
        expected = {('currency_amount', 5000): pence, ('quantity', 5000): None}
        nested = [{'any_of': [self.BIG, self.MANY]}]
        made = self.build(
            tiles(items=[{'label': 'Big', 'filters': nested}]),
            tiles('Share', value='percent_of_count', part_filters=nested),
            {'kind': 'bar', 'name': 'Bars', 'report_type': 'payment', 'date_field': 'date', 'period': 'month',
             'items': [{'label': 'Big', 'filters': nested}]},
            {'kind': 'table', 'name': 'Column', 'report_type': 'payment', 'columns': [
                {'column': 'company__name', 'title': 'Company'},
                {'column': 'quantity', 'title': 'Big', 'sum_by': 'sum', 'filters': nested}]},
            # On another report type than its report's own, which has no such filter.
            {'kind': 'multi', 'name': 'Cells', 'report_type': 'company',
             'cells': [[{'value': 'count', 'report_type': 'payment', 'filters': nested}]]},
        )['reports']  # fmt: skip
        for report in made:
            with self.subTest(report=report.name):
                self.assertEqual(self.units(report), expected)

    def test_a_field_comparison_has_none_and_nothing_stored_changes(self):
        report = self.build(tiles(items=[{'label': 'Big', 'filters': [self.BIG]}]))['reports'][0]
        query = report.reportquery_set.get()
        compared = {
            'id': 'currency_amount__field_vs_field',
            'field': 'amount',
            'operator': 'equal',
            'value': 'quantity',
        }
        query.query['rules'].append(compared)
        query.save()
        stored = copy.deepcopy(query.query)
        self.assertIsNone(self.units(report)['currency_amount__field_vs_field', 'quantity'])
        query.refresh_from_db()
        self.assertEqual(query.query, stored)


class ModelMistakesTests(AssistantTestBase):
    """What a model gets wrong comes back as a problem to fix, or is read as it was meant: never an exception."""

    def test_a_null_stacked_is_the_default(self):
        bar = {'kind': 'bar', 'name': 'Bar', 'report_type': 'company', 'date_field': 'date_created',
               'stacked': None, 'items': [{'label': 'A', 'filters': [begins('A')]}]}  # fmt: skip
        report = self.build(bar)['reports'][0]
        self.assertTrue(BarChartReport.objects.get(pk=report.pk).stacked)

    def test_a_number_for_a_label_is_its_digits_and_a_list_for_a_name_is_a_problem(self):
        items = [{'label': 2024, 'filters': [begins('A')]}, {'label': 2025, 'filters': [begins('B')]}]
        bar = {'kind': 'bar', 'name': 'Bar', 'report_type': 'company', 'date_field': 'date_created', 'items': items}
        report = self.build(bar)['reports'][0]
        read = existing.read(self.user, report.pk)
        self.assertEqual([item['label'] for item in read['items']], ['2024', '2025'])
        self.assertIn('name must be text', '\n'.join(self.errors(table(name=['Companies']))))
        self.assertIn('dashboard_name must be text', '\n'.join(self.errors(table(), dashboard_name={'x': 1})))

    def test_a_decimal_filter_value_is_kept(self):
        from advanced_report_builder.ai.rules import _coerce

        self.assertEqual(_coerce('4.5', 'integer'), 4.5)
        self.assertEqual(_coerce(4.0, 'integer'), 4)
        self.assertEqual(_coerce('12', 'integer'), 12)

    def test_no_decimal_places_is_an_option_too(self):
        report = self.build(
            payments(columns=['company__name', {'column': 'quantity', 'title': 'Q', 'sum_by': 'sum',
                                                'decimal_places': 0}])
        )['reports'][0]  # fmt: skip
        self.assertEqual(existing.read(self.user, report.pk)['columns'][1]['decimal_places'], 0)

    def test_a_whole_column_list_given_to_a_table_is_checked_for_grouping(self):
        report = self.build(payments(columns=['company__name', 'quantity']))['reports'][0]
        text = '\n'.join(
            self.errors(
                {
                    'report_id': report.pk,
                    'columns': ['quantity', {'column': 'currency_amount', 'title': 'Paid', 'sum_by': 'sum'}],
                }
            )
        )
        self.assertIn('"quantity" needs a sum_by', text)

    def test_a_report_deleted_after_the_check_is_a_problem_not_a_crash(self):
        report = self.build(table())['reports'][0]
        resolved = self.resolve({'report_id': report.pk, 'name': 'Renamed', 'kind': 'table'})
        Report.objects.filter(pk=report.pk).delete()
        with self.assertRaisesMessage(existing.ExistingError, 'has been deleted since the plan was checked'):
            builder.build(resolved, request_id='test')


def a_chart(kind, name='Payments', **extra):
    return {'kind': kind, 'name': name, 'report_type': 'payment', **extra}


ALL = {'label': 'All', 'filters': []}


class ChartTests(AssistantTestBase):
    """Every chart counts its rows or adds up a number field, and each takes the settings its editor offers."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        acme = Company.objects.get(name='Acme')
        for amount, received in ((100, True), (250, False), (40, True)):
            Payment.objects.create(
                company=acme, date=datetime.date(2026, 3, 1), amount=amount, quantity=1, received=received
            )
        cls.takings = Target.objects.create(
            slug='takings', name='Takings', target_type=Target.TargetType.MONEY, default_value=5000
        )
        cls.share = Target.objects.create(
            slug='paid-share', name='Paid share', target_type=Target.TargetType.PERCENTAGE, default_percentage=80
        )
        cls.yearly = Target.objects.create(
            slug='yearly', name='Yearly', target_type=Target.TargetType.COUNT, period_type=5, default_value=10
        )

    def test_each_chart_adds_up_a_field_is_built_and_draws(self):
        made = self.build(
            a_chart(
                'bar', 'By company', value='sum', field='currency_amount', category_field='company',
                orientation='horizontal', x_label='Company', y_label='Taken', items=[ALL],
            ),
            a_chart(
                'line', 'Over time', value='average', field='currency_amount', date_field='date', period='month',
                show_totals=True, targets=['takings'], items=[ALL, {'label': 'Received', 'filters': [RECEIVED]}],
            ),
            a_chart('pie', 'Received', value='sum', field='quantity', style='pie', items=[ALL]),
            a_chart(
                'funnel', 'Stages', value='max', field='currency_amount',
                items=[ALL, {'label': 'Received', 'filters': [RECEIVED]}],
            ),
        )  # fmt: skip
        bar, line, pie, funnel = made['reports']
        bar = BarChartReport.objects.get(pk=bar.pk)
        self.assertTrue(bar.is_by_field())
        self.assertEqual(
            (bar.category_field, bar.axis_value_type, bar.bar_chart_orientation, bar.x_label, bar.show_breakdown),
            ('company', 1, BarChartReport.BarChartOrientation.HORIZONTAL, 'Company', False),
        )
        self.assertEqual(bar.fields[0]['field'], 'currency_amount')
        line = LineChartReport.objects.get(pk=line.pk)
        self.assertEqual((line.axis_value_type, line.axis_scale, line.has_targets), (5, 3, True))
        self.assertEqual(list(line.targets.all()), [self.takings])
        self.assertEqual(PieChartReport.objects.get(pk=pie.pk).style, PieChartReport.PieChartStyle.PIE)
        self.assertEqual(FunnelChartReport.objects.get(pk=funnel.pk).axis_value_type, 2)
        self.assertEqual(self.draw(made['reports']), [])
        read = existing.read(self.user, made['reports'][1].pk)
        self.assertEqual(
            {key: read[key] for key in ('value', 'field', 'period', 'targets', 'show_totals')},
            {
                'value': 'average',
                'field': 'currency_amount',
                'period': 'month',
                'targets': ['takings'],
                'show_totals': True,
            },
        )
        self.assertEqual(existing.read(self.user, bar.pk)['category_field'], 'company')

    def test_a_series_can_add_up_a_field_of_its_own(self):
        bar = self.build(
            a_chart(
                'bar', date_field='date', value='sum', field='currency_amount',
                items=[{'label': 'Amount'}, {'label': 'Quantity', 'field': 'quantity'}],
            )
        )['reports'][0]  # fmt: skip
        fields = [f['field'] for f in BarChartReport.objects.get(pk=bar.pk).fields]
        self.assertEqual(fields, ['currency_amount', 'quantity'])
        read = existing.read(self.user, bar.pk)
        self.assertEqual([item['field'] for item in read['items']], ['currency_amount', 'quantity'])
        self.assertNotIn('field', read)
        self.assertEqual(self.draw([bar]), [])

    def test_mistakes_are_explained(self):
        text = '\n'.join(
            self.errors(
                a_chart('bar', 'A', date_field='date', field='quantity', items=[ALL]),
                a_chart('line', 'B', date_field='date', value='sum', items=[ALL]),
                a_chart('pie', 'C', value='sum', field='date', items=[ALL]),
                a_chart('funnel', 'D', value='median', items=[ALL]),
                a_chart('bar', 'E', category_field='date', items=[ALL]),
                a_chart('bar', 'F', category_field='received', date_field='date', columns=['date'], items=[ALL]),
                a_chart('line', 'G', date_field='date', targets=['paid-share', 'nothing'], x_label=5, items=[ALL]),
                a_chart('pie', 'H', style='flat', orientation='horizontal', items=[ALL]),
                a_chart('line', 'I', date_field='date', period='week', targets=['takings', 'yearly'], items=[ALL]),
            )
        )
        for expected in (
            'Report 1 ("A"): field is for a sum, average, max or min; a count counts the rows.',
            'Report 2 ("B") item 1: a sum needs field',
            'Report 3 ("C"): field "date" is not a number field of Payment',
            'Report 4 ("D"): value must be one of count, sum, average, max, min.',
            'Report 5 ("E"): category_field "date" is not a field bars can be for of Payment. Use one of its',
            'Report 6 ("F"): bars for a field have no dates; leave out date_field.',
            'Report 6 ("F"): bars for a field have no columns to click through to.',
            'Report 7 ("G"): target "Paid share" is a percentage; a chart draws counts and money.',
            'Report 7 ("G"): there is no target "nothing". Use list_targets.',
            'Report 7 ("G"): x_label must be text.',
            'Report 8 ("H"): style must be one of doughnut, pie.',
            'Report 8 ("H"): orientation is for bar charts only.',
            'Report 9 ("I"): target "Yearly" is yearly; a chart draws monthly targets only.',
            'Report 9 ("I"): targets are monthly; a line with targets needs period month.',
        ):
            self.assertIn(expected, text)

    def test_a_chart_changes_in_place(self):
        bar = self.build(a_chart('bar', date_field='date', items=[ALL, {'label': 'Received', 'filters': [RECEIVED]}]))[
            'reports'
        ][0]
        # Counting to summing: its series keep their labels and filters, and add up the field.
        self.build({'report_id': bar.pk, 'value': 'sum', 'field': 'currency_amount', 'stacked': False})
        chart = BarChartReport.objects.get(pk=bar.pk)
        self.assertEqual(
            [(f['title'], f['field']) for f in chart.fields],
            [('All', 'currency_amount'), ('Received', 'currency_amount')],
        )
        self.assertEqual((chart.axis_value_type, chart.stacked), (1, False))
        self.assertIn('has_filter-1-filter-', chart.fields[1]['data_attr'])
        # A bar per company now, then back to dates.
        self.build({'report_id': bar.pk, 'category_field': 'company'})
        self.assertTrue(BarChartReport.objects.get(pk=bar.pk).is_by_field())
        self.assertEqual(self.draw([bar]), [])
        self.assertIn('need dates', '\n'.join(self.errors({'report_id': bar.pk, 'period': 'month'})))
        self.build({'report_id': bar.pk, 'date_field': 'date', 'period': 'month', 'end_date_field': 'modified'})
        chart = BarChartReport.objects.get(pk=bar.pk)
        self.assertEqual((chart.is_by_field(), chart.axis_scale, chart.date_field_type), (False, 3, 2))
        self.assertTrue(chart.show_blank_dates)
        self.assertEqual(self.draw([bar]), [])
        # Back to counting.
        self.build({'report_id': bar.pk, 'value': 'count'})
        self.assertEqual({f['field'] for f in BarChartReport.objects.get(pk=bar.pk).fields}, {'id'})
        self.assertIn('needs field', '\n'.join(self.errors({'report_id': bar.pk, 'value': 'sum'})))

    def test_a_line_takes_targets_and_a_pie_its_style_in_place(self):
        line, pie = self.build(
            a_chart('line', date_field='date', targets=['takings'], items=[ALL]),
            a_chart('pie', 'Slices', items=[ALL]),
        )['reports']
        self.build({'report_id': line.pk, 'targets': [], 'y_label': 'Payments'}, {'report_id': pie.pk, 'style': 'pie'})
        line = LineChartReport.objects.get(pk=line.pk)
        self.assertEqual((line.has_targets, line.targets.count(), line.y_label), (False, 0, 'Payments'))
        self.assertEqual(existing.read(self.user, pie.pk)['style'], 'pie')

    def test_undo_puts_a_chart_and_its_targets_back(self):
        line = self.build(a_chart('line', date_field='date', targets=['takings'], items=[ALL]))['reports'][0]
        host = get_host()
        saved = host.snapshot(line)
        self.build({'report_id': line.pk, 'targets': []})
        host.restore(saved)
        self.assertEqual(list(LineChartReport.objects.get(pk=line.pk).targets.all()), [self.takings])

    def test_a_series_splits_into_one_per_value(self):
        catalogue = ReportTypeCatalogue('payment')
        colour = next(iter(catalogue.colour_fields))
        bar, line = self.build(
            a_chart('bar', date_field='date', items=[{**ALL, 'split_by': 'company', 'colour_field': colour,
                                                      'negative_colour_field': colour, 'append_title': True}]),
            a_chart('line', date_field='date', items=[{**ALL, 'split_by': 'user_profile'}]),
        )['reports']  # fmt: skip
        attributes = split_attr(BarChartReport.objects.get(pk=bar.pk).fields[0])
        self.assertEqual(
            {key: attributes.get(key) for key in ('multiple_columns', 'multiple_column_field', 'append_column_title',
                                                 'positive_colour_field', 'negative_colour_field')},
            {'multiple_columns': '1', 'multiple_column_field': 'company', 'append_column_title': '1',
             'positive_colour_field': colour, 'negative_colour_field': colour},
        )  # fmt: skip
        item = existing.read(self.user, bar.pk)['items'][0]
        self.assertEqual((item['split_by'], item['colour_field'], item['append_title']), ('company', colour, True))
        self.assertEqual(existing.read(self.user, line.pk)['items'][0]['split_by'], 'user_profile')
        self.assertEqual(kinds.get('bar').losses(Report.objects.get(pk=bar.pk)), [])
        self.assertEqual(self.draw([bar, line]), [])
        # Kept when the series is given again without a split; taken off with an empty one.
        self.build({'report_id': bar.pk, 'items': [{**ALL, 'keep_filter': True, 'filters': []}]})
        self.assertEqual(existing.read(self.user, bar.pk)['items'][0]['split_by'], 'company')
        self.build({'report_id': bar.pk, 'items': [{**ALL, 'keep_filter': True, 'filters': [], 'split_by': ''}]})
        attributes = split_attr(BarChartReport.objects.get(pk=bar.pk).fields[0])
        self.assertNotIn('multiple_columns', attributes)
        self.assertNotIn('positive_colour_field', attributes)

    def test_a_split_lists_only_the_values_its_own_filter_leaves(self):
        apex = Company.objects.get(name='Apex')
        Payment.objects.create(company=apex, date=datetime.date(2026, 3, 1), amount=1, quantity=1, received=False)
        for kind in ('pie', 'funnel', 'bar', 'line'):
            with self.subTest(kind=kind):
                dates = {'date_field': 'date', 'period': 'month'} if kind in ('bar', 'line') else {}
                split = {'label': 'Received', 'filters': [RECEIVED], 'split_by': 'company'}
                report = self.build(a_chart(kind, f'{kind} narrowed', items=[split], **dates))['reports'][0]
                self.client.force_login(self.user)
                page = self.client.get(f'/report/{report.slug}/').content.decode()
                titles = json.loads(re.search(r'"row_titles": (\[.*?\])', page)[1])
                self.assertIn('Acme', titles)
                self.assertNotIn('Apex', titles)

    def test_a_split_with_too_many_values_is_refused(self):
        for number in range(common.MAX_SERIES + 1):
            company = Company.objects.create(name=f'Split {number}')
            Payment.objects.create(company=company, date=datetime.date(2026, 3, 1), amount=1, quantity=1)
        text = '\n'.join(self.errors(a_chart('line', date_field='date', items=[{**ALL, 'split_by': 'company'}])))
        self.assertIn(f'split_by "company" makes more than {common.MAX_SERIES} series under these filters', text)
        # Narrowed by the series' own filters, it can be read.
        acme_only = {**ALL, 'split_by': 'company', 'filters': [{'filter_id': 'company__name', 'operator': 'equal',
                                                                 'value': 'Acme'}]}  # fmt: skip
        self.assertEqual(len(self.build(a_chart('line', date_field='date', items=[acme_only]))['reports']), 1)
        # A table can have 30 columns: these 18 are fine.
        wide = table(name='Wide', report_type='payment', columns=[
            {'column': 'date', 'title': 'Month', 'group_by': 'month'},
            {'column': 'currency_amount', 'title': 'Taken', 'sum_by': 'sum', 'split_by': 'company'},
        ])  # fmt: skip
        self.assertEqual(len(self.build(wide)['reports']), 1)

    def test_split_mistakes_are_explained(self):
        text = '\n'.join(
            self.errors(
                a_chart('bar', date_field='date', items=[{**ALL, 'split_by': 'nowhere'}]),
                a_chart('line', 'L', date_field='date', items=[{**ALL, 'colour_field': 'x'}]),
                a_chart('line', 'M', date_field='date', items=[{**ALL, 'split_by': 'company', 'colour_field': 'x'}]),
                a_chart('pie', 'Slices', items=[{**ALL, 'append_title': True}]),
            )
        )
        for expected in (
            'split_by "nowhere" is not one of its split_by_fields',
            'colour_field need split_by',
            'colour_field "x" is not one of its colour_fields',
            'append_title need split_by',
        ):
            self.assertIn(expected, text)

    def drawn(self, report):
        """What a pie or funnel is drawn from: {name: value} of its slices or bands."""
        self.client.force_login(self.user)
        page = self.client.get(f'/report/{report.slug}/').content.decode()
        data = json.loads(re.search(r'"data": (\[\[.*?\]\])', page)[1])
        return dict(zip(json.loads(re.search(r'"row_titles": (\[.*?\])', page)[1]), map(str, data[0]), strict=True))

    def test_a_pie_and_a_funnel_split_into_one_per_value(self):
        apex = Company.objects.get(name='Apex')
        Payment.objects.create(company=apex, date=datetime.date(2026, 3, 1), amount=700, quantity=1, received=True)
        for kind in ('pie', 'funnel'):
            with self.subTest(kind=kind):
                split = {**ALL, 'split_by': 'company', 'append_title': True}
                made = self.build(
                    a_chart(kind, f'{kind} counted', items=[split]),
                    a_chart(kind, f'{kind} added', value='sum', field='quantity',
                            items=[{'label': 'Received', 'filters': [RECEIVED], 'split_by': 'company'}]),
                )['reports']  # fmt: skip
                self.assertEqual(self.draw(made), [])
                self.assertEqual(self.drawn(made[0]), {'Acme All': '3', 'Apex All': '1'})
                self.assertEqual(self.drawn(made[1]), {'Acme': '2', 'Apex': '1'})
                item = existing.read(self.user, made[0].pk)['items'][0]
                self.assertEqual((item['split_by'], item['append_title']), ('company', True))
                self.assertEqual(kinds.get(kind).losses(made[0]), [])
                self.build({'report_id': made[0].pk, 'items': [{**ALL, 'split_by': ''}]})
                self.assertEqual(self.drawn(made[0]), {'All': '4'})

    def test_the_schema_offers_every_value_and_where_bars_can_be(self):
        report = plan.plan_schema()['properties']['reports']['items']['properties']
        self.assertEqual(report['value']['enum'][-3:], ['max', 'min', None])
        self.assertIn('tiles', report['value']['description'])
        self.assertIn('bar charts', report['value']['description'])
        self.assertIn('bar_fields', report['category_field']['description'])
        self.assertIn('line', report['kind']['enum'])
        self.assertIn('funnel', report['kind']['enum'])
        self.assertEqual(ReportTypeCatalogue('payment').search('rec')['bar_fields'], {'received': 'Received'})


class DashboardSettingsTests(AssistantTestBase):
    """A dashboard's own settings and each report's card on it, on a new dashboard or one that is there already,
    undone as the rest of a run is."""

    def companies_board(self):
        made = self.build(
            table(),
            {'kind': 'tiles', 'name': 'Counts', 'report_type': 'company', 'items': [{'label': 'A'}, {'label': 'B'}]},
            dashboard_name='Board',
            dashboard={'layout': 'rows'},
        )
        return made['dashboard'], made['reports']

    def test_a_new_dashboard_and_its_cards_are_set_up_as_asked(self):
        card = {
            'title': 'Every company',
            'size': 'large',
            'font_size': 120,
            'link_text': 'Open the list',
            'link_url': '/report/companies/',
            'show_options': False,
            'grid': {'x': 0, 'y': 0, 'w': 6, 'h': 4},
        }
        made = self.build(
            table(card=card),
            dashboard_name='Grid board',
            dashboard={'theme': 'modern', 'layout': 'grid', 'font_size': 'large', 'width': 'third'},
        )
        board = made['created_dashboard']
        self.assertEqual((board.theme, board.layout, board.font_size_type, board.display_option), (2, 2, 4, 3))
        slot = DashboardReport.objects.get(dashboard=board)
        self.assertEqual(
            (slot.name_override, slot.size, slot.options, slot.link_text, slot.show_options),
            ('Every company', 2, {'font_size_type': 6, 'font_size': 120}, 'Open the list', False),
        )
        self.assertEqual((slot.grid_x, slot.grid_y, slot.grid_w, slot.grid_h), (0, 0, 6, 4))
        found = existing.find(self.user, 'grid board')['dashboards'][0]
        self.assertEqual(
            {key: found[key] for key in ('theme', 'layout', 'font_size', 'width')},
            {'theme': 'modern', 'layout': 'grid', 'font_size': 'large', 'width': 'third'},
        )
        self.assertEqual(found['reports'][0]['card'], card)

    def test_an_existing_dashboard_changes_and_undo_puts_it_back(self):
        board, (companies, counts) = self.companies_board()
        made = self.build(
            dashboard_id=board.pk,
            dashboard={'name': 'Renamed', 'layout': 'grid', 'font_size': 80},
            arrange=[
                {'report_id': companies.pk, 'card': {'grid': {'x': 6, 'y': 0, 'w': 6, 'h': 5}, 'size': 'large'}},
                {'report_id': counts.pk, 'card': {'show_versions': False, 'font_size': 'small'}},
            ],
        )
        board.refresh_from_db()
        self.assertEqual((board.name, board.layout, board.font_size_type, board.font_size), ('Renamed', 2, 6, 80))
        self.assertEqual(board.slug, 'board')  # renamed, its address kept
        self.assertEqual(DashboardReport.objects.get(report=companies).grid_w, 6)
        self.assertEqual(
            [slot.options for slot in DashboardReport.objects.filter(report=counts)], [{'font_size_type': 2}] * 2
        )
        builder.undo([], made['snapshots'], dashboard_id=board.pk, layout_changes=made['layout_changes'])
        board.refresh_from_db()
        self.assertEqual((board.name, board.layout, board.font_size_type), ('Board', 1, 3))
        slot = DashboardReport.objects.get(report=companies)
        self.assertEqual((slot.grid_w, slot.size), (None, 1))
        self.assertEqual({slot.options for slot in DashboardReport.objects.filter(report=counts)} - {None}, set())

    def test_undo_leaves_a_dashboard_someone_has_changed_since(self):
        board, _ = self.companies_board()
        made = self.build(dashboard_id=board.pk, dashboard={'theme': 'modern'})
        Dashboard.objects.filter(pk=board.pk).update(theme=1, font_size_type=5)
        builder.undo([], made['snapshots'], dashboard_id=board.pk, layout_changes=made['layout_changes'])
        self.assertEqual(Dashboard.objects.get(pk=board.pk).font_size_type, 5)

    def test_a_card_given_again_with_no_font_size_goes_back_to_the_dashboards(self):
        board, (companies, _) = self.companies_board()
        self.build(dashboard_id=board.pk, arrange=[{'report_id': companies.pk, 'card': {'font_size': 'small'}}])
        self.build(dashboard_id=board.pk, arrange=[{'report_id': companies.pk, 'card': {'font_size': ''}}])
        self.assertIsNone(DashboardReport.objects.get(report=companies).options)

    def test_mistakes_are_explained(self):
        board, (companies, counts) = self.companies_board()
        text = '\n'.join(
            self.errors(
                table(card={'grid': {'x': 0, 'y': 0, 'w': 4, 'h': 3}, 'link_text': 'Go'}),
                dashboard_id=board.pk,
                dashboard={'theme': 'dark', 'font_size': 400, 'colour': 'red'},
                arrange=[
                    {'report_id': companies.pk, 'card': {'link_text': 'Go', 'link_url': 'javascript:alert(1)'}},
                    {'report_id': counts.pk, 'card': {'title': 'All', 'size': 'huge'}},
                ],
            )
        )
        for expected in (
            'dashboard: colour are not dashboard settings',
            'dashboard: theme must be one of classic, modern.',
            'dashboard: font_size as a percentage must be 25 to 300.',
            'Report 1 ("Companies") card: grid places a card on a grid dashboard; set the dashboard\'s layout to grid.',
            'Report 1 ("Companies") card: a link needs both link_text and link_url',
            'arrange 1 card: link_url must start with / for a page on this site, or with https://.',
            "arrange 2 card: a tile's title is its item's label; change that instead.",
            'arrange 2 card: size must be one of standard, large.',
        ):
            self.assertIn(expected, text)
        text = '\n'.join(
            self.errors(
                table(),
                dashboard_id=board.pk,
                dashboard={'layout': 'grid'},
                arrange=[{'report_id': counts.pk, 'card': {'grid': {'x': 10, 'y': 0, 'w': 4, 'h': 2}}}],
            )
        )
        self.assertIn('arrange 1 card: grid x and w must fit the 12 columns', text)
        self.assertIn(
            'dashboard settings need the dashboard', '\n'.join(self.errors(table(), dashboard={'theme': 'modern'}))
        )
        self.assertIn(
            'a new dashboard is named by dashboard_name',
            '\n'.join(self.errors(table(), dashboard_name='New', dashboard={'name': 'Other'})),
        )
        self.assertIn(
            'grid x and w must fit the 12 columns',
            '\n'.join(
                self.errors(
                    table(card={'grid': {'x': 10, 'y': 0, 'w': 4, 'h': 2}}),
                    dashboard_name='New',
                    dashboard={'layout': 'grid'},
                )
            ),
        )

    def test_a_plan_can_change_only_the_dashboard(self):
        board, _ = self.companies_board()
        made = builder.build(
            plan.resolve_plan(
                {'summary': 'x', 'reports': [], 'dashboard_id': board.pk, 'dashboard': {'theme': 'modern'}},
                user=self.user,
            ),
            request_id='test',
        )
        self.assertEqual(made['dashboard'].pk, board.pk)
        self.assertEqual(Dashboard.objects.get(pk=board.pk).theme, 2)

    def test_the_schema_offers_dashboard_settings_and_cards(self):
        schema = plan.plan_schema()['properties']
        self.assertIn('theme', schema['dashboard']['properties'])
        self.assertIn('grid', schema['arrange']['items']['properties']['card']['properties'])
        self.assertIn('link_url', schema['reports']['items']['properties']['card']['properties'])


def received(value=True):
    return {'filter_id': 'received', 'operator': 'equal', 'value': '1' if value else '0'}


def a_grid(**extra):
    return {
        'kind': 'multi',
        'name': 'Takings',
        'report_type': 'payment',
        'cells': [
            [{'text': 'Payments', 'bold': True}, {'text': 'Taken', 'bold': True, 'align': 'right'}],
            [{'value': 'count'}, {'value': 'sum', 'field': 'currency_amount', 'filters': [received()]}],
            [{'text': 'Paid'}, {'value': 'percent_of_count', 'part_filters': [received()], 'decimal_places': 1}],
            [{'text': 'Companies'}, {'value': 'count', 'report_type': 'company', 'filters': [begins('A')]}],
        ],
        **extra,
    }


class OptionsMultiValueAndCustomTests(AssistantTestBase):
    """A report's options; a multi value report's grid, each cell on a report type of its own; and a custom report,
    drawn by one of the project's own views."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        acme = Company.objects.get(name='Acme')
        for amount, paid in ((100, True), (250, False), (40, True)):
            Payment.objects.create(
                company=acme, date=datetime.date(2026, 3, 1), amount=amount, quantity=1, received=paid
            )

    def test_options_are_made_read_back_and_replaced(self):
        made = self.build(payments(columns=['currency_amount'], options=[{'name': 'Company', 'field': 'company'}]))
        report = made['reports'][0]
        option = ReportOption.objects.get(report=report)
        self.assertEqual(
            (option.name, option.field, option.content_type.model, option.report_builder_class_name),
            ('Company', 'company', 'company', 'ReportBuilder'),
        )
        self.assertEqual(existing.read(self.user, report.pk)['options'], [{'name': 'Company', 'field': 'company'}])
        self.assertEqual(self.draw(made['reports']), [])
        # Changed: the list given replaces them, and Undo puts them back.
        changed = self.build({'report_id': report.pk, 'options': [{'name': 'Who', 'field': 'user_profile'}]})
        self.assertEqual(list(report.reportoption_set.values_list('name', 'field')), [('Who', 'user_profile')])
        builder.undo([], changed['snapshots'], layout_changes=changed['layout_changes'])
        self.assertEqual(list(report.reportoption_set.values_list('name', 'field')), [('Company', 'company')])
        # Left out, they stay; [] takes them off.
        self.build({'report_id': report.pk, 'name': 'Renamed'})
        self.assertEqual(report.reportoption_set.count(), 1)
        self.build({'report_id': report.pk, 'options': []})
        self.assertFalse(report.reportoption_set.exists())

    def test_options_must_be_something_the_report_belongs_to(self):
        errors = '\n'.join(self.errors(payments(options=[{'name': 'Amount', 'field': 'amount'}])))
        self.assertIn('is not something Payment belongs to', errors)
        errors = '\n'.join(
            self.errors(
                payments(options=[{'name': 'A', 'field': 'company'}, {'name': 'B', 'field': 'company'}]),
                {
                    'kind': 'kanban',
                    'name': 'Board',
                    'report_type': 'company',
                    'options': [{'name': 'X', 'field': 'user_profile'}],
                },
            )
        )
        self.assertIn('there is already an option on company', errors)
        self.assertIn('has no options', errors)
        self.assertIn('option_fields', ReportTypeCatalogue('payment').search(''))
        self.assertIn('options', plan.plan_schema()['properties']['reports']['items']['properties'])

    def test_a_multi_value_grid_is_built_drawn_and_read_back(self):
        made = self.build(a_grid(), dashboard_name='Grid')
        report = made['reports'][0]
        typed = MultiValueReport.objects.get(pk=report.pk)
        self.assertEqual((typed.rows, typed.columns), (4, 2))
        self.assertEqual(self.draw(made['reports']), [])
        response = self.client_for().get(get_host().report_url(report))
        content = response.content.decode()
        self.assertIn('Payments', content)
        self.assertIn('66.7', content)  # two of the three payments were received
        self.assertNotIn('arb-cell-error', content)
        read = existing.read(self.user, report.pk)
        self.assertEqual(read['kind'], 'multi')
        self.assertEqual(read['cells'][0][1], {'text': 'Taken', 'bold': True, 'align': 'right'})
        self.assertEqual(read['cells'][1][1]['field'], 'currency_amount')
        self.assertEqual(read['cells'][3][1]['report_type'], 'company')
        self.assertEqual(read['cells'][2][1]['value'], 'percent_of_count')

    def test_a_cell_that_cannot_be_worked_out_is_a_problem(self):
        made = self.build(a_grid())
        cell = MultiValueReport.objects.get(pk=made['reports'][0].pk).multivaluereportcell_set.get(row=2, column=2)
        cell.field = 'no_such_field'
        cell.save()
        problems = self.draw(made['reports'])
        self.assertEqual(len(problems), 1)
        self.assertIn('Takings: cell B2', problems[0])

    def test_a_grid_is_checked(self):
        errors = '\n'.join(
            self.errors(
                {
                    'kind': 'multi',
                    'name': 'Bad',
                    'cells': [
                        [{'value': 'count'}, {'value': 'sum', 'report_type': 'payment'}],
                        [{'value': 'percent_of_count', 'report_type': 'payment'}, {'text': '<b>x</b>'}],
                        [{'value': 'median', 'report_type': 'payment'}, {'text': 'x', 'filters': [received()]}],
                    ],
                    'filters': [received()],
                    'options': [{'name': 'Company', 'field': 'company'}],
                }
            )
        )
        for expected in (
            'cell A1: a value needs a report_type',
            'cell B1: a sum needs field',
            'cell A2: percent_of_count needs part_filters',
            'cell B2: text cannot have "<"',
            'cell A3: value must be one of',
            'cell B3: filters is for a cell with a value',
            'a multi value report has no filters',
            'a multi value report has no options',
        ):
            self.assertIn(expected, errors)

    def test_rebuilding_a_grid_names_what_a_plan_cannot_give(self):
        typed = MultiValueReport.objects.get(pk=self.build(a_grid())['reports'][0].pk)
        typed.multivaluereportcell_set.filter(row=1, column=1).update(show_breakdown=True)
        self.assertIn('cell A1 lists its rows when clicked, with no columns chosen', kinds.get('multi').losses(typed))

    @override_settings(
        ADVANCED_REPORT_BUILDER_AI_CUSTOM_VIEWS={
            'custom_with_query': {'description': 'Companies, our way.', 'report_type': 'company'},
            'custom1': {'description': 'A placeholder.'},
        }
    )
    def test_a_custom_report_is_built_on_a_custom_view(self):
        made = self.build(
            {'kind': 'custom', 'name': 'Our companies', 'view': 'custom_with_query', 'filters': [begins('A')]},
            {'kind': 'custom', 'name': 'Placeholder', 'view': 'custom1'},
        )
        ours, placeholder = (CustomReport.objects.get(pk=report.pk) for report in made['reports'])
        self.assertEqual((ours.view_name, ours.report_type.slug), ('custom_with_query', 'company'))
        self.assertEqual(ours.reportquery_set.get().query['rules'][0]['value'], 'A')
        self.assertIsNone(placeholder.report_type)
        self.assertEqual(self.draw(made['reports']), [])
        self.assertEqual(existing.read(self.user, ours.pk)['view'], 'custom_with_query')
        errors = '\n'.join(
            self.errors(
                {'kind': 'custom', 'name': 'X', 'view': 'nope'},
                {'kind': 'custom', 'name': 'Y', 'view': 'custom1', 'filters': [begins('A')]},
            )
        )
        self.assertIn('view must be one of the custom views (custom_with_query, custom1)', errors)
        # In an order, as the editor's Query Order: on every version.
        order = [{'column': 'active', 'descending': True}, {'column': 'name', 'descending': False}]
        ordered = self.build(
            {'kind': 'custom', 'name': 'In order', 'view': 'custom_with_query', 'sort': order,
             'versions': [{'name': 'All', 'filters': []}, {'name': 'A', 'filters': [begins('A')]}]},
        )['reports'][0]  # fmt: skip
        self.assertEqual(existing.read(self.user, ordered.pk)['sort'], order)
        self.assertEqual(kinds.get('custom').losses(ordered), [])
        ordered.reportquery_set.last().reportqueryorder_set.first().delete()
        self.assertEqual(kinds.get('custom').losses(ordered), ['its versions are each in an order of their own'])
        view = CustomWithQuery()
        view.report, view.request, view.slug, view.dashboard_report = ordered, None, {}, None
        self.assertEqual(
            [company.name for company in view.get_query_results()], ['Acme', 'Birch Ltd', 'Cedar & Co', 'Apex']
        )
        text = self.errors(
            {'kind': 'custom', 'name': 'Z', 'view': 'custom_with_query', 'sort': [{'column': 'nope'}]},
            {'kind': 'custom', 'name': 'Z', 'view': 'custom1', 'sort': order},
        )
        self.assertIn('sort "nope" is not a column it can be ordered by', text[0])
        self.assertIn('draws no report type, so it takes no sort', text[1])
        self.assertIn('the custom1 view draws no report type, so it takes no filters', errors)

    def client_for(self):
        self.client.force_login(self.user)
        return self.client


class GridTopTests(AssistantTestBase):
    """On a grid dashboard, top alone cannot lift reports above those with boxes of their own: putting them at the top
    gives them boxes in a band along the top and moves the rest down. And a tile report's tiles share a box."""

    def grid_board(self):
        made = self.build(
            table(),
            {'kind': 'tiles', 'name': 'Counts', 'report_type': 'company', 'items': [{'label': 'A'}, {'label': 'B'}]},
            dashboard_name='Board',
            dashboard={'layout': 'grid'},
        )
        board, (companies, counts) = made['dashboard'], made['reports']
        # As a person leaves one: the table given a box at the top, the tiles none -- so drawn below it.
        DashboardReport.objects.filter(report=companies).update(grid_x=0, grid_y=0, grid_w=12, grid_h=6)
        DashboardReport.objects.filter(report=counts).update(top=False)
        return board, companies, counts

    def boxes(self, report):
        return [
            (slot.grid_x, slot.grid_y, slot.grid_w, slot.grid_h)
            for slot in DashboardReport.objects.filter(report=report).order_by('order', 'pk')
        ]

    def test_top_on_a_grid_puts_them_in_a_band_and_moves_the_rest_down(self):
        board, companies, counts = self.grid_board()
        made = self.build(dashboard_id=board.pk, arrange=[{'report_id': counts.pk, 'top': True}])
        self.assertEqual(self.boxes(counts), [(0, 0, 6, None), (6, 0, 6, None)])
        self.assertEqual(self.boxes(companies), [(0, 2, 12, 6)])
        response = self.client_logged_in().get(f'/dashboards/{board.slug}/')
        content = response.content.decode()
        # The tiles come before the table on the page, at the top of the grid.
        self.assertLess(content.index('gs-y="0"'), content.index('gs-y="2"'))
        builder.undo([], made['snapshots'], dashboard_id=board.pk, layout_changes=made['layout_changes'])
        self.assertEqual(self.boxes(counts), [(None, None, None, None)] * 2)
        self.assertEqual(self.boxes(companies), [(0, 0, 12, 6)])

    def test_a_new_report_at_the_top_of_a_grid_gets_a_box_there(self):
        board, companies, _ = self.grid_board()
        made = self.build(
            {'kind': 'tiles', 'name': 'More', 'report_type': 'company', 'items': [{'label': 'C'}], 'top': True},
            dashboard_id=board.pk,
        )
        self.assertEqual(self.boxes(made['reports'][0]), [(0, 0, 12, None)])
        self.assertEqual(self.boxes(companies), [(0, 2, 12, 6)])

    def test_a_width_given_with_top_is_kept(self):
        board, companies, counts = self.grid_board()
        self.build(
            dashboard_id=board.pk,
            arrange=[{'report_id': companies.pk, 'top': True, 'width': 'half'}, {'report_id': counts.pk, 'top': True}],
        )
        boxes = self.boxes(companies) + self.boxes(counts)
        # The tiles share a row as they would alone, one of them beside the table or above it.
        self.assertEqual([box[2] for box in boxes], [6, 6, 6])
        self.assertEqual(len({box[:2] for box in boxes}), 3)
        # And with no boxes yet, where the page places them.
        DashboardReport.objects.filter(dashboard=board).update(grid_x=None, grid_y=None, grid_w=None, grid_h=None)
        content = self.client_logged_in().get(f'/dashboards/{board.slug}/').content.decode()
        self.assertEqual(re.findall(r'gs-w="(\d+)"', content), ['6', '6', '6'])
        DashboardReport.objects.filter(report=companies).update(display_option=0)
        DashboardReport.objects.filter(report=counts).update(top=False)
        content = self.client_logged_in().get(f'/dashboards/{board.slug}/').content.decode()
        self.assertEqual(re.findall(r'gs-w="(\d+)"', content)[0], '12')

    def test_a_box_given_with_top_is_kept(self):
        board, companies, counts = self.grid_board()
        self.build(
            dashboard_id=board.pk,
            arrange=[{'report_id': counts.pk, 'top': True, 'card': {'grid': {'x': 0, 'y': 6, 'w': 12, 'h': 2}}}],
        )
        self.assertEqual(self.boxes(counts), [(0, 6, 6, 2), (6, 6, 6, 2)])
        self.assertEqual(self.boxes(companies), [(0, 0, 12, 6)])

    def test_top_on_a_dashboard_in_rows_changes_no_boxes(self):
        made = self.build(
            table(),
            {'kind': 'tiles', 'name': 'Counts', 'report_type': 'company', 'items': [{'label': 'A'}], 'top': True},
            dashboard_name='Rows',
        )
        self.assertEqual(self.boxes(made['reports'][1]), [(None, None, None, None)])

    def test_a_tile_reports_tiles_share_its_box(self):
        board, _, counts = self.grid_board()
        self.build(
            dashboard_id=board.pk,
            arrange=[{'report_id': counts.pk, 'card': {'grid': {'x': 0, 'y': 6, 'w': 9, 'h': 2}}}],
        )
        self.assertEqual(self.boxes(counts), [(0, 6, 4, 2), (4, 6, 5, 2)])
        self.assertEqual(
            dashboards.share_box({'grid_x': 0, 'grid_y': 0, 'grid_w': 4, 'grid_h': 4}, 3),
            [
                {'grid_x': 0, 'grid_y': 0, 'grid_w': 2, 'grid_h': 2},
                {'grid_x': 2, 'grid_y': 0, 'grid_w': 2, 'grid_h': 2},
                {'grid_x': 0, 'grid_y': 2, 'grid_w': 4, 'grid_h': 2},
            ],
        )

    def client_logged_in(self):
        self.client.force_login(self.user)
        return self.client


class TileFillTests(AssistantTestBase):
    """A tile's fill and colours on a dashboard, as its card gives them: what the tile editor's Fill, Colour and Text
    colour set there."""

    def test_a_tile_is_made_solid_red_and_read_back(self):
        made = self.build(
            {'kind': 'tiles', 'name': 'Counts', 'report_type': 'company', 'items': [{'label': 'A'}]},
            dashboard_name='Board',
            dashboard={'theme': 'modern'},
        )
        counts = made['reports'][0]
        changed = self.build(
            dashboard_id=made['dashboard'].pk,
            arrange=[
                {'report_id': counts.pk, 'card': {'fill': 'solid', 'colour': '#c0392b', 'text_colour': '#ffffff'}}
            ],
        )
        slot = DashboardReport.objects.get(report=counts)
        self.assertEqual(slot.options, {'tile_fill': 2, 'tile_colour': 'C0392B', 'tile_text_colour': 'FFFFFF'})
        self.assertEqual(
            existing.find(self.user, 'board')['dashboards'][0]['reports'][0]['card'],
            {'fill': 'solid', 'colour': '#C0392B', 'text_colour': '#FFFFFF'},
        )
        self.assertEqual(self.draw([counts]), [])
        page = self.client_logged_in().get(f'/dashboards/{made["dashboard"].slug}/').content.decode()
        self.assertIn('arb-tile-solid', page)
        self.assertIn('--arb-tile-colour: #C0392B', page)
        # Back to the theme's fill and the report's own colour; Undo of the first change puts it as it was.
        self.build(
            dashboard_id=made['dashboard'].pk,
            arrange=[{'report_id': counts.pk, 'card': {'fill': 'theme', 'colour': ''}}],
        )
        self.assertEqual(DashboardReport.objects.get(report=counts).options, {'tile_text_colour': 'FFFFFF'})
        builder.undo(
            [], changed['snapshots'], dashboard_id=made['dashboard'].pk, layout_changes=changed['layout_changes']
        )

    def test_fill_and_colours_are_for_tiles(self):
        made = self.build(table(), dashboard_name='Board')
        errors = '\n'.join(
            self.errors(
                dashboard_id=made['dashboard'].pk,
                arrange=[{'report_id': made['reports'][0].pk, 'card': {'fill': 'solid', 'colour': '#ff0000'}}],
            )
        )
        self.assertIn("fill is for a tile's card", errors)
        self.assertIn("colour is for a tile's card", errors)
        errors = '\n'.join(
            self.errors(
                {
                    'kind': 'tiles',
                    'name': 'T',
                    'report_type': 'company',
                    'items': [{'label': 'A'}],
                    'card': {'fill': 'striped', 'colour': 'red'},
                },
                dashboard_name='New',
            )
        )
        self.assertIn('fill must be one of theme, pale, solid', errors)
        self.assertIn('colour must be a colour as #RRGGBB', errors)

    def client_logged_in(self):
        self.client.force_login(self.user)
        return self.client


class SharedTests(AssistantTestBase):
    """Reports made for a dashboard are only on it, not in the list of reports, unless a plan says they're shared;
    and a plan can change whether one is."""

    def test_reports_made_for_a_dashboard_are_private_to_it(self):
        made = self.build(table(), table('Shared one', shared=True), dashboard_name='Board')
        self.assertEqual([report.shared for report in made['reports']], [False, True])
        self.assertTrue(self.build(table('On its own'))['reports'][0].shared)
        self.assertIs(existing.read(self.user, made['reports'][0].pk)['shared'], False)

    def test_shared_is_changed_and_undone(self):
        report = self.build(table(shared=True), dashboard_name='Board')['reports'][0]
        changed = self.build({'report_id': report.pk, 'shared': False})
        self.assertFalse(Report.objects.get(pk=report.pk).shared)
        builder.undo([], changed['snapshots'], layout_changes=changed['layout_changes'])
        self.assertTrue(Report.objects.get(pk=report.pk).shared)

    def test_tiles_can_be_unshared_and_given_options(self):
        tiles = self.build(
            {'kind': 'tiles', 'name': 'Counts', 'report_type': 'payment', 'items': [{'label': 'All'}], 'shared': True},
            dashboard_name='Board',
        )['reports'][0]
        self.build({'report_id': tiles.pk, 'shared': False, 'options': [{'name': 'Company', 'field': 'company'}]})
        self.assertFalse(Report.objects.get(pk=tiles.pk).shared)
        self.assertEqual(list(tiles.reportoption_set.values_list('field', flat=True)), ['company'])

    def test_a_report_on_no_dashboard_cannot_be_unshared(self):
        alone = self.build(table('On its own'))['reports'][0]
        errors = '\n'.join(self.errors({'report_id': alone.pk, 'shared': False}, table('New', shared=False)))
        self.assertIn('it is on no dashboard, so with shared false nothing would show it', errors)
        self.assertIn('a report not shared is only on its dashboards', errors)


class CurrencyTotalTests(AssistantTestBase):
    """An amount of money is added up at the foot of a table, and of a tile's breakdown, unless the plan says not to;
    and a breakdown's columns take a table's options for what it lists."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        acme = Company.objects.get(name='Acme')
        for amount in (100, 250):
            Payment.objects.create(company=acme, date=datetime.date(2026, 3, 1), amount=amount, quantity=1)

    @staticmethod
    def attrs(columns, field):
        return next(split_attr(column) for column in columns if column['field'] == field)

    def test_a_new_tables_currency_columns_are_totalled(self):
        made = self.build(
            payments(columns=['currency_amount', {'column': 'quantity'}]),
            payments(name='No total', columns=[{'column': 'currency_amount', 'total': False}]),
        )
        first, second = (TableReport.objects.get(pk=report.pk) for report in made['reports'])
        self.assertEqual(
            self.attrs(first.table_fields, 'currency_amount'), {'show_totals': '1', 'currency_prefix_type': '0'}
        )
        self.assertEqual(self.attrs(first.table_fields, 'quantity'), {})
        self.assertEqual(self.attrs(second.table_fields, 'currency_amount'), {})
        self.assertEqual(self.draw(made['reports']), [])

    def test_a_column_already_there_keeps_what_it_has(self):
        report = self.build(payments(columns=[{'column': 'currency_amount', 'total': False}]))['reports'][0]
        self.build({'report_id': report.pk, 'columns': ['date', 'currency_amount']})
        table = TableReport.objects.get(pk=report.pk)
        self.assertEqual(self.attrs(table.table_fields, 'currency_amount'), {})
        # A total is taken off a table's column with total false, its other options kept.
        report = self.build(payments(columns=[{'column': 'currency_amount', 'align': 'left'}]))['reports'][0]
        self.build({'report_id': report.pk, 'columns': [{'column': 'currency_amount', 'total': False}]})
        table = TableReport.objects.get(pk=report.pk)
        self.assertEqual(
            self.attrs(table.table_fields, 'currency_amount'), {'alignment': '0', 'currency_prefix_type': '0'}
        )

    def test_a_breakdown_totals_money_and_takes_column_options(self):
        tiles = {
            'kind': 'tiles',
            'name': 'Takings',
            'report_type': 'payment',
            'items': [{'label': 'All'}],
            'columns': ['date', {'column': 'currency_amount', 'align': 'right'}],
        }
        report = self.build(tiles)['reports'][0]
        typed = SingleValueReport.objects.get(pk=report.pk)
        self.assertEqual(
            self.attrs(typed.breakdown_fields, 'currency_amount'),
            {'alignment': '2', 'show_totals': '1', 'currency_prefix_type': '0'},
        )
        read = existing.read(self.user, report.pk)['columns']
        self.assertEqual(
            read[1],
            {
                'column': 'currency_amount',
                'title': read[1]['title'],
                'align': 'right',
                'total': True,
                'prefix': 'auto',
            },
        )
        # The breakdown draws, Totals line and all.
        self.assertEqual(self.draw([report]), [])
        # Turned off on a change; adding up rows is refused.
        self.build({'report_id': report.pk, 'columns': ['date', {'column': 'currency_amount', 'total': False}]})
        typed.refresh_from_db()
        self.assertNotIn('show_totals', self.attrs(typed.breakdown_fields, 'currency_amount'))
        errors = '\n'.join(self.errors({**tiles, 'columns': [{'column': 'currency_amount', 'sum_by': 'sum'}]}))
        self.assertIn('a breakdown lists the rows, so it takes no sum_by', errors)

    def test_a_bar_charts_click_through_totals_money(self):
        bar = {
            'kind': 'bar',
            'name': 'Takings by month',
            'report_type': 'payment',
            'date_field': 'date',
            'period': 'month',
            'items': [{'label': 'All'}],
            'columns': ['date', 'company__name', {'column': 'currency_amount', 'align': 'right'}],
        }
        report = self.build(bar)['reports'][0]
        typed = BarChartReport.objects.get(pk=report.pk)
        self.assertEqual(
            self.attrs(typed.breakdown_fields, 'currency_amount'),
            {'alignment': '2', 'show_totals': '1', 'currency_prefix_type': '0'},
        )
        self.assertEqual(self.attrs(typed.breakdown_fields, 'date'), {})
        read = existing.read(self.user, report.pk)['columns']
        self.assertTrue(read[2]['total'])
        self.assertEqual(self.draw([report]), [])
        # A column already there keeps what it has; total false takes it off.
        self.build({'report_id': report.pk, 'columns': ['currency_amount', 'date']})
        typed.refresh_from_db()
        self.assertEqual(
            self.attrs(typed.breakdown_fields, 'currency_amount'),
            {'alignment': '2', 'show_totals': '1', 'currency_prefix_type': '0'},
        )
        self.build({'report_id': report.pk, 'columns': [{'column': 'currency_amount', 'total': False}]})
        typed.refresh_from_db()
        self.assertEqual(
            self.attrs(typed.breakdown_fields, 'currency_amount'), {'alignment': '2', 'currency_prefix_type': '0'}
        )


class NewDashboardLayoutTests(AssistantTestBase):
    """A dashboard the assistant makes is a grid, whose cards can be moved and resized, unless the plan says rows."""

    def test_a_new_dashboard_is_a_grid_unless_given_rows(self):
        grid = self.build(table(), dashboard_name='Grid by default')['dashboard']
        self.assertEqual(grid.layout, DashboardLayout.GRID)
        rows = self.build(table(), dashboard_name='Rows', dashboard={'layout': 'rows'})['dashboard']
        self.assertEqual(rows.layout, DashboardLayout.ROWS)
        # A card can be given its box on the new one without saying grid.
        made = self.build({**table(), 'card': {'grid': {'x': 0, 'y': 0, 'w': 6, 'h': 4}}}, dashboard_name='Boxed')
        slot = DashboardReport.objects.get(dashboard=made['dashboard'])
        self.assertEqual((slot.grid_x, slot.grid_y, slot.grid_w, slot.grid_h), (0, 0, 6, 4))
        self.assertEqual(self.draw(made['reports']), [])


class ColumnMergeTests(AssistantTestBase):
    """Options given to a column are merged with what it has, not put in its place; a currency column says which
    prefix it shows; and a breakdown's columns are added, moved and taken out as a table's are."""

    @staticmethod
    def attrs(columns, field):
        return next(split_attr(column) for column in columns if column['field'] == field)

    def test_options_given_keep_what_the_editor_set(self):
        report = self.build(
            payments(
                columns=[
                    'company__name',
                    {'column': 'date', 'group_by': 'month'},
                    {'column': 'quantity', 'sum_by': 'sum'},
                ]
            )
        )
        report = report['reports'][0]
        table = TableReport.objects.get(pk=report.pk)
        # As the editor leaves a date: a format and a width the assistant has no option for.
        for column in table.table_fields:
            if column['field'] == 'date':
                column['data_attr'] = 'annotations_value-3-date_format-1-max_width-120'
        table.save()
        year = {'column': 'date', 'title': 'Year', 'group_by': 'year'}
        self.assertIn(
            'would replace its group_by. To change', self.errors({'report_id': report.pk, 'add_columns': [year]})[0]
        )
        self.build({'report_id': report.pk, 'add_columns': [{**year, 'change': True}]})
        self.build({'report_id': report.pk, 'add_columns': [{'column': 'quantity', 'title': 'Q', 'total': True}]})
        table.refresh_from_db()
        self.assertEqual(
            self.attrs(table.table_fields, 'date'),
            {'annotations_value': '1', 'date_format': '1', 'max_width': '120'},
        )
        self.assertEqual(self.attrs(table.table_fields, 'quantity'), {'annotations_type': '1', 'show_totals': '1'})

    def test_a_currency_column_says_its_prefix(self):
        report = self.build(payments(columns=['company__name', 'currency_amount']))['reports'][0]
        table = TableReport.objects.get(pk=report.pk)
        self.assertEqual(
            self.attrs(table.table_fields, 'currency_amount'), {'show_totals': '1', 'currency_prefix_type': '0'}
        )
        # A custom one, then none, then the site's own sign again: the custom text goes with it.
        self.build(
            {'report_id': report.pk, 'add_columns': [{'column': 'currency_amount', 'title': 'A', 'prefix': '$'}]}
        )
        table.refresh_from_db()
        self.assertEqual(self.attrs(table.table_fields, 'currency_amount')['currency_prefix'], 'JA==')
        self.build(
            {'report_id': report.pk, 'add_columns': [{'column': 'currency_amount', 'title': 'A', 'prefix': 'auto'}]}
        )
        table.refresh_from_db()
        self.assertEqual(
            self.attrs(table.table_fields, 'currency_amount'), {'show_totals': '1', 'currency_prefix_type': '0'}
        )
        read = existing.read(self.user, report.pk)['columns']
        self.assertEqual(next(c for c in read if c['column'] == 'currency_amount')['prefix'], 'auto')
        # One left with a total and no prefix type (drawn with no sign) gets the site's sign once it is touched.
        next(c for c in table.table_fields if c['field'] == 'currency_amount')['data_attr'] = 'show_totals-1'
        table.save()
        # Moved, given nothing else: as much a touch as an option.
        self.build(
            {'report_id': report.pk, 'add_columns': [{'column': 'currency_amount', 'title': 'A', 'first': True}]}
        )
        table.refresh_from_db()
        self.assertEqual(table.table_fields[0]['field'], 'currency_amount')
        self.assertEqual(self.attrs(table.table_fields, 'currency_amount')['currency_prefix_type'], '0')
        # Decimal places are for numbers: money is always shown to 2.
        errors = '\n'.join(self.errors(payments(columns=[{'column': 'currency_amount', 'decimal_places': 0}])))
        self.assertIn('decimal_places need a maths or number column; this one is currency', errors)

    def test_a_table_column_is_moved(self):
        report = self.build(payments(columns=['company__name', 'date', 'quantity']))['reports'][0]
        self.build({'report_id': report.pk, 'add_columns': [{'column': 'quantity', 'title': 'Q', 'first': True}]})
        self.build(
            {
                'report_id': report.pk,
                'add_columns': [{'column': 'company__name', 'title': 'Who', 'after_column': 'date'}],
            }
        )
        table = TableReport.objects.get(pk=report.pk)
        self.assertEqual(
            [(c['field'], c['title']) for c in table.table_fields if 'collink' not in c['field']],
            [('quantity', 'Q'), ('date', 'Date'), ('company__name', 'Who')],
        )

    def test_a_breakdown_takes_add_move_and_remove(self):
        tiles = {
            'kind': 'tiles',
            'name': 'Takings',
            'report_type': 'payment',
            'items': [{'label': 'All'}],
            'columns': ['date', 'company__name'],
        }
        report = self.build(tiles)['reports'][0]
        typed = SingleValueReport.objects.get(pk=report.pk)
        self.build(
            {'report_id': report.pk, 'add_columns': [{'column': 'currency_amount', 'title': 'Paid', 'first': True}]}
        )
        typed.refresh_from_db()
        self.assertEqual([c['field'] for c in typed.breakdown_fields], ['currency_amount', 'date', 'company__name'])
        self.assertEqual(
            self.attrs(typed.breakdown_fields, 'currency_amount'), {'show_totals': '1', 'currency_prefix_type': '0'}
        )
        moved = {'column': 'date', 'title': 'Date', 'after_column': 'company__name'}
        self.build({'report_id': report.pk, 'add_columns': [moved], 'remove_columns': ['currency_amount']})
        typed.refresh_from_db()
        self.assertEqual([c['field'] for c in typed.breakdown_fields], ['company__name', 'date'])
        # All of them out: nothing to click through to.
        self.build({'report_id': report.pk, 'remove_columns': ['company__name', 'date']})
        typed.refresh_from_db()
        self.assertEqual((typed.breakdown_fields, typed.show_breakdown), (None, False))
        # A bar chart's the same way.
        bar = {'kind': 'bar', 'name': 'By month', 'report_type': 'payment', 'date_field': 'date', 'period': 'month',
               'items': [{'label': 'All'}], 'columns': ['date']}  # fmt: skip
        chart = self.build(bar)['reports'][0]
        self.build({'report_id': chart.pk, 'add_columns': [{'column': 'company__name', 'title': 'Who', 'first': True}]})
        typed = BarChartReport.objects.get(pk=chart.pk)
        self.assertEqual([c['field'] for c in typed.breakdown_fields], ['company__name', 'date'])
        self.assertEqual(self.draw([report, chart]), [])


class ColumnSettingsTests(AssistantTestBase):
    """Every column setting the table editor has for the kinds of column the assistant can use: a heading, a width, a
    date format, a link's text, a list's delimiter and how it combines several records -- set, read back, taken off,
    on a table and a breakdown alike."""

    @staticmethod
    def attrs(columns, field):
        return next(split_attr(column) for column in columns if column['field'] == field)

    def column(self, report_id, field):
        return next(c for c in existing.read(self.user, report_id)['columns'] if c['column'] == field)

    def test_each_setting_is_set_and_read_back(self):
        columns = [
            {'column': 'collink_1', 'title': 'Open', 'link_text': 'fas fa-eye', 'icon': True, 'link_css': 'btn btn-sm'},
            {'column': 'name', 'title': 'Name', 'max_width': 150, 'heading': False},
            {'column': 'contract_notes', 'title': 'Notes', 'delimiter': 'pipe'},
            {'column': 'contract_valid', 'title': 'Valid', 'combine': 'all'},
            {'column': 'contract_created', 'title': 'Contracts', 'combine': 'latest', 'date_format': 'dd/mm/yyyy'},
            {'column': 'date_created', 'title': 'Created', 'date_format': 'mm yyyy'},
        ]
        report = self.build(table(columns=columns))['reports'][0]
        stored = TableReport.objects.get(pk=report.pk).table_fields
        self.assertEqual(self.attrs(stored, 'name'), {'max_width': '150', 'display_heading': '0'})
        self.assertEqual(self.attrs(stored, 'contract_notes'), {'delimiter_type': '3'})
        self.assertEqual(self.attrs(stored, 'contract_valid'), {'annotations_type': '2'})
        self.assertEqual(self.attrs(stored, 'contract_created'), {'annotations_type': '3', 'date_format': '2'})
        self.assertEqual(
            {k: v for k, v in self.column(report.pk, 'collink_1').items() if k != 'title'},
            {'column': 'collink_1', 'link_text': 'fas fa-eye', 'link_css': 'btn btn-sm', 'icon': True},
        )
        self.assertEqual(self.column(report.pk, 'name')['max_width'], 150)
        self.assertIs(self.column(report.pk, 'name')['heading'], False)
        self.assertEqual(self.column(report.pk, 'date_created')['date_format'], 'mm yyyy')
        self.assertEqual(self.column(report.pk, 'contract_notes')['delimiter'], 'pipe')
        # Combining several records' values doesn't make the table add up its rows.
        self.assertNotIn('annotation_label', self.attrs(stored, 'name'))
        self.assertEqual(self.draw([report]), [])
        # Taken off again: the heading shown, no width limit, the automatic date format, the plain link.
        self.build({'report_id': report.pk, 'add_columns': [
            {'column': 'name', 'title': 'Name', 'heading': True, 'max_width': 0},
            {'column': 'date_created', 'title': 'Created', 'date_format': 'auto'},
            {'column': 'collink_1', 'title': 'Open', 'link_text': '', 'icon': False, 'link_css': ''},
        ]})  # fmt: skip
        stored = TableReport.objects.get(pk=report.pk).table_fields
        for field in ('name', 'date_created', 'collink_1'):
            self.assertEqual(self.attrs(stored, field), {}, field)

    def test_mistakes_are_explained(self):
        text = '\n'.join(
            self.errors(
                table(
                    columns=[
                        {'column': 'name', 'title': 'N', 'date_format': 'dd/mm/yy', 'delimiter': 'comma'},
                        {'column': 'date_created', 'title': 'D', 'date_format': 'yyyy/dd'},
                        {'column': 'collink_1', 'title': 'L', 'link_text': '<b>x</b>'},
                        {'column': 'contract_valid', 'title': 'V', 'combine': 'earliest'},
                        {'column': 'company_number', 'title': 'C', 'max_width': 5000},
                    ]
                )
            )
        )
        for expected in (
            'column "name": date_format, delimiter need a',
            'column "date_created": date_format must be one of auto',
            'link_text is plain text',
            'combine must be one of any, all, list for this column',
            'max_width must be a whole number of pixels',
        ):
            self.assertIn(expected, text)

    def rows(self, report):
        self.client.force_login(self.user)
        response = self.client.post(
            get_host().report_url(report),
            urlencode({'datatable_data': 'true', 'table_id': f'table_{report.pk}'}),
            content_type='application/x-www-form-urlencoded',
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        rows = {}
        for row in json.loads(response.content)['data']:
            # By its first text; a row's link goes before that, and shows it too.
            key = next(cell for cell in row if isinstance(cell, str))
            rows[key] = row[len(row) - row[::-1].index(key) :]
        return rows

    def contracts(self):
        for notes, amount in (('Support', 5000), ('Support', 7000), ('Training', 20000)):
            Contract.objects.create(company=Company.objects.get(name='Acme'), notes=notes, amount=amount, valid=True,
                                    temperature=1, start_date='2026-01-05', end_date='2026-02-05')  # fmt: skip

    def test_a_column_with_a_sum_of_its_own(self):
        """A company's contracts added up, its people counted: a total and a filter as the editor gives them."""
        self.contracts()
        found = ReportTypeCatalogue('company').search('')
        self.assertLessEqual({'people', 'total_contract_amount'}, set(found['worked_out_columns']))
        only_acme = [{'filter_id': 'name', 'operator': 'equal', 'value': 'Acme'}]
        report = self.build(table(columns=[
            {'column': 'name', 'title': 'Name'},
            {'column': 'people', 'title': 'People', 'total': True},
            {'column': 'total_contract_amount', 'title': 'Contracts', 'filters': only_acme},
        ]))['reports'][0]  # fmt: skip
        stored = TableReport.objects.get(pk=report.pk).table_fields
        self.assertEqual(self.attrs(stored, 'people'), {'show_totals': '1'})
        self.assertEqual(self.attrs(stored, 'total_contract_amount')['append_annotation_query'], '1')
        self.assertIs(self.column(report.pk, 'people')['total'], True)
        rows = self.rows(report)
        self.assertEqual((rows['Acme'][1], rows['Apex'][1]), ('£320.00', '£0.00'))
        # Taken off again, and beside a column that adds rows up it is neither grouped by nor summed anew.
        self.build({'report_id': report.pk, 'remove_columns': ['collink_1'], 'add_columns': [
            {'column': 'total_contract_amount', 'title': 'Contracts', 'filters': []},
            {'column': 'importance', 'title': 'Importance', 'sum_by': 'sum'},
        ]})  # fmt: skip
        stored = TableReport.objects.get(pk=report.pk).table_fields
        self.assertNotIn('filter', self.attrs(stored, 'total_contract_amount'))
        self.assertNotIn('annotation_label', self.attrs(stored, 'people'))
        self.assertEqual(self.rows(report)['Acme'][1], '£320.00')
        self.assertIn('it takes no sum_by', '\n'.join(self.errors(table(columns=[
            {'column': 'name', 'title': 'N'}, {'column': 'payments', 'title': 'P', 'sum_by': 'average'},
        ]))))  # fmt: skip

    def test_rows_a_filter_leaves_out_are_not_noughts(self):
        """In an average or a minimum, a row left out is not there, rather than there as 0; and a filter turned on
        with nothing in it leaves none out."""
        self.contracts()
        Company.objects.update(active=True)
        Contract.objects.create(company=Company.objects.get(name='Apex'), notes='Support', amount=4000, valid=True,
                                temperature=1, start_date='2026-01-05', end_date='2026-02-05')  # fmt: skip
        only_acme = {'condition': 'AND', 'valid': True, 'rules': [
            {'id': 'name', 'field': 'name', 'type': 'string', 'operator': 'equal', 'value': 'Acme'}]}  # fmt: skip
        acme = f'-has_filter-1-filter-{encode_attribute(json.dumps(only_acme))}'
        cases = ((Avg, acme, '106.67'), (Min, acme, '50.00'), (Sum, acme, '320.00'), (Avg, '', '90.00'))
        for aggregate, own_filter, expected in cases:
            report = TableReport.objects.create(
                name='Filtered', report_type=ReportType.objects.get(name='Company'),
                table_fields=[{'field': 'active', 'title': 'A', 'data_attr': 'annotation_label-1'},
                              {'field': 'total_contract_amount', 'title': 'C',
                               'data_attr': f'append_annotation_query-1{own_filter}'}],
            )  # fmt: skip
            annotations = {'total_contract_amount': aggregate('contract__amount')}
            declared = CurrencyPenceColumn(annotations=annotations)
            with mock.patch.object(Company.Datatable, 'total_contract_amount', declared):
                ((shown,),) = self.rows(report).values()
            self.assertEqual(shown.strip('£'), expected, (aggregate, own_filter))

    def test_a_lists_own_filter(self):
        self.contracts()
        found = ReportTypeCatalogue('company').search('contract notes')['many_filters']
        self.assertEqual(found['contract_notes'], {'filters_of_report_type': 'contract'})
        support = [{'filter_id': 'notes', 'operator': 'equal', 'value': 'Support'}]
        notes = {'column': 'contract_notes', 'title': 'Notes', 'filters': support}
        report = self.build(table(columns=[{'column': 'name', 'title': 'Name'}, notes]))['reports'][0]
        self.assertEqual(self.rows(report)['Acme'], ['Support'])
        self.assertEqual(self.column(report.pk, 'contract_notes')['stored_filter']['rules'][0]['value'], 'Support')
        self.build({'report_id': report.pk, 'add_columns': [{**notes, 'filters': []}]})
        self.assertEqual(self.rows(report)['Acme'], ['Support, Training'])
        # Its records' filters, not the company's; and a breakdown takes one too.
        wrong = {**notes, 'filters': [{'filter_id': 'company_number', 'operator': 'equal', 'value': 'x'}]}
        self.assertIn('is not a filter of Contract', '\n'.join(self.errors(table(columns=[wrong]))))
        tiles = {'kind': 'tiles', 'name': 'Counts', 'report_type': 'company', 'items': [{'label': 'All'}],
                 'columns': [{'column': 'name', 'title': 'Name'}, notes]}  # fmt: skip
        typed = SingleValueReport.objects.get(pk=self.build(tiles)['reports'][0].pk)
        self.assertEqual(self.attrs(typed.breakdown_fields, 'contract_notes')['has_filter'], '1')
        # Where the records have no report type to search, the filters themselves are listed.
        ReportType.objects.filter(slug='contract').update(hidden=True)
        listed = ReportTypeCatalogue('company').search('contract notes')['many_filters']['contract_notes']['filters']
        self.assertIn('notes', [definition['filter_id'] for definition in listed])

    def test_extra_totals_only_where_the_project_has_them(self):
        columns = [{'column': 'name', 'title': 'Name'},
                   {'column': 'payments', 'title': 'Paid', 'total': True, 'extra_total': True}]  # fmt: skip
        self.assertIn('needs one of the extra_total_columns', '\n'.join(self.errors(table(columns=columns))))

        class PaymentsColumn(CurrencyPenceColumn):
            extra_totals = True

        with mock.patch.object(
            Company.Datatable, 'payments', PaymentsColumn(annotations={'payments': Sum('payment__amount')})
        ):
            self.assertEqual(ReportTypeCatalogue('company').search('payments')['extra_total_columns'], ['payments'])
            report = self.build(table(columns=columns))['reports'][0]
            stored = TableReport.objects.get(pk=report.pk).table_fields
            self.assertEqual(self.attrs(stored, 'payments')['extra_totals'], '1')
            self.assertIs(self.column(report.pk, 'payments')['extra_total'], True)
            self.build({'report_id': report.pk, 'add_columns': [{**columns[1], 'extra_total': False}]})
        stored = TableReport.objects.get(pk=report.pk).table_fields
        self.assertNotIn('extra_totals', self.attrs(stored, 'payments'))

    def test_a_breakdown_takes_them_too(self):
        tiles = {
            'kind': 'tiles',
            'name': 'Counts',
            'report_type': 'company',
            'items': [{'label': 'All'}],
            'columns': [
                {'column': 'name', 'title': 'Name', 'max_width': 200},
                {'column': 'contract_notes', 'title': 'N', 'delimiter': 'semicolon'},
            ],
        }
        report = self.build(tiles)['reports'][0]
        typed = SingleValueReport.objects.get(pk=report.pk)
        self.assertEqual(self.attrs(typed.breakdown_fields, 'name'), {'max_width': '200'})
        self.assertEqual(self.attrs(typed.breakdown_fields, 'contract_notes'), {'delimiter_type': '2'})
        self.assertEqual(self.column(report.pk, 'name')['max_width'], 200)


class SeriesColourTests(AssistantTestBase):
    """A chart's series take their colours from the plan, and a change to its series keeps what each has -- its
    colour, what only the editor sets -- found by its label, or the label it was."""

    @staticmethod
    def attrs(series):
        return split_attr(series)

    def bar(self, **extra):
        return {
            'kind': 'bar',
            'name': 'Takings',
            'report_type': 'payment',
            'date_field': 'date',
            'period': 'month',
            'items': [
                {'label': 'Received', 'filters': [RECEIVED], 'colour': '#112233', 'negative_colour': '#aa0000'},
                {'label': 'All', 'filters': []},
            ],
            **extra,
        }

    def test_colours_are_set_and_read_back(self):
        report = self.build(self.bar())['reports'][0]
        fields = BarChartReport.objects.get(pk=report.pk).fields
        self.assertEqual(self.attrs(fields[0])['positive_bar_colour'], '112233')
        self.assertEqual(self.attrs(fields[0])['negative_bar_colour'], 'AA0000')
        self.assertEqual(self.attrs(fields[1])['positive_bar_colour'], PALETTE[1])
        items = existing.read(self.user, report.pk)['items']
        self.assertEqual((items[0]['colour'], items[0]['negative_colour']), ('#112233', '#AA0000'))
        pie = {
            'kind': 'pie',
            'name': 'Split',
            'report_type': 'payment',
            'items': [{'label': 'A', 'filters': [], 'colour': '#00ff00'}],
        }
        made = self.build(pie)['reports'][0]
        self.assertEqual(existing.read(self.user, made.pk)['items'][0]['colour'], '#00FF00')
        self.assertEqual(self.draw([report, made]), [])

    def test_a_change_keeps_what_each_series_has(self):
        report = self.build(self.bar())['reports'][0]
        typed = BarChartReport.objects.get(pk=report.pk)
        # As the editor leaves a series split into one per company.
        typed.fields[1]['data_attr'] += '-multiple_columns-1-multiple_column_field-company'
        typed.save()
        received_filter = self.attrs(typed.fields[0])['filter']
        self.build(
            {
                'report_id': report.pk,
                'items': [
                    {'label': 'Paid', 'was': 'Received', 'keep_filter': True, 'filters': []},
                    {'label': 'All', 'filters': [], 'colour': '#445566'},
                    {'label': 'New one', 'filters': [RECEIVED]},
                ],
            }
        )
        typed.refresh_from_db()
        paid, everything, new = (self.attrs(series) for series in typed.fields)
        self.assertEqual(typed.fields[0]['title'], 'Paid')
        self.assertEqual(
            (paid['positive_bar_colour'], paid['negative_bar_colour'], paid['filter']),
            ('112233', 'AA0000', received_filter),
        )
        self.assertEqual((everything['positive_bar_colour'], everything['multiple_columns']), ('445566', '1'))
        self.assertEqual(new['positive_bar_colour'], PALETTE[2])
        self.assertEqual(self.draw([report]), [])

    def test_mistakes_are_explained(self):
        text = '\n'.join(self.errors(self.bar(items=[{'label': 'A', 'filters': [], 'colour': 'red', 'was': 'B'}])))
        self.assertIn('colour must be a colour as #RRGGBB', text)
        self.assertIn('was and keep_filter are for changing a chart', text)
        report = self.build(self.bar())['reports'][0]
        text = '\n'.join(
            self.errors(
                {
                    'report_id': report.pk,
                    'items': [
                        {'label': 'X', 'was': 'Nothing', 'filters': []},
                        {'label': 'Received', 'keep_filter': True, 'filters': [RECEIVED]},
                    ],
                }
            )
        )
        self.assertIn('the chart has no series "Nothing" to rename', text)
        self.assertIn('give keep_filter or filters, not both', text)


class VersionAndTileChangeTests(AssistantTestBase):
    """A report's versions, and a tile report's tiles, renamed, re-filtered, taken out, added and reordered -- each
    on the filters its report's queries share -- and Undo putting all of it back, the slots that went with it too."""

    def names(self, report):
        return list(ReportQuery.objects.filter(report=report).order_by('order', 'pk').values_list('name', flat=True))

    def test_versions_are_renamed_refiltered_taken_out_and_reordered(self):
        report = self.build(
            payments(
                columns=['date', 'quantity'],
                filters=[{'filter_id': 'quantity', 'operator': 'greater', 'value': 0}],
                versions=[
                    {'name': 'Received', 'filters': [RECEIVED]},
                    {'name': 'Not received', 'filters': [{**RECEIVED, 'value': False}]},
                    {'name': 'Spare', 'filters': []},
                ],
            )
        )['reports'][0]
        made = self.build(
            {
                'report_id': report.pk,
                'version_changes': [
                    {'version': 'received', 'name': 'Paid'},
                    {'version': 'Not received', 'filters': []},
                    {'version': 'Spare', 'delete': True},
                ],
                'reorder': ['Not received', 'Paid'],
            }
        )
        self.assertEqual(self.names(report), ['Not received', 'Paid'])
        unpaid = ReportQuery.objects.get(report=report, name='Not received').query
        # Its own filter gone, the shared one kept.
        self.assertEqual([rule['id'] for rule in unpaid['rules']], ['quantity'])
        builder.undo([], made['snapshots'], layout_changes=made['layout_changes'])
        self.assertEqual(self.names(report), ['Received', 'Not received', 'Spare'])

    def test_version_mistakes_are_explained(self):
        report = self.build(payments(columns=['date']))['reports'][0]
        text = '\n'.join(
            self.errors(
                {
                    'report_id': report.pk,
                    'version_changes': [{'version': 'Nope'}, {'version': 'Standard', 'delete': True}],
                    'reorder': ['Who'],
                }
            )
        )
        self.assertIn('it has no version "Nope"', text)
        self.assertIn('this would take out every version', text)
        self.assertIn('reorder names Who', text)
        board = self.build(table(), dashboard_name='Board')['reports'][0]
        text = '\n'.join(self.errors({'report_id': board.pk, 'kind': 'table', 'reorder': ['x']}))
        self.assertIn('reorder names x', text)

    def test_tiles_are_renamed_refiltered_added_taken_out_and_reordered(self):
        made = self.build(
            tiles(items=[{'label': 'All'}, {'label': 'Received', 'filters': [RECEIVED]}, {'label': 'Spare'}]),
            dashboard_name='Board',
        )
        report, board = made['reports'][0], made['dashboard']
        slots = lambda: list(  # noqa: E731
            DashboardReport.objects.filter(dashboard=board).order_by('order').values_list('name_override', flat=True)
        )
        self.assertEqual(slots(), ['All', 'Received', 'Spare'])
        change = self.build(
            {
                'report_id': report.pk,
                'items': [
                    {'label': 'Paid', 'was': 'Received', 'filters': []},
                    {'label': 'Unpaid', 'new': True, 'filters': [{**RECEIVED, 'value': False}], 'colour': '#aa0000'},
                    {'label': 'Spare', 'delete': True},
                    {'label': 'All', 'filters': [RECEIVED]},
                ],
                'reorder': ['Unpaid', 'Paid', 'All'],
            }
        )
        self.assertEqual(self.names(report), ['Unpaid', 'Paid', 'All'])
        self.assertEqual(slots(), ['Unpaid', 'Paid', 'All'])
        unpaid = ReportQuery.objects.get(report=report, name='Unpaid')
        self.assertEqual((unpaid.colour, unpaid.query['rules'][-1]['id']), ('AA0000', 'received'))
        self.assertEqual(ReportQuery.objects.get(report=report, name='All').query['rules'][-1]['id'], 'received')
        self.assertEqual(self.draw([report]), [])
        # Undo: the tiles and their places as they were.
        builder.undo([], change['snapshots'], layout_changes=change['layout_changes'])
        self.assertEqual(self.names(report), ['All', 'Received', 'Spare'])
        self.assertEqual(slots(), ['All', 'Received', 'Spare'])

    def test_tile_mistakes_are_explained(self):
        report = self.build(tiles(items=[{'label': 'All'}]))['reports'][0]
        text = '\n'.join(
            self.errors(
                {
                    'report_id': report.pk,
                    'items': [{'label': 'Nope', 'colour': '#000000'}, {'label': 'All', 'delete': True}],
                }
            )
        )
        self.assertIn('To add one, give new: true', text)
        self.assertIn('this would take out every tile', text)


class ReportSettingsTests(AssistantTestBase):
    """What the report editors set beyond columns and filters: tags and notes on any report, and a table's record
    navigation, New Version button, clickable rows and collapsed pivots -- set, read back and put back by Undo."""

    def setUp(self):
        super().setUp()
        ReportTag.objects.create(name='Finance', slug='finance', order=1)
        ReportTag.objects.create(name='Sales', slug='sales', order=2)

    def test_a_tile_report_changes_its_tags_notes_and_switch(self):
        report = self.build(tiles())['reports'][0]
        self.build({'report_id': report.pk, 'tags': ['Sales'], 'notes': 'Weekly.', 'record_nav': False})
        read = existing.read(self.user, report.pk)
        self.assertEqual((read['tags'], read['notes'], read['record_nav']), (['Sales'], 'Weekly.', False))
        self.build({'report_id': report.pk, 'tags': []})
        self.assertEqual(existing.read(self.user, report.pk)['tags'], [])
        self.assertIn(
            'has no allow_new_version', '\n'.join(self.errors({'report_id': report.pk, 'allow_new_version': True}))
        )

    def test_a_new_table_takes_tags_notes_and_switches(self):
        report = self.build(
            table(
                tags=['finance', 'Sales'],
                notes='For the Monday meeting.',
                record_nav=False,
                allow_new_version=True,
                row_link='collink_1',
                pivots=['tags', 'importance_choice'],
                collapsed_pivots=['importance_choice'],
            )
        )['reports'][0]
        typed = TableReport.objects.get(pk=report.pk)
        self.assertEqual(sorted(typed.report_tags.values_list('name', flat=True)), ['Finance', 'Sales'])
        self.assertTrue(typed.notes.startswith('For the Monday meeting.\n\n[ai-report:'))
        self.assertEqual(
            (typed.record_nav, typed.allow_new_version, typed.has_clickable_rows, typed.link_field),
            (False, True, True, 'collink_1'),
        )
        described = existing.read(self.user, report.pk)
        self.assertEqual(described['notes'], 'For the Monday meeting.')
        self.assertEqual(described['collapsed_pivots'], ['importance_choice'])
        self.assertEqual((described['row_link'], described['tags']), ('collink_1', ['Finance', 'Sales']))
        self.assertEqual(self.draw([report]), [])

    def test_a_change_sets_them_and_undo_puts_them_back(self):
        report = self.build(table(pivots=['tags']))['reports'][0]
        TableReport.objects.filter(pk=report.pk).update(
            pivot_fields=[{'field': 'tags', 'title': 'My tags', 'data_attr': 'collapsed-0'}]
        )
        made = self.build(
            {
                'report_id': report.pk,
                'tags': ['Sales'],
                'notes': 'Checked.',
                'record_nav': False,
                'row_link': False,
                'collapsed_pivots': ['tags'],
            }
        )
        typed = TableReport.objects.get(pk=report.pk)
        self.assertEqual(list(typed.report_tags.values_list('name', flat=True)), ['Sales'])
        # The marker it was built with stays, after the notes.
        self.assertTrue(typed.notes.startswith('Checked.\n\n[ai-report:'))
        self.assertFalse(typed.record_nav)
        # Its title from the editor kept, now collapsed.
        self.assertEqual(typed.pivot_fields, [{'field': 'tags', 'title': 'My tags', 'data_attr': 'collapsed-1'}])
        builder.undo([], made['snapshots'], layout_changes=made['layout_changes'])
        typed = TableReport.objects.get(pk=report.pk)
        self.assertEqual(list(typed.report_tags.all()), [])
        self.assertTrue(typed.record_nav)
        self.assertEqual(typed.pivot_fields[0]['data_attr'], 'collapsed-0')

    def test_mistakes_are_explained(self):
        text = '\n'.join(
            self.errors(
                table(tags=['Nope'], row_link='name', collapsed_pivots=['tags']),
                payments(columns=['date'], allow_new_version='yes'),
                {**tiles(), 'allow_new_version': True},
            )
        )
        self.assertIn('there is no tag Nope (the tags: Finance, Sales)', text)
        self.assertIn('row_link "name" is not a link_field', text)
        self.assertIn('collapsed_pivots names tags, not pivots of this table', text)
        self.assertIn('allow_new_version must be true or false', text)
        self.assertIn('a tile report has no allow_new_version', text)


class CardSettingsTests(AssistantTestBase):
    """A dashboard card's settings that depend on its report: the version it shows, the value of each of its report
    options there, and the view a calendar opens in."""

    def test_a_card_shows_a_version_and_an_option_value(self):
        made = self.build(
            payments(
                columns=['date'],
                versions=[
                    {'name': 'Paid', 'filters': [RECEIVED]},
                    {'name': 'Unpaid', 'filters': [{**RECEIVED, 'value': False}]},
                ],
                options=[{'name': 'Company', 'field': 'company'}],
                card={'version': 'Unpaid', 'option_values': {'company': 'Acme'}},
            ),
            dashboard_name='Board',
        )
        report, board = made['reports'][0], made['dashboard']
        slot = DashboardReport.objects.get(dashboard=board, report=report)
        option = ReportOption.objects.get(report=report)
        acme = Company.objects.get(name='Acme')
        self.assertEqual(slot.report_query.name, 'Unpaid')
        self.assertEqual(slot.options[f'option{option.pk}'], acme.pk)
        card = existing.layout(board)[0]['card']
        self.assertEqual((card['version'], card['option_values']), ('Unpaid', {'Company': acme.pk}))
        # Changed with arrange. An option a change gives again keeps its id, and so its value here.
        change = self.build(
            {'report_id': report.pk, 'options': [{'name': 'Company', 'field': 'company'}]},
            dashboard_id=board.pk,
            arrange=[{'report_id': report.pk, 'card': {'version': '', 'option_values': {'Company': None}}}],
        )
        self.assertEqual(ReportOption.objects.get(report=report).pk, option.pk)
        slot.refresh_from_db()
        self.assertIsNone(slot.report_query)
        self.assertFalse((slot.options or {}).get(f'option{option.pk}'))
        builder.undo([], change['snapshots'], layout_changes=change['layout_changes'])
        slot.refresh_from_db()
        self.assertEqual((slot.report_query.name, slot.options[f'option{option.pk}']), ('Unpaid', acme.pk))

    def test_a_calendar_card_opens_in_a_view(self):
        made = self.build(
            {'kind': 'calendar', 'name': 'Created', 'report_type': 'company', 'heading': 'name',
             'date_field': 'date_created', 'card': {'calendar_view': 'week'}},
            dashboard_name='Calendars',
        )  # fmt: skip
        slot = DashboardReport.objects.get(report=made['reports'][0])
        self.assertEqual(slot.options['calendar_view_type'], '2')

    def test_mistakes_are_explained(self):
        made = self.build(payments(columns=['date']), dashboard_name='Board')
        report = made['reports'][0]
        text = '\n'.join(
            self.errors(
                dashboard_id=made['dashboard'].pk,
                arrange=[
                    {
                        'report_id': report.pk,
                        'card': {'version': 'Nope', 'option_values': {'Who': 1}, 'calendar_view': 'week'},
                    }
                ],
            )
        )
        self.assertIn('it has no version "Nope"', text)
        self.assertIn('it has no option "Who"', text)
        self.assertIn('calendar_view is for a calendar', text)
        # Given inside a report, the plan's own settings are pointed out, not dropped.
        text = '\n'.join(self.errors({'report_id': report.pk, 'name': 'X', 'arrange': [], 'dashboard_id': 1}))
        self.assertIn('dashboard_id, arrange go at the top level of the plan', text)


class PlaceExistingTests(AssistantTestBase):
    """Putting reports that already exist on a dashboard as they are -- a tile report's tiles each in a place of
    their own -- after a report there, with a card; and Undo taking them off again."""

    def test_reports_are_placed_on_a_dashboard_and_undo_takes_them_off(self):
        made = self.build(table(), dashboard_name='Board')
        board, first = made['dashboard'], made['reports'][0]
        elsewhere = self.build(payments(columns=['date']))['reports'][0]
        counts = self.build(tiles(items=[{'label': 'All'}, {'label': 'Received', 'filters': [RECEIVED]}]))['reports'][0]
        placed = self.build(
            dashboard_id=board.pk,
            place=[
                {'report_id': counts.pk, 'top': True},
                {'report_id': elsewhere.pk, 'after': first.pk, 'width': 'half', 'card': {'title': 'Payments here'}},
            ],
        )
        slots = list(DashboardReport.objects.filter(dashboard=board).order_by('-top', 'order'))
        self.assertEqual(
            [(slot.report_id, slot.name_override, slot.top) for slot in slots],
            [(counts.pk, 'All', True), (counts.pk, 'Received', True), (first.pk, None, False),
             (elsewhere.pk, 'Payments here', False)],
        )  # fmt: skip
        self.assertEqual(slots[-1].display_option, common.WIDTHS['half'])
        # Not copies: the reports themselves.
        self.assertEqual(Report.objects.filter(name='Payments').count(), 2)
        builder.undo([], placed['snapshots'], layout_changes=placed['layout_changes'])
        self.assertEqual(
            list(DashboardReport.objects.filter(dashboard=board).values_list('report_id', flat=True)), [first.pk]
        )
        self.assertTrue(Report.objects.filter(pk=elsewhere.pk).exists())

    def test_a_new_dashboard_can_hold_only_placed_reports(self):
        report = self.build(table())['reports'][0]
        made = self.build(dashboard_name='Placed only', place=[{'report_id': report.pk}])
        self.assertEqual(made['dashboard'].name, 'Placed only')
        self.assertTrue(DashboardReport.objects.filter(dashboard=made['dashboard'], report=report).exists())

    def test_mistakes_are_explained(self):
        made = self.build(table(), dashboard_name='Board')
        board, first = made['dashboard'], made['reports'][0]
        text = '\n'.join(
            self.errors(
                dashboard_id=board.pk,
                place=[{'report_id': 999999}, {'report_id': first.pk}, {'report_id': first.pk, 'after': 5}],
            )
        )
        self.assertIn('place 1: there is no report 999999', text)
        self.assertIn('is on dashboard', text)
        text = '\n'.join(self.errors(place=[{'report_id': first.pk}]))
        self.assertIn('place needs the dashboard', text)


class BoardSettingsTests(AssistantTestBase):
    """A kanban's and a calendar's settings beyond their lanes' filters and lines: card text written out, heading
    colours, a calendar's height, what its entries show and how long they last -- built, read back and so kept by a
    successor built with replaces."""

    def kanban(self, **extra):
        return {
            'kind': 'kanban',
            'name': 'Board',
            'report_type': 'company',
            'heading': 'name',
            'items': [{'label': 'A', 'filters': [begins('A')]}],
            **extra,
        }

    def test_a_calendar_entry_can_last_days(self):
        """More seconds than a small integer holds: over nine hours."""
        three_days = 3 * 24 * 60
        report = self.build(
            {'kind': 'calendar', 'name': 'Days', 'report_type': 'payment', 'heading': 'company__name',
             'date_field': 'date', 'duration_minutes': three_days}
        )['reports'][0]  # fmt: skip
        self.assertEqual(CalendarReportDataSet.objects.get().end_duration, three_days * 60)
        self.assertEqual(existing.read(self.user, report.pk)['items'][0]['duration_minutes'], three_days)
        self.assertEqual(self.draw([report]), [])

    def test_a_kanban_takes_card_text_and_heading_colours(self):
        made = self.build(
            self.kanban(
                card_text='Active: {active}\nMade <{date_created}>',
                colour_field='background_colour_column',
                heading_colour_field='background_colour_column',
            )
        )
        lane = KanbanReportLane.objects.get(kanban_report__report_ptr=made['reports'][0])
        self.assertEqual(
            lane.kanban_report_description.description,
            'Active: {{ active }}<br>Made &lt;{{ date_created }}&gt;',
        )
        self.assertEqual(lane.heading_colour_field, 'background_colour_column')
        item = existing.read(self.user, made['reports'][0].pk)['items'][0]
        self.assertEqual(item['card_text'], 'Active: {active}\nMade <{date_created}>')
        self.assertEqual(item['heading_colour_field'], 'background_colour_column')
        # Nothing a successor built from it would lose.
        self.assertEqual(kinds.get('kanban').losses(made['reports'][0]), [])
        self.assertEqual(self.draw(made['reports']), [])

    def card_texts(self, description, model=Company, report_type='company', view=KanbanView, **kwargs):
        """What each row's card says, by the row's order in the database."""
        report_type = ReportType.objects.get(name=report_type.title())
        drawer = view()
        drawer.request = RequestFactory().get('/')
        drawer.request.user = self.user
        drawer.kwargs = kwargs
        lanes = []
        if view is KanbanView:
            lane = KanbanReportLane(report_type=report_type, order_by_field='id')
            lane.kanban_report_description = KanbanReportDescription(description=description)
            drawer.get_lane(model, lane, lanes)
        else:
            entries = CalendarReportDataSet(
                report_type=report_type,
                start_date_field='date_created',
                end_date_type=3,
                end_duration=60,
                display_type=1,
                heading_field='name',
            )
            entries.calendar_report_description = CalendarReportDescription(description=description)
            drawer.get_calendar_events(model, entries, lanes)
        drawn = lanes[0]['datatable']
        rows = drawn.get_table_array(drawer.request, drawn.get_query())
        return [row[drawn.table_options['indexes'].index('description')] for row in rows]

    def test_a_card_shows_worked_out_columns(self):
        acme = Company.objects.get(name='Acme')
        Company.objects.exclude(pk=acme.pk).delete()
        for first_name in ('Ann', 'Bob', 'Cat'):
            Person.objects.create(company=acme, first_name=first_name, surname='Payer', date_entered='2026-01-05')
        for notes, amount in (('Support', 10000), ('Training', 2550)):
            Contract.objects.create(company=acme, notes=notes, amount=amount, valid=True, temperature=1,
                                    start_date='2026-01-05', end_date='2026-02-05')  # fmt: skip
        text = '{{ people }}|{{ total_contract_amount }}|{{ contract_notes }}|{{ contract_temperature }}|{{ payments }}'
        # The people do not multiply the amount, and a sum of nothing says nothing.
        expected = ['3|125.50|Support, Training|Warm|']
        self.assertEqual(self.card_texts(text), expected)
        self.assertEqual(self.card_texts(text, view=CalendarView), expected)
        related = '{{ company__people }}|{{ company__total_contract_amount }}|{{ company__contract_notes }}'
        self.assertEqual(self.card_texts(related, Contract, 'contract'), ['3|125.50|Support, Training'] * 2)

    def test_a_card_shows_a_related_column_with_a_name_of_its_own(self):
        acme = Company.objects.get(name='Acme')
        Company.objects.filter(pk=acme.pk).update(importance=1, number='N123')
        Payment.objects.create(company=acme, date=datetime.date(2026, 1, 5), amount=100, quantity=1)
        text = '{{ company__importance_choice }} {{ company__company_number }}'
        # Twice: the column belongs to every report type that reaches it, so drawing a card must not change it.
        for _ in range(2):
            self.assertEqual(self.card_texts(text, Payment, 'payment'), ['High N123'])

    def test_a_card_shows_tags_sectors_and_a_button_as_a_table_does(self):
        def shown(*args, **kwargs):
            # The sectors come in whichever order the database gives them.
            return [text.replace('Trade, Retail', 'Retail, Trade') for text in self.card_texts(*args, **kwargs)]

        acme = Company.objects.get(name='Acme')
        Company.objects.exclude(pk=acme.pk).delete()
        text = '{{ Tags }}|{{ Tags|length }}|{{ sector_names }}|{% if Tags %}tagged{% endif %}'
        self.assertEqual(self.card_texts(text), ['|0||'])
        for tag in ('VIP', '<b>New</b>'):
            Tags.objects.create(tag=tag).company.add(acme)
        for name in ('Retail', 'Trade'):
            acme.sectors.add(Sector.objects.create(name=name, type=1))
        expected = ['VIP, &lt;b&gt;New&lt;/b&gt;|2|Retail, Trade|tagged']
        self.assertEqual(shown(text), expected)
        self.assertEqual(shown(text, view=CalendarView), expected)
        button = '<button class="btn btn-sm btn-outline-dark"><i class="fas fa-building"></i></button>'
        # No link where links are switched off, as on a wall board, or a page that has not asked for them.
        self.assertEqual(self.card_texts('{{ collink_2 }}'), [button])
        linked = [f'<a href="{reverse("report_builder_examples:example_link", args=[acme.pk])}">{button}</a>']
        self.assertEqual(self.card_texts('{{ collink_2 }}', enable_links=True), linked)
        Payment.objects.create(company=acme, date=datetime.date(2026, 1, 5), amount=100, quantity=1)
        related = '{{ company__collink_2 }}'
        self.assertEqual(self.card_texts(related, Payment, 'payment', enable_links=True), linked)
        related = '{{ company__Tags }}|{{ company__sector_names }}'
        self.assertEqual(shown(related, Payment, 'payment'), ['VIP, &lt;b&gt;New&lt;/b&gt;|Retail, Trade'])

    def test_a_yes_or_no_field_in_a_condition_is_what_it_says(self):
        Company.objects.exclude(name__in=('Acme', 'Apex')).delete()  # Acme is active, Apex is not.
        text = '{{ active }} {% if active %}yes{% else %}no{% endif %} {% if not active and name %}off{% endif %}'
        # The way round it, comparing with the text shown, still works.
        text += '{% if active == "false" %}!{% endif %}'
        expected = ['true yes ', 'false no off!']
        self.assertEqual(self.card_texts(text), expected)
        self.assertEqual(sorted(self.card_texts(text, view=CalendarView)), sorted(expected))
        for company in Company.objects.order_by('id'):
            Payment.objects.create(company=company, date=datetime.date(2026, 1, 5), amount=100, quantity=1)
        related = '{% if company__active %}yes{% else %}no{% endif %}'
        self.assertEqual(self.card_texts(related, Payment, 'payment'), ['yes', 'no'])

    def test_a_condition_in_a_card_can_join_two(self):
        text = '{% if people and name %}both{% endif %}{% if people or not name %}one{% endif %}'
        Company.objects.exclude(name='Acme').delete()
        Person.objects.create(
            company=Company.objects.get(), first_name='Ann', surname='Payer', date_entered='2026-01-05'
        )
        self.assertEqual(self.card_texts(text), ['bothone'])

    def test_a_calendar_takes_its_height_display_and_durations(self):
        made = self.build(
            {
                'kind': 'calendar',
                'name': 'Created',
                'report_type': 'company',
                'heading': 'name',
                'date_field': 'date_created',
                'height': 900,
                'items': [
                    {'label': 'Hour', 'duration_minutes': 90, 'card_text': 'Is {active}', 'display': 'lines'},
                    {'label': 'Plain', 'columns': ['active'], 'display': 'heading'},
                ],
            }
        )
        calendar = CalendarReport.objects.get(pk=made['reports'][0].pk)
        sets = list(calendar.calendarreportdataset_set.order_by('order'))
        self.assertEqual(calendar.height, 900)
        self.assertEqual((sets[0].end_date_type, sets[0].end_duration), (3, 5400))
        self.assertEqual(sets[0].calendar_report_description.description, 'Is {{ active }}')
        self.assertEqual(sets[0].display_type, 2)
        # Kept hidden, as the editor keeps them.
        self.assertEqual((sets[1].display_type, bool(sets[1].calendar_report_description)), (3, True))
        read = existing.read(self.user, calendar.pk)
        self.assertEqual(read['height'], 900)
        self.assertEqual(
            (read['items'][0]['duration_minutes'], read['items'][0]['card_text'], read['items'][1]['display']),
            (90, 'Is {active}', 'heading'),
        )
        self.assertEqual(kinds.get('calendar').losses(calendar), [])
        self.assertEqual(self.draw(made['reports']), [])

    def test_a_calendars_own_text_is_escaped_as_a_cards_is(self):
        entries = {
            'kind': 'calendar',
            'name': 'Created',
            'report_type': 'company',
            'heading': 'name',
            'date_field': 'date_created',
        }
        text = 'Size <b>{active}</b> & up\nMade {date_created}'
        made = self.build({**entries, 'items': [{'label': 'A', 'card_text': text}]})
        used = CalendarReportDescription.objects.get(calendar_report__report_ptr=made['reports'][0])
        self.assertEqual(used.description, 'Size &lt;b&gt;{{ active }}&lt;/b&gt; &amp; up<br>Made {{ date_created }}')
        self.assertEqual(existing.read(self.user, made['reports'][0].pk)['items'][0]['card_text'], text)
        # One saved as plain lines, before its text was HTML, is read as it was.
        used.description = 'Active: {{ active }}\nMade: {{ date_created }}'
        used.save()
        columns = existing.read(self.user, made['reports'][0].pk)['items'][0]['columns']
        self.assertEqual([column['column'] for column in columns], ['active', 'date_created'])
        self.assertEqual(self.draw(made['reports']), [])

    def test_mistakes_are_explained(self):
        text = '\n'.join(
            self.errors(
                self.kanban(card_text='{% load x %}{nope}', heading_colour_field='name'),
                {
                    'kind': 'calendar',
                    'name': 'C',
                    'report_type': 'company',
                    'heading': 'name',
                    'date_field': 'date_created',
                    'height': 5,
                    'items': [{'label': 'X', 'duration_minutes': 5, 'duration_field': 'name', 'display': 'lines'}],
                },
            )
        )
        self.assertIn('braces go only round a column', text)
        self.assertIn('heading_colour_field "name" is not a colour field', text)
        self.assertIn('height must be a number of pixels', text)
        self.assertIn('give one', text)
        self.assertIn('duration_field "name" is not a number field', text)
        self.assertIn('display lines needs columns or card_text', text)
        text = '\n'.join(self.errors(self.kanban(card_text='{nope}')))
        self.assertIn('card_text shows nope, not columns of', text)


class TargetTests(AssistantTestBase):
    """Targets made and changed as the targets editor does -- name, type, period, value, colour and colours by how
    far towards it a value is -- and Undo deleting what it made and putting back what it changed."""

    def test_a_target_is_made_used_and_undone(self):
        made = self.build(
            target_changes=[
                {
                    'name': 'Monthly takings',
                    'type': 'money',
                    'period': 'month',
                    'value': 5000,
                    'colour': '#00aa00',
                    'colours': [{'up_to': 50, 'colour': '#ff0000'}, {'up_to': 90, 'colour': '#ffaa00'}],
                }
            ]
        )
        target = Target.objects.get(slug='monthly-takings')
        self.assertEqual(
            (target.target_type, target.period_type, target.default_value, target.default_colour),
            (Target.TargetType.MONEY, 3, 5000, '00AA00'),
        )
        self.assertEqual(list(target.targetcolour_set.order_by('percentage').values_list('percentage', 'colour')),
                         [(50.0, 'FF0000'), (90.0, 'FFAA00')])  # fmt: skip
        # A tile can then be measured against it.
        self.build(tiles(value='sum', field='currency_amount', items=[{'label': 'All', 'target': 'monthly-takings'}]))
        builder.undo([], made['snapshots'], layout_changes=made['layout_changes'])
        # In use by a tile now, so kept.
        self.assertTrue(Target.objects.filter(slug='monthly-takings').exists())
        ReportQuery.objects.filter(target=target).update(target=None)
        builder.undo([], made['snapshots'], layout_changes=made['layout_changes'])
        self.assertFalse(Target.objects.filter(slug='monthly-takings').exists())

    def test_a_change_is_put_back_by_undo(self):
        target = Target.objects.create(slug='calls', name='Calls', target_type=1, default_value=10)
        TargetColour.objects.create(target=target, percentage=50, colour='FF0000')
        made = self.build(target_changes=[{'target': 'calls', 'value': 20, 'colours': []}])
        target.refresh_from_db()
        self.assertEqual((target.default_value, target.targetcolour_set.count()), (20, 0))
        builder.undo([], made['snapshots'], layout_changes=made['layout_changes'])
        target.refresh_from_db()
        self.assertEqual((target.default_value, list(target.targetcolour_set.values_list('colour', flat=True))),
                         (10, ['FF0000']))  # fmt: skip

    def test_mistakes_are_explained(self):
        text = '\n'.join(
            self.errors(
                target_changes=[
                    {'name': 'X'},
                    {'target': 'nope', 'value': 1},
                    {'name': 'Y', 'type': 'count', 'value': 2.5, 'colours': [{'up_to': 10, 'colour': 'red'}]},
                ]
            )
        )
        self.assertIn('target 1: a new target needs a name and a type', text)
        self.assertIn('there is no target "nope"', text)
        self.assertIn('a count target is a whole number', text)
        self.assertIn('each colour is #RRGGBB', text)


class MultiValueCellTests(AssistantTestBase):
    """A multi value report's cells as the editor makes them: every value, equations between cells, spans, styles,
    a list of a cell's rows when clicked, and its columns' widths -- built, read back, and drawn."""

    def test_a_grid_takes_every_cell_setting(self):
        made = self.build(
            {
                'kind': 'multi',
                'name': 'Takings',
                'report_type': 'payment',
                'column_widths': [40, '200px', 30],
                'cells': [
                    [{'text': 'Takings', 'span': {'columns': 3}, 'bold': True, 'font_size': 20,
                      'background': '#003366', 'colour': '#ffffff', 'align': 'centre'}, {}, {}],
                    [{'value': 'sum', 'field': 'currency_amount', 'breakdown_columns': ['date', 'currency_amount']},
                     {'value': 'count'},
                     {'equation': 'A2 + B2', 'decimal_places': 2, 'italic': True}],
                    [{'value': 'percent', 'field': 'currency_amount', 'numerator': 'currency_amount',
                      'part_filters': [RECEIVED]},
                     {'value': 'average_over_time', 'field': 'currency_amount', 'average_per': 'month',
                      'average_from': 'Last 12 months', 'average_to': 'This month'},
                     {'text': ''}],
                ],
            }
        )  # fmt: skip
        typed = MultiValueReport.objects.get(pk=made['reports'][0].pk)
        cells = {(c.row, c.column): c for c in typed.multivaluereportcell_set.select_related('multi_cell_style')}
        self.assertNotIn((1, 2), cells)
        heading = cells[1, 1]
        self.assertEqual((heading.col_span, heading.multi_cell_style.font_size), (3, 20))
        self.assertEqual(heading.multi_cell_style.background_colour, '003366')
        self.assertEqual(
            (cells[2, 3].multi_value_type, cells[2, 3].text), (MultiValueReportCell.MultiValueType.EQUATION, 'A2 + B2')
        )
        self.assertTrue(cells[2, 1].show_breakdown)
        self.assertEqual([f['field'] for f in cells[2, 1].breakdown_fields], ['date', 'currency_amount'])
        self.assertEqual((cells[3, 1].numerator, cells[3, 2].average_scale), ('currency_amount', 3))
        widths = list(typed.multivaluereportcolumn_set.order_by('column').values_list('width_type', 'width'))
        self.assertEqual(widths, [(0, 40), (1, 200), (0, 30)])
        read = existing.read(self.user, typed.pk)
        self.assertEqual(read['cells'][0][0]['span'], {'columns': 3, 'rows': 1})
        self.assertEqual(read['cells'][1][2]['equation'], 'A2 + B2')
        self.assertEqual(read['column_widths'], [40, '200px', 30])
        self.assertEqual(kinds.get('multi').losses(typed), [])
        self.assertEqual(self.draw(made['reports']), [])

    def test_an_equation_dividing_by_zero_draws_blank(self):
        made = self.build(
            {
                'kind': 'multi',
                'name': 'Ratio',
                'report_type': 'payment',
                'cells': [[{'value': 'count', 'filters': [RECEIVED]}, {'value': 'count'}],
                          [{'equation': 'A1 / B1'}, {'text': ''}]],
            }
        )  # fmt: skip
        Payment.objects.all().delete()
        self.assertEqual(self.draw(made['reports']), [])

    def test_mistakes_are_explained(self):
        text = '\n'.join(
            self.errors(
                {
                    'kind': 'multi',
                    'name': 'Bad',
                    'report_type': 'payment',
                    'column_widths': [50],
                    'cells': [
                        [{'text': 'X', 'span': {'columns': 2}}, {'text': 'in the way'}],
                        [{'equation': 'import os'}, {'equation': 'Z9 + 1'}],
                        [{'value': 'percent', 'field': 'currency_amount'}, {'text': 'y', 'font_size': 400}],
                    ],
                }
            )
        )
        self.assertIn('it spans B1, which must be left empty', text)
        self.assertIn('an equation is cells by name', text)
        self.assertIn('its equation names Z9, outside the grid', text)
        self.assertIn('a percent needs numerator', text)
        self.assertIn('font_size must be', text)
        self.assertIn('column_widths gives one width per column: 2', text)


class SameFieldTwiceTests(AssistantTestBase):
    """A table that shows one field in several columns, each adding it up its own way: ``amount`` and
    ``amount#total``. Asked for a count and a sum of the amount, the model could give only one, and adding the other
    put it in the first one's place."""

    COUNT = {'column': 'currency_amount', 'title': 'Payments', 'sum_by': 'count', 'total': True}
    TOTAL = {'column': 'currency_amount#total', 'title': 'Paid', 'sum_by': 'sum'}

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        acme, birch = Company.objects.get(name='Acme'), Company.objects.get(name='Birch Ltd')
        for company, amount in ((acme, 1000), (acme, 2500), (birch, 9900)):
            Payment.objects.create(company=company, date=datetime.date(2026, 1, 5), amount=amount, quantity=1)

    def payments(self, *columns, **extra):
        columns = ['company__name', *columns]
        return self.build(table(name='Paid', report_type='payment', columns=columns, **extra))['reports'][0]

    def change(self, report, *added, **extra):
        return {'report_id': report.pk, 'add_columns': list(added), **extra}

    def columns(self, report):
        return {c['column']: c for c in existing.read(self.user, report.pk)['columns']}

    def rows(self, report):
        self.client.force_login(self.user)
        response = self.client.post(
            get_host().report_url(report),
            urlencode({'datatable_data': 'true', 'table_id': f'table_{report.pk}'}),
            content_type='application/x-www-form-urlencoded',
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        return [[str(cell) for cell in row] for row in json.loads(response.content)['data']]

    def sorted_by(self, report):
        """The place of the column the page sorts the table by, and which way."""
        self.client.force_login(self.user)
        page = self.client.get(get_host().report_url(report)).content.decode()
        return json.loads(re.search(r'"order":\[(\[.*?\])', page)[1])

    def test_a_count_and_a_sum_of_one_field(self):
        average = {'column': 'maths:each', 'title': 'Each', 'maths': 'divide', 'of': ['total', 'how_many'],
                   'decimal_places': 2}  # fmt: skip
        report = self.payments({**self.COUNT, 'id': 'how_many'}, self.TOTAL, average)
        self.assertEqual(self.draw([report]), [])
        self.assertCountEqual(
            self.rows(report), [['Acme', '2', '£35.00', '£17.50'], ['Birch Ltd', '1', '£99.00', '£99.00']]
        )
        # Stored as the table editor does: the same field twice, the name as its id, a total under the money.
        stored = TableReport.objects.get(pk=report.pk).table_fields
        self.assertEqual([c['field'] for c in stored][1:3], ['currency_amount', 'currency_amount'])
        self.assertEqual(decode_attribute(split_attr(stored[2])['annotation_column_id']), 'total')
        self.assertEqual(split_attr(stored[2])['show_totals'], '1')
        # Read back, each by the name a plan gives it, and given again as read nothing changes.
        read = existing.read(self.user, report.pk)['columns']
        self.assertEqual([c['column'] for c in read][1:3], ['currency_amount#how_many', 'currency_amount#total'])
        self.build({'report_id': report.pk, 'columns': read})
        self.assertEqual(TableReport.objects.get(pk=report.pk).table_fields, stored)

    def test_adding_a_column_never_replaces_one(self):
        report = self.payments(self.COUNT)
        summed = {**self.TOTAL, 'column': 'currency_amount'}
        received = {**self.COUNT, 'filters': [RECEIVED]}
        for added, what in ((summed, 'sum_by'), (received, 'filters')):
            error = self.errors(self.change(report, added))[0]
            self.assertIn(f'would replace its {what}. To add another beside it, give it as "currency_amount#', error)
        self.build(self.change(report, self.TOTAL))
        self.assertEqual(
            {name: c.get('sum_by') for name, c in self.columns(report).items()},
            {'company__name': None, 'currency_amount': 'count', 'currency_amount#total': 'sum'},
        )
        self.assertEqual(self.draw([report]), [])
        self.assertIn(['Acme', '2', '£35.00'], self.rows(report))
        # Its title and look are changed as they were, and what it adds up when that is what is asked for.
        self.build(self.change(report, {'column': 'currency_amount', 'title': 'How many', 'align': 'left'}))
        self.build(self.change(report, {**self.TOTAL, 'sum_by': 'max', 'change': True}))
        columns = self.columns(report)
        self.assertEqual(
            (columns['currency_amount']['title'], columns['currency_amount']['sum_by']), ('How many', 'count')
        )
        self.assertEqual(columns['currency_amount#total']['sum_by'], 'max')
        self.build({'report_id': report.pk, 'remove_columns': ['currency_amount']})
        self.assertEqual(self.columns(report)['currency_amount']['sum_by'], 'max')

    def test_a_field_shown_twice_is_named_to_be_changed(self):
        report = self.payments({**self.COUNT, 'id': 'how_many'}, self.TOTAL)
        names = 'It shows that field as "currency_amount#how_many", "currency_amount#total": say which.'
        self.assertIn(names, self.errors({'report_id': report.pk, 'remove_columns': ['currency_amount']})[0])
        self.assertIn(names, self.errors(self.change(report, self.COUNT))[0])

    def test_columns_the_editor_made_without_an_id(self):
        report = self.payments(self.COUNT)
        typed = TableReport.objects.get(pk=report.pk)
        typed.table_fields.append({'field': 'currency_amount', 'title': 'Paid', 'data_attr': 'annotations_type-1'})
        typed.save()
        self.assertEqual(list(self.columns(report))[1:], ['currency_amount', 'currency_amount#3'])
        self.build(self.change(report, {'column': 'currency_amount#3', 'title': 'Taken'}))
        typed.refresh_from_db()
        self.assertEqual([c['title'] for c in typed.table_fields[1:]], ['Payments', 'Taken'])
        self.assertNotIn('annotation_column_id', split_attr(typed.table_fields[2]))
        self.assertEqual(self.draw([report]), [])

    def test_it_is_sorted_by_the_last_of_them(self):
        report = self.payments(self.COUNT, self.TOTAL, order_by='currency_amount#total', descending=True)
        self.assertEqual(TableReport.objects.get(pk=report.pk).order_by_field, 'currency_amount')
        self.assertEqual(existing.read(self.user, report.pk)['order_by'], 'currency_amount#total')
        self.assertEqual(self.sorted_by(report), [2, 'desc'])
        with self.assertRaises(plan.PlanErrors) as raised:
            self.payments(self.COUNT, self.TOTAL, order_by='currency_amount')
        self.assertIn('is sorted by the last of them, "currency_amount#total"', raised.exception.errors[0])
        # Adding one must not change what a table is sorted by without saying so.
        report = self.payments(self.COUNT, order_by='currency_amount', descending=True)
        error = self.errors(self.change(report, self.TOTAL))[0]
        self.assertIn('is sorted by "currency_amount", and this would sort it by "currency_amount#total"', error)
        self.build(self.change(report, {**self.TOTAL, 'after_column': 'company__name'}))
        self.assertEqual([c['title'] for c in TableReport.objects.get(pk=report.pk).table_fields][2], 'Payments')
        self.assertEqual(self.sorted_by(report), [2, 'desc'])

    def test_each_way_of_adding_up_money_can_be_sorted_by(self):
        """A count of a money column went by the field's name, which no column had: sorted by it, the table failed.
        With a sum beside it, it was the sum the table was sorted by."""
        for ways, place in ((('count',), 1), (('sum',), 1), (('count', 'sum'), 2), (('sum', 'count'), 2),
                            (('sum', 'average'), 2)):  # fmt: skip
            with self.subTest(ways=ways):
                report = self.payments(self.COUNT)
                typed = TableReport.objects.get(pk=report.pk)
                typed.table_fields = [typed.table_fields[0]] + [
                    {'field': 'currency_amount', 'title': way, 'data_attr': f'annotations_type-{common.SUM_BY[way]}'}
                    for way in ways
                ]
                typed.order_by_field, typed.order_by_ascending = 'currency_amount', False
                typed.save()
                self.assertEqual(self.sorted_by(report), [place, 'desc'])

    def test_mistakes_are_explained(self):
        def errors(*columns):
            return '\n'.join(self.errors(table(report_type='payment', columns=['company__name', *columns])))

        self.assertIn(
            'name it: "currency_amount#<name>"', errors(self.COUNT, {**self.TOTAL, 'column': 'currency_amount'})
        )
        self.assertIn('needs a sum_by', errors(self.COUNT, {'column': 'currency_amount#total', 'title': 'Paid'}))
        self.assertIn('its id is the name after #, "total"', errors(self.COUNT, {**self.TOTAL, 'id': 'other'}))
        for name in ('2', 'a b', 'quantity'):
            self.assertIn(
                'starting with a letter', errors(self.COUNT, {**self.TOTAL, 'column': f'currency_amount#{name}'})
            )
        self.assertIn('two columns are named "total"', errors({**self.COUNT, 'id': 'total'}, self.TOTAL))
        # Only a number column can be added up two ways.
        self.assertIn('is not a column of this report type', errors({'column': 'company__name#two', 'title': 'Who'}))


class MathsColumnTests(AssistantTestBase):
    """A table's maths columns (add, subtract, times, divide, percent), the ids summed columns give themselves for
    them, hidden ones, and a summed column split into one column per value -- built, read back, changed, drawn."""

    @staticmethod
    def attrs(columns, field):
        return next(split_attr(column) for column in columns if column['field'] == field)

    def payments(self, columns):
        return self.build(table(name='Takings', report_type='payment', columns=columns))['reports'][0]

    def test_a_maths_column_works_on_summed_columns(self):
        report = self.payments([
            {'column': 'user_profile__full_name', 'title': 'Who'},
            {'column': 'currency_amount', 'title': 'Taken', 'sum_by': 'sum', 'id': 'taken'},
            {'column': 'quantity', 'title': 'Payments', 'sum_by': 'count', 'id': 'how_many'},
            {'column': 'maths:per_payment', 'title': 'Per payment', 'maths': 'divide', 'of': ['taken', 'how_many'],
             'decimal_places': 2, 'total': True},
            {'column': 'maths:share', 'title': 'Share', 'maths': 'percent', 'of': ['taken', 'taken'], 'hidden': True},
        ])  # fmt: skip
        stored = TableReport.objects.get(pk=report.pk).table_fields
        self.assertEqual([c['field'] for c in stored][2:], ['quantity', 'rb_division', 'rb_percentage'])
        division = self.attrs(stored, 'rb_division')
        self.assertEqual(decode_attribute(division['numerator_column']), 'taken')
        self.assertEqual(decode_attribute(division['column_id']), 'per_payment')
        self.assertEqual((division['decimal_places'], division['show_totals']), ('2', '1'))
        self.assertNotIn('annotation_label', division)
        self.assertEqual(self.attrs(stored, 'rb_percentage')['hidden'], '1')
        self.assertEqual(decode_attribute(self.attrs(stored, 'currency_amount')['annotation_column_id']), 'taken')
        read = {c['column']: c for c in existing.read(self.user, report.pk)['columns']}
        self.assertEqual(read['maths:per_payment']['maths'], 'divide')
        self.assertEqual(read['maths:per_payment']['of'], ['taken', 'how_many'])
        self.assertTrue(read['maths:share']['hidden'])
        self.assertEqual(read['currency_amount']['id'], 'taken')
        self.assertEqual(self.draw([report]), [])

        # Changed in place: the sum and its columns, the hidden one shown, a title on its own kept.
        self.build({'report_id': report.pk, 'add_columns': [
            {'column': 'maths:per_payment', 'title': 'Average', 'maths': 'times', 'of': ['taken', 'how_many']},
            {'column': 'maths:share', 'title': 'Share', 'hidden': False},
        ]})  # fmt: skip
        stored = TableReport.objects.get(pk=report.pk).table_fields
        times = self.attrs(stored, 'rb_times')
        self.assertEqual(decode_attribute(times['multiplicand_column']), 'taken')
        self.assertNotIn('numerator_column', times)
        self.assertEqual(next(c['title'] for c in stored if c['field'] == 'rb_times'), 'Average')
        self.assertNotIn('hidden', self.attrs(stored, 'rb_percentage'))
        self.build({'report_id': report.pk, 'remove_columns': ['maths:share']})
        stored = TableReport.objects.get(pk=report.pk).table_fields
        self.assertNotIn('rb_percentage', [c['field'] for c in stored])
        self.assertEqual(self.draw([report]), [])

    def test_maths_on_pence_columns_works_in_pounds(self):
        people = [UserProfile.objects.create_user(name, first_name=name, last_name='Payer') for name in ('Ann', 'Bob')]
        company = Company.objects.get(name='Acme')
        for person, pence in ((people[0], 1000050), (people[0], 2000), (people[1], 555)):
            Payment.objects.create(company=company, date=datetime.date(2026, 1, 5), user_profile=person,
                                   amount=pence, quantity=2, received=True)  # fmt: skip
        taken = {'column': 'currency_amount', 'title': 'Taken', 'sum_by': 'sum', 'id': 'taken'}

        def maths(name, sum_, *of):
            return {'column': f'maths:{name}', 'title': name, 'maths': sum_, 'of': list(of), 'decimal_places': 2,
                    'total': True}  # fmt: skip

        report = self.payments([
            {'column': 'user_profile__full_name', 'title': 'Who'},
            taken,
            {'column': 'quantity', 'title': 'Payments', 'sum_by': 'count', 'id': 'how_many'},
            maths('average', 'divide', 'taken', 'how_many'),
            # On another maths column: converted from pence once, not twice.
            maths('twice', 'add', 'average', 'average'),
            maths('share', 'percent', 'taken', 'taken'),
            maths('ratio', 'divide', 'taken', 'taken'),
        ])  # fmt: skip
        self.client.force_login(self.user)
        response = self.client.post(
            get_host().report_url(report),
            urlencode({'datatable_data': 'true', 'table_id': f'table_{report.pk}'}),
            content_type='application/x-www-form-urlencoded',
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        rows = {row[0]: row[1:] for row in json.loads(response.content)['data']}
        self.assertEqual(rows['Ann Payer'], ['£10,020.50', '2', '£5,010.25', '£10,020.50', '100', '1.00'])
        self.assertEqual(rows['Bob Payer'], ['£5.55', '1', '£5.55', '£11.10', '100', '1.00'])

    def drawn(self, report):
        response = self.client.post(
            get_host().report_url(report),
            urlencode({'datatable_data': 'true', 'table_id': f'table_{report.pk}'}),
            content_type='application/x-www-form-urlencoded',
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        return json.loads(response.content)['data']

    def test_rows_on_the_same_day_keep_their_order(self):
        """The page sorts by date and keeps level rows as they came, so they must always come the same way."""
        company = Company.objects.get(name='Acme')
        payments = [
            Payment.objects.create(company=company, date=datetime.date(2026, 1, 5), amount=100, quantity=number)
            for number in range(1, 6)
        ]
        listed = self.payments([{'column': 'date', 'title': 'Date'}, {'column': 'quantity', 'title': 'Quantity'}])
        grouped = self.payments([
            {'column': 'date', 'title': 'Month', 'group_by': 'month'},
            {'column': 'company__name', 'title': 'Company'},
            {'column': 'currency_amount', 'title': 'Taken', 'sum_by': 'sum'},
        ])  # fmt: skip
        self.client.force_login(self.user)
        before = self.drawn(grouped)
        self.assertEqual(before, [['01/01/2026', 'Acme', '£5.00']])
        # The database gives a row it has rewritten last, when it is not told an order.
        Payment.objects.filter(pk=payments[1].pk).update(received=True)
        self.assertEqual([row[-1] for row in self.drawn(listed)], [1, 2, 3, 4, 5])
        self.assertEqual(self.drawn(grouped), before)

    def test_the_total_of_a_money_column_is_written_as_its_rows(self):
        report = self.payments([
            {'column': 'company__name', 'title': 'Company'},
            {'column': 'currency_amount', 'title': 'Taken', 'sum_by': 'sum', 'id': 'taken', 'total': True},
            {'column': 'quantity', 'title': 'Payments', 'sum_by': 'count', 'id': 'how_many', 'total': True},
            {'column': 'maths:average', 'title': 'Average', 'maths': 'divide', 'of': ['taken', 'how_many'],
             'total': True},
        ])  # fmt: skip
        self.client.force_login(self.user)
        page = self.client.get(get_host().report_url(report)).content.decode()
        setup = json.loads(re.search(r'setup: (\{.*?\}),\n', page)[1])
        # Thousands commas too, on what is money and not on a count, as in the rows.
        written = {name: (column.get('prefix'), column.get('thousands')) for name, column in setup.items()}
        self.assertEqual(written, {'0': (None, None), '1': ('£', True), '2': (None, None), '3': ('£', True)})

    def test_the_total_of_a_count_is_a_whole_number_on_the_right(self):
        reports = self.build(
            table(name='Worked out', columns=[
                {'column': 'name', 'title': 'Company'},
                {'column': 'people', 'title': 'People', 'total': True},
            ]),
            table(name='Counted', report_type='payment', columns=[
                {'column': 'company__name', 'title': 'Company'},
                {'column': 'currency_amount', 'title': 'How many', 'sum_by': 'count', 'total': True},
            ]),
            table(name='Added up', report_type='payment', columns=[
                {'column': 'company__name', 'title': 'Company'},
                {'column': 'currency_amount', 'title': 'Taken', 'sum_by': 'sum', 'total': True},
            ]),
        )['reports']  # fmt: skip
        self.client.force_login(self.user)
        for report, places in zip(reports, ([0], [0], [2]), strict=True):
            with self.subTest(report=report.name):
                page = self.client.get(get_host().report_url(report)).content.decode()
                setup = json.loads(re.search(r'setup: (\{.*?\}),\n', page)[1])
                totals = [column for column in setup.values() if 'decimal_places' in column]
                self.assertEqual([column['decimal_places'] for column in totals], places)
                for column in totals:
                    self.assertIn('dt-right', column['css_class'])

    def test_a_total_line_comes_with_one_for_all_pages(self):
        report = self.payments([{'column': 'date', 'title': 'Date'}, {'column': 'currency_amount', 'title': 'Taken'}])
        self.client.force_login(self.user)
        page = self.client.get(get_host().report_url(report)).content.decode()
        self.assertIn('<th>Totals</th>', page)
        self.assertIn('All pages', page)

    def test_a_first_column_keeps_its_own_total_after_the_label(self):
        report = TableReport.objects.create(
            name='Money first',
            report_type=ReportType.objects.get(name='Payment'),
            table_fields=[
                {'field': 'currency_amount', 'title': 'Taken', 'data_attr': 'show_totals-1'},
                {'field': 'quantity', 'title': 'Quantity', 'data_attr': 'show_totals-1'},
            ],
        )
        self.client.force_login(self.user)
        page = self.client.get(get_host().report_url(report)).content.decode()
        self.assertRegex(page, r'<tr><th[^>]*>Totals %0%</th><th[^>]*>%1%</th></tr>')
        self.assertEqual(json.loads(re.search(r'column_totals = (\{.*?\});', page)[1]), {'0': 0, '1': 0})

    def test_columns_from_two_lists_do_not_multiply_each_other(self):
        acme, apex = Company.objects.get(name='Acme'), Company.objects.get(name='Apex')
        Company.objects.exclude(pk__in=[acme.pk, apex.pk]).delete()
        Company.objects.update(active=True)
        for company, people in ((acme, 3), (apex, 2)):
            for number in range(people):
                Person.objects.create(company=company, first_name=f'P{number}', surname='X', date_entered='2026-01-05')
            for notes in ('Support', 'Training'):
                Contract.objects.create(company=company, notes=notes, amount=5000, valid=True, temperature=1,
                                        start_date='2026-01-05', end_date='2026-02-05')  # fmt: skip
        for _ in range(2):  # Alike, and both counted.
            Payment.objects.create(company=acme, date=datetime.date(2026, 1, 5), amount=100, quantity=1)

        def made(first, *others):
            fields = [first, *({'field': name, 'title': name} for name in others)]
            return TableReport.objects.create(name='Lists', report_type=ReportType.objects.get(name='Company'),
                                              table_fields=fields)  # fmt: skip

        lists = ('people', 'payments', 'total_contract_amount')
        self.client.force_login(self.user)
        name = {'field': 'name', 'title': 'Name'}
        rows = self.drawn(made(name, *lists, 'contract_notes'))
        self.assertEqual(sorted([row[0], row[1], row[2].strip('£'), row[3].strip('£'), row[4]] for row in rows), [
            ['Acme', 3, '2.00', '100.00', 'Support, Training'], ['Apex', 2, '0.00', '100.00', 'Support, Training'],
        ])  # fmt: skip
        together = self.drawn(made({'field': 'active', 'title': 'Active', 'data_attr': 'annotation_label-1'}, *lists))
        self.assertEqual([[row[1], *(cell.strip('£') for cell in row[2:])] for row in together],
                         [[5, '2.00', '200.00']])  # fmt: skip
        # A filter on a list neither repeats a company's row nor changes what is worked out for it.
        filtered = made(name, 'total_contract_amount')
        with mock.patch(
            'advanced_report_builder.views.datatables.utils.TableUtilsMixin.extra_filters',
            new=lambda self, query: query.filter(person__first_name__startswith='P'),
        ):
            rows = self.drawn(filtered)
        self.assertEqual(sorted([row[0], row[1].strip('£')] for row in rows), [['Acme', '100.00'], ['Apex', '100.00']])
        # Nor does a list whose value for a group cannot be made of its companies' own: an average, a joined up list.
        Company.objects.filter(pk=acme.pk).update(importance=1)
        Company.objects.filter(pk=apex.pk).update(importance=2)
        Contract.objects.create(company=acme, notes='Support', amount=20000, valid=True, temperature=2,
                                start_date='2026-01-05', end_date='2026-02-05')  # fmt: skip
        report = made({'field': 'active', 'title': 'Active', 'data_attr': 'annotation_label-1'}, *lists,
                      'average_contract_amount', 'contract_notes')  # fmt: skip
        report.table_fields.append({'field': 'importance', 'title': 'Importance', 'data_attr': 'annotations_type-1'})
        report.save()
        self.assertEqual([[str(cell).strip('£') for cell in row[1:]] for row in self.drawn(report)],
                         [['5', '2.00', '400.00', '80.00', 'Support, Training', '3']])  # fmt: skip

    def test_a_maths_column_works_on_number_columns(self):
        report = self.payments([
            {'column': 'date', 'title': 'Date'},
            {'column': 'quantity', 'title': 'Quantity'},
            {'column': 'maths:double', 'title': 'Twice', 'maths': 'add', 'of': ['quantity', 'quantity']},
        ])  # fmt: skip
        stored = TableReport.objects.get(pk=report.pk).table_fields
        self.assertEqual(stored[-1]['field'], 'rb_addition')
        self.assertEqual(self.draw([report]), [])
        # A column worked out, or shown under a name of its own, has no path of its own to work on.
        text = '\n'.join(self.errors(table(name='Bad', report_type='payment', columns=[
            {'column': 'currency_amount', 'title': 'A'},
            {'column': 'maths:x', 'title': 'X', 'maths': 'add', 'of': ['currency_amount', 'quantity']},
        ])))  # fmt: skip
        self.assertIn('works on "currency_amount", which is not a column of the table', text)

    def test_a_summed_column_splits_into_one_per_value(self):
        catalogue = ReportTypeCatalogue('payment')
        self.assertIn('user_profile', catalogue.split_by_fields)
        report = self.payments([
            {'column': 'date', 'title': 'Month', 'group_by': 'month'},
            {'column': 'currency_amount', 'title': 'Taken', 'sum_by': 'sum', 'split_by': 'user_profile'},
        ])  # fmt: skip
        stored = TableReport.objects.get(pk=report.pk).table_fields
        self.assertEqual(self.attrs(stored, 'currency_amount')['multiple_column_field'], 'user_profile')
        read = existing.read(self.user, report.pk)['columns']
        self.assertEqual(read[1]['split_by'], 'user_profile')
        self.assertEqual(self.draw([report]), [])
        self.build({'report_id': report.pk, 'add_columns': [{'column': 'currency_amount', 'title': 'Taken',
                                                             'split_by': ''}]})  # fmt: skip
        stored = TableReport.objects.get(pk=report.pk).table_fields
        self.assertNotIn('multiple_columns', self.attrs(stored, 'currency_amount'))

    def test_mistakes_are_explained(self):
        text = '\n'.join(
            self.errors(
                table(name='Bad', report_type='payment', columns=[
                    {'column': 'currency_amount', 'title': 'A', 'sum_by': 'sum', 'id': 'date'},
                    {'column': 'quantity', 'title': 'Q', 'sum_by': 'sum', 'split_by': 'nowhere'},
                    {'column': 'maths:x', 'title': 'X', 'maths': 'divide', 'of': ['nothing', 'quantity']},
                    {'column': 'maths:y', 'title': 'Y'},
                    {'column': 'maths:z', 'title': 'Z', 'maths': 'add', 'of': ['quantity']},
                    {'column': 'user_profile__full_name', 'title': 'U', 'hidden': True},
                ]),
                {'kind': 'bar', 'name': 'Bars', 'report_type': 'payment', 'columns': ['maths:x']},
            )
        )  # fmt: skip
        for expected in (
            'id is letters, digits and _',
            'split_by "nowhere" is not one of its split_by_fields',
            'works on "nothing", which is not a column of the table',
            'maths column "maths:y" needs maths',
            'a maths column gives of: its two columns',
            'hidden need a maths column',
        ):
            self.assertIn(expected, text)


class RepeatingRowTests(AssistantTestBase):
    """A multi value report's repeating rows and held queries: built, read back, and drawn with a row per period or
    value, each counting only its own."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        for name, month, received in (('Acme', 1, True), ('Acme', 3, False), ('Apex', 3, True)):
            Payment.objects.create(company=Company.objects.get(name=name), date=datetime.date(2026, month, 5),
                                   amount=100, quantity=1, received=received)  # fmt: skip

    def drawn_rows(self, report):
        """Each row's cells as drawn: its text, or the value its script is given."""
        self.client.force_login(self.user)
        page = self.client.get(f'/report/{report.slug}/').content.decode()
        drawn = re.search(r'<table class="table table-bordered kanban_summary">.*?</table>', page, re.S)[0]

        def shown(cell):
            data = re.search(r'"data": \[\["([^"]*)"\]\]', cell)
            return data[1] if data else cell

        rows = re.findall(r'<tr>(.*?)</tr>', drawn, re.S)
        return [[shown(cell) for cell in re.findall(r'<td[^>]*>(.*?)</td>', row, re.S)] for row in rows]

    def grid(self, repeat, cells, **extra):
        return {'kind': 'multi', 'name': 'By row', 'report_type': 'payment', 'repeat_rows': [repeat],
                'cells': [[{'text': 'When'}, {'text': 'Payments'}], cells], **extra}  # fmt: skip

    def test_a_row_repeats_per_period(self):
        report = self.build(self.grid(
            {'row': 2, 'field': 'date', 'period': 'month', 'label_format': '%b %Y', 'descending': True,
             'show_blanks': True, 'limit': 12},
            [{'text': '{{ value }}'}, {'value': 'count', 'label': 'Paid', 'record_nav': False,
                                       'breakdown_columns': [{'column': 'date', 'title': 'Paid on'}]}],
        ))['reports'][0]  # fmt: skip
        self.assertEqual(self.draw([report]), [])
        self.assertEqual(self.drawn_rows(report)[1:], [['Mar 2026', '2'], ['Feb 2026', '0'], ['Jan 2026', '1']])
        read = existing.read(self.user, report.pk)
        repeat = read['repeat_rows'][0]
        self.assertEqual([repeat[key] for key in ('row', 'field', 'period', 'label_format', 'show_blanks', 'limit')],
                         [2, 'date', 'month', '%b %Y', True, 12])  # fmt: skip
        cell = read['cells'][1][1]
        self.assertEqual((cell['label'], cell['record_nav']), ('Paid', False))
        self.assertEqual(cell['breakdown_columns'], [{'column': 'date', 'title': 'Paid on'}])
        self.assertEqual(kinds.get('multi').losses(MultiValueReport.objects.get(pk=report.pk)), [])

    def test_a_row_repeats_per_value_across_report_types(self):
        report = self.build(self.grid(
            {'row': 2, 'field': 'company__name'},
            [{'text': '{{ value }}'}, {'value': 'count', 'held_query': 'Paid'},
             {'value': 'count', 'report_type': 'company', 'repeat_field': 'name'}],
            held_queries=[{'name': 'Paid', 'filters': [RECEIVED]}],
        ))['reports'][0]  # fmt: skip
        self.assertEqual(self.draw([report]), [])
        self.assertEqual(self.drawn_rows(report)[1:], [['Acme', '1', '1'], ['Apex', '1', '1']])
        read = existing.read(self.user, report.pk)
        self.assertEqual(read['held_queries'][0]['name'], 'Paid')
        self.assertNotIn('period', read['repeat_rows'][0])
        self.assertEqual((read['cells'][1][1]['held_query'], read['cells'][1][2]['repeat_field']), ('Paid', 'name'))

    def test_every_repeat_field_offered_draws(self):
        for field in ReportTypeCatalogue('payment').repeat_fields:
            with self.subTest(field=field):
                made = self.build(self.grid({'row': 2, 'field': field}, [{'text': '{{ value }}'}, {'value': 'count'}]))
                self.assertEqual(self.draw(made['reports']), [])

    def test_a_repeating_row_that_fails_is_a_problem(self):
        made = self.build(self.grid({'row': 2, 'field': 'date'}, [{'text': 'x'}, {'value': 'count'}]))
        MultiValueReport.objects.get(pk=made['reports'][0].pk).multivaluereportrow_set.update(group_field='gone')
        self.assertIn('By row: Row 2:', '\n'.join(self.draw(made['reports'])))

    def test_mistakes_are_explained(self):
        text = '\n'.join(self.errors(
            self.grid({'row': 2, 'field': 'company__name', 'period': 'month', 'limit': 0},
                      [{'equation': 'A1 + 1'}, {'value': 'count', 'report_type': 'company', 'held_query': 'Nope'}]),
            self.grid({'row': 9, 'field': 'date'}, [{'text': 'x'}, {'value': 'count', 'repeat_field': 'date'}]),
            self.grid({'row': 2, 'field': 'currency_amount'}, [{'text': 'x'}]),
            self.grid({'row': 2, 'field': 'date', 'label_format': '<b>'}, [{'text': 'x'}]),
        ))  # fmt: skip
        for expected in (
            'period is for a date field',
            'limit must be a whole number',
            'a grid with a repeating row cannot have equations',
            'held_query "Nope" is not one of its held_queries',
            'so it needs repeat_field',
            'row must be one of its 2 rows',
            'repeat_field is for a cell in a repeating row',
            'field "currency_amount" is not one of the repeat_fields',
            'label_format is strftime codes',
        ):
            self.assertIn(expected, text)
