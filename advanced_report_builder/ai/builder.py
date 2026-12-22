"""Turns a checked plan into report builder records: reports, their queries, and a dashboard.

Each kind of report is built by its kind in :mod:`.kinds`; this module makes them, changes existing ones, and
does what a plan does to a dashboard -- placing, replacing, arranging, removing -- with Undo and Discard.

Each report a request builds has the request's marker written into its notes, so a person can see
where it came from. That is provenance only: what a request built is found again by the ids the
caller recorded from :func:`build`, never by the marker -- the report builder's Duplicate copies
notes, and a person's copy must not go with a Discard.
"""

from collections import defaultdict

from django.db.models import Q

from advanced_report_builder.ai import dashboards, existing, kinds, options, report_settings, targets
from advanced_report_builder.ai.host import get_host
from advanced_report_builder.models import Dashboard, DashboardReport, Report, ReportQuery

MARKER_PREFIX = '[ai-report:'


def marker(request_id):
    """Written into the notes of every report a request builds, so a person can see where it came
    from. Nothing is found by it: the request records the ids of what it built, because the report
    builder's Duplicate copies notes, and a person's copy must never go with a Discard."""
    return f'{MARKER_PREFIX}{request_id}]'


def built_reports(report_ids):
    return Report.objects.filter(pk__in=report_ids or [])


def discard(report_ids, created_dashboard_id=None):
    """Delete the reports one request built, and the dashboard it made if that is now empty.

    Only a dashboard the request created can go: one it merely added reports to is someone's own,
    and may have been empty before it started."""
    built_reports(report_ids).delete()
    if created_dashboard_id:
        dashboard = Dashboard.objects.filter(pk=created_dashboard_id).first()
        if dashboard is not None and not dashboard.dashboardreport_set.exists():
            dashboard.delete()


def build(resolved, *, request_id, prefix=''):
    """Make the new reports, change the existing ones, and place the new ones on a dashboard.

    Returns what was made, what was changed, and a snapshot of every changed report as it was --
    which is what undoes the change. A changed report never carries the request's marker: that
    marker is what Discard deletes by, and the report is someone's own.
    """
    note = marker(request_id)
    made = []
    changed = []
    edits = []
    snapshots = []
    # Slots of the reports changed, which a change to their tiles or versions can rename or take away: for Undo.
    slot_changes = []
    # How many of each kind this plan has built so far: a tile report takes the next of the tile colours.
    numbers = defaultdict(int)
    for spec in resolved['reports']:
        if spec.get('edit') is not None:
            # Locked and read afresh inside the build's transaction: the copy the plan was checked
            # against may be minutes old, and an edit saved since must be neither overwritten by this
            # change nor missing from the snapshot Undo puts back.
            locked = Report.objects.select_for_update().filter(pk=spec['edit'].pk).first()
            if locked is None:
                raise existing.ExistingError(
                    f'Report {spec["edit"].pk} has been deleted since the plan was checked. Look again with '
                    'find_existing.'
                )
            spec['edit'] = locked
            saved = existing.snapshot(spec['edit'])
            # Its queries as they were, by id: one renamed is still one it had, for Undo's check.
            saved['query_ids'] = list(locked.reportquery_set.values_list('pk', flat=True))
            slots = DashboardReport.objects.select_for_update().filter(report=locked)
            rows = {row['id']: row for row in slots.values(*SLOT_ROW)}
            before = _layout(DashboardReport.objects.filter(pk__in=rows))
            changed.append(_edit(spec, prefix))
            after = _layout(DashboardReport.objects.filter(pk__in=rows))
            slot_changes += _changes(before, after)
            # Its own places for tiles it added: Undo takes them away with the tiles.
            saved['placed_slot_ids'] = list(
                DashboardReport.objects.filter(report=locked).exclude(pk__in=rows).values_list('pk', flat=True)
            )
            # Gone with a tile or version taken out: put back by Undo once the query is back.
            slot_changes += [
                {'slot_id': pk, 'before': before[pk], 'after': None, 'row': rows[pk]} for pk in rows if pk not in after
            ]
            edits.append(spec)
            # What the report looks like straight after the change: Undo only puts the old one back
            # while the report still looks like this, so it never overwrites later work.
            saved['after'] = existing.fingerprint(spec['edit'])
            snapshots.append(saved)
            continue
        name = f'{prefix}{spec["name"]}'
        report = kinds.get(spec['kind']).build(spec, name, note, number=numbers[spec['kind']])
        options.save_options(report, spec.get('options'))
        numbers[spec['kind']] += 1
        if spec.get('replaces'):
            _carry_over(spec['replaces'], report)
        report_settings.apply(report, spec.get('report_settings'), note=note)
        made.append((spec, report))
    # Made for a dashboard, a report is only on it -- not in the list of reports -- unless the plan says it is
    # shared; one that takes another's place is as that one was.
    for spec, report in made:
        shared = spec.get('shared')
        if shared is None and spec.get('replaces'):
            shared = Report.objects.filter(pk=spec['replaces']).values_list('shared', flat=True).first()
        if shared is None:
            shared = not (resolved.get('dashboard') or resolved.get('dashboard_name'))
        if shared != report.shared:
            Report.objects.filter(pk=report.pk).update(shared=shared)
            report.shared = shared

    dashboard = resolved.get('dashboard')
    created = None
    # A dashboard is made only to hold new reports: a plan that only changes reports makes none.
    settings = resolved.get('dashboard_settings') or {}
    if (made or resolved.get('place')) and dashboard is None and resolved['dashboard_name']:
        dashboard = created = Dashboard.objects.create(
            name=f'{prefix}{resolved["dashboard_name"]}',
            **{'display_option': 2, 'layout': dashboards.NEW_LAYOUT, **settings},
        )
    layout_changes = list(slot_changes)
    if settings and created is None and dashboard is not None:
        # Locked and read afresh, as a report is: Undo puts back what it was just before this change.
        dashboard = Dashboard.objects.select_for_update().get(pk=dashboard.pk)
        if change := dashboards.change_dashboard(dashboard, settings):
            layout_changes.append(change)
    versioned = [report.pk for spec, report in zip(edits, changed, strict=True) if spec.get('versions')]
    if versioned:
        # A report given versions shows their dropdown wherever it is on a dashboard, a slot pinned to one
        # of its queries included. Locked first, so a dashboard edit saved meanwhile is neither lost nor
        # taken into what Undo would compare with.
        slots = DashboardReport.objects.select_for_update().filter(report_id__in=versioned)
        before = _layout(slots)
        DashboardReport.objects.filter(pk__in=before).update(show_versions=True)
        layout_changes += _changes(before, _layout(DashboardReport.objects.filter(pk__in=before)))
    placed = []
    if dashboard is not None and (made or resolved.get('arrange') or resolved.get('remove') or resolved.get('place')):
        # Every slot as it was, locked for the rest of the build: Undo puts back whichever the build moved,
        # resized or handed over, and a dashboard edit cannot land between this reading and the moves.
        before = _layout(DashboardReport.objects.select_for_update().filter(dashboard=dashboard))
        _check_still_placed(dashboard, resolved, made)
        layout_changes += _take_off(dashboard, resolved.get('remove'))
        for spec, report in made:
            if spec.get('replaces'):
                _take_place(dashboard, spec['replaces'], report)
            elif kinds.get(spec['kind']).slot_per_query:
                for query in report.reportquery_set.order_by('order', 'pk'):
                    _place(dashboard, report, spec, query=query, name=query.name)
            else:
                _place(dashboard, report, spec)
        for entry in resolved.get('place') or ():
            placed += _place_existing(dashboard, entry)
        # Reports already there are moved first, so a new report put after one of them goes where that one
        # ends up. A report replaced in this plan has handed its slot to its successor: "after" it means
        # after that.
        successor = {spec['replaces']: report.pk for spec, report in made if spec.get('replaces')}
        moves = [
            (move['report_id'], move['after'], move.get('top'))
            for move in resolved.get('arrange', [])
            if move.get('after') or move.get('top') is not None
        ]
        moves += [
            (report.pk, successor.get(spec['after'], spec['after']), None) for spec, report in made if spec.get('after')
        ]
        moves += [(entry['report_id'], entry['after'], None) for entry in resolved.get('place') or () if entry['after']]
        _arrange(dashboard, moves)
        for move in resolved.get('arrange', []):
            if move.get('width'):
                DashboardReport.objects.filter(dashboard=dashboard, report_id=move['report_id']).update(
                    display_option=move['width']
                )
        for spec, report in made:
            dashboards.apply_card(DashboardReport.objects.filter(dashboard=dashboard, report=report), spec.get('card'))
        for move in [*resolved.get('arrange', []), *(resolved.get('place') or ())]:
            dashboards.apply_card(
                DashboardReport.objects.filter(dashboard=dashboard, report_id=move['report_id']), move.get('card')
            )
        # A report given its own box in this plan keeps it.
        raised = {
            move['report_id']
            for move in resolved.get('arrange', [])
            if move.get('top') and 'grid_w' not in (move.get('card') or {})
        }
        raised |= {report.pk for spec, report in made if spec.get('top') and 'grid_w' not in (spec.get('card') or {})}
        raised |= {
            entry['report_id']
            for entry in resolved.get('place') or ()
            if entry['top'] and 'grid_w' not in (entry.get('card') or {})
        }
        if raised:
            # On a grid, top alone does not lift a report above those with boxes of their own.
            dashboards.raise_to_top(dashboard.pk, raised)
        after = _layout(DashboardReport.objects.filter(dashboard=dashboard))
        layout_changes += _changes(before, after)
        # Put there by this request: Undo takes each off again, while it is still as the request left it.
        layout_changes += [{'slot_id': pk, 'before': None, 'after': after[pk]} for pk in placed if pk in after]
    # Targets last: Undo puts them back with the rest of what isn't a report.
    layout_changes += targets.apply(resolved.get('targets'))
    return {
        'reports': [report for _, report in made],
        'changed': changed,
        'snapshots': snapshots,
        # A plan that arranges a dashboard is about it even when it was already laid out as asked.
        'dashboard': dashboard
        if made or layout_changes or settings or any(resolved.get(key) for key in ('arrange', 'remove', 'place'))
        else None,
        'created_dashboard': created,
        'layout_changes': layout_changes,
    }


def undo(
    report_ids, snapshots, created_dashboard_id=None, built_fingerprints=None, dashboard_id=None, layout_changes=()
):
    """Discard what one request built, put back every report it changed, and lay its dashboard out again.
    Returns the queries putting reports back re-created, old id to new (see :func:`remap_queries`).

    Refuses (:class:`existing.UndoConflict`) before touching anything if a person has since made
    any of it theirs: a built report changed or put on another dashboard, or a changed report
    changed again. Deleting or overwriting that would throw their work away."""
    existing.check_unchanged(snapshots)
    _check_handed_over_slots(layout_changes)
    if built_fingerprints is not None:
        existing.check_still_as_built(report_ids, built_fingerprints, {created_dashboard_id, dashboard_id} - {None})
    # Before the discard: deleting a new report would take a slot it was handed with it.
    _restore_layout(layout_changes)
    discard(report_ids, created_dashboard_id)
    # Newest first, so that were a report ever changed twice the first snapshot -- the original --
    # is the one that stands.
    query_ids = {}
    for saved in reversed(snapshots):
        existing.restore(saved, query_ids=query_ids)
    # Slots that went with a tile or version the request took out: back now their query is.
    _restore_layout(remap_queries([change for change in layout_changes or () if _went_with_query(change)], query_ids))
    return query_ids


def _went_with_query(change):
    row = change.get('row') if change.get('after') is None else None
    return bool(row and row.get('report_query_id'))


def remap_queries(layout_changes, query_ids):
    """``layout_changes`` with each re-created query's old id (``query_ids``, from :func:`undo`) replaced by
    its new one, so an earlier request's Undo still recognises the tiles pinned to them."""
    remapped = []
    for change in layout_changes or ():
        change = {**change}
        for key in ('before', 'after', 'row'):
            state = change.get(key)
            if state and state.get('report_query_id') in query_ids:
                change[key] = {**state, 'report_query_id': query_ids[state['report_query_id']]}
        remapped.append(change)
    return remapped


def _edit(spec, prefix):
    """Change an existing report in place, as its kind does: its name here, the rest by its kind."""
    report = spec['edit']
    typed = getattr(report, report.instance_type)
    if spec['name']:
        typed.name = f'{prefix}{spec["name"]}' if prefix and not spec['name'].startswith(prefix) else spec['name']
    if spec.get('shared') is not None:
        typed.shared = spec['shared']
    changed = kinds.get(spec['kind']).change(spec, typed, prefix)
    options.save_options(changed, spec.get('options'))
    report_settings.apply(changed, spec.get('report_settings'))
    return changed


#: Everything about a dashboard slot that a person can change: what Undo compares and puts back. All
#: of it, so that a change to any of it after the request counts as theirs and is kept.
SLOT_FIELDS = (
    'report_id', 'report_query_id', 'order', 'top', 'display_option', 'name_override', 'size', 'show_versions',
    'show_options', 'options', 'grid_x', 'grid_y', 'grid_w', 'grid_h', 'link_text', 'link_url',
)  # fmt: skip


def _layout(slots):
    return {slot['id']: {field: slot[field] for field in SLOT_FIELDS} for slot in slots.values('id', *SLOT_FIELDS)}


def _matching(state):
    """``state`` as filter arguments. An empty ``options`` is SQL NULL, which ``options=None`` would not
    match: on a JSON field that means JSON null."""
    return {
        f'{field}__isnull' if value is None else field: True if value is None else value
        for field, value in state.items()
    }


def _check_still_placed(dashboard, resolved, made):
    """Raise :class:`existing.ExistingError` if a report the plan places by, moves, replaces or takes off
    has left ``dashboard`` since the plan was checked -- then the plan no longer fits it."""
    needed = {spec['replaces'] for spec, _ in made if spec.get('replaces')}
    needed |= {spec['after'] for spec, _ in made if spec.get('after')}
    needed |= {move['report_id'] for move in resolved.get('arrange', [])}
    needed |= {move['after'] for move in resolved.get('arrange', []) if move.get('after')}
    needed |= set(resolved.get('remove') or ())
    there = set(
        DashboardReport.objects.filter(dashboard=dashboard, report_id__in=needed).values_list('report_id', flat=True)
    )
    if gone := sorted(needed - there):
        raise existing.ExistingError(
            f'{", ".join(f"report {pk}" for pk in gone)} has been taken off dashboard {dashboard.pk} since the plan '
            'was checked. Look at it again with find_existing.'
        )


#: Everything a dashboard slot is made of: what Undo needs to put one back that was taken off.
SLOT_ROW = ('id', 'dashboard_id', *SLOT_FIELDS)


def _take_off(dashboard, report_ids):
    """Take each report's slots off ``dashboard``, recording each slot whole for Undo. The reports stay."""
    if not report_ids:
        return []
    slots = DashboardReport.objects.filter(dashboard=dashboard, report_id__in=report_ids)
    taken = [
        {'slot_id': row['id'], 'before': {field: row[field] for field in SLOT_FIELDS}, 'after': None, 'row': row}
        for row in slots.values(*SLOT_ROW)
    ]
    slots.delete()
    return taken


def _changes(before, after):
    """Each slot whose state differs between two :func:`_layout` readings, as Undo records it."""
    return [
        {'slot_id': pk, 'before': state, 'after': after[pk]}
        for pk, state in before.items()
        if pk in after and after[pk] != state
    ]


def _take_place(dashboard, old_report_id, report):
    """Put ``report`` where ``old_report_id`` is on ``dashboard``, which takes that report off it.

    The slot itself is handed over, so the new report sits exactly where the old one did, at its
    width and size. The old report is kept -- it may be on other dashboards, or wanted again."""
    # update(), not save(): DashboardReport.save() would renumber the slot's place. Its version dropdown
    # is the new report's: shown where it has versions to choose between.
    DashboardReport.objects.filter(dashboard=dashboard, report_id=old_report_id, report_query=None).update(
        report=report, name_override=None, show_versions=report.reportquery_set.count() > 1
    )


def _arrange(dashboard, moves):
    """Move each report's slots, in the order given: (report, after, top).

    A dashboard fills its rows left to right in slot order -- top slots first -- so "after" is
    "beside, if the row has room, else at the start of the next". With no after, top moves the
    report into (true) or out of (false) the top row, first there. Reports put after the same one, or
    first in the same row, keep the order they were given in. Every slot is numbered afresh, with
    update() so that DashboardReport.save() does not renumber it again."""
    if not moves:
        return
    moves = _anchors_first(moves)
    slots = list(DashboardReport.objects.filter(dashboard=dashboard).order_by('-top', 'order', 'pk'))
    # What this plan has put after each report, and first in each row: a report goes after the whole run
    # of those, so "A after B, X after A, Y after B" keeps X after A -- B, A, X, Y.
    placed_after = defaultdict(list)
    placed_first = defaultdict(list)

    def run(report_ids, found=None):
        """The reports given and everything this plan has put after them, however far down. ``found`` stops a
        loop going round for ever, though the plan's checks rule loops out."""
        found = set() if found is None else found
        for report_id in report_ids:
            if report_id not in found:
                found.add(report_id)
                run(placed_after[report_id], found)
        return found

    for report_id, anchor_id, top in moves:
        block = [slot for slot in slots if slot.report_id == report_id]
        rest = [slot for slot in slots if slot.report_id != report_id]
        if not block:
            continue
        if anchor_id:
            members = run([anchor_id])
            anchor = next((slot for slot in reversed(rest) if slot.report_id in members), None)
            if anchor is None:
                continue
            at = rest.index(anchor) + 1
            placed_after[anchor_id].append(report_id)
            for slot in block:
                slot.top = anchor.top
        else:
            # First in its row -- after whatever this plan has already put first there.
            members = run(placed_first[top])
            anchor = next((slot for slot in reversed(rest) if slot.report_id in members), None)
            if anchor is not None:
                at = rest.index(anchor) + 1
            else:
                at = next((i for i, slot in enumerate(rest) if slot.top == top), 0 if top else len(rest))
            placed_first[top].append(report_id)
            for slot in block:
                slot.top = top
        slots = rest[:at] + block + rest[at:]
    for top in (True, False):
        # From 0 in each row, as the dashboard editor numbers them when a report is dragged: the slots a move
        # leaves where they were keep their numbers, so neither records a change to them.
        for number, slot in enumerate(s for s in slots if s.top == top):
            DashboardReport.objects.filter(pk=slot.pk).update(order=number, top=top)


def _anchors_first(moves):
    """``moves`` reordered so that a report moved after one that is moved too goes once that one has: "A after
    B, B after C" then ends C, B, A, where taken in turn the second would pull B away from A. Moves that do
    not depend on one another keep their order. The plan has ruled out loops; one met here is cut."""
    by_report = {move[0]: move for move in moves}
    ordered = []
    done = set()

    def visit(move, chain):
        report_id, anchor = move[0], move[1]
        if report_id in done:
            return
        if anchor in by_report and anchor not in chain:
            visit(by_report[anchor], chain | {report_id})
        done.add(report_id)
        ordered.append(move)

    for move in moves:
        visit(move, frozenset())
    return ordered


def _check_handed_over_slots(layout_changes):
    """Raise :class:`existing.UndoConflict` if a slot the request handed to a replacement has been moved,
    resized or taken away since, or the report it was handed over from has been deleted. Undo deletes
    the replacement, and the slot would go with it -- that edit with it, or the dashboard's place for it."""
    moved = []
    for change in layout_changes or ():
        if dashboards.is_dashboard_change(change) or targets.is_target_change(change) or change['before'] is None:
            continue
        if change['after'] is None or change['before']['report_id'] == change['after']['report_id']:
            continue
        if not Report.objects.filter(pk=change['before']['report_id']).exists():
            raise existing.UndoConflict(
                f'Report {change["before"]["report_id"]}, which this request replaced on the dashboard, has been '
                'deleted since, so undoing would leave its place empty. Change the dashboard back by hand instead.'
            )
        # Locked for the rest of the Undo, so a change saved after this check cannot go with the slot.
        slot = DashboardReport.objects.select_for_update().filter(pk=change['slot_id']).select_related('report').first()
        if slot is None:
            # The replacement, or its place, has gone: nothing is left to give the old report its place back.
            raise existing.UndoConflict(
                f'The report that took the place of report {change["before"]["report_id"]} on the dashboard has '
                'been taken off it or deleted since, so undoing could not put the old one back. Add it again by '
                'hand instead.'
            )
        if {field: getattr(slot, field) for field in change['after']} != change['after']:
            moved.append(slot.report.name)
    if moved:
        raise existing.UndoConflict(
            f'{", ".join(moved)} has been moved or resized on the dashboard since, so undoing would throw that '
            'away. Change it back by hand instead.'
        )


def _restore_layout(layout_changes):
    """Put each slot a request moved, resized or handed over back as it was -- where it is still as
    the request left it, and any report it held is still there. A slot someone has moved since is
    theirs, and is left alone."""
    # Newest first: a slot changed twice in one build (its dropdown turned on, then moved) is put back
    # through each step in turn.
    for change in reversed(layout_changes or ()):
        if dashboards.is_dashboard_change(change):
            # Its own settings: put back only while they are still as the request left them.
            dashboards.restore_dashboard(change)
            continue
        if targets.is_target_change(change):
            targets.restore(change)
            continue
        if change['before'] is None:
            # Put on the dashboard by the request: taken off, unless someone has moved or changed it since.
            DashboardReport.objects.filter(pk=change['slot_id'], **_matching(change['after'])).delete()
            continue
        if not Report.objects.filter(pk=change['before']['report_id']).exists():
            continue
        if change['after'] is None:
            # Taken off: put back, in the place it had, unless something has taken its id or its tile's query
            # has gone.
            row = change['row']
            query_gone = row['report_query_id'] and not ReportQuery.objects.filter(pk=row['report_query_id']).exists()
            dashboard_gone = not Dashboard.objects.filter(pk=row['dashboard_id']).exists()
            # Someone has put it back on the dashboard since: theirs stands, and a second copy would not do.
            back_since = DashboardReport.objects.filter(
                Q(pk=row['id'])
                | Q(
                    dashboard_id=row['dashboard_id'], report_id=row['report_id'], report_query_id=row['report_query_id']
                )
            ).exists()
            if not query_gone and not dashboard_gone and not back_since:
                DashboardReport.objects.create(**row)
            continue
        # "Still as the request left it" is the update's own condition, so an edit landing in between
        # makes it match nothing rather than be overwritten.
        DashboardReport.objects.filter(pk=change['slot_id'], **_matching(change['after'])).update(**change['before'])


def _place_existing(dashboard, entry):
    """Put a report that already exists on ``dashboard``, as it is: a slot per tile for tiles. Returns the slots."""
    report = Report.objects.get(pk=entry['report_id'])
    queries = list(report.reportquery_set.order_by('order', 'pk'))
    spec = {'width': entry['width'], 'top': entry['top'], 'versions': queries}
    if entry['per_query']:
        for query in queries:
            _place(dashboard, report, {**spec, 'versions': []}, query=query, name=query.name)
    else:
        _place(dashboard, report, spec)
    return list(DashboardReport.objects.filter(dashboard=dashboard, report=report).values_list('pk', flat=True))


def _place(dashboard, report, spec, query=None, name=None):
    DashboardReport(
        dashboard=dashboard,
        report=report,
        report_query=query,
        name_override=name,
        display_option=spec['width'],
        # The dropdown, where there is something to choose between.
        show_versions=len(spec.get('versions') or []) > 1,
        top=spec['top'],
    ).save()


def _carry_over(old_report_id, report):
    """Give a replacement what goes with the place it takes -- its tags, and whatever else the host carries
    over, such as who may see it. All go with it on Discard."""
    get_host().carry_over(Report.objects.get(pk=old_report_id), report)
