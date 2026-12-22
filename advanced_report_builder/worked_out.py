"""Columns worked out from a list each row has: a company's payments added up, its people counted.

Two in one query join both lists to the row, and each is repeated for every item of the other: a company with 3 people
and £100 of contracts shows £300. Worked out in a query of its own, each is told of nothing but its row.
"""

import copy

from django.core.exceptions import FieldError
from django.db.models import Count, Max, Min, OuterRef, Subquery, Sum
from django.db.models.expressions import Col
from django.db.models.fields.reverse_related import ForeignObjectRel

#: What makes a group's value out of its records' own values.
OF_A_GROUP = {Sum: Sum, Count: Sum, Min: Min, Max: Max}


class OfARecord(Subquery):
    """A record's own value. An aggregate to the query showing it, as what it stands in for was: the query stays
    grouped by record, where a filter on a list would otherwise repeat its rows."""

    contains_aggregate = True

    def get_group_by_cols(self, *args, **kwargs):
        return []


def relations_joined(query, annotations):
    """The relations working out ``annotations`` joins to ``query``, and the annotations as the query has them."""
    try:
        joined = query.annotate(**annotations).query
    except FieldError:
        # Worked out from the table's other columns, as a maths column is.
        return [], {}
    relations = [getattr(join, 'join_field', None) for join in joined.alias_map.values()]
    return [relation for relation in relations if relation is not None], joined.annotations


def adds_up(expression, relations):
    """Whether a group's value can be made from its records' own.

    Not an average or a joined up list, nor values counted once each, as two records can share one. But an item counted
    by its key, reached only by going from a record to its own items, belongs to one record."""
    if type(expression) not in OF_A_GROUP:
        return False
    if not getattr(expression, 'distinct', False) or type(expression) in (Min, Max):
        return True
    counted = expression.get_source_expressions()[0]
    return (
        type(expression) is Count
        and isinstance(counted, Col)
        and counted.target.primary_key
        and all(isinstance(relation, ForeignObjectRel) and relation.one_to_many for relation in relations)
    )


def separate_worked_out_columns(table):
    """Give each of ``table``'s columns worked out from a list a query of its own.

    Where the table groups its rows, a group's value is made from those of its records. One that cannot be is left in
    the table's own query."""
    grouped = bool(table.initial_values) or any(column.annotations_value for column in table.columns)
    query = table.base_queryset().order_by()
    for index, column in enumerate(table.columns):
        if not column.annotations:
            continue
        relations, resolved = relations_joined(query, column.annotations)
        if not any(isinstance(relation, ForeignObjectRel) and not relation.one_to_one for relation in relations):
            continue
        if grouped and not all(adds_up(resolved[name], relations) for name in column.annotations):
            continue
        row = query.filter(pk=OuterRef('pk')).values('pk')
        worked_out = {name: row.annotate(**column.annotations).values(name)[:1] for name in column.annotations}
        if grouped:
            worked_out = {name: OF_A_GROUP[type(resolved[name])](Subquery(own)) for name, own in worked_out.items()}
        else:
            worked_out = {name: OfARecord(own) for name, own in worked_out.items()}
        # A copy, as a column can be shared by every table that shows it: the table is all they still share.
        column = copy.deepcopy(column, {id(column.table): column.table})
        field, model_path = column.field, column.model_path
        # The names and fields have the path already: without it here, the setters leave them alone.
        column.model_path = ''
        column.annotations = worked_out
        column.field = field
        column.model_path = model_path
        table.columns[index] = column
