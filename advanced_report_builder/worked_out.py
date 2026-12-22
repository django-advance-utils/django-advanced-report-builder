"""Columns worked out from a list each row has: a company's payments added up, its people counted.

Two in one query join both lists to the row, and each is repeated for every item of the other: a company with 3 people
and £100 of contracts shows £300. Worked out in a query of its own, each is told of nothing but its row.
"""

import copy

from django.core.exceptions import FieldError
from django.db.models import BooleanField, Func, OuterRef, Subquery, Value
from django.db.models.fields.reverse_related import ForeignObjectRel


class WorkedOut(Subquery):
    """A row's own value. An aggregate to the query showing it, as what it stands in for was: the query stays grouped
    as it was, where a filter on a list would otherwise repeat its rows."""

    contains_aggregate = True

    def get_group_by_cols(self, *args, **kwargs):
        return []


class InGroup(Func):
    """Whether a record is one of those the row outside is made of. Not told to Django as the aggregate it has, which
    is the outside query's, not that of the query it filters."""

    template = '%(expressions)s))'
    arg_joiner = ' = ANY(ARRAY_AGG('
    output_field = BooleanField()


def relations_joined(query, annotations):
    """The relations working out ``annotations`` joins to ``query``."""
    try:
        joined = query.annotate(**annotations).query
    except FieldError:
        # Worked out from the table's other columns, as a maths column is.
        return []
    relations = [getattr(join, 'join_field', None) for join in joined.alias_map.values()]
    return [relation for relation in relations if relation is not None]


def separate_worked_out_columns(table):
    """Give each of ``table``'s columns worked out from a list a query of its own: over the row's record or, where the
    table groups its rows, all of the group's."""
    grouped = bool(table.initial_values) or any(column.annotations_value for column in table.columns)
    query = table.base_queryset().order_by()
    if grouped:
        # One value for them all: grouped by something that is the same for each.
        own = query.filter(InGroup('pk', OuterRef('pk'))).annotate(_group=Value(1)).values('_group')
    else:
        own = query.filter(pk=OuterRef('pk')).values('pk')
    for index, column in enumerate(table.columns):
        if not column.annotations:
            continue
        relations = relations_joined(query, column.annotations)
        if not any(isinstance(relation, ForeignObjectRel) and not relation.one_to_one for relation in relations):
            continue
        worked_out = {
            name: WorkedOut(own.annotate(**column.annotations).values(name)[:1]) for name in column.annotations
        }
        # A copy, as a column can be shared by every table that shows it: the table is all they still share.
        column = copy.deepcopy(column, {id(column.table): column.table})
        field, model_path = column.field, column.model_path
        # The names and fields have the path already: without it here, the setters leave them alone.
        column.model_path = ''
        column.annotations = worked_out
        column.field = field
        column.model_path = model_path
        table.columns[index] = column
