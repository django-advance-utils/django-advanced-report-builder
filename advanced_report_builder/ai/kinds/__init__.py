"""One module per kind of report a plan can hold, each with everything about that kind: its part of the plan's
schema, its checks (``resolve``, and ``resolve_edit`` where one can be changed in place), how it is built
(``build``, ``edit``) and how it is read back (``read``).

A module says what it is with ``KIND`` (its name in a plan), ``INSTANCE_TYPE`` (the report builder's), ``EDITABLE``
(changed in place by a plan's report_id), ``LINKS`` (its rows, cards or entries open a record) and ``BOARD`` (its
query is on each lane or set of entries, not on the report).
"""

from advanced_report_builder.ai.kinds import bar, calendar, kanban, pie, single_value, table

#: Every kind, in the order a plan lists them.
BY_KIND = {module.KIND: module for module in (table, single_value, bar, pie, kanban, calendar)}
BY_INSTANCE_TYPE = {module.INSTANCE_TYPE: module for module in BY_KIND.values()}
KINDS = tuple(BY_KIND)
#: Kinds whose query lives on each lane or set of entries rather than on the report: no versions, no Standard query.
BOARDS = tuple(kind for kind, module in BY_KIND.items() if getattr(module, 'BOARD', False))
#: Report builder instance type -> plan kind, for the kinds a plan can change in place.
EDITABLE = {module.INSTANCE_TYPE: kind for kind, module in BY_KIND.items() if module.EDITABLE}


def schema():
    """The report properties only some kinds take, from each kind's module."""
    properties = {}
    for module in BY_KIND.values():
        properties.update(module.SCHEMA)
    return properties


def item_schema():
    """The item properties only some kinds take, such as a tile's target."""
    properties = {}
    for module in BY_KIND.values():
        properties.update(getattr(module, 'ITEM_SCHEMA', {}))
    return properties
