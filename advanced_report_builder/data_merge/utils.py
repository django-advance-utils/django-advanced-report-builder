import copy
import re

from django.apps import apps
from django.db.models import OuterRef, Subquery

from advanced_report_builder.column_types import (
    REVERSE_FOREIGN_KEY_BOOL_COLUMNS,
    REVERSE_FOREIGN_KEY_CHOICE_COLUMNS,
    REVERSE_FOREIGN_KEY_DATE_COLUMNS,
    REVERSE_FOREIGN_KEY_STR_COLUMNS,
)
from advanced_report_builder.field_utils import ReportBuilderFieldUtils
from advanced_report_builder.globals import (
    DATE_FORMAT_TYPE_DD_MM_YY_SLASH,
    REVERSE_FOREIGN_KEY_ANNOTATION_BOOLEAN_XOR,
    REVERSE_FOREIGN_KEY_ANNOTATION_DATE_ARRAY,
    REVERSE_FOREIGN_KEY_DELIMITER_COMMA,
)
from advanced_report_builder.utils import get_report_builder_class

#: How a column of many related values is worked out in a card, which has no settings of its own for it: as a table
#: column whose settings have not been touched.
REVERSE_FOREIGN_KEY_DEFAULTS = (
    (REVERSE_FOREIGN_KEY_STR_COLUMNS, {'delimiter_type': REVERSE_FOREIGN_KEY_DELIMITER_COMMA}),
    (REVERSE_FOREIGN_KEY_CHOICE_COLUMNS, {'delimiter_type': REVERSE_FOREIGN_KEY_DELIMITER_COMMA}),
    (REVERSE_FOREIGN_KEY_BOOL_COLUMNS, {'annotations_type': REVERSE_FOREIGN_KEY_ANNOTATION_BOOLEAN_XOR}),
    (
        REVERSE_FOREIGN_KEY_DATE_COLUMNS,
        {
            'delimiter_type': REVERSE_FOREIGN_KEY_DELIMITER_COMMA,
            'date_format_type': DATE_FORMAT_TYPE_DD_MM_YY_SLASH,
            'annotations_type': REVERSE_FOREIGN_KEY_ANNOTATION_DATE_ARRAY,
        },
    ),
)


class DataMergeUtils(ReportBuilderFieldUtils):
    def get_menu_fields(
        self,
        base_model,
        report_builder_class,
        menus=None,
        codes=None,
        code_prefix='',
        next_code_prefix='__',
        previous_base_model=None,
        table=None,
        show_includes=True,
    ):
        for report_builder_field in report_builder_class.fields:
            django_field, col_type_override, columns, _ = self.get_field_details(
                base_model=base_model,
                field=report_builder_field,
                report_builder_class=report_builder_class,
                table=table,
            )
            for column in columns:
                full_id = code_prefix + column.column_name
                if column.title != '':
                    if menus is not None:
                        menus.append({'code': full_id, 'text': column.title})
                    if codes is not None:
                        codes.add(full_id)
        if show_includes:
            for include_field, include in report_builder_class.includes.items():
                app_label, model, report_builder_fields_str = include['model'].split('.')

                new_model = apps.get_model(app_label, model)
                if new_model != previous_base_model:
                    new_report_builder_class = get_report_builder_class(
                        model=new_model, class_name=report_builder_fields_str
                    )

                    title = include.get('title')
                    if title is None or title == '':
                        title = new_report_builder_class.title
                    menu = [] if menus is not None else None
                    self.get_menu_fields(
                        base_model=new_model,
                        report_builder_class=new_report_builder_class,
                        menus=menu,
                        codes=codes,
                        code_prefix=f'{code_prefix}{include_field}{next_code_prefix}',
                        next_code_prefix=next_code_prefix,
                        previous_base_model=base_model,
                        table=table,
                        show_includes=include.get('show_includes', True),
                    )
                    if menus is not None:
                        menus.append({'text': title, 'menu': menu})

    @staticmethod
    def get_data_merge_variables(html):
        variables = re.findall(r'{{\s*([^*\s*}}]+)\s*}}', html)

        all_fields = set()
        for variable in variables:
            if '|' in variable:
                field = variable.split('|')[0]
            elif '&' in variable:
                field = variable.split('&')[0]
            else:
                field = variable
            all_fields.add(field)

        variables = re.findall(r'{%\s*(if|elif|with)\s([^%}]+)\s*%}', html)

        for variable in variables:
            for field in variable[1].split(' '):
                if field != '' and (field == 'as' or field[0] in ['=', '<', '>']):
                    break
                if field not in ['', 'not', 'and', 'or'] and field[0] not in [
                    '(',
                    ')',
                    '"',
                    "'",
                ]:
                    all_fields.add(field)
        return all_fields

    @staticmethod
    def own_merge_column(base_model, field, column):
        """A hidden copy of ``column`` for a card to show as ``field``, or None when naming the field is enough.

        A column of many related values has to be told how to work them out. Any worked out column is worked out for
        its row alone: side by side in one query, a sum over one relation is repeated for each row of another's. A
        column declared with a name of its own is shared by every report type that reaches it, and does not know the
        relation it was reached through."""
        many = next((defaults for types, defaults in REVERSE_FOREIGN_KEY_DEFAULTS if isinstance(column, types)), None)
        lost_path = '__' in field and column.model_path == ''
        if many is None and not lost_path and not column.annotations:
            return None
        # The table is the one thing the copy shares.
        own = copy.deepcopy(column, {id(column.table): column.table})
        own.column_name = field
        own.options['hidden'] = True
        if many is not None:
            own.setup_annotations(**many, field_name=f'{column.field_name}_merged')
        elif lost_path and not own.annotations:
            own.model_path = field.rpartition('__')[0] + '__'
            own.field = own.field  # its setter adds the path
        if own.annotations:
            row = base_model._base_manager.filter(pk=OuterRef('pk')).order_by().values('pk')
            worked_out = {name: Subquery(row.annotate(**own.annotations).values(name)) for name in own.annotations}
            # The names have the path already: without it here, the setter leaves them alone.
            model_path, own.model_path = own.model_path, ''
            own.annotations = worked_out
            own.model_path = model_path
        return own

    def get_data_merge_columns(self, base_model, report_builder_class, html, table):
        all_fields = self.get_data_merge_variables(html)
        columns = set()
        column_map = {}
        for field in all_fields:
            django_field, col_type_override, _, _ = self.get_field_details(
                base_model=base_model,
                field=field,
                report_builder_class=report_builder_class,
                table=table,
            )
            own_column = self.own_merge_column(base_model, field, col_type_override)
            if own_column is not None:
                columns.add(own_column)
            elif django_field is not None or isinstance(col_type_override.field, list | tuple):
                if field not in columns and f'.{field}' not in columns:
                    columns.add('.' + field)

                field_parts = field.split('__')

                if col_type_override is not None and field_parts[-1] != col_type_override.field:
                    column_map[field] = col_type_override.field
        return columns, column_map
