"""Tiles: a single value report, one count per tile -- each tile one of its saved queries, shown on a dashboard as
a tile of its own. An existing one can have its name and colours changed, not its tiles."""

from advanced_report_builder.ai.common import MAX_NAME, MAX_TILES, _colour, series_items
from advanced_report_builder.ai.kinds.base import TILE_COLOURS, _save_query, stored_columns
from advanced_report_builder.models import Report, SingleValueReport

KIND = 'tiles'
INSTANCE_TYPE = TILES_INSTANCE_TYPE = 'singlevaluereport'
#: Only its name and colours change in place: its queries are its tiles, each with a dashboard slot of its own.
EDITABLE = False
SETTINGS_EDITABLE = True
LINKS = False
#: A tile report's default share of a dashboard row.
DEFAULT_WIDTH = 'sixth'

SCHEMA = {
    'colour': {
        'type': 'string',
        'description': 'tiles only: the tile background, as #RRGGBB (e.g. "#C0392B" for red).',
    },
    'text_colour': {
        'type': 'string',
        'description': 'tiles only: the colour of the tile text, as #RRGGBB.',
    },
}


# --- Checking a plan --------------------------------------------------------------------------------
def resolve(report, resolved, catalogue, where, errors, catalogues=None):
    resolved['colour'] = _colour(report.get('colour'), where, 'colour', errors)
    resolved['text_colour'] = _colour(report.get('text_colour'), where, 'text_colour', errors)
    resolved['items'] = series_items(report, catalogue, where, errors, MAX_TILES)


#: What a change to a tile report may give: its name and colours. Everything else is its tiles.
TILE_EDIT_KEYS = {'report_id', 'kind', 'name', 'colour', 'text_colour', 'keep_filters', 'report_type'}


def _check_tile_only(report, kind, where, errors):
    """A tile colour given to anything else is a mistake to point out, not something to drop quietly and
    report as done."""
    given = [label for label in ('colour', 'text_colour') if report.get(label) not in (None, '')]
    if kind != 'tiles' and given:
        errors.append(f"{where}: {' and '.join(given)} are for tiles only; a {kind}'s colours are its items' own.")


def resolve_settings_edit(report, existing, where, errors):
    """A change to a tile report: its name and colours, and nothing else."""
    if report.get('kind') not in (None, 'tiles'):
        errors.append(f'{where}: this report is tiles; it cannot become a {report["kind"]}. Build a new one.')
    others = sorted(key for key, value in report.items() if key not in TILE_EDIT_KEYS and value not in (None, [], ''))
    if others or report.get('keep_filters') is False:
        errors.append(
            f'{where}: on tiles only the name, colour and text_colour can change, not '
            f'{", ".join(others) or "the filters"}. For anything else, add a new tile report.'
        )
    name = (report.get('name') or '').strip()
    if len(name) > MAX_NAME:
        errors.append(f'{where}: a name can be at most {MAX_NAME} characters.')
    colour = _colour(report.get('colour'), where, 'colour', errors)
    text_colour = _colour(report.get('text_colour'), where, 'text_colour', errors)
    if not (name or colour or text_colour):
        errors.append(f'{where}: give a new name, colour or text_colour.')
    return {'kind': 'tiles', 'edit': existing, 'name': name or None, 'colour': colour, 'text_colour': text_colour}


# --- Building ---------------------------------------------------------------------------------------
def build(spec, name, note, number=0):
    """One count report; each item is a saved query, which a dashboard shows as its own tile. ``number``: how many
    tile reports this plan has built before it, for its default colour."""
    columns = stored_columns(spec)
    report = SingleValueReport(
        name=name,
        report_type=spec['catalogue'].report_type,
        notes=note,
        single_value_type=SingleValueReport.SingleValueType.COUNT,
        tile_colour=spec.get('colour') or TILE_COLOURS[number % len(TILE_COLOURS)],
        font_colour=spec.get('text_colour'),
        show_breakdown=bool(columns),
        breakdown_fields=columns or None,
    )
    report.save()
    for item in spec['items']:
        rules = spec['query']['rules'] + item['rules']
        _save_query(report, {'condition': 'AND', 'valid': True, 'rules': rules}, name=item['label'])
    return report


def edit_settings(spec, typed):
    """Its own settings only: its queries are its tiles, each with a dashboard slot of its own."""
    if spec['colour']:
        typed.tile_colour = spec['colour']
    if spec['text_colour']:
        typed.font_colour = spec['text_colour']
    typed.save()
    return Report.objects.get(pk=typed.pk)
