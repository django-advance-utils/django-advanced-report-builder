import copy

from django.contrib.humanize.templatetags.humanize import intcomma
from django.contrib.postgres.aggregates import ArrayAgg, BoolAnd, BoolOr, StringAgg
from django.db.models import BooleanField, Count, F, Max, Min, Q
from django.db.models.functions import Cast
from django_datatables.columns import (
    ColumnBase,
    ColumnLink,
    CurrencyColumn,
    CurrencyPenceColumn,
    ManyToManyColumn,
    NoHeadingColumn,
)
from django_datatables.helpers import DUMMY_ID, get_url, render_replace
from django_datatables.model_def import DatatableModel

from advanced_report_builder.field_access import checks_suspended
from advanced_report_builder.globals import (
    DATE_FORMAT_TYPE_DD_MM_YY_SLASH,
    DATE_FORMAT_TYPES_DJANGO_FORMAT,
    REVERSE_FOREIGN_KEY_ANNOTATION_BOOLEAN_AND,
    REVERSE_FOREIGN_KEY_ANNOTATION_BOOLEAN_ARRAY,
    REVERSE_FOREIGN_KEY_ANNOTATION_BOOLEAN_XOR,
    REVERSE_FOREIGN_KEY_ANNOTATION_DATE_ARRAY,
    REVERSE_FOREIGN_KEY_ANNOTATION_DATE_MAX,
    REVERSE_FOREIGN_KEY_ANNOTATION_DATE_MIN,
    REVERSE_FOREIGN_KEY_DELIMITER_COMMA,
    REVERSE_FOREIGN_KEY_DELIMITER_VALUES,
)
from advanced_report_builder.restrict import restrict_queryset


class ReportBuilderDateColumn(ColumnBase):
    def __init__(self, *, date_format=None, **kwargs):
        if not self.initialise(locals()):
            return
        super().__init__(**kwargs)
        if date_format:
            self.date_format = date_format
        else:
            self.date_format = '%d/%m/%Y'

    def row_result(self, data, _page_data):
        try:
            date = data[self.field].strftime(self.date_format)
            return date
        except AttributeError:
            return ''


class ReportBuilderNumberColumn(ColumnBase):
    #: The currency sign of a number that is money (a maths column's), which also groups its thousands.
    prefix = ''

    def __init__(self, *, decimal_places=0, trim_zeros=True, **kwargs):
        if not self.initialise(locals()):
            return
        super().__init__(**kwargs)
        self.decimal_places = f'{{:.{decimal_places}f}}'
        self.trim_zeros = trim_zeros

    def row_result(self, data, _page_data):
        number = data.get(self.field)
        if number is None:
            return ''
        else:
            number = self.decimal_places.format(number)
        if self.trim_zeros and '.' in number:
            number = number.rstrip('0').rstrip('.')
        return f'{self.prefix}{intcomma(number)}' if self.prefix else number


class ReportBuilderCurrencyPenceColumn(CurrencyPenceColumn):
    currency_prefix = ''

    def row_result(self, data, _page_data):
        try:
            value = intcomma(f'{data[self.field] / 100.0:.2f}')
            return f'{self.currency_prefix}{value}' if self.currency_prefix else value
        except (KeyError, TypeError):
            return '0.00'


class ReportBuilderCurrencyColumn(CurrencyColumn):
    currency_prefix = ''

    def row_result(self, data, _page_data):
        try:
            value = intcomma(f'{data[self.field]:.2f}')
            return f'{self.currency_prefix}{value}' if self.currency_prefix else value
        except (KeyError, TypeError):
            return '0.00'


class ArrowColumn(NoHeadingColumn):
    def __init__(self, **kwargs):
        if not self.initialise(locals()):
            return
        kwargs['render'] = [{'html': '<i class="fa fa-angle-right fa-2x"></i>', 'function': 'Html'}]
        kwargs['width'] = '10px'
        super().__init__(**kwargs)


class ColourColumn(ColumnBase):
    def __init__(self, **kwargs):
        if not self.initialise(locals()):
            return
        kwargs['render'] = [
            render_replace(
                html='<span style="display: inline-block; width: 60px; height: 15px;'
                ' background-color: #%1%; vertical-align: middle;"></span>',
                column=kwargs['column_name'],
            )
        ]
        super().__init__(**kwargs)


class FilterForeignKeyColumn(ColumnBase):
    def view_request(self):
        """The request of the view this column's table belongs to, when it has one."""
        table = getattr(self, 'table', None)
        view = getattr(table, 'view', None)
        return getattr(view, 'request', None)

    def get_query_options(self):
        # Only the values in rows this user may see: the list itself would otherwise show the rest.
        values = (
            restrict_queryset(self.model.objects.all(), self.view_request())
            .distinct(self.field)
            .order_by(self.field)
            .values_list(self.field, flat=True)
        )
        return {v: v for v in values if v}


def prefixed_condition(condition, prefix):
    """``condition`` led to from further back by ``prefix``: each lookup, and each field it compares with.

    A ``Q``'s children are ``(lookup, value)`` pairs or more ``Q``s; a value is left alone unless it names a field
    (a plain ``F``).
    """
    if not prefix or condition is None:
        return condition
    prefixed = copy.copy(condition)
    prefixed.children = []
    for child in condition.children:
        if isinstance(child, Q):
            prefixed.children.append(prefixed_condition(child, prefix))
        else:
            lookup, value = child
            if type(value) is F:
                value = F(prefix + value.name)
            prefixed.children.append((prefix + lookup, value))
    return prefixed


class ReverseForeignKeyAnnotationMixin:
    """A reverse foreign key column's aggregate, written at the column's ``model_path``.

    Reached through an include, the aggregate's field and its own filter are both written against the column's
    model, so both need the include's path. The column adds it to both here and sets the annotation with
    ``model_path`` blanked, so the annotations setter -- the datatables library's, or a host app's own -- has
    nothing left to add: it grows an aggregate's field but not its ``filter``, and a host's that grows both would
    otherwise grow them twice.
    """

    def set_path_annotation(self, field_name, aggregate, sub_filter):
        """``aggregate(field path, filter)`` as the column's annotation, named ``field_name`` at its path."""
        model_path = self.model_path or ''
        expression = aggregate(model_path + self.field_name, prefixed_condition(sub_filter, model_path))
        self.model_path = ''
        try:
            self.annotations = {model_path + field_name: expression}
        finally:
            self.model_path = model_path


class ReverseForeignKeyStrColumn(ReverseForeignKeyAnnotationMixin, ColumnBase):
    def __init__(self, field_name, report_builder_class_name, **kwargs):
        if not self.initialise(locals()):
            return
        super().__init__(**kwargs)
        self.field_name = field_name
        self.report_builder_class_name = report_builder_class_name

    def setup_annotations(self, delimiter_type=None, sub_filter=None, field_name=None):
        if field_name is None:
            field_name = self.field_name
        delimiter = REVERSE_FOREIGN_KEY_DELIMITER_VALUES[delimiter_type]

        self.set_path_annotation(
            field_name,
            lambda path, condition: StringAgg(path, delimiter=delimiter, distinct=True, filter=condition),
            sub_filter,
        )


class ReverseForeignKeyBoolColumn(ReverseForeignKeyAnnotationMixin, ColumnBase):
    def __init__(self, field_name, report_builder_class_name, **kwargs):
        if not self.initialise(locals()):
            return
        super().__init__(**kwargs)
        self.field_name = field_name
        self.report_builder_class_name = report_builder_class_name

    def setup_annotations(self, annotations_type, sub_filter=None, field_name=None):
        if field_name is None:
            field_name = self.field_name

        if annotations_type == REVERSE_FOREIGN_KEY_ANNOTATION_BOOLEAN_XOR:
            aggregate = lambda path, condition: BoolOr(Cast(path, BooleanField()), filter=condition)  # noqa: E731
        elif annotations_type == REVERSE_FOREIGN_KEY_ANNOTATION_BOOLEAN_AND:
            aggregate = lambda path, condition: BoolAnd(Cast(path, BooleanField()), filter=condition)  # noqa: E731
        elif annotations_type == REVERSE_FOREIGN_KEY_ANNOTATION_BOOLEAN_ARRAY:
            aggregate = lambda path, condition: ArrayAgg(path, distinct=True, filter=condition)  # noqa: E731
        else:
            return
        self.set_path_annotation(field_name, aggregate, sub_filter)


class ReverseForeignKeyChoiceColumn(ReverseForeignKeyAnnotationMixin, ColumnBase):
    def __init__(self, field_name, report_builder_class_name, **kwargs):
        if not self.initialise(locals()):
            return
        self.field_name = field_name
        self.choices = None
        self.report_builder_class_name = report_builder_class_name
        self.delimiter_type = REVERSE_FOREIGN_KEY_DELIMITER_COMMA
        super().__init__(**kwargs)

    def setup_results(self, request, all_results):
        _, django_field, _ = DatatableModel.get_setup_data(self.model, self.field_name)
        self.choices = {c[0]: c[1] for c in django_field.choices}

    def row_result(self, data, _page_data):
        results = []
        # A filtered aggregate over no matching rows is NULL, not an empty array.
        for x in data.get(self.field) or []:
            results.append(self.choices.get(x, ''))
        delimiter = REVERSE_FOREIGN_KEY_DELIMITER_VALUES[self.delimiter_type]
        return delimiter.join(results)

    def setup_annotations(self, delimiter_type=None, sub_filter=None, field_name=None):
        if field_name is None:
            field_name = self.field_name
        self.delimiter_type = delimiter_type
        self.set_path_annotation(
            field_name, lambda path, condition: ArrayAgg(path, distinct=True, filter=condition), sub_filter
        )


class ReverseForeignKeyDateColumn(ReverseForeignKeyAnnotationMixin, ColumnBase):
    def __init__(self, field_name, report_builder_class_name, **kwargs):
        if not self.initialise(locals()):
            return
        super().__init__(**kwargs)
        self.field_name = field_name
        self.report_builder_class_name = report_builder_class_name
        self.delimiter_type = REVERSE_FOREIGN_KEY_DELIMITER_COMMA
        self.date_format_type = DATE_FORMAT_TYPE_DD_MM_YY_SLASH
        self.annotations_type = REVERSE_FOREIGN_KEY_ANNOTATION_DATE_ARRAY

    def setup_annotations(
        self,
        delimiter_type=None,
        date_format_type=None,
        annotations_type=None,
        sub_filter=None,
        field_name=None,
    ):
        if field_name is None:
            field_name = self.field_name
        self.delimiter_type = delimiter_type
        self.date_format_type = date_format_type
        self.annotations_type = annotations_type

        if annotations_type == REVERSE_FOREIGN_KEY_ANNOTATION_DATE_ARRAY:
            aggregate = lambda path, condition: ArrayAgg(path, distinct=True, filter=condition)  # noqa: E731
        elif annotations_type == REVERSE_FOREIGN_KEY_ANNOTATION_DATE_MIN:
            aggregate = lambda path, condition: Min(path, filter=condition)  # noqa: E731
        elif annotations_type == REVERSE_FOREIGN_KEY_ANNOTATION_DATE_MAX:
            aggregate = lambda path, condition: Max(path, filter=condition)  # noqa: E731
        else:
            return
        self.set_path_annotation(field_name, aggregate, sub_filter)

    def row_result(self, data, _page_data):
        field = self.field
        if isinstance(field, list):
            field = field[-1]
        try:
            date_formate_type_str = DATE_FORMAT_TYPES_DJANGO_FORMAT[self.date_format_type]
            results = []
            date_values = data[field]
            if date_values is None:
                return ''
            if isinstance(date_values, list):
                for value in date_values:
                    results.append(value.strftime(date_formate_type_str))
                delimiter = REVERSE_FOREIGN_KEY_DELIMITER_VALUES[self.delimiter_type]
                return delimiter.join(results)
            else:
                return date_values.strftime(date_formate_type_str)
        except AttributeError:
            return ''


class ReportBuilderColumnLink(ColumnLink):
    """Sometimes you may want to have a report where the links don't work.
    This is used for when you have a wall board"""

    @property
    def url(self):
        return self._url

    def setup_link(self, link_css, link_html, new_tab=False):
        if self.enable_links():
            link_css = f' class="{link_css}"' if link_css else ''
            target = 'target="_blank" ' if new_tab else ''
            link = f'<a{link_css} {target}href="{self.url}">{{}}</a>'
        else:
            link = '{}'
        if isinstance(self.field, list | tuple):
            self.options['render'] = [
                render_replace(column=self.column_name + ':0', html=link.format(link_html), var='999999'),
                render_replace(column=self.column_name + ':1'),
            ]
        elif self.var not in link_html:
            self.options['render'] = [
                render_replace(column=self.link_ref_column, html=link.format(link_html), var='999999')
            ]
        else:
            self.options['render'] = [
                render_replace(column=self.column_name, html=link.format(link_html), var=self.var),
                render_replace(column=self.link_ref_column, var='999999'),
            ]

    @url.setter
    def url(self, url_name):
        # Working out the paths a report type offers builds its columns with no page to link to, and maybe no
        # urlconf to reverse with (a background task).
        if self.enable_links() and not checks_suspended():
            self._url = get_url(url_name)
        else:
            self._url = f'#?{DUMMY_ID}'

    def enable_links(self):
        if self.table and self.table.view is None:
            # A card's table has no view: it is told (KanbanView, CalendarView).
            return getattr(self.table, 'enable_links', True)
        return (
            not self.table
            or self.table.view.kwargs.get('enable_links')
            or getattr(self.table.view, 'enable_links', False)
        )


class RecordCountColumn(ColumnBase):
    def __init__(self, field=None, **kwargs):
        if 'annotations' not in kwargs:
            kwargs['annotations'] = {'record_count': Count(1)}
        if 'column_name' not in kwargs:
            kwargs['column_name'] = 'record_count'
        super().__init__(field, **kwargs)


class ReportBuilderManyToManyColumn(ManyToManyColumn):
    def __init__(self, *arg, **kwargs):
        if not self.initialise(locals()):
            return
        super().__init__(*arg, **kwargs)
        if self.model_path is not None:
            self.field = 'id'

    def row_result(self, data_dict, page_results):
        return page_results['m2m' + self.column_name].get(data_dict[self.model_path + 'id'], self.blank)
