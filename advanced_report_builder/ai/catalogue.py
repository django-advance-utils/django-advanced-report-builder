"""What the report assistant can see of a project's reporting: the report types, their columns and
filters, and the data behind them.

Everything here is read-only and comes from the report builder itself rather than from a second
description of it. The columns are the ones the report editor offers (``_get_fields``) and the
filters are the ones its query builder offers (``get_query_builder_report_type_field``), so a plan
the assistant makes out of them is one a person could have made in the editor -- and a filter rule
is copied from the builder's own definition, never written by the model.
"""

import re
from functools import cached_property

from django.apps import apps
from django.core.exceptions import FieldDoesNotExist, FieldError
from django.db.models import Count, DateTimeField
from django_datatables.columns import CurrencyPenceColumn

from advanced_report_builder.ai.host import get_host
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
from advanced_report_builder.exceptions import ReportError
from advanced_report_builder.models import ReportType, Target
from advanced_report_builder.utils import get_report_builder_class
from advanced_report_builder.views.modals_base import QueryBuilderModalBaseMixin


class CatalogueError(ValueError):
    """A lookup the assistant asked for doesn't exist. The message goes back to the model."""


def financial_month():
    """The month the financial year starts in, as the project's report pages read it (the host's)."""
    return get_host().financial_month()


def report_types():
    """Every report type a person can build on. No row counts: counting every type's table would be a
    full count of each on a large database, when only the few shortlisted matter (``count_rows``)."""
    result = []
    for report_type in ReportType.objects.filter(hidden=False).select_related('content_type').order_by('name'):
        model = report_type.content_type.model_class()
        if model is None or get_report_builder_class(model=model, report_type=report_type) is None:
            continue
        result.append({'report_type': report_type.slug, 'name': report_type.name})
    return result


def custom_views():
    """The project's custom report views a plan can build a custom report on: each one's view (what a plan gives),
    what it shows and the report type it draws, if any (its filters are on that)."""
    return [{'view': name, **view} for name, view in get_host().custom_views().items()]


def targets():
    """The targets a tile can be measured against, or a line chart draw: each one's slug (what a plan gives), name,
    what it counts (count, money or percentage) and its period."""
    kinds = {value: label.lower() for value, label in Target.TargetType.choices}
    return [
        {
            'target': target.slug,
            'name': target.name,
            'type': kinds.get(target.target_type),
            'period': target.get_period_type_display().lower(),
        }
        for target in Target.objects.order_by('name')
    ]


#: A table's maths column, as a plan names it: ``maths:`` and the id it gives itself.
MATHS_PREFIX = 'maths:'
#: Between a number column and a name, a second column of the same field in one table: currency_amount#total.
REPEAT = '#'
#: How the query builder names a filter that compares one field with another.
COMPARISON = '__field_vs_field'
#: How a filter's id ends where it is no column: a way of giving a date, or a comparison with another field.
NOT_A_COLUMN = (
    '__variable_date',
    '__variable_year',
    '__financial_variable_year',
    '__variable_month',
    '__variable_quarter',
    '__variable_day',
    COMPARISON,
)
MATHS_ID = re.compile(r'^[A-Za-z][A-Za-z0-9_]{0,39}$')


class ReportTypeCatalogue:
    """The columns, pivots, date fields and filters of one report type."""

    def __init__(self, slug):
        self.report_type = ReportType.objects.filter(slug=slug, hidden=False).select_related('content_type').first()
        if self.report_type is None:
            raise CatalogueError(f'There is no report type "{slug}". Use list_report_types.')
        self.model = self.report_type.content_type.model_class()
        self.builder_class = get_report_builder_class(model=self.model, report_type=self.report_type)
        self._mixin = QueryBuilderModalBaseMixin()
        self.name = self.report_type.name
        self._kinds = {}
        self._date_times = set()
        #: Those of its columns that come with a sum or count of their own, and with extra rows under a total.
        self._worked_out = set()
        self._extra_totals = set()
        self._lists = {}

    @cached_property
    def _fields_and_pivots(self):
        fields, pivots = [], []
        self._mixin._get_fields(
            base_model=self.model, fields=fields, report_builder_class=self.builder_class, pivot_fields=pivots
        )
        columns = {field['field']: field['label'] for field in fields if 'include' not in field}
        return columns, {pivot['field']: pivot['label'] for pivot in pivots}

    @property
    def columns(self):
        return self._fields_and_pivots[0]

    @property
    def pivots(self):
        return self._fields_and_pivots[1]

    @cached_property
    def date_fields(self):
        fields = []
        self._mixin._get_date_fields(base_model=self.model, fields=fields, report_builder_class=self.builder_class)
        return {field['id']: field['text'] for field in fields}

    @cached_property
    def number_fields(self):
        """Columns that hold a number, as the single value editor offers them for its field and numerator: what a
        tile can sum, average or take a percentage of, and a chart's series add up."""
        fields = []
        self._mixin._get_number_fields(base_model=self.model, fields=fields, report_builder_class=self.builder_class)
        return {field['id']: field['text'] for field in fields}

    @cached_property
    def option_fields(self):
        """What a report can be narrowed to one of by an option -- a company, a user -- as the report option
        editor offers them: {field: {'label', 'model'}}, the model as app.Model.ReportBuilderClass."""
        fields = []
        self._mixin._get_include_names(
            base_model=self.model, fields=fields, report_builder_class=self.builder_class, for_select2=False
        )
        return {
            field['field']: {'label': field['label'], 'model': field['include']['model']}
            for field in fields
            if field.get('include', {}).get('model')
        }

    @cached_property
    def bar_fields(self):
        """Fields a bar chart can have a bar per value of -- choices, what a row belongs to, yes/no -- as its editor
        offers them."""
        from advanced_report_builder.views.bar_charts import category_field_choices

        return dict(category_field_choices(self.report_type))

    @cached_property
    def model_fields(self):
        """The report type's own fields, as a tile's style picks them: {name: label}. A tile's first item shows
        one of these; ``split_fields`` are those it can split into segments."""
        return {name: label for name, (label, _) in self._model_fields.items()}

    @cached_property
    def split_fields(self):
        """Fields with a few values each -- choices, what a record belongs to, yes/no -- that a Segments tile splits
        its records by."""
        return {name: label for name, (label, splits) in self._model_fields.items() if splits}

    @cached_property
    def _model_fields(self):
        fields = {}
        for field in self.model._meta.get_fields():
            if not field.concrete or field.many_to_many or field.primary_key:
                continue
            splits = bool(field.choices or field.many_to_one or field.get_internal_type() == 'BooleanField')
            fields[field.name] = (str(field.verbose_name).capitalize(), splits)
        return fields

    @cached_property
    def link_fields(self):
        """Columns that link to a record's page: the row's own (``link``) and those of what it belongs to
        (``company__link``). A kanban card or calendar entry opens one when clicked."""
        fields = []
        self._mixin._get_column_link_fields(
            base_model=self.model, fields=fields, report_builder_class=self.builder_class
        )
        return {field['id']: field['text'] for field in fields}

    @cached_property
    def colour_fields(self):
        """Columns holding a colour (a company's colour, a user's label): what a kanban card or a calendar entry
        can be coloured by. Many records have none, and those keep the board's own colour."""
        fields = []
        self._mixin._get_colour_fields(base_model=self.model, fields=fields, report_builder_class=self.builder_class)
        return {field['id']: field['text'] for field in fields}

    @cached_property
    def date_ranges(self):
        """Date fields that are two dates -- a deadline given as earliest and latest -- as {field: (start, end)},
        each a plain date field of its own. A calendar or a split lane cannot draw the pair as one: it takes
        the start and the end."""
        ranges = {}
        for field_id in self.date_fields:
            column = self._mixin.get_field_details(
                base_model=self.model, field=field_id, report_builder_class=self.builder_class
            )[1]
            if isinstance(getattr(column, 'field', None), list | tuple):
                ranges[field_id] = (f'{field_id}_min', f'{field_id}_max')
        return ranges

    def is_column(self, key, maths=False):
        """Whether ``key`` names a column: one of the type's, or -- ``maths``, in a table -- a maths column or
        another column of a field it shows already."""
        return key in self.columns or (maths and (self.is_maths(key) or self.is_repeat(key)))

    def is_repeat(self, key):
        """Whether ``key`` is a number column with a name after it, so that a table can show the field twice."""
        if not isinstance(key, str) or REPEAT not in key:
            return False
        field, _, name = key.partition(REPEAT)
        return (
            bool(name)
            and field in self.columns
            and self.column_kind(field) in ('number', 'currency')
            and not self.is_worked_out(field)
        )

    @staticmethod
    def field_of(key):
        """The field a column shows, whatever name it goes by."""
        return key.partition(REPEAT)[0] if isinstance(key, str) else key

    @staticmethod
    def is_maths(key):
        return isinstance(key, str) and key.startswith(MATHS_PREFIX) and bool(MATHS_ID.match(key[len(MATHS_PREFIX) :]))

    def column_label(self, key):
        return 'Maths' if self.is_maths(key) else self.columns[self.field_of(key)]

    def is_free_id(self, name):
        """Whether ``name`` can be a column's id: a maths column would read one of the model's own fields as that
        field rather than as the column (check_mathematical_operand)."""
        if name in self.columns:
            return False
        try:
            self.model._meta.get_field(name)
        except FieldDoesNotExist:
            return True
        return False

    @cached_property
    def split_by_fields(self):
        """What a table's summed column can be split by, one column per value (the editor's "multiple columns"):
        what a row belongs to whose report builder says how to title its columns."""
        split = {}

        def walk(builder, model_here, prefix, title, came_from):
            for include_field, include in (getattr(builder, 'includes', None) or {}).items():
                app_label, model_name, class_name = include['model'].split('.')
                model = apps.get_model(app_label, model_name)
                if model == came_from or prefix.count('__') >= 2:
                    continue
                included = get_report_builder_class(model=model, class_name=class_name)
                if getattr(included, 'default_multiple_column_fields', None):
                    split[f'{prefix}{include_field}'] = f'{title}{include["title"]}'
                walk(included, model, f'{prefix}{include_field}__', f'{title}{include["title"]} -> ', model_here)

        walk(self.builder_class, self.model, '', '', None)
        return split

    @cached_property
    def repeat_fields(self):
        """What a multi value report's row can repeat per value or period of: columns that are a field of the model
        under their own path, which the report reads the values of, and which its filters can be narrowed to."""
        from advanced_report_builder.field_access import _model_filter_paths, _model_key

        offered = _model_filter_paths(_model_key(self.model))[0]
        fields = {}
        for column, label in self.columns.items():
            if column not in offered:
                continue
            try:
                django_field, _, _, path = self._mixin.get_field_details(
                    base_model=self.model, field=column, report_builder_class=self.builder_class
                )
            except (ReportError, LookupError, AttributeError, FieldDoesNotExist):
                continue
            if django_field is not None and path == column:
                fields[column] = label
        return fields

    @cached_property
    def maths_operands(self):
        """The number columns a maths column can work on row by row, as {column id: its database path}: those
        that are a field of the model, not worked out, under their own path (the report checks the path is one it
        offers)."""
        operands = {}
        for column in self.number_fields:
            try:
                django_field, _, _, path = self._mixin.get_field_details(
                    base_model=self.model, field=column, report_builder_class=self.builder_class
                )
            except (ReportError, LookupError, AttributeError, FieldDoesNotExist):
                continue
            if django_field is not None and path == column:
                operands[column] = path
        return operands

    def column_kind(self, field_id):
        """What a column holds, which decides the options it can have in a table: ``date`` (grouped by a
        period), ``currency`` and ``number`` (summed, averaged, totalled...), ``link``; ``worked_out`` for any other
        that comes with a sum or count of its own; ``many_text``, ``many_yes_no``
        or ``many_date`` for one listing several records' values; or ``other``. In the table editor's order."""
        if self.is_maths(field_id):
            return 'maths'
        field_id = self.field_of(field_id)
        if field_id not in self._kinds:
            try:
                django_field, column, _, _ = self._mixin.get_field_details(
                    base_model=self.model, field=field_id, report_builder_class=self.builder_class
                )
            except (ReportError, LookupError, AttributeError, FieldDoesNotExist):
                # A column the editor reaches another way (a related model's own report builder): no options.
                django_field, column = None, None
            if django_field is not None and isinstance(django_field, DATE_FIELDS):
                kind = 'date'
                if isinstance(django_field, DateTimeField):
                    self._date_times.add(field_id)
            elif isinstance(column, CURRENCY_COLUMNS):
                kind = 'currency'
            elif django_field is not None and isinstance(django_field, NUMBER_FIELDS):
                kind = 'number'
            elif isinstance(column, LINK_COLUMNS):
                kind = 'link'
            elif isinstance(column, REVERSE_FOREIGN_KEY_STR_COLUMNS | REVERSE_FOREIGN_KEY_CHOICE_COLUMNS):
                kind = 'many_text'
            elif isinstance(column, REVERSE_FOREIGN_KEY_BOOL_COLUMNS):
                kind = 'many_yes_no'
            elif isinstance(column, REVERSE_FOREIGN_KEY_DATE_COLUMNS):
                kind = 'many_date'
            else:
                kind = 'other'
            if getattr(column, 'annotations', None) and not kind.startswith('many_'):
                self._worked_out.add(field_id)
                # Neither text to group rows by nor a number to add up: the editor gives it a total.
                kind = 'worked_out' if kind == 'other' else kind
            if getattr(column, 'extra_totals', None) and kind in ('number', 'currency', 'worked_out'):
                self._extra_totals.add(field_id)
            self._kinds[field_id] = kind
        return self._kinds[field_id]

    def is_worked_out(self, field_id):
        """Whether a column comes with a sum or count of its own: a company's payments, its people."""
        self.column_kind(field_id)
        return self.field_of(field_id) in self._worked_out

    def has_extra_totals(self, field_id):
        """Whether the project gives a column extra rows under its total."""
        self.column_kind(field_id)
        return self.field_of(field_id) in self._extra_totals

    def list_catalogue(self, field_id):
        """The filters of the records a column of many lists, as its editor offers them."""
        if field_id not in self._lists:
            column = self._mixin.get_field_details(
                base_model=self.model, field=field_id, report_builder_class=self.builder_class
            )[1]
            self._lists[field_id] = ListCatalogue(column.report_builder_class_name)
        return self._lists[field_id]

    def is_date_time(self, field_id):
        """Whether a date column holds a time too."""
        self.column_kind(field_id)
        return field_id in self._date_times

    def database_field(self, field_id):
        """The database path behind a column or date field, e.g. for filtering on it directly."""
        return self._mixin.get_field_details(
            base_model=self.model, field=field_id, report_builder_class=self.builder_class
        )[3]

    @cached_property
    def order_fields(self):
        """What a kanban lane can be sorted on: columns backed by a database field, which its queryset is
        ordered by directly -- an annotation or a computed column would fail there."""
        fields = []
        self._mixin._get_fields(
            base_model=self.model,
            fields=fields,
            report_builder_class=self.builder_class,
            for_select2=True,
            show_order_by_fields=True,
            must_have_django_field=True,
        )
        return {field['id']: field['text'] for field in fields}

    @cached_property
    def _all_filters(self):
        return {
            definition['id']: definition
            for definition in self._mixin.get_query_builder_fields(self.model, self.builder_class)
        }

    @cached_property
    def filters(self):
        """Each filter that takes a value. Those comparing one field with another are a filter's ``value_field``
        (:meth:`comparison`), not listed twice over."""
        return {key: value for key, value in self._all_filters.items() if not key.endswith(COMPARISON)}

    def comparison(self, filter_id):
        """The editor's "Field vs Field" filter on the field ``filter_id`` filters: what it can be compared with
        (``values``), and how."""
        # A date has a filter per way of giving one, and none by its own name: that is its field, though.
        if (own := f'{filter_id.removesuffix(COMPARISON)}{COMPARISON}') in self._all_filters:
            return self._all_filters[own]
        field = self.filter_definition(filter_id)['field']
        for key, definition in self._all_filters.items():
            if key.endswith(COMPARISON) and definition['field'] == field:
                return definition
        raise CatalogueError(f'{filter_id} cannot be compared with another field.')

    # --- Lookups the model makes ----------------------------------------------------------------
    def search(self, text, limit=40):
        """Columns, pivots, date and number fields, a tile's style fields and filters whose id or label contains
        every word of ``text``."""
        words = [word.lower() for word in (text or '').split()]

        def matches(key, label):
            haystack = f'{key} {label}'.lower()
            return all(word in haystack for word in words)

        columns = _first({k: v for k, v in self.columns.items() if matches(k, v)}, limit)
        kinds = {key: self.column_kind(key) for key in columns}
        return {
            'columns': columns,
            # What a table can do with them: sum, average or total a number or currency, group a date by a period.
            'number_columns': [key for key, kind in kinds.items() if kind in ('number', 'currency')],
            'date_columns': [key for key, kind in kinds.items() if kind == 'date'],
            'currency_columns': [key for key, kind in kinds.items() if kind == 'currency'],
            'link_columns': [key for key, kind in kinds.items() if kind == 'link'],
            # Columns listing several records' values: text, yes/no or dates (delimiter, combine).
            'many_columns': {key: kind[5:] for key, kind in kinds.items() if kind.startswith('many_')},
            # Columns with a sum or count of their own, and those with extra rows to show under a total.
            'worked_out_columns': [key for key in kinds if self.is_worked_out(key)],
            'extra_total_columns': [key for key in kinds if self.has_extra_totals(key)],
            # Where the filters of a many column's records are: those of a report type, or listed here.
            'many_filters': {
                key: self.list_catalogue(key).described(limit)
                for key, kind in kinds.items()
                if kind.startswith('many_')
            },
            'pivots': _first({k: v for k, v in self.pivots.items() if matches(k, v)}, limit),
            'date_fields': _first({k: v for k, v in self.date_fields.items() if matches(k, v)}, limit),
            'link_fields': _first({k: v for k, v in self.link_fields.items() if matches(k, v)}, limit),
            'colour_fields': _first({k: v for k, v in self.colour_fields.items() if matches(k, v)}, limit),
            # What a tile or chart can sum, average or take a percentage of (its field and numerator).
            'number_fields': _first({k: v for k, v in self.number_fields.items() if matches(k, v)}, limit),
            # What a tile's style shows: the first item (any of model_fields), or segments (split_fields).
            'model_fields': _first({k: v for k, v in self.model_fields.items() if matches(k, v)}, limit),
            'split_fields': _first({k: v for k, v in self.split_fields.items() if matches(k, v)}, limit),
            # What a table's summed column, or a bar or line chart's series, can be split by: one column or series
            # per value (their split_by).
            'split_by_fields': _first({k: v for k, v in self.split_by_fields.items() if matches(k, v)}, limit),
            # What a multi value report's row can repeat per value of, or per period of a date (repeat_rows).
            'repeat_fields': _first({k: v for k, v in self.repeat_fields.items() if matches(k, v)}, limit),
            # What a report's options can narrow it to one of (each option's field).
            'option_fields': _first(
                {k: v['label'] for k, v in self.option_fields.items() if matches(k, v['label'])}, limit
            ),
            # What a bar chart can have a bar per value of (its category_field).
            'bar_fields': _first({k: v for k, v in self.bar_fields.items() if matches(k, v)}, limit),
            'filters': [
                self.describe_filter(definition)
                for key, definition in list(self.filters.items())
                if matches(key, definition.get('label', ''))
            ][:limit],
            # Fields a filter can compare with another field, in place of a value (its value_field).
            'field_comparisons': [
                {
                    'filter_id': key.removesuffix(COMPARISON),
                    'operators': definition['operators'],
                    'value_field': list(definition['values'])[:limit],
                }
                for key, definition in self._all_filters.items()
                if key.endswith(COMPARISON) and matches(key.removesuffix(COMPARISON), definition.get('label', ''))
            ][:limit],
        }

    def describe_filter(self, definition):
        described = _describe_filter(definition)
        if self.in_pence(definition['id']):
            described['unit'] = 'pence (or cents), though reports show pounds: 500.00 is given as 50000'
        return described

    def in_pence(self, filter_id):
        """Whether a filter's values are pence, of an amount reports show in pounds."""
        definition = self._all_filters.get(filter_id)
        if filter_id.endswith(NOT_A_COLUMN) or (definition and definition.get('type') is None):
            # Not left to the lookup below to refuse: REPORT_BUILDER_UNOFFERED_FIELD_PATHS can let it through to it. Nor
            # is one not offered taken for one of these: a saved filter may be on an amount that is offered no more.
            return False
        try:
            column = self._mixin.get_field_details(
                base_model=self.model, field=filter_id, report_builder_class=self.builder_class
            )[1]
        except (ReportError, LookupError, AttributeError, FieldDoesNotExist):
            return False  # A filter that is no column: a way of giving a date, say.
        return isinstance(column, CurrencyPenceColumn)

    def distinct_values(self, filter_id, query=None, limit=50):
        """The values a text filter's field actually holds, most common first."""
        definition = self.filter_definition(filter_id)
        choices = definition.get('values')
        if choices:
            # A choice list can run to thousands (every company, every person): the first ``limit``
            # and how many more, never the lot.
            listed = dict(list(choices.items())[:limit])
            return {'choices': listed, 'more': max(len(choices) - len(listed), 0)}
        field = definition['field']
        queryset = self.queryset(query)
        try:
            rows = list(
                queryset.order_by()
                .values_list(field)
                .annotate(n=Count('pk', distinct=True))
                .order_by('-n')[: limit + 1]
            )
        except FieldError as error:
            raise CatalogueError(f'Values of {filter_id} cannot be listed: {error}') from error
        return {
            'values': [{'value': value, 'rows': count} for value, count in rows[:limit]],
            'more': len(rows) > limit,
        }

    def count_rows(self, query=None):
        return self.queryset(query).count()

    # --- Used by the plan -------------------------------------------------------------------------
    def filter_definition(self, filter_id):
        definition = self.filters.get(filter_id)
        if definition is None:
            raise CatalogueError(f'"{filter_id}" is not a filter of {self.name}. Search for one.')
        return definition

    def queryset(self, query=None):
        """The rows the host lets the assistant see, filtered by ``query`` as the report pages filter them."""
        host = get_host()
        queryset = host.queryset(self.model)
        if query and query.get('rules'):
            queryset = host.filter_query().process_query_filters(queryset, query)
        return queryset

    def pivot_database_field(self, pivot_id):
        """The field a pivot groups on, walking the includes the pivot id was prefixed with."""
        return _pivot_field(self.builder_class, pivot_id, prefix='', seen=set())


class ListCatalogue(ReportTypeCatalogue):
    """The filters of the records a column of many lists, which may have no report type to search."""

    def __init__(self, class_path):
        app_label, model, class_name = class_path.split('.')
        self.model = apps.get_model(app_label, model)
        self.builder_class = get_report_builder_class(model=self.model, class_name=class_name)
        self._mixin = QueryBuilderModalBaseMixin()
        self.report_type = next(
            (
                report_type
                for report_type in ReportType.objects.filter(hidden=False, report_builder_class_name=class_name)
                if report_type.content_type.model_class() is self.model
            ),
            None,
        )
        self.name = self.report_type.name if self.report_type else str(self.model._meta.verbose_name)

    def described(self, limit):
        """Where the model finds them: a report type's are searched, so only its slug is given."""
        if self.report_type:
            return {'filters_of_report_type': self.report_type.slug}
        return {'filters': [self.describe_filter(definition) for definition in list(self.filters.values())[:limit]]}


def _pivot_field(builder_class, pivot_id, prefix, seen):
    for code, pivot in builder_class.pivot_fields.items():
        if prefix + code == pivot_id:
            return prefix + pivot['field']
    for include_field, include in builder_class.includes.items():
        if not pivot_id.startswith(f'{prefix}{include_field}__') or include['model'] in seen:
            continue
        app_label, model, class_name = include['model'].split('.')
        include_class = get_report_builder_class(model=apps.get_model(app_label, model), class_name=class_name)
        found = _pivot_field(include_class, pivot_id, f'{prefix}{include_field}__', seen | {include['model']})
        if found:
            return found
    return None


def _describe_filter(definition):
    """A filter as the model needs to see it: what to call it, how, and with which values."""
    described = {
        'filter_id': definition['id'],
        'label': definition.get('label', ''),
        'operators': definition['operators'],
    }
    values = definition.get('values')
    if values:
        described['values'] = _first(values, 60)
        described['multiple'] = bool(definition.get('multiple'))
    else:
        described['type'] = definition.get('type', 'string')
    return described


def _first(mapping, limit):
    return dict(list(mapping.items())[:limit])
