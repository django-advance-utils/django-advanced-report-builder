import datetime
import json
from unittest import mock

from django.apps import apps
from django.db import models
from django.db.models import Count, F, Q
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.utils.safestring import SafeData
from django_datatables.columns import ColumnBase
from django_datatables.datatables import DatatableTable
from django_modals.modals import Modal

from advanced_report_builder.columns import ReverseForeignKeyStrColumn, prefixed_condition
from advanced_report_builder.duplicate import DuplicateReport
from advanced_report_builder.exceptions import ReportError
from advanced_report_builder.field_access import (
    check_filter_path,
    clear_offered_paths,
    offered_field_paths,
)
from advanced_report_builder.globals import (
    ANNOTATION_CHOICE_COUNT,
    REVERSE_FOREIGN_KEY_ANNOTATION_BOOLEAN_ARRAY,
    REVERSE_FOREIGN_KEY_ANNOTATION_BOOLEAN_XOR,
    REVERSE_FOREIGN_KEY_ANNOTATION_DATE_ARRAY,
    REVERSE_FOREIGN_KEY_ANNOTATION_DATE_MAX,
    REVERSE_FOREIGN_KEY_ANNOTATION_DATE_MIN,
)
from advanced_report_builder.models import Report, SingleValueReport
from advanced_report_builder.report_builder import ReportBuilderFields
from advanced_report_builder.signals import report_duplicated
from advanced_report_builder.utils import encode_attribute
from advanced_report_builder.views.datatables.modal import TableFieldModal
from advanced_report_builder.views.datatables.utils import TableUtilsMixin
from advanced_report_builder.views.modals_base import QueryBuilderModalBaseMixin
from report_builder_examples.models import Company, Contract, Person


# Declared here rather than in models.py, so they have no migration and no table: working out the offered paths
# never queries the database.
class InheritedParent(models.Model):
    name = models.CharField(max_length=10)

    class Meta:
        app_label = 'report_builder_examples'

    class ReportBuilder(ReportBuilderFields):
        title = 'Inherited parent'
        colour = '#ffffff'
        # Named from the parent's side: they resolve from InheritedParent but not from InheritedChild, which
        # inherits this ReportBuilder.
        fields = ['name', 'inheritedchild__extra']


class InheritedChild(InheritedParent):
    extra = models.CharField(max_length=10)

    class Meta:
        app_label = 'report_builder_examples'


class InheritedReportBuilderTests(SimpleTestCase):
    """A multi-table child drawn with its parent's ReportBuilder offers what it can reach and refuses the rest."""

    def setUp(self):
        clear_offered_paths()
        self.addCleanup(clear_offered_paths)

    def test_the_child_offers_the_fields_it_can_reach(self):
        paths = offered_field_paths(InheritedChild, InheritedChild.ReportBuilder)
        self.assertIn('name', paths)
        self.assertNotIn('inheritedchild__extra', paths)

    def test_the_child_can_be_filtered_on_a_field_it_can_reach(self):
        check_filter_path(InheritedChild, 'name')

    def test_the_child_refuses_a_filter_on_the_parents_accessor(self):
        with self.assertRaises(ReportError):
            check_filter_path(InheritedChild, 'inheritedchild__extra')

    def test_the_parent_still_offers_both(self):
        paths = offered_field_paths(InheritedParent, InheritedParent.ReportBuilder)
        self.assertIn('name', paths)
        self.assertIn('inheritedchild__extra', paths)


def rule(field, operator='equal', value='x', rule_id=None, data_type='string'):
    return {'id': rule_id or field, 'field': field, 'type': data_type, 'operator': operator, 'value': value}


def column_filter(*rules):
    """A reverse foreign key column's settings as its window saves them, with its own filter of ``rules``."""
    query = {'condition': 'AND', 'rules': list(rules), 'valid': True}
    return f'has_filter-1-filter-{encode_attribute(json.dumps(query))}'


class ReverseForeignKeyColumnFilterTests(TestCase):
    """A reverse foreign key column's own filter: a company's contracts, filtered to some of them.

    Its rules are written against the contract, the model its relation leads to from the model the column is on.
    Reached through an include -- the company's column on a person report -- that model is the company, not the
    report's, and the filter has to be led there from the person, as the column's field is.
    """

    @classmethod
    def setUpTestData(cls):
        cls.company = Company.objects.create(name='Acme')
        cls.empty = Company.objects.create(name='Empty')
        cls.person = Person.objects.create(company=cls.company, first_name='Ann', surname='Smith')
        # 2 Jan 2023 was a Monday (week_day 2), 3 Jan a Tuesday.
        cls.alpha = cls.contract(
            notes='alpha',
            start_date=datetime.date(2023, 1, 2),
            end_date=datetime.date(2023, 1, 2),
            valid=True,
            temperature=2,
            amount=5,
        )
        cls.beta = cls.contract(
            notes='beta', start_date=datetime.date(2023, 1, 3), end_date=datetime.date(2023, 2, 1), amount=7
        )
        Contract.objects.filter(pk=cls.alpha.pk).update(created=datetime.datetime(2023, 1, 2, tzinfo=datetime.UTC))
        Contract.objects.filter(pk=cls.beta.pk).update(created=datetime.datetime(2023, 3, 4, tzinfo=datetime.UTC))

    @classmethod
    def contract(cls, **kwargs):
        kwargs.setdefault('amount', 1)
        return Contract.objects.create(company=cls.company, **kwargs)

    def table(self, base_model, field, data_attr):
        """A table of ``base_model`` with the one column, built as a table report builds it."""
        table = DatatableTable('report', model=base_model)
        TableUtilsMixin().process_query_results(
            report_builder_class=base_model.ReportBuilder,
            table=table,
            base_model=base_model,
            fields_used=set(),
            fields_map={},
            table_fields=[{'field': field, 'title': 'Contracts', 'data_attr': data_attr}],
        )
        (column,) = [column for column in table.columns if getattr(column, 'annotations', None)]
        return table, column

    def cell(self, base_model, field, data_attr, pk):
        """The column's value for row ``pk``, read from the table's own query."""
        table, column = self.table(base_model, field, data_attr)
        (key,) = column.annotations
        return table.get_query().filter(pk=pk).values_list(key, flat=True).get()

    def company_cell(self, *rules, field='contract_notes', extra=''):
        return self.cell(Company, field, column_filter(*rules) + extra, self.company.pk)

    def person_cell(self, *rules, field='contract_notes', extra=''):
        return self.cell(Person, f'company__{field}', column_filter(*rules) + extra, self.person.pk)

    def test_on_its_own_models_report_it_filters_the_contracts(self):
        self.assertEqual('alpha', self.company_cell(rule('notes', value='alpha')))

    def test_through_an_include_it_filters_the_contracts(self):
        """It used to resolve ``contract`` on the person, which has none, and refuse the whole report; then to be
        checked on the contract but run from the person without the include's path, and fail the query."""
        self.assertEqual('beta', self.person_cell(rule('notes', value='beta')))

    def test_a_field_the_contract_does_not_offer_is_refused(self):
        with self.assertRaises(ReportError):
            self.person_cell(rule('created', value='2023-01-02', data_type='date'))

    def test_field_vs_field_compares_two_fields_of_the_contract(self):
        """The compared field is offered by the column's own query builder, so it is the contract's too."""
        same_day = rule('start_date', value='end_date', rule_id='start_date__field_vs_field')

        self.assertEqual('alpha', self.company_cell(same_day))
        self.assertEqual('alpha', self.person_cell(same_day))
        self.assertEqual('beta', self.person_cell({**same_day, 'operator': 'not_equal'}))

    def test_field_vs_field_compares_with_the_field_a_column_id_names(self):
        """The rule saves the compared column's id: ``currency_amount`` is the field ``amount``. It was put into
        the query as written, and failed it."""
        same_amount = rule(
            'amount', value='currency_amount', rule_id='currency_amount__field_vs_field', data_type='integer'
        )

        self.assertEqual(['alpha', 'beta'], sorted(self.person_cell(same_amount).split(', ')))
        self.assertIsNone(self.person_cell({**same_amount, 'operator': 'not_equal'}))

    def test_a_compared_field_the_contract_does_not_offer_is_refused(self):
        with self.assertRaises(ReportError):
            self.person_cell(rule('start_date', value='created', rule_id='start_date__field_vs_field'))

    def test_a_day_of_week_rule_filters_rather_than_being_dropped(self):
        """A column's filter has no query to annotate, so the day is a lookup. The window saves the day as text."""
        monday = rule('start_date', value='2', rule_id='start_date__variable_day')

        self.assertEqual('alpha', self.person_cell(monday))
        self.assertEqual('beta', self.person_cell({**monday, 'operator': 'not_equal'}))

    def test_a_filter_saved_with_nothing_in_it_shows_every_contract(self):
        """A window saved while its query builder could not load stores ``has_filter-1`` and no filter. It used
        to fail the report with a KeyError."""
        cell = self.cell(Person, 'company__contract_notes', 'has_filter-1', self.person.pk)

        self.assertEqual(['alpha', 'beta'], sorted(cell.split(', ')))

    def test_an_empty_rule_group_is_no_filter(self):
        self.assertEqual(['alpha', 'beta'], sorted(self.person_cell().split(', ')))

    def test_a_bool_column_through_an_include(self):
        beta = rule('notes', value='beta')

        self.assertIs(False, self.person_cell(beta, field='contract_valid', extra='-annotations_type-1'))
        self.assertEqual(
            [False],
            self.person_cell(
                beta, field='contract_valid', extra=f'-annotations_type-{REVERSE_FOREIGN_KEY_ANNOTATION_BOOLEAN_ARRAY}'
            ),
        )
        self.assertIs(
            True,
            self.person_cell(
                rule('notes', value='alpha'),
                field='contract_valid',
                extra=f'-annotations_type-{REVERSE_FOREIGN_KEY_ANNOTATION_BOOLEAN_XOR}',
            ),
        )

    def test_a_choice_column_through_an_include(self):
        self.assertEqual([2], self.person_cell(rule('notes', value='alpha'), field='contract_temperature'))

    def test_a_choice_column_shows_nothing_for_a_row_with_no_matching_contract(self):
        """A filtered aggregate over no rows is NULL, not an empty list, and the cell used to fail on it."""
        table, column = self.table(Company, 'contract_temperature', column_filter(rule('notes', value='alpha')))
        (key,) = column.annotations
        values = table.get_query().filter(pk=self.empty.pk).values(key).get()
        column.setup_results(None, {})

        self.assertEqual('', column.row_result({column.field: values[key]}, None))

    def test_a_date_column_through_an_include(self):
        beta = rule('notes', value='beta')
        for annotations_type, expected in (
            (REVERSE_FOREIGN_KEY_ANNOTATION_DATE_ARRAY, [self.beta_created()]),
            (REVERSE_FOREIGN_KEY_ANNOTATION_DATE_MIN, self.beta_created()),
            (REVERSE_FOREIGN_KEY_ANNOTATION_DATE_MAX, self.beta_created()),
        ):
            with self.subTest(annotations_type=annotations_type):
                cell = self.person_cell(beta, field='contract_created', extra=f'-annotations_type-{annotations_type}')

                self.assertEqual(expected, cell)

    def test_a_date_min_or_max_is_of_the_filtered_contracts(self):
        """They were given the filter under a name the aggregate does not take, and showed every contract's."""
        alpha = rule('notes', value='alpha')
        alpha_created = Contract.objects.get(pk=self.alpha.pk).created

        cell = self.company_cell(
            alpha, field='contract_created', extra=f'-annotations_type-{REVERSE_FOREIGN_KEY_ANNOTATION_DATE_MAX}'
        )

        self.assertEqual(alpha_created, cell)

    def beta_created(self):
        return Contract.objects.get(pk=self.beta.pk).created

    def test_a_host_column_that_leads_the_filter_itself_is_not_led_twice(self):
        """A host's columns can grow an annotation's filter by ``model_path`` as well as its field. The column sets
        its annotation with ``model_path`` blanked, so the host has nothing left to grow."""

        class HostColumn(ReverseForeignKeyStrColumn):
            def _set_annotations(self, value):
                if self.model_path:
                    for expression in value.values():
                        expression.filter = prefixed_condition(expression.filter, self.model_path)
                return super()._set_annotations(value)

        column = HostColumn(
            column_name='contract_notes',
            field_name='contract__notes',
            report_builder_class_name='report_builder_examples.Contract.ReportBuilder',
        )
        column.model_path = 'company__'
        column.setup_annotations(delimiter_type=1, sub_filter=Q(contract__notes='beta'), field_name='notes_1')

        ((key, annotation),) = column.annotations.items()
        self.assertEqual('company__notes_1', key)
        self.assertEqual('beta', Person.objects.annotate(**{key: annotation}).values_list(key, flat=True).get())


class ReverseForeignKeyColumnFilterPathTests(SimpleTestCase):
    """How the column's filter is led from the report's model to the column's own."""

    @staticmethod
    def column(model_path):
        return mock.Mock(model_path=model_path)

    def test_the_column_model_follows_the_include(self):
        self.assertIs(
            Company, TableUtilsMixin.column_model(base_model=Person, col_type_override=self.column('company__'))
        )
        self.assertIs(Company, TableUtilsMixin.column_model(base_model=Company, col_type_override=self.column('')))

    def test_a_path_that_leads_nowhere_is_a_report_error(self):
        for base_model, model_path in ((Person, 'surname__'), (Person, 'nothing__'), (None, 'company__')):
            with self.subTest(model_path=model_path), self.assertRaises(ReportError):
                TableUtilsMixin.column_model(base_model=base_model, col_type_override=self.column(model_path))

    def test_negation_nesting_and_compared_fields_are_led_from_the_include(self):
        condition = ~(Q(contract__notes='x') | Q(contract__start_date=F('contract__end_date')))

        prefixed = prefixed_condition(condition, 'company__')

        self.assertEqual(
            ~(Q(company__contract__notes='x') | Q(company__contract__start_date=F('company__contract__end_date'))),
            prefixed,
        )

    def test_a_value_is_led_only_when_it_names_a_field(self):
        condition = Q(contract__start_date__range=('2023-01-01', '2023-02-01'), contract__notes__in=['a', 'b'])

        prefixed = prefixed_condition(condition, 'company__')

        self.assertEqual(
            Q(
                company__contract__start_date__range=('2023-01-01', '2023-02-01'),
                company__contract__notes__in=['a', 'b'],
            ),
            prefixed,
        )


class QueryBuilderFieldsTests(SimpleTestCase):
    @staticmethod
    def offered(base_model, query_builder_filters, report_builder_class):
        query_builder_filters.extend([{'id': 'notes'}, {'id': 'start_date'}, {'id': 'notes'}])

    def test_a_field_offered_twice_is_offered_once(self):
        """The query builder refuses a list with an id in it twice and draws nothing."""
        picker = QueryBuilderModalBaseMixin()
        with mock.patch.object(picker, '_get_query_builder_fields', side_effect=self.offered):
            fields = picker.get_query_builder_fields(base_model=Contract, report_builder_class=Contract.ReportBuilder)

        self.assertEqual(['notes', 'start_date'], [field['id'] for field in fields])

    def test_the_column_window_offers_each_field_once(self):
        window = TableFieldModal.__new__(TableFieldModal)
        with (
            mock.patch.object(TableFieldModal, '_get_query_builder_fields', side_effect=self.offered),
            mock.patch.object(TableFieldModal, 'command_response', side_effect=lambda name, data: data, create=True),
        ):
            data = window.ajax_get_query_builder_fields(
                field_auto_id='1', report_builder_class_name='report_builder_examples.Contract.ReportBuilder'
            )

        self.assertEqual(['notes', 'start_date'], [field['id'] for field in json.loads(data)])


class ReportTypeIconTests(SimpleTestCase):
    """A report type's icon is the markup its class declares, marked safe.

    The Reports list draws it in its icon column; a table escaping its cells (django-advanced-datatables 2.1.0,
    ``DATATABLES_ESCAPE_CELLS``) would show an unmarked one as its tags."""

    def test_every_report_types_icon_is_marked(self):
        report_types = [
            model
            for model in apps.get_app_config('advanced_report_builder').get_models()
            if issubclass(model, Report) and model is not Report
        ]
        self.assertTrue(report_types)
        for model in report_types:
            with self.subTest(report_type=model.__name__):
                icon = Report(instance_type=model._meta.model_name).get_output_type_icon()

                self.assertIsInstance(icon, SafeData)
                self.assertEqual(model.report_type_icon, icon)

    def test_a_report_of_no_known_type_has_the_base_icon_marked(self):
        icon = Report(instance_type='nosuchreport').get_output_type_icon()

        self.assertIsInstance(icon, SafeData)
        self.assertEqual(Report.report_type_icon, icon)


class RelatedColumnSeriesTests(TestCase):
    """A chart's series, or a column with its own filter, on a related column worked out by the database."""

    def test_its_field_is_the_name_its_value_goes_by(self):
        company = Company.objects.create(name='Acme')
        for name, amount in (('A', 100), ('B', 50)):
            Contract.objects.create(company=company, notes=name, amount=amount)
        column = ColumnBase(
            column_name='contracts', model_path='company__', annotations={'contracts': Count('contract')}
        )
        fields = []
        TableUtilsMixin().get_number_field(
            annotations_type=0,
            append_annotation_query=True,
            index='0_0',
            table_field={'field': 'company__contracts', 'title': 'Contracts'},
            data_attr={},
            fields=fields,
            col_type_override=column,
            extra_filter=Q(notes='A'),
        )
        (series,) = fields
        self.assertEqual(series.field, 'company__contracts_0_0')
        found = Contract.objects.annotate(**series.annotations).values_list('notes', series.field)
        self.assertEqual(dict(found), {'A': 2, 'B': 0})

    def test_a_related_field_is_counted(self):
        company = Company.objects.create(name='Acme', importance=3)
        for notes in ('A', 'B'):
            Contract.objects.create(company=company, notes=notes, amount=1)
        for only, count in ((None, 2), (Q(notes='A'), 1)):
            with self.subTest(only=only):
                fields = []
                TableUtilsMixin().get_number_field(
                    annotations_type=ANNOTATION_CHOICE_COUNT,
                    append_annotation_query=False,
                    index=0,
                    table_field={'field': 'company__importance', 'title': 'Importance'},
                    data_attr={},
                    fields=fields,
                    col_type_override=ColumnBase(column_name='company__importance', field='importance'),
                    extra_filter=only,
                )
                (column,) = fields
                found = Contract.objects.values('company').annotate(**column.annotations).values_list(column.field)
                self.assertEqual(list(found), [(count,)])


class NotAReportModal(QueryBuilderModalBaseMixin, Modal):
    permission_name = 'report_builder_examples:not_a_report'
    edits_reports = False


class AReportsModal(NotAReportModal):
    edits_reports = True


@override_settings(
    DJANGO_ADVANCED_PERMISSION_CHECK='report_builder_examples.test_dashboard_features.deny_edit_reports'
)
class NotAReportsModalTests(SimpleTestCase):
    def test_a_modal_that_edits_something_else_does_not_ask_to_edit_reports(self):
        for modal, allowed in ((NotAReportModal, True), (AReportsModal, False)):
            with self.subTest(modal=modal.__name__):
                view = modal()
                view.request = RequestFactory().get('/')
                self.assertEqual(bool(view.modal_permission()), allowed)
                self.assertEqual(bool(modal.view_permission(view.request, None)), allowed)


class ReportDuplicatedTests(TestCase):
    def test_a_copy_is_announced_with_its_original(self):
        heard = []

        def hear(sender, report, new_report, **_kwargs):
            heard.append((sender, report.pk, new_report.pk))

        report_duplicated.connect(hear)
        self.addCleanup(report_duplicated.disconnect, hear)
        report = SingleValueReport.objects.create(name='Doors', single_value_type=1)
        copy = DuplicateReport().duplicate(report=Report.objects.get(pk=report.pk))
        self.assertEqual(heard, [(SingleValueReport, report.pk, copy.pk)])
