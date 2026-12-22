import copy

from django.apps import apps
from django.core.exceptions import FieldDoesNotExist
from django_datatables.columns import ColumnBase, ColumnNameError
from django_datatables.datatables import ColumnInitialisor

from advanced_report_builder.column_types import (
    COLOUR_COLUMNS,
    DATE_FIELDS,
    LINK_COLUMNS,
    NUMBER_FIELDS,
)
from advanced_report_builder.exceptions import ReportError
from advanced_report_builder.field_access import check_field_path, checks_suspended
from advanced_report_builder.utils import get_report_builder_class


def related_column(column, name, options=None, title=None):
    """A copy of ``column`` as the one reached by the path ``name`` (``company__importance_choice``).

    A column declared with a name of its own is one object, shared by every report type that reaches it, and does not
    know the relation it was reached through: as it is, its fields are looked for on the report's own model."""
    # The table is the one thing the copy shares.
    own = copy.deepcopy(column, {id(column.table): column.table})
    own.column_name = name
    own.options.update(options or {})
    if title is not None:
        own.title = title
    annotations = own.annotations or {}
    fields = own.field
    own.model_path = name.rpartition('__')[0] + '__'
    if isinstance(fields, list | tuple):
        own.field = [field for field in fields if field not in annotations] or None
    else:
        own.field = None if fields in annotations else fields  # its setter adds the path
    if annotations:
        own.annotations = annotations  # as does this one's, which adds the names to the field
    return own


class RelatedColumnInitialisor(ColumnInitialisor):
    """Finds the columns of a path as datatables does, but a related column with a name of its own knows its path."""

    def get_columns(self):
        columns = super().get_columns()
        if (
            self.next_prefix
            and isinstance(self.setup, ColumnBase)
            and self.setup.initialised
            and self.setup.model_path == ''
        ):
            name, options = ColumnBase.extract_options(self.kwargs['column_name'])
            self.columns = columns = [related_column(self.setup, name, options, self.kwargs.get('title'))]
        return columns


class ReportBuilderFieldUtils:
    column_initialisor_cls = RelatedColumnInitialisor

    def get_field_details(self, base_model, field, report_builder_class, table=None, field_attr=None):
        if field_attr is None:
            field_attr = {}
        # Only a path the report type's pickers offer reaches the ORM (field_access).
        check_field_path(model=base_model, report_builder_class=report_builder_class, path=field)
        if isinstance(field, str) and field in report_builder_class.field_classes:
            field = report_builder_class.field_classes[field]

        path = field
        original_column_initialisor = self.column_initialisor_cls(
            start_model=base_model, path=field, table=table, **field_attr
        )

        try:
            columns = original_column_initialisor.get_columns()
        except (AttributeError, ColumnNameError) as e:
            raise ReportError(e)
        django_field = original_column_initialisor.django_field
        col_type_override = None
        if columns:
            col_type_override = columns[0]
            if isinstance(field, str) and '__' in field and col_type_override.model_path == '':
                # I think there is a bug in datatables where the model path isn't always set! hence the following code
                # On a copy: the column can be the related model's report builder's own, shared by every report type
                # that reaches it, and one given this path would reach the model through it twice.
                col_type_override = copy.copy(col_type_override)
                field_parts = field.split('__')[:-1]
                model_path = '__'.join(field_parts) + '__'
                col_type_override.model_path = model_path
                col_type_override.field = col_type_override.field  # actions the setter
                path = model_path

        if django_field is None and columns:
            col_type_override = columns[0]
            col_field = col_type_override.field
            if isinstance(col_field, list):
                col_field = col_field[0]
            if isinstance(col_field, str):
                if isinstance(field, str):
                    path_parts = field.split('__')[:-1]
                    if path_parts:
                        path_parts.append(col_field.split('__')[-1])
                        path = '__'.join(path_parts)
                    else:
                        path = col_field
                    column_initialisor = self.column_initialisor_cls(
                        start_model=base_model, path=path, table=table, **field_attr
                    )
                    column_initialisor.get_columns()
                    django_field = column_initialisor.django_field
                else:
                    column_initialisor = self.column_initialisor_cls(
                        start_model=base_model,
                        path=col_field,
                        table=table,
                        **field_attr,
                    )
                    column_initialisor.get_columns()
                    django_field = column_initialisor.django_field

        return django_field, col_type_override, columns, path

    def get_field_display_value(
        self,
        field_type,
        fields_values,
        base_model,
        report_builder_class,
        selected_field_value,
        for_select2=False,
    ):
        if field_type == 'date':
            self._get_date_fields(
                base_model=base_model,
                fields=fields_values,
                report_builder_class=report_builder_class,
                selected_field_id=selected_field_value,
            )
        elif field_type == 'link':
            self._get_column_link_fields(
                base_model=base_model,
                fields=fields_values,
                report_builder_class=report_builder_class,
                selected_field_id=selected_field_value,
            )
        elif field_type == 'number':
            self._get_number_fields(
                base_model=base_model,
                fields=fields_values,
                report_builder_class=report_builder_class,
                selected_field_id=selected_field_value,
            )
        elif field_type == 'colour':
            self._get_colour_fields(
                base_model=base_model,
                fields=fields_values,
                report_builder_class=report_builder_class,
                selected_field_id=selected_field_value,
            )
        elif field_type == 'all':
            self._get_fields(
                base_model=base_model,
                fields=fields_values,
                report_builder_class=report_builder_class,
                selected_field_id=selected_field_value,
                for_select2=for_select2,
            )
        elif field_type == 'order' or field_type == 'django_order':
            self._get_fields(
                base_model=base_model,
                fields=fields_values,
                report_builder_class=report_builder_class,
                selected_field_id=selected_field_value,
                for_select2=for_select2,
                show_order_by_fields=True,
            )
        elif field_type == 'include_names':
            self._get_include_names(
                base_model=base_model,
                fields=fields_values,
                report_builder_class=report_builder_class,
                selected_field_id=selected_field_value,
                for_select2=for_select2,
            )

    def _get_date_fields(
        self,
        base_model,
        fields,
        report_builder_class,
        selected_field_id=None,
        search_string=None,
    ):
        return self._get_fields(
            base_model=base_model,
            fields=fields,
            report_builder_class=report_builder_class,
            selected_field_id=selected_field_id,
            field_types=DATE_FIELDS,
            for_select2=True,
            allow_annotations_fields=False,
            search_string=search_string,
        )

    def _get_number_fields(
        self,
        base_model,
        fields,
        report_builder_class,
        selected_field_id=None,
        search_string=None,
    ):
        return self._get_fields(
            base_model=base_model,
            fields=fields,
            report_builder_class=report_builder_class,
            selected_field_id=selected_field_id,
            field_types=NUMBER_FIELDS,
            for_select2=True,
            search_string=search_string,
        )

    def _get_column_link_fields(
        self,
        base_model,
        fields,
        report_builder_class,
        selected_field_id=None,
        search_string=None,
    ):
        return self._get_fields(
            base_model=base_model,
            fields=fields,
            report_builder_class=report_builder_class,
            selected_field_id=selected_field_id,
            column_types=LINK_COLUMNS,
            for_select2=True,
            search_string=search_string,
            allow_annotations_fields=False,
        )

    def _get_colour_fields(
        self,
        base_model,
        fields,
        report_builder_class,
        selected_field_id=None,
        search_string=None,
    ):
        return self._get_fields(
            base_model=base_model,
            fields=fields,
            report_builder_class=report_builder_class,
            selected_field_id=selected_field_id,
            column_types=COLOUR_COLUMNS,
            for_select2=True,
            search_string=search_string,
            allow_annotations_fields=False,
        )

    def _get_include_names(
        self,
        base_model,
        fields,
        report_builder_class,
        selected_field_id=None,
        search_string=None,
        for_select2=True,
    ):
        return self._get_fields(
            base_model=base_model,
            fields=fields,
            report_builder_class=report_builder_class,
            selected_field_id=selected_field_id,
            column_types=None,
            for_select2=for_select2,
            search_string=search_string,
            allow_annotations_fields=False,
            only_include_names=True,
        )

    def _get_fields(
        self,
        base_model,
        fields,
        report_builder_class,
        tables=None,
        prefix='',
        title_prefix='',
        title=None,
        colour=None,
        previous_base_model=None,
        selected_field_id=None,
        for_select2=False,
        pivot_fields=None,
        allow_annotations_fields=True,
        field_types=None,
        column_types=None,
        search_string=None,
        show_order_by_fields=False,
        extra_fields=None,
        must_have_django_field=False,
        allow_pivots=True,
        include_mathematical_columns=False,
        show_includes=True,
        only_include_names=False,
    ):
        if title is None:
            title = report_builder_class.title
        if colour is None:
            colour = report_builder_class.colour

        if tables is not None:
            tables.append({'name': title, 'colour': colour})

        report_builder_class_fields = report_builder_class.fields

        if extra_fields:
            # A new list: += would add them to the ReportBuilder class's own fields, for good.
            report_builder_class_fields = [*report_builder_class_fields, *extra_fields]
        if not only_include_names:
            for report_builder_field in report_builder_class_fields:
                if (
                    not isinstance(report_builder_field, str)
                    or report_builder_field not in report_builder_class.exclude_display_fields
                    or (show_order_by_fields and report_builder_field in report_builder_class.order_by_fields)
                ):
                    try:
                        django_field, col_type_override, columns, _ = self.get_field_details(
                            base_model=base_model,
                            field=report_builder_field,
                            report_builder_class=report_builder_class,
                        )
                    except FieldDoesNotExist:
                        if not checks_suspended():
                            raise
                        # Working out what the report type offers: a field this model cannot reach (one a
                        # ReportBuilder inherited from a parent model names from the parent's side) is not
                        # offered, rather than leaving nothing offered at all.
                        continue
                    if django_field is None and must_have_django_field:
                        continue
                    for column in columns:
                        if (
                            (field_types is None and column_types is None)
                            or (field_types is not None and isinstance(django_field, field_types))
                            or (column_types is not None and isinstance(col_type_override, column_types))
                            or (allow_annotations_fields and column.annotations)
                        ):
                            full_id = prefix + column.column_name
                            if selected_field_id is None or selected_field_id == full_id:
                                if column.title == '':
                                    full_title = title_prefix + col_type_override.title_from_name(column.column_name)
                                else:
                                    full_title = title_prefix + column.title
                                if self._is_search_match(search_string=search_string, title=full_title):
                                    if for_select2:
                                        fields.append({'id': full_id, 'text': full_title})
                                    else:
                                        fields.append(
                                            {
                                                'field': full_id,
                                                'label': full_title,
                                                'colour': colour,
                                            }
                                        )

        if allow_pivots and not for_select2 and pivot_fields is not None:
            for pivot_code, pivot_field in report_builder_class.pivot_fields.items():
                full_id = prefix + pivot_code
                full_title = title_prefix + pivot_field['title']
                if self._is_search_match(search_string=search_string, title=full_title):
                    pivot_fields.append(
                        {
                            'field': full_id,
                            'label': title_prefix + pivot_field['title'],
                            'colour': colour,
                        }
                    )
        if show_includes:
            for include_field, include in report_builder_class.includes.items():
                include_full_id = f'{prefix}{include_field}'
                if only_include_names and (selected_field_id is None or selected_field_id == include_full_id):
                    if for_select2:
                        fields.append({'id': include_full_id, 'text': f'{title_prefix}{include["title"]}'})
                    else:
                        fields.append(
                            {
                                'field': include_full_id,
                                'label': f'{title_prefix}{include["title"]}',
                                'colour': include.get('colour'),
                                'include': include,
                            }
                        )

                app_label, model, report_builder_fields_str = include['model'].split('.')
                local_allow_pivots = allow_pivots
                if local_allow_pivots and not include.get('allow_pivots', True):
                    local_allow_pivots = False

                new_model = apps.get_model(app_label, model)
                if new_model != previous_base_model:
                    new_report_builder_class = get_report_builder_class(
                        model=new_model, class_name=report_builder_fields_str
                    )
                    self._get_fields(
                        base_model=new_model,
                        fields=fields,
                        report_builder_class=new_report_builder_class,
                        tables=tables,
                        prefix=f'{prefix}{include_field}__',
                        title_prefix=f'{title_prefix}{include["title"]} -> ',
                        title=include.get('title'),
                        colour=include.get('colour'),
                        previous_base_model=base_model,
                        selected_field_id=selected_field_id,
                        for_select2=for_select2,
                        pivot_fields=pivot_fields,
                        allow_annotations_fields=allow_annotations_fields,
                        field_types=field_types,
                        column_types=column_types,
                        search_string=search_string,
                        show_order_by_fields=show_order_by_fields,
                        allow_pivots=local_allow_pivots,
                        show_includes=include.get('show_includes', True),
                        only_include_names=only_include_names,
                    )

        if include_mathematical_columns:
            fields.extend(
                [
                    {
                        'colour': '#D4AF37',
                        'field': 'rb_addition',
                        'label': 'Maths: Addition Field',
                    },
                    {
                        'colour': '#D4AF37',
                        'field': 'rb_subtraction',
                        'label': 'Maths: Subtraction Field',
                    },
                    {
                        'colour': '#D4AF37',
                        'field': 'rb_times',
                        'label': 'Maths: Times Field',
                    },
                    {
                        'colour': '#D4AF37',
                        'field': 'rb_division',
                        'label': 'Maths: Division Field',
                    },
                    {
                        'colour': '#D4AF37',
                        'field': 'rb_percentage',
                        'label': 'Maths: Percentage Field',
                    },
                ]
            )

    @staticmethod
    def _is_search_match(search_string, title):
        if search_string is None:
            return True
        return search_string.lower() in title.lower()
