"""The kinds of report a plan can hold, each a :class:`~advanced_report_builder.ai.kinds.base.ReportKind`.

The report builder's own are registered here: ``table``, ``tiles``, ``bar``, ``line``, ``pie``, ``funnel``,
``kanban`` and ``calendar``.
A project adds its own, or replaces one, by naming them in ``ADVANCED_REPORT_BUILDER_AI_KINDS`` (dotted paths to
the classes), or with :func:`register`. A kind with the name of one already registered takes its place.

plan, builder and existing ask only this registry. The plan schema is put together from the registered kinds'
own properties (``schema``, ``item_schema``), and a setting given to a kind that does not take it is refused here,
from the same schemas -- so a kind never checks another's settings.
"""

from django.conf import settings
from django.utils.module_loading import import_string

#: The report builder's own kinds, in the order a plan lists them.
DEFAULT_KINDS = (
    'advanced_report_builder.ai.kinds.table.TableKind',
    'advanced_report_builder.ai.kinds.single_value.TilesKind',
    'advanced_report_builder.ai.kinds.bar.BarKind',
    'advanced_report_builder.ai.kinds.line.LineKind',
    'advanced_report_builder.ai.kinds.pie.PieKind',
    'advanced_report_builder.ai.kinds.funnel.FunnelKind',
    'advanced_report_builder.ai.kinds.kanban.KanbanKind',
    'advanced_report_builder.ai.kinds.calendar.CalendarKind',
    'advanced_report_builder.ai.kinds.multi.MultiValueKind',
    'advanced_report_builder.ai.kinds.custom.CustomKind',
)

_registry = None


def _instance(kind):
    if isinstance(kind, str):
        kind = import_string(kind)
    return kind() if isinstance(kind, type) else kind


def _kinds():
    global _registry
    if _registry is None:
        registry = {}
        for path in (*DEFAULT_KINDS, *getattr(settings, 'ADVANCED_REPORT_BUILDER_AI_KINDS', ())):
            kind = _instance(path)
            registry[kind.kind] = kind
        _registry = registry
    return _registry


def register(kind):
    """Add a kind (a ReportKind subclass, an instance of one, or a dotted path to either), or put it in the place of
    the registered kind with its name. Build the plan schema afresh after (``plan.plan_schema()``)."""
    kind = _instance(kind)
    _kinds()[kind.kind] = kind
    return kind


def reset():
    """Forget every kind registered since, and read the setting again."""
    global _registry
    _registry = None


def all_kinds():
    return list(_kinds().values())


def names():
    return list(_kinds())


def get(name):
    """The kind a plan names, or None."""
    return _kinds().get(name)


def for_instance_type(instance_type):
    """The kind of a stored report (``Report.instance_type``), or None for one no kind builds."""
    return next((kind for kind in _kinds().values() if kind.instance_type == instance_type), None)


# --- The plan schema, from the kinds ------------------------------------------------------------------------
def _owners(attribute):
    """{property: [the kinds that take it]}, from each kind's ``schema`` or ``item_schema``."""
    owners = {}
    for kind in _kinds().values():
        for key in getattr(kind, attribute):
            owners.setdefault(key, []).append(kind)
    return owners


def _and(words):
    return words[0] if len(words) == 1 else f'{", ".join(words[:-1])} and {words[-1]}'


def _merged(attribute):
    """Each property the kinds take, once: as the first kind to take it gives it, described by every kind that takes
    it -- "tables only: ..." for one, "tables: ... kanbans: ..." for several."""
    properties = {}
    for key, kinds in _owners(attribute).items():
        prop = {name: value for name, value in getattr(kinds[0], attribute)[key].items() if name != 'description'}
        # Choices several kinds give are all offered -- a tile's value and a chart's -- each kind checking its own.
        for kind in kinds[1:]:
            for choice in getattr(kind, attribute)[key].get('enum', ()):
                if 'enum' in prop and choice not in prop['enum']:
                    # Before the None that says it can be left out, which stays last.
                    at = prop['enum'].index(None) if None in prop['enum'] else len(prop['enum'])
                    prop['enum'] = [*prop['enum'][:at], choice, *prop['enum'][at:]]
        described = [(kind.plural, getattr(kind, attribute)[key].get('description', '')) for kind in kinds]
        if len(kinds) == 1:
            prop['description'] = f'{described[0][0]} only: {described[0][1]}'.rstrip(': ')
        else:
            # Said once for all the kinds that describe it alike.
            alike = {}
            for plural, text in described:
                if text:
                    alike.setdefault(text, []).append(plural)
            uses = ' '.join(f'{_and(plurals)}: {text}' for text, plurals in alike.items())
            prop['description'] = uses or f'{_and([plural for plural, _ in described])} only.'
        properties[key] = prop
    return properties


def schema():
    """The report properties only some kinds take, and changing a report's versions (or tiles), which any with
    versions takes."""
    from advanced_report_builder.ai import queries

    return {**_merged('schema'), **queries.SCHEMA}


def item_schema():
    """The item properties only some kinds take, such as a tile's target or a kanban lane's split."""
    return _merged('item_schema')


def uses(attribute):
    """What each kind makes of a property every report has -- its columns, its items -- for the model: "table: the
    columns, in order. ..." from each kind's ``columns_use`` or ``items_use``."""
    return ' '.join(
        f'{kind.kind}: {getattr(kind, attribute)}' for kind in _kinds().values() if getattr(kind, attribute)
    )


def versioned():
    """The kinds that have versions, by name: "table/bar/pie"."""
    return '/'.join(kind.kind for kind in _kinds().values() if kind.has_versions)


def kind_description():
    """What each kind is, for the model."""
    return '; '.join(f'{kind.kind} = {kind.description}' for kind in _kinds().values() if kind.description) + '.'


# --- Settings given to a kind that does not take them --------------------------------------------------------
def _given(value):
    return value not in (None, '', [], False)


def check_owned(report, kind, where, errors):
    """Every report and item property that only some kinds take, given to ``kind`` when it is not one of them: a
    mistake to point out, not something to drop quietly and describe as done."""
    for attribute, entries in (('schema', [(where, report)]), ('item_schema', _items(report, where))):
        refused = {}
        for here, entry in entries:
            for key, kinds in _owners(attribute).items():
                if kind not in kinds and _given(entry.get(key)):
                    refused.setdefault((here, tuple(k.plural for k in kinds)), []).append(key)
        for (here, plurals), keys in refused.items():
            verb = 'is' if len(keys) == 1 else 'are'
            errors.append(f'{here}: {_and(keys)} {verb} for {_and(list(plurals))} only.')


def _items(report, where):
    items = report.get('items') or []
    return [(f'{where} item {number}', item) for number, item in enumerate(items, start=1) if isinstance(item, dict)]
