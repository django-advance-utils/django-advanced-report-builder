import copy
import json
import operator

from django.core.exceptions import FieldDoesNotExist
from django.db.models import ExpressionWrapper, F, FloatField, Q, Value
from django.db.models.functions import NullIf
from django.template import Context, Template, TemplateSyntaxError
from django.utils.html import conditional_escape
from django.utils.safestring import SafeString, mark_safe
from django_datatables.columns import BooleanColumn, ColumnBase, CurrencyPenceColumn, DateColumn, DateTimeColumn
from django_datatables.helpers import render_replace
from django_datatables.plugins.column_totals import ColumnTotals

from advanced_report_builder.column_types import (
    CURRENCY_COLUMNS,
    DATE_FIELDS,
    LINK_COLUMNS,
    NUMBER_FIELDS,
    REVERSE_FOREIGN_KEY_BOOL_COLUMNS,
    REVERSE_FOREIGN_KEY_CHOICE_COLUMNS,
    REVERSE_FOREIGN_KEY_DATE_COLUMNS,
    REVERSE_FOREIGN_KEY_STR_COLUMNS,
)
from advanced_report_builder.columns import ReportBuilderDateColumn
from advanced_report_builder.exceptions import ReportError
from advanced_report_builder.field_access import check_field_path, check_mathematical_operand
from advanced_report_builder.globals import (
    ALIGNMENT_CHOICE_RIGHT,
    ALIGNMENT_CLASS,
    ANNOTATION_CHOICE_COUNT,
    ANNOTATION_CHOICE_NA,
    ANNOTATION_VALUE_FUNCTIONS,
    DATE_FORMAT_TYPE_DD_MM_YY_SLASH,
    DATE_FORMAT_TYPES_DJANGO_FORMAT,
    DATE_FORMAT_TYPES_MOMENT_FORMAT,
    PREFIX_TYPE_AUTOMATIC,
    PREFIX_TYPE_CUSTOM,
    PREFIX_TYPE_NONE,
    REVERSE_FOREIGN_KEY_ANNOTATION_BOOLEAN_XOR,
    REVERSE_FOREIGN_KEY_DELIMITER_COMMA,
)
from advanced_report_builder.restrict import restrict_queryset, restricted
from advanced_report_builder.utils import decode_attribute, split_attr
from advanced_report_builder.views.report_utils_mixin import ReportUtilsMixin
from advanced_report_builder.worked_out import separate_worked_out_columns

#: Each maths column: its two operands' names in the column's attributes, and what it does with them.
MATHS_COLUMNS = {
    'rb_addition': ('first_value_column', 'second_value_column', operator.add),
    'rb_subtraction': ('first_value_column', 'second_value_column', operator.sub),
    'rb_times': ('multiplicand_column', 'multiplier_column', operator.mul),
    'rb_division': ('numerator_column', 'denominator_column', operator.truediv),
    'rb_percentage': ('numerator_column', 'denominator_column', None),
}


def stable_order(query):
    """``query`` with the rows its own ordering leaves level always in the same order.

    The page sorts the rows it is given and keeps level ones (payments on the same day) as they came, and the
    database gives rows with no order in any: a row could change page, and the page's Totals, between loads."""
    built = query.query
    if built.is_sliced or built.distinct_fields:
        return query
    if built.group_by is None and not built.distinct:
        ordering = built.order_by or (built.get_meta().ordering if built.default_ordering else ())
        return query.order_by(*ordering, 'pk')
    # Ordering by a key that is not shown would split the groups. By all that is shown, only identical rows are level.
    return query.order_by(*built.order_by, *built.values_select, *built.annotation_select)


class ReportColumnTotals(ColumnTotals):
    """A Totals line for the page showing and, when the list has more than one page, a line below it for them all."""

    base_template = 'advanced_report_builder/datatables/column_totals.html'


class TableUtilsMixin(ReportUtilsMixin):
    date_field = ReportBuilderDateColumn
    column_totals_class = ReportColumnTotals

    def __init__(self, *args, **kwargs):
        self.table_report = None
        super().__init__(*args, **kwargs)

    def get_date_field(self, index, col_type_override, table_field, fields, table=None):
        data_attr = split_attr(table_field)
        field_name = table_field['field']
        date_format_type = data_attr.get('date_format')
        picked_format = bool(date_format_type) and int(date_format_type) != 0
        date_format_type = int(date_format_type) if date_format_type else self.get_default_date_format()

        date_format = DATE_FORMAT_TYPES_DJANGO_FORMAT.get(date_format_type)
        moment_format = DATE_FORMAT_TYPES_MOMENT_FORMAT.get(date_format_type)

        if table is not None and moment_format and hasattr(table, 'date_formats'):
            table.date_formats.add(moment_format)

        if int(data_attr.get('display_heading', 1)) == 0:
            display_heading = False
            title = ''
        else:
            display_heading = True
            title = table_field.get('title')

        annotations_value = int(data_attr.get('annotations_value', 0))
        if col_type_override and annotations_value == 0:
            col_type_override.table = None
            field = copy.deepcopy(col_type_override)
            if date_format:
                field.date_format = date_format
                if picked_format and isinstance(field, DateColumn):
                    # A datatables DateColumn formats with date_str and never reads date_format. Set only for a
                    # format picked for the column, so one left on Automatic keeps the column's own default.
                    date_str = date_format
                    if isinstance(field, DateTimeColumn):
                        # A DateTimeColumn adds the time itself: given a format with the time, it would show it twice.
                        date_str = date_str.removesuffix(' %H:%M')
                    field.date_str = date_str
            if title or not display_heading:
                field.title = title
            fields.append(field)
            return table_field['field']

        if col_type_override:
            field_name = col_type_override.field

        date_function_kwargs = {'title': title, 'date_format': date_format}

        if annotations_value != 0:
            new_field_name = f'{annotations_value}_{field_name}_{index}'
            new_field_name = new_field_name.replace('__', '_')
            function = ANNOTATION_VALUE_FUNCTIONS[annotations_value]
            date_function_kwargs['annotations_value'] = {new_field_name: function(field_name)}
            field_name = new_field_name

        date_function_kwargs.update({'field': field_name, 'column_name': field_name})

        field = self.date_field(**date_function_kwargs)
        if title or not display_heading:
            field.title = title
        fields.append(field)

        return field_name

    @staticmethod
    def get_link_field(table_field, fields, col_type_override):
        field_name = table_field['field']
        col_type_override.table = None
        field = copy.deepcopy(col_type_override)
        data_attr = split_attr(table_field)
        link_css = ''
        if 'link_css' in data_attr:
            link_css = decode_attribute(data_attr['link_css'])

        link_html = ''
        if 'link_html' in data_attr:
            link_html = decode_attribute(data_attr['link_html'])

        if link_css or link_html:
            field.setup_link(link_css=link_css, link_html=link_html)

        is_icon = data_attr.get('is_icon')
        if is_icon == '1':
            field.title = ''
            field.options['no_col_search'] = True
            field.column_defs['orderable'] = False
            field.column_defs['width'] = '10px'

        elif 'title' in table_field:
            field.title = table_field['title']
        fields.append(field)

        return field_name

    TRUNCATE_CLASS = 'rb-truncate-col'

    @classmethod
    def _merge_max_width_defs(cls, column_defs, width_value):
        """Set the DataTables column width and append the truncating class, preserving any
        existing ``className`` (e.g. an alignment class)."""
        column_defs['width'] = width_value
        existing = column_defs.get('className')
        if existing:
            if cls.TRUNCATE_CLASS not in existing.split():
                column_defs['className'] = f'{existing} {cls.TRUNCATE_CLASS}'
        else:
            column_defs['className'] = cls.TRUNCATE_CLASS
        return column_defs

    def apply_column_max_width(self, data_attr, fields, start_index):
        """Apply the optional per-column ``max_width`` (pixels) to every column added by the
        current field. Handles all three shapes an entry in ``fields`` can take: a column
        object, a ``(name, attr_dict)`` tuple, or a bare field-name string."""
        max_width = data_attr.get('max_width')
        if not max_width:
            return
        try:
            width_px = int(max_width)
        except (TypeError, ValueError):
            return
        if width_px <= 0:
            return
        width_value = f'{width_px}px'

        for i in range(start_index, len(fields)):
            entry = fields[i]
            if isinstance(entry, (list, tuple)):
                name = entry[0]
                attr = dict(entry[1]) if len(entry) > 1 and isinstance(entry[1], dict) else {}
                attr['column_defs'] = self._merge_max_width_defs(dict(attr.get('column_defs') or {}), width_value)
                fields[i] = (name, attr)
            elif isinstance(entry, str):
                fields[i] = (entry, {'column_defs': self._merge_max_width_defs({}, width_value)})
            else:
                column_defs = getattr(entry, 'column_defs', None)
                if column_defs is not None:
                    self._merge_max_width_defs(column_defs, width_value)

    def set_table_filters(self, table):
        """Give the table this view's filters, restricted to the rows the user may see, in an order of their own."""
        filters = restricted(self, self.extra_filters)

        def ordered_filters(query):
            return stable_order(filters(query))

        table.extra_filters = ordered_filters

    @staticmethod
    def apply_order_by(table, order_by_field, ascending, fields_used, fields_map, base_model, report_builder_class):
        """Sort the table on order_by_field, adding it as a column when no selected column shows it."""
        if not order_by_field:
            return
        check_field_path(model=base_model, report_builder_class=report_builder_class, path=order_by_field)
        if order_by_field not in fields_used:
            table.add_columns(f'.{order_by_field}')
        elif order_by_field in fields_map:
            order_by_field = fields_map[order_by_field]
        if ascending:
            table.sort(order_by_field)
        else:
            table.sort(f'-{order_by_field}')

    def process_query_results(
        self,
        report_builder_class,
        table,
        base_model,
        fields_used,
        fields_map,
        table_fields,
        pivot_fields=None,
    ):
        # The table finds the columns added by name as this does.
        table.column_initialisor_cls = self.column_initialisor_cls
        first_field_name = None

        field_name = None
        fields = []
        totals = {}

        money = None
        has_annotations = False
        if not table_fields:
            return fields, totals, first_field_name

        for index, table_field in enumerate(table_fields):
            field = table_field['field']
            field_attr = {}
            if 'title' in table_field:
                field_attr['title'] = table_field['title']

            # Remember how many columns already exist so any column(s) this iteration adds
            # (a single field can expand into several, e.g. multiple_columns) can have the
            # optional per-column max width applied to just those entries.
            fields_before = len(fields)

            original_field_name = field
            fields_used.add(field)
            django_field, col_type_override, _, _ = self.get_field_details(
                base_model=base_model,
                field=field,
                table=table,
                report_builder_class=report_builder_class,
                field_attr=field_attr,
            )

            data_attr = split_attr(table_field)
            if int(data_attr.get('display_heading', 1)) == 0:
                field_attr['title'] = ''

            annotations_type = int(data_attr.get('annotations_type', 0))
            append_annotation_query = int(data_attr.get('append_annotation_query', 0))

            if annotations_type != 0 or append_annotation_query != 0:
                has_annotations = True
            # Columns that carry their own pre-built annotation (e.g. a Sum/Count defined on the
            # report builder column) also make the query aggregate. Count them so the default
            # (non-aggregate) columns are not injected, which would otherwise be added to the
            # GROUP BY and break grouping (every row splits out on its own line).
            if col_type_override is not None and getattr(col_type_override, 'annotations', None):
                has_annotations = True

            if isinstance(django_field, DATE_FIELDS):
                field_name = self.get_date_field(
                    index=index,
                    col_type_override=col_type_override,
                    table_field=table_field,
                    fields=fields,
                    table=table,
                )
            elif isinstance(col_type_override, CURRENCY_COLUMNS):
                annotations_type = int(data_attr.get('annotations_type', 0))
                append_annotation_query = int(data_attr.get('append_annotation_query', 0)) == 1
                fields_before = len(fields)
                field_name = self.get_number_fields(
                    field_name=field_name,
                    table=table,
                    base_model=base_model,
                    report_builder_class=report_builder_class,
                    annotations_type=annotations_type,
                    append_annotation_query=append_annotation_query,
                    index=index,
                    data_attr=data_attr,
                    table_field=table_field,
                    fields=fields,
                    totals=totals,
                    col_type_override=col_type_override,
                    decimal_places=2,
                    convert_currency_fields=True,
                )
                currency_prefix = self.column_currency_prefix(data_attr)
                # A count of the column is a number column, with no sign.
                for f in fields[fields_before:]:
                    if hasattr(f, 'currency_prefix'):
                        if currency_prefix:
                            f.currency_prefix = currency_prefix
                        # A summed column's total goes by the name of its sum, which is its field.
                        self.set_money_total(totals, f.field if f.annotations else f.column_name, currency_prefix)

            elif isinstance(django_field, NUMBER_FIELDS) and (django_field is None or django_field.choices is None):
                decimal_places = data_attr.get('decimal_places')
                append_annotation_query = int(data_attr.get('append_annotation_query', 0)) == 1

                field_name = self.get_number_fields(
                    field_name=field_name,
                    table=table,
                    base_model=base_model,
                    report_builder_class=report_builder_class,
                    annotations_type=annotations_type,
                    append_annotation_query=append_annotation_query,
                    index=index,
                    data_attr=data_attr,
                    table_field=table_field,
                    fields=fields,
                    totals=totals,
                    col_type_override=col_type_override,
                    decimal_places=decimal_places,
                )

            elif isinstance(col_type_override, REVERSE_FOREIGN_KEY_STR_COLUMNS):
                field_name = table_field['field']
                field = self.get_reverse_foreign_key_str_field(
                    col_type_override=col_type_override,
                    data_attr=data_attr,
                    field_attr=field_attr,
                    index=index,
                    base_model=base_model,
                )
                fields.append(field)
            elif isinstance(col_type_override, REVERSE_FOREIGN_KEY_BOOL_COLUMNS):
                field_name = table_field['field']
                field = self.get_reverse_foreign_key_bool_field(
                    col_type_override=col_type_override,
                    data_attr=data_attr,
                    field_attr=field_attr,
                    index=index,
                    base_model=base_model,
                )
                fields.append(field)
            elif isinstance(col_type_override, REVERSE_FOREIGN_KEY_CHOICE_COLUMNS):
                field_name = table_field['field']
                field = self.get_reverse_foreign_key_choice_field(
                    col_type_override=col_type_override,
                    data_attr=data_attr,
                    field_attr=field_attr,
                    index=index,
                    base_model=base_model,
                )
                fields.append(field)

            elif isinstance(col_type_override, REVERSE_FOREIGN_KEY_DATE_COLUMNS):
                field_name = table_field['field']
                field = self.get_reverse_foreign_key_date_field(
                    col_type_override=col_type_override,
                    data_attr=data_attr,
                    field_attr=field_attr,
                    index=index,
                    base_model=base_model,
                )
                fields.append(field)

            elif isinstance(col_type_override, LINK_COLUMNS):
                field_name = self.get_link_field(
                    table_field=table_field,
                    col_type_override=col_type_override,
                    fields=fields,
                )

            elif django_field is None and table_field['field'] in MATHS_COLUMNS:
                if money is None:
                    money = self.money_columns(base_model, report_builder_class, table_fields)
                self.setup_mathematical_field(
                    base_model=base_model,
                    report_builder_class=report_builder_class,
                    data_attr=data_attr,
                    fields=fields,
                    field_attr=field_attr,
                    table_field=table_field,
                    col_type_override=col_type_override,
                    index=index,
                    totals=totals,
                    money=money,
                )
            else:
                if col_type_override is not None and data_attr.get('annotation_label') == '1':
                    if isinstance(col_type_override.field, list):
                        table.initial_values += col_type_override.field
                    else:
                        table.initial_values.append(col_type_override.field)

                field_name = field
                if col_type_override is not None and col_type_override.annotations is not None:
                    css_class = col_type_override.column_defs.get('className') or ''
                    if not {'dt-left', 'dt-center', 'dt-right'} & set(css_class.split()):
                        # Numbers are put on the right by the table itself, which leaves its totals alone.
                        css_class = f'{css_class} {ALIGNMENT_CLASS[ALIGNMENT_CHOICE_RIGHT]}'.strip()
                    show_total = data_attr.get('show_totals')
                    if show_total == '1':
                        self.set_annotation_total(
                            totals=totals,
                            field_name=field_name,
                            col_type_override=col_type_override,
                            decimal_places=0 if self.is_whole_number(col_type_override) else 2,
                            css_class=css_class,
                        )
                    if field_attr:
                        field = (field, field_attr)
                        fields.append(field)
                else:
                    if field_attr:
                        field = (field, field_attr)
                    fields.append(field)

            if int(data_attr.get('display_heading', 1)) == 0:
                # Those added by name were given a blank title above; one made here may have kept its own.
                for column in fields[fields_before:]:
                    if isinstance(column, tuple):
                        column = column[0]
                    if isinstance(column, ColumnBase):
                        column.title = ''

            self.apply_column_max_width(data_attr=data_attr, fields=fields, start_index=fields_before)

            if not first_field_name:
                first_field_name = field_name
            fields_map[original_field_name] = field_name

        if not has_annotations and len(report_builder_class.default_columns) > 0:
            table.add_columns(*report_builder_class.default_columns)
        table.add_columns(*fields)
        separate_worked_out_columns(table)
        table.show_pivot_table = False
        if pivot_fields is not None:
            for pivot_field in pivot_fields:
                pivot_field_data = self._get_pivot_details(
                    base_model=base_model,
                    pivot_str=pivot_field['field'],
                    report_builder_class=report_builder_class,
                )
                if pivot_field_data is None:
                    continue

                if pivot_field_data['id'] not in fields_used:
                    table.add_columns('.' + pivot_field_data['id'])
                    fields_used.add(pivot_field_data['id'])

                pivot_field_details = pivot_field_data['details']
                # Copy so a per-report override of ``collapsed`` never mutates the shared
                # kwargs dict on the report builder class definition.
                pivot_kwargs = dict(pivot_field_details['kwargs'])
                pivot_data_attr = split_attr(pivot_field)
                if 'collapsed' in pivot_data_attr:
                    pivot_kwargs['collapsed'] = pivot_data_attr['collapsed'] == '1'
                table.add_js_filters(
                    pivot_field_details['type'],
                    pivot_field_data['id'],
                    filter_title=pivot_field_details['title'],
                    **pivot_kwargs,
                )
                table.show_pivot_table = True
        if totals:
            first_total = totals.get(first_field_name)
            if first_total:
                # The first column has a total of its own, which goes after the label.
                totals[first_field_name] = {**first_total, 'text': f'Totals %{first_field_name}%'}
            else:
                totals[first_field_name] = {'text': 'Totals'}
            table.add_plugin(self.column_totals_class, totals)

    def get_number_fields(
        self,
        field_name,
        table,
        base_model,
        report_builder_class,
        annotations_type,
        append_annotation_query,
        index,
        data_attr,
        table_field,
        fields,
        totals,
        col_type_override,
        decimal_places,
        convert_currency_fields=False,
    ):
        if (annotations_type != ANNOTATION_CHOICE_NA or append_annotation_query) and data_attr.get(
            'multiple_columns'
        ) == '1':
            query = self.extra_filters(query=table.model.objects)
            multiple_column_field = data_attr.get('multiple_column_field')

            field_report_builder_class = self._get_report_builder_class(
                base_model=base_model,
                field_str=multiple_column_field,
                report_builder_class=report_builder_class,
            )
            _fields = field_report_builder_class.default_multiple_column_fields
            default_multiple_column_fields = [multiple_column_field + '__' + x for x in _fields]
            order_by = f'{multiple_column_field}__{field_report_builder_class.default_multiple_pk}'

            results = (
                query.order_by(order_by)
                .distinct(multiple_column_field)
                .values(multiple_column_field, *default_multiple_column_fields)
            )

            for multiple_index, result in enumerate(results):
                suffix = self._set_multiple_title(
                    database_values=result,
                    value_prefix=multiple_column_field,
                    fields=_fields,
                    text=field_report_builder_class.default_multiple_column_text,
                    null_text=field_report_builder_class.default_multiple_column_null_text,
                )
                extra_filter = Q((multiple_column_field, result[multiple_column_field]))

                field_name = self.get_number_field(
                    base_model=base_model,
                    annotations_type=annotations_type,
                    append_annotation_query=append_annotation_query,
                    index=f'{index}_{multiple_index}',
                    data_attr=data_attr,
                    table_field=table_field,
                    fields=fields,
                    totals=totals,
                    col_type_override=col_type_override,
                    extra_filter=extra_filter,
                    title_suffix=suffix,
                    decimal_places=decimal_places,
                    convert_currency_fields=convert_currency_fields,
                )
        else:
            field_name = self.get_number_field(
                base_model=base_model,
                annotations_type=annotations_type,
                append_annotation_query=append_annotation_query,
                index=index,
                data_attr=data_attr,
                table_field=table_field,
                fields=fields,
                totals=totals,
                col_type_override=col_type_override,
                decimal_places=decimal_places,
                convert_currency_fields=convert_currency_fields,
            )
        return field_name

    def extra_filters(self, query):
        report_query = self.get_report_query(report=self.table_report)
        option_query = self.get_report_option_query()
        if report_query or option_query:
            query = self.process_query_filters(
                query=query,
                search_filter_data=report_query.query if report_query else None,
                extra_filter=option_query,
            )
        return restrict_queryset(query, getattr(self, 'request', None))

    def column_currency_prefix(self, data_attr):
        """The sign a currency column's settings give it."""
        if 'currency_prefix_type' in data_attr:
            prefix_type = int(data_attr['currency_prefix_type'])
        elif data_attr:
            prefix_type = PREFIX_TYPE_NONE  # existing saved field without prefix setting
        else:
            prefix_type = PREFIX_TYPE_AUTOMATIC  # new field, no data_attr yet
        if prefix_type == PREFIX_TYPE_AUTOMATIC:
            return self.get_currency_prefix()
        if prefix_type == PREFIX_TYPE_CUSTOM and 'currency_prefix' in data_attr:
            return decode_attribute(data_attr['currency_prefix'])
        return ''

    def money_columns(self, base_model, report_builder_class, table_fields):
        """``{name: (in pence, currency sign)}`` for each column of the table a maths column can name, with None for
        one that is not money. A maths column's own result is in pounds."""
        money, maths, stored = {}, {}, {}
        for index, table_field in enumerate(table_fields):
            field, data_attr = table_field['field'], split_attr(table_field)
            if field in MATHS_COLUMNS:
                column_id = data_attr.get('column_id')
                name = decode_attribute(column_id) if column_id else f'{field}_{index}'
                maths[name] = (field, data_attr)
                continue
            column = self.get_field_details(
                base_model=base_model, field=field, report_builder_class=report_builder_class
            )[1]
            annotations_type = int(data_attr.get('annotations_type', 0))
            found = None
            if isinstance(column, CURRENCY_COLUMNS) and annotations_type != ANNOTATION_CHOICE_COUNT:
                found = (isinstance(column, CurrencyPenceColumn), self.column_currency_prefix(data_attr))
            declared = getattr(column, 'annotations', None)
            name = field
            if declared and int(data_attr.get('append_annotation_query', 0)):
                name = f'{field}_{index}'
            if annotations_type != ANNOTATION_CHOICE_NA and (
                not declared or annotations_type == ANNOTATION_CHOICE_COUNT
            ):
                name = self.get_new_annotation_field_name(
                    annotations_type=annotations_type, field_name=name, index=index, data_attr=data_attr
                )
            money[name] = found
            if found and not declared and isinstance(column.field, str):
                # The model's field behind it, which a maths column can name too, holds the same amounts.
                stored[column.field] = found

        def resolve(name, above=()):
            if name in money:
                return money[name]
            if name in maths and name not in above:
                field, data_attr = maths[name]
                *keys, _ = MATHS_COLUMNS[field]
                operands = [
                    resolve(decode_attribute(data_attr[key]), (*above, name)) if data_attr.get(key) else None
                    for key in keys
                ]
                money[name] = self.maths_money(field, operands)
                return money[name]
            return stored.get(name)

        for name in maths:
            resolve(name)
        return {**stored, **money}

    @staticmethod
    def maths_money(field, operands):
        """What a maths column of ``operands`` is: money (in pounds, with their sign) or, for None, a plain number.
        Money by a number is money; a share of money, or money by money, is not."""
        first, second = operands
        if field in ('rb_addition', 'rb_subtraction'):
            found = first or second
        elif field == 'rb_times':
            found = None if first and second else first or second
        elif field == 'rb_division':
            found = None if second else first
        else:
            found = None
        return (False, found[1]) if found else None

    def operand_money(self, name, money, base_model, report_builder_class):
        """``money_columns``' entry for ``name``, or for the report type's own column when the table has none."""
        if name in money:
            return money[name]
        try:
            column = self.get_field_details(
                base_model=base_model, field=name, report_builder_class=report_builder_class
            )[1]
        except ReportError:
            return None
        if isinstance(column, CURRENCY_COLUMNS):
            return isinstance(column, CurrencyPenceColumn), self.get_currency_prefix()
        return None

    @staticmethod
    def operand_expression(name, money):
        """A maths column's operand as the table shows it: an amount held in pence is worked on in pounds."""
        if money and money[0]:
            return ExpressionWrapper(F(name) / Value(100.0), output_field=FloatField())
        return F(name)

    def setup_mathematical_field(
        self,
        base_model,
        report_builder_class,
        data_attr,
        fields,
        field_attr,
        table_field,
        col_type_override,
        index,
        totals,
        money=None,
    ):
        field = table_field['field']
        first_name, second_name, work_out = MATHS_COLUMNS[field]
        values = self.decode_mathematical_columns(
            base_model=base_model,
            report_builder_class=report_builder_class,
            data_attr=data_attr,
            first_value_column_name=first_name,
            second_value_column_name=second_name,
        )
        if values is None:
            return
        operands = [self.operand_money(name, money or {}, base_model, report_builder_class) for name in values]
        first, second = (self.operand_expression(name, held) for name, held in zip(values, operands, strict=True))
        if field == 'rb_percentage':
            self.get_mathematical_percentage_field(
                fields=fields,
                field_attr=field_attr,
                data_attr=data_attr,
                table_field=table_field,
                index=index,
                totals=totals,
                values=values,
                expression=ExpressionWrapper(NullIf(first * 100.00, 0) / second, output_field=FloatField()),
            )
            return
        self.get_mathematical_field(
            fields=fields,
            field_attr=field_attr,
            data_attr=data_attr,
            table_field=table_field,
            col_type_override=col_type_override,
            index=index,
            totals=totals,
            expression=ExpressionWrapper(work_out(NullIf(first, 0), second), output_field=FloatField()),
        )
        result = self.maths_money(field, operands)
        if result and result[1]:
            fields[-1].prefix = result[1]
            self.set_money_total(totals, fields[-1].column_name, result[1])

    @staticmethod
    def decode_mathematical_columns(
        base_model,
        report_builder_class,
        data_attr,
        first_value_column_name='first_value_column',
        second_value_column_name='second_value_column',
    ):
        first_value_column = data_attr.get(first_value_column_name)
        second_value_column = data_attr.get(second_value_column_name)
        if not first_value_column or not second_value_column:
            return None

        first_value_column = decode_attribute(first_value_column)
        second_value_column = decode_attribute(second_value_column)
        for operand in (first_value_column, second_value_column):
            check_mathematical_operand(base_model, report_builder_class, operand)

        return first_value_column, second_value_column

    def get_mathematical_percentage_field(
        self, fields, field_attr, data_attr, table_field, index, totals, values, expression
    ):
        decimal_places = data_attr.get('decimal_places', 2)
        field_attr['decimal_places'] = int(decimal_places)
        alignment_class = ALIGNMENT_CLASS.get(int(data_attr.get('alignment', ALIGNMENT_CHOICE_RIGHT)))
        field_attr['options'] = {}
        field = table_field['field']

        column_id = data_attr.get('column_id')
        field_name = decode_attribute(column_id) if column_id else f'{field}_{index}'
        field_attr['annotations'] = {field_name: expression}

        field_attr.update(
            {
                'field': field_name,
                'column_name': field_name,
                'model_path': '',
                'render': [render_replace(html='%1%%', column=field_name)],
                'hidden': data_attr.get('hidden', 0) == '1',
            }
        )
        if alignment_class != '':
            field_attr['column_defs'] = {'className': alignment_class}
        field = self.number_field(**field_attr)

        if totals is not None:
            show_total = data_attr.get('show_totals')
            if show_total == '1':
                self.set_percentage_total(
                    totals=totals,
                    field_name=field_name,
                    denominator=values[1],
                    numerator=values[0],
                    decimal_places=decimal_places,
                    css_class=alignment_class,
                )
        fields.append(field)

    def get_mathematical_field(
        self,
        fields,
        field_attr,
        data_attr,
        table_field,
        col_type_override,
        index,
        totals,
        expression,
    ):
        decimal_places = data_attr.get('decimal_places', 2)
        alignment_class = ALIGNMENT_CLASS.get(int(data_attr.get('alignment', ALIGNMENT_CHOICE_RIGHT)))
        field_attr['decimal_places'] = int(decimal_places)
        field_attr['options'] = {}
        field = table_field['field']
        column_id = data_attr.get('column_id')
        field_name = decode_attribute(column_id) if column_id else f'{field}_{index}'
        field_attr['annotations'] = {field_name: expression}

        field_attr.update(
            {
                'field': field_name,
                'column_name': field_name,
                'model_path': '',
                'trim_zeros': False,
                'hidden': data_attr.get('hidden', 0) == '1',
                'css_class': alignment_class,
            }
        )
        if alignment_class != '':
            field_attr['column_defs'] = {'className': alignment_class}
        field = self.number_field(**field_attr)

        if totals is not None:
            show_total = data_attr.get('show_totals')
            if show_total == '1':
                self.set_number_total(
                    totals=totals,
                    field_name=field_name,
                    col_type_override=col_type_override,
                    decimal_places=decimal_places,
                    css_class=alignment_class,
                )
        fields.append(field)

    def reverse_foreign_key_filter(self, col_type_override, data_attr, base_model):
        """A reverse foreign key column's own filter, as a filter for its aggregate, or None for none.

        Its rules are written against what the column's ``report_builder_class_name`` offers, the model its
        relation leads to from the model the column is on. That is the report's model only when the column is
        the report's own: reached through an include, it is on the included model, and the rules are checked
        there. The filter is left at the column's model, as the aggregate's field is: the column leads both from
        the report's model (``ReverseForeignKeyAnnotationMixin``).

        A column saved as having a filter but with none in it (a window saved while its query builder could not
        load) has no filter, rather than failing the report.
        """
        if int(data_attr.get('has_filter', 0)) != 1 or not data_attr.get('filter'):
            return None
        _filter = json.loads(decode_attribute(data_attr['filter']))
        condition = self.process_filters(
            search_filter_data=_filter,
            prefix_field_name=col_type_override.field_name.split('__')[0],
            model=self.column_model(base_model=base_model, col_type_override=col_type_override),
        )
        return condition or None

    @staticmethod
    def column_model(base_model, col_type_override):
        """The model a column is on: the report's own, or the one its include reaches (``model_path``)."""
        model = base_model
        model_path = (getattr(col_type_override, 'model_path', None) or '').removesuffix('__')
        for part in model_path.split('__') if model_path else []:
            try:
                model = model._meta.get_field(part).related_model
            except (AttributeError, FieldDoesNotExist):
                model = None
            if model is None:
                raise ReportError(f'"{model_path}" is not a path this report can use')
        return model

    def get_reverse_foreign_key_str_field(self, col_type_override, data_attr, field_attr, index, base_model=None):
        col_type_override.table = None
        field_name = f'{col_type_override.field_name}_{index}'
        field = copy.deepcopy(col_type_override)
        delimiter_type = int(data_attr.get('delimiter_type', REVERSE_FOREIGN_KEY_DELIMITER_COMMA))

        sub_query = self.reverse_foreign_key_filter(
            col_type_override=col_type_override, data_attr=data_attr, base_model=base_model
        )
        field.setup_annotations(delimiter_type=delimiter_type, sub_filter=sub_query, field_name=field_name)
        if field_attr:
            field = (field, field_attr)
        return field

    def get_reverse_foreign_key_bool_field(self, col_type_override, data_attr, field_attr, index, base_model=None):
        col_type_override.table = None
        field_name = f'{col_type_override.field_name}_{index}'
        field = copy.deepcopy(col_type_override)
        sub_query = self.reverse_foreign_key_filter(
            col_type_override=col_type_override, data_attr=data_attr, base_model=base_model
        )
        annotations_type = int(data_attr.get('annotations_type', REVERSE_FOREIGN_KEY_ANNOTATION_BOOLEAN_XOR))
        field.setup_annotations(
            annotations_type=annotations_type,
            sub_filter=sub_query,
            field_name=field_name,
        )
        if field_attr:
            field = (field, field_attr)
        return field

    def get_reverse_foreign_key_choice_field(self, col_type_override, data_attr, field_attr, index, base_model=None):
        col_type_override.table = None
        field_name = f'{col_type_override.field_name}_{index}'
        field = copy.deepcopy(col_type_override)
        delimiter_type = int(data_attr.get('delimiter_type', REVERSE_FOREIGN_KEY_DELIMITER_COMMA))
        sub_query = self.reverse_foreign_key_filter(
            col_type_override=col_type_override, data_attr=data_attr, base_model=base_model
        )
        field.setup_annotations(delimiter_type=delimiter_type, sub_filter=sub_query, field_name=field_name)
        if field_attr:
            field = (field, field_attr)
        return field

    def get_reverse_foreign_key_date_field(self, col_type_override, data_attr, field_attr, index, base_model=None):
        col_type_override.table = None
        field_name = f'{col_type_override.field_name}_{index}'
        field = copy.deepcopy(col_type_override)
        delimiter_type = int(data_attr.get('delimiter_type', REVERSE_FOREIGN_KEY_DELIMITER_COMMA))
        date_format_type = int(data_attr.get('date_format', DATE_FORMAT_TYPE_DD_MM_YY_SLASH))
        annotations_type = int(data_attr.get('annotations_type', REVERSE_FOREIGN_KEY_ANNOTATION_BOOLEAN_XOR))

        sub_query = self.reverse_foreign_key_filter(
            col_type_override=col_type_override, data_attr=data_attr, base_model=base_model
        )

        field.setup_annotations(
            delimiter_type=delimiter_type,
            date_format_type=date_format_type,
            annotations_type=annotations_type,
            sub_filter=sub_query,
            field_name=field_name,
        )
        if field_attr:
            field = (field, field_attr)
        return field


class No(SafeString):
    """What a yes/no column shows for no ("false"), and false in a condition, as text with anything in it is not."""

    def __bool__(self):
        return False


class DrawnList(list):
    """A column's list of values, which in a card's text shows as ``text``, the HTML the column is drawn as."""

    def __init__(self, values, text):
        super().__init__(values)
        self.text = mark_safe(text)

    def __str__(self):
        return self.text


class DescriptionColumn(ColumnBase):
    def drawn(self, column, value):
        """``value`` as a table shows it, when it is a list the page is left to draw: a table does that in the
        browser, by the column's ``render``. The names of a list of keys, or a link given the key it goes to."""
        renders = column.options.get('render')
        if not isinstance(value, list | tuple) or not isinstance(renders, list | tuple) or not renders:
            return value
        if any(not isinstance(render.get('var'), str) for render in renders):
            return value
        functions = {render.get('function') for render in renders}
        if functions == {'ReplaceLookup'} and len(renders) == 1:
            # Read once for all the rows: this column is made for one drawing of the card.
            lookups = self.__dict__.setdefault('lookups', {})
            if id(column) not in lookups:
                lookups[id(column)] = dict(column.options.get('lookup') or ())
            names = [lookups[id(column)][key] for key in value if key in lookups[id(column)]]
            var, html = renders[0]['var'], renders[0].get('html', renders[0]['var']).strip()
            separator = ', ' if html == var else ' '
            return DrawnList(names, separator.join(html.replace(var, conditional_escape(name)) for name in names))
        if functions == {'Replace'}:
            text = ''
            for render in renders:
                index = str(render.get('column')).rpartition(':')[2]
                if not index.isdecimal() or int(index) >= len(value):
                    return value
                if value[int(index)] is None:  # no related record to link to
                    return DrawnList(value, '')
                text = render.get('html', text).replace(render['var'], conditional_escape(value[int(index)]))
            return DrawnList(value, text)
        return value

    def row_result(self, data, _page_data, columns):
        html = self.options['html']
        # Beside the row and not in it: a column can be named as the field it reads, and is drawn again after this.
        shown = {
            column.column_name: self.drawn(column, column.row_result(data, _page_data))
            for column in columns
            if not isinstance(column, DescriptionColumn)
        }
        # A sum or list of nothing is left out, not shown as "None".
        shown.update({c.column_name: '' for c in columns if c.annotations and shown.get(c.column_name) is None})
        for column in columns:
            value = shown.get(column.column_name)
            if isinstance(column, BooleanColumn) and isinstance(value, str) and value != column.choices[0]:
                shown[column.column_name] = No(conditional_escape(value))

        try:
            template = Template(html)
            context = Context({**data, **shown})
            return template.render(context)
        except TemplateSyntaxError as e:
            return f'Error in description ({e})'
