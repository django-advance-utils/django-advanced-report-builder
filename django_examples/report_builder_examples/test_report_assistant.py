"""The report assistant's helpers: the catalogue, the plan checks, the builder and the render check.

No model is called here, and none is needed: a plan is what a model would hand back, and everything from there --
checking it, building it and drawing what was built -- runs for real against the example app's report types.

They run on Django's own test database: python manage.py test report_builder_examples
"""

import datetime
import json
from urllib.parse import urlencode

from django.db import transaction
from django.test import TestCase, override_settings

from advanced_report_builder.ai import builder, existing, plan, verify
from advanced_report_builder.ai.catalogue import CatalogueError, ReportTypeCatalogue, report_types
from advanced_report_builder.ai.host import ReportAssistantHost, get_host, reset_host
from advanced_report_builder.models import (
    BarChartReport,
    Dashboard,
    DashboardReport,
    KanbanReportLane,
    Report,
    ReportQuery,
    ReportTag,
    TableReport,
)
from advanced_report_builder.utils import split_attr
from report_builder_examples.import_data import import_report_types
from report_builder_examples.models import Company, Payment, UserProfile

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
        with self.assertRaisesMessage(CatalogueError, 'is not a whole number'):
            self.rule(filter_id='importance', operator='equal', value='lots')
        with self.assertRaisesMessage(CatalogueError, 'needs a value'):
            self.rule(filter_id='name', operator='equal', value='')
        with self.assertRaisesMessage(CatalogueError, 'is not a filter of'):
            self.rule(filter_id='nothing', operator='equal', value='x')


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
        self.assertIn('colour are for tiles only', '\n'.join(self.errors(table(colour='#FF0000'))))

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
        self.assertEqual(existing.find(self.user, 'mine')['dashboards'][0]['layout'][0]['report_id'], self.report.pk)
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
                        'decimal_places': 2,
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
                'decimal_places': '2',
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
        self.assertIn("are for a table's columns only", text)
        self.assertIn('page_length are for tables only', text)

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
        self.assertEqual(self.attributes(report, 'currency_amount'), {'annotations_type': '1'})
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
        self.assertIn('after_column "nothing" is not a column of the table', text)
        self.assertIn('would take them all out', text)


class SharedColumnTests(AssistantTestBase):
    def test_looking_at_a_related_column_leaves_other_report_types_alone(self):
        """A column the report builder reaches on a related model is that model's own: looking at one must not change
        it for the next report type that reaches the same model."""
        ReportTypeCatalogue('company').column_kind('companyinformation__company_value')
        self.assertIn('company__companyinformation__company_value', ReportTypeCatalogue('contract').columns)
