"""A report's saved queries changed one at a time: its versions (the dropdown a table or chart can have) and a tile
report's tiles, each one saved query. Renamed, re-filtered, taken out and put in another order -- what the report
editor's version list does -- checked here and written by :func:`apply`.

A query's filters are the ones its report's queries all share (``version_base``) with its own on top: re-filtering
one replaces its own and keeps the shared ones."""

from django.db.models import F

from advanced_report_builder.ai.common import MAX_VERSION_NAME
from advanced_report_builder.ai.rules import _rules, tangled_fields, version_base, with_rules
from advanced_report_builder.models import DashboardReport, ReportQuery

#: Changing a report's versions; a tile report's tiles are changed through its items.
SCHEMA = {
    'version_changes': {
        'type': 'array',
        'items': {
            'type': 'object',
            'properties': {
                'version': {'type': 'string', 'description': 'the name the version has now.'},
                'name': {'type': ['string', 'null'], 'description': 'a new name for it.'},
                'filters': {
                    'type': ['array', 'null'],
                    'description': "its own filters, in place of the ones it has; the report's shared ones stay.",
                },
                'delete': {'type': 'boolean', 'description': 'take this version out.'},
            },
            'required': ['version'],
        },
        'description': (
            'changing a report (report_id): its versions, each by the name it has -- renamed, given its own filters '
            'again, or taken out. read_report gives their names and filters.'
        ),
    },
    'reorder': {
        'type': 'array',
        'items': {'type': 'string'},
        'description': (
            'changing a report (report_id): the names of its versions (its tiles, for a tile report) in the order '
            'wanted; any left out keep their order, after those given.'
        ),
    },
}


def resolve(entries, order, existing, catalogue, where, errors, *, noun='version', adding=()):
    """``entries`` -- {name: the name it has, rename, filters (None to keep), delete} -- and ``order`` checked
    against ``existing``'s queries: {'queries': [{'pk', 'name', 'rules', 'delete'}], 'order': [names] or None}.
    ``adding``: the names of queries this change adds, which ``order`` may name too."""
    queries = list(existing.reportquery_set.order_by('order', 'pk'))
    by_name = {query.name.strip().lower(): query for query in queries}
    base = version_base([query.query for query in queries])
    names = {query.pk: query.name for query in queries}
    resolved = []
    seen = set()
    for number, entry in enumerate(entries or (), start=1):
        here = f'{where} {noun} {number}'
        current = str(entry.get('name') or '').strip()
        query = by_name.get(current.lower())
        if query is None:
            errors.append(f'{here}: it has no {noun} "{current}" (its {noun}s: {", ".join(q.name for q in queries)}).')
            continue
        if query.pk in seen:
            errors.append(f'{here}: give each {noun} once.')
            continue
        seen.add(query.pk)
        change = {'pk': query.pk, 'name': None, 'rules': None, 'delete': bool(entry.get('delete'))}
        rename = str(entry.get('rename') or '').strip()
        if rename and rename != query.name:
            if len(rename) > MAX_VERSION_NAME:
                errors.append(f'{here}: a name can be at most {MAX_VERSION_NAME} characters.')
            change['name'] = rename
            names[query.pk] = rename
        if entry.get('filters') is not None and not change['delete']:
            change['rules'] = _rules(catalogue, entry['filters'], here, errors)
            if tangled := tangled_fields(base, change['rules']):
                errors.append(
                    f"{here}: the report's filter on {', '.join(sorted(tangled))} is one of several alternatives "
                    f'("any of"), so a {noun}\'s own filter cannot take its place.'
                )
        resolved.append(change)
    deleted = {change['pk'] for change in resolved if change['delete']}
    if deleted and len(deleted) == len(queries) and not adding:
        errors.append(f'{where}: this would take out every {noun}; a report needs at least one.')
    kept = [names[query.pk] for query in queries if query.pk not in deleted]
    taken = [name.lower() for name in [*kept, *adding]]
    for name in {name for name in taken if taken.count(name) > 1}:
        errors.append(f'{where}: two {noun}s would be called "{name}".')
    if order:
        known = {name.lower() for name in [*kept, *adding]}
        unknown = [name for name in order if str(name).strip().lower() not in known]
        if unknown:
            errors.append(f'{where}: reorder names {", ".join(unknown)}, not {noun}s it will have.')
    return {'queries': resolved, 'order': [str(name).strip() for name in order] if order else None}


def apply(report, changes, *, base=None):
    """Write ``changes`` (from :func:`resolve`) to ``report``'s queries. Taking one out takes the dashboard slots
    pinned to it (a tile's own) with it; the builder records them first, for Undo. A renamed tile's slots that showed
    its name show the new one. ``base``: the shared filters a re-filtered query starts from, read before any query
    was added in this change."""
    if not changes:
        return
    queries = list(report.reportquery_set.order_by('order', 'pk'))
    if base is None:
        base = version_base([query.query for query in queries])
    for change in changes['queries']:
        query = ReportQuery.objects.filter(pk=change['pk'], report=report).first()
        if query is None:
            continue
        if change['delete']:
            query.delete()
            continue
        if change['name']:
            DashboardReport.objects.filter(report_query=query, name_override=query.name).update(
                name_override=change['name']
            )
            query.name = change['name']
        if change['rules'] is not None:
            query.query = with_rules(base, change['rules'])
        query.report = report
        query.save()
    if changes['order']:
        wanted = [name.lower() for name in changes['order']]
        queries = list(report.reportquery_set.order_by('order', 'pk'))
        ranked = sorted(
            queries,
            key=lambda q: (wanted.index(q.name.lower()) if q.name.lower() in wanted else len(wanted), q.order, q.pk),
        )
        for position, query in enumerate(ranked, start=1):
            # update(), not save(): save() renumbers a query that has no order, and saves its report each time.
            ReportQuery.objects.filter(pk=query.pk).update(order=position)
        _reorder_places(report, [query.pk for query in ranked])


#: Where a slot is on its dashboard: what a reorder hands from one tile to another.
PLACE_FIELDS = ('order', 'top', 'grid_x', 'grid_y', 'grid_w', 'grid_h')


def _reorder_places(report, query_ids):
    """On each dashboard, the places ``report``'s tiles have handed round so they run in ``query_ids``'s order:
    the same places, so the tiles stay where they were among the rest."""
    slots = DashboardReport.objects.filter(report=report, report_query_id__in=query_ids)
    for dashboard_id in sorted(set(slots.values_list('dashboard_id', flat=True))):
        here = list(
            slots.filter(dashboard_id=dashboard_id)
            .order_by('order', 'pk')
            .values('pk', 'report_query_id', *PLACE_FIELDS)
        )
        places = [{field: slot[field] for field in PLACE_FIELDS} for slot in here]
        wanted = sorted(here, key=lambda slot: (query_ids.index(slot['report_query_id']), slot['pk']))
        for slot, place in zip(wanted, places, strict=True):
            DashboardReport.objects.filter(pk=slot['pk']).update(**place)


def place_new(report, query, label):
    """Give a tile added to ``report`` a slot of its own on every dashboard its tiles are on: straight after its
    last tile there, sized as that one is (not boxed on a grid: it is drawn after the boxed ones)."""
    # A set, not distinct(): the slots' default ordering would make each slot distinct.
    dashboards = sorted(set(DashboardReport.objects.filter(report=report).values_list('dashboard_id', flat=True)))
    for dashboard_id in dashboards:
        last = DashboardReport.objects.filter(dashboard_id=dashboard_id, report=report).order_by('-order').first()
        DashboardReport.objects.filter(dashboard_id=dashboard_id, order__gt=last.order).update(order=F('order') + 1)
        DashboardReport.objects.create(
            dashboard_id=dashboard_id,
            report=report,
            report_query=query,
            name_override=label,
            order=last.order + 1,
            top=last.top,
            display_option=last.display_option,
            size=last.size,
            show_versions=False,
            show_options=last.show_options,
            options=last.options,
        )
