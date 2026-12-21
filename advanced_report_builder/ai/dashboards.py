"""A dashboard's own settings -- its theme, rows or a grid, its text size and the share of a row its reports take --
and each report's card on it: its place and size on a grid, its title, its text size, the link at its foot, and
whether it shows its versions and options. Checked here, applied by the builder, read back by ``existing``.

A change to an existing dashboard is recorded among a build's ``layout_changes`` (``{'dashboard_id', 'before',
'after'}``), so a project that keeps those to undo a run undoes it too, with nothing new to keep.
"""

from django.core.exceptions import ValidationError

from advanced_report_builder.ai.common import MAX_NAME, WIDTHS, _text
from advanced_report_builder.globals import (
    FONT_SIZE_MAX,
    FONT_SIZE_MIN,
    GRID_COLUMNS,
    DashboardLayout,
    DashboardTheme,
    DisplaySizeOption,
    FontSize,
)
from advanced_report_builder.models import Dashboard, validate_card_link_url

THEMES = {'classic': DashboardTheme.CLASSIC.value, 'modern': DashboardTheme.MODERN.value}
LAYOUTS = {'rows': DashboardLayout.ROWS.value, 'grid': DashboardLayout.GRID.value}
FONT_SIZES = {
    'extra_small': FontSize.EXTRA_SMALL.value,
    'small': FontSize.SMALL.value,
    'standard': FontSize.STANDARD.value,
    'large': FontSize.LARGE.value,
    'extra_large': FontSize.EXTRA_LARGE.value,
}
SIZES = {'standard': DisplaySizeOption.STANDARD.value, 'large': DisplaySizeOption.LARGE.value}

#: The tallest box a report can have on a grid, in grid rows: a sanity check, not the editor's limit.
MAX_GRID_HEIGHT = 40
MAX_LINK_TEXT = 100
MAX_LINK_URL = 500

#: What a change to a dashboard can touch, and so what Undo compares and puts back.
DASHBOARD_FIELDS = ('name', 'theme', 'layout', 'font_size_type', 'font_size', 'display_option')

_FONT_SIZE = {
    'type': ['string', 'integer', 'null'],
    'description': (
        f'extra_small, small, standard, large or extra_large -- or a percentage of the normal size, '
        f'{FONT_SIZE_MIN} to {FONT_SIZE_MAX}.'
    ),
}

DASHBOARD_SCHEMA = {
    'type': ['object', 'null'],
    'description': (
        "The dashboard's own settings, on the new one (dashboard_name) or the one given (dashboard_id). Only those "
        'given change.'
    ),
    'properties': {
        'name': {'type': ['string', 'null'], 'description': 'An existing dashboard only: rename it.'},
        'theme': {'type': ['string', 'null'], 'enum': [*THEMES, None], 'description': 'How it looks.'},
        'layout': {
            'type': ['string', 'null'],
            'enum': [*LAYOUTS, None],
            'description': 'rows (each report a share of a row) or grid (12 columns; each card can be given its box).',
        },
        'font_size': {**_FONT_SIZE, 'description': f"The size of its reports' text: {_FONT_SIZE['description']}"},
        'width': {
            'type': ['string', 'null'],
            'enum': [*WIDTHS, None],
            'description': 'The share of a row each report takes unless it has a width of its own.',
        },
    },
}

CARD_SCHEMA = {
    'type': ['object', 'null'],
    'description': 'Its card on the dashboard. Only what is given changes.',
    'properties': {
        'title': {
            'type': ['string', 'null'],
            'description': 'A title on this dashboard instead of the report\'s name ("" for its name). Not for tiles.',
        },
        'size': {
            'type': ['string', 'null'],
            'enum': [*SIZES, None],
            'description': 'large doubles its share of a row.',
        },
        'font_size': {
            **_FONT_SIZE,
            'description': f'Its own text size: {_FONT_SIZE["description"]} "" for the dashboard\'s.',
        },
        'link_text': {
            'type': ['string', 'null'],
            'description': (
                'A link at the foot of the card, such as "Open the lead board" ("" for none). With link_url.'
            ),
        },
        'link_url': {
            'type': ['string', 'null'],
            'description': 'Where it goes: a page on this site (starting /) or a web address (https://).',
        },
        'show_versions': {'type': ['boolean', 'null'], 'description': 'Show the dropdown of its saved versions.'},
        'show_options': {'type': ['boolean', 'null'], 'description': 'Show the dropdown of its report options.'},
        'grid': {
            'type': ['object', 'null'],
            'description': (
                f'A grid dashboard only: its box, in grid cells -- x (0 to {GRID_COLUMNS - 1}, from the left), y (rows '
                f'from the top), w (1 to {GRID_COLUMNS} columns) and h (rows). null puts it back where rows would.'
            ),
            'properties': {
                'x': {'type': 'integer'},
                'y': {'type': 'integer'},
                'w': {'type': 'integer'},
                'h': {'type': 'integer'},
            },
            'required': ['x', 'y', 'w', 'h'],
        },
    },
}


def _whole(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _font_size(value, where, errors):
    """A text size as (font_size_type, percentage): a name, or a percentage that is a Custom size."""
    if _whole(value):
        if not FONT_SIZE_MIN <= value <= FONT_SIZE_MAX:
            errors.append(f'{where}: font_size as a percentage must be {FONT_SIZE_MIN} to {FONT_SIZE_MAX}.')
            return None
        return FontSize.CUSTOM.value, value
    if _text(value) in FONT_SIZES:
        return FONT_SIZES[value], 100
    errors.append(f'{where}: font_size must be one of {", ".join(FONT_SIZES)}, or a percentage.')
    return None


def _flag(entry, key, where, errors):
    value = entry.get(key)
    if value is not None and not isinstance(value, bool):
        errors.append(f'{where}: {key} must be true or false.')
        return None
    return value


# --- The dashboard -------------------------------------------------------------------------------------
def resolve_dashboard(settings, dashboard, errors):
    """The dashboard fields ``settings`` change: {field: value}. ``dashboard`` is the existing one, or None for one
    the plan makes."""
    if settings in (None, {}):
        return {}
    where = 'dashboard'
    if not isinstance(settings, dict):
        errors.append(f'{where} must be an object of its settings.')
        return {}
    known = set(DASHBOARD_SCHEMA['properties'])
    if unknown := sorted(set(settings) - known):
        errors.append(f'{where}: {", ".join(unknown)} are not dashboard settings; give {", ".join(sorted(known))}.')
    fields = {}
    if settings.get('name') not in (None, ''):
        name = _text(settings['name']).strip()
        if dashboard is None:
            errors.append(f'{where}: a new dashboard is named by dashboard_name.')
        elif not name:
            errors.append(f'{where}: name must be text.')
        elif len(name) > MAX_NAME:
            errors.append(f'{where}: a name can be at most {MAX_NAME} characters.')
        else:
            fields['name'] = name
    named = (('theme', THEMES, 'theme'), ('layout', LAYOUTS, 'layout'), ('width', WIDTHS, 'display_option'))
    for key, choices, field in named:
        if settings.get(key) is None:
            continue
        if _text(settings[key]) not in choices:
            errors.append(f'{where}: {key} must be one of {", ".join(choices)}.')
        else:
            fields[field] = choices[settings[key]]
    if settings.get('font_size') not in (None, ''):
        size = _font_size(settings['font_size'], where, errors)
        if size:
            fields['font_size_type'], fields['font_size'] = size
    return fields


def dashboard_state(dashboard):
    return {field: getattr(dashboard, field) for field in DASHBOARD_FIELDS}


def change_dashboard(dashboard, fields):
    """Apply ``fields`` to ``dashboard`` (locked by the caller), and the change as Undo records it, or None if it
    was already so. Saved with update(): its address (slug) stays as it is when it is renamed."""
    before = dashboard_state(dashboard)
    after = {**before, **fields}
    if after == before:
        return None
    Dashboard.objects.filter(pk=dashboard.pk).update(**fields)
    for field, value in fields.items():
        setattr(dashboard, field, value)
    return {'dashboard_id': dashboard.pk, 'before': before, 'after': after}


def is_dashboard_change(change):
    return 'dashboard_id' in change and 'slot_id' not in change


def restore_dashboard(change):
    """Put a dashboard back as it was before a build changed it -- only while it is still as the build left it:
    a setting someone has changed since is theirs."""
    Dashboard.objects.filter(pk=change['dashboard_id'], **change['after']).update(**change['before'])


# --- A report's card ------------------------------------------------------------------------------------
def resolve_card(card, where, errors, *, grid, tiles=False):
    """The slot fields ``card`` changes, as {field: value} -- and ``options`` as {key: value or None} to merge into
    the slot's options. ``grid``: the dashboard is, or will be, a grid. ``tiles``: a report with a card per tile."""
    if card in (None, {}):
        return {}
    where = f'{where} card'
    if not isinstance(card, dict):
        errors.append(f'{where} must be an object.')
        return {}
    known = set(CARD_SCHEMA['properties'])
    if unknown := sorted(set(card) - known):
        errors.append(f'{where}: {", ".join(unknown)} are not card settings; give {", ".join(sorted(known))}.')
    fields = {}
    if card.get('title') is not None:
        title = card['title']
        if not isinstance(title, str):
            errors.append(f'{where}: title must be text.')
        elif tiles:
            errors.append(f"{where}: a tile's title is its item's label; change that instead.")
        elif len(title.strip()) > MAX_NAME:
            errors.append(f'{where}: a title can be at most {MAX_NAME} characters.')
        else:
            fields['name_override'] = title.strip() or None
    if card.get('size') is not None:
        if _text(card['size']) not in SIZES:
            errors.append(f'{where}: size must be one of {", ".join(SIZES)}.')
        else:
            fields['size'] = SIZES[card['size']]
    for key in ('show_versions', 'show_options'):
        value = _flag(card, key, where, errors)
        if value is not None:
            fields[key] = value
    if card.get('font_size') is not None:
        if card['font_size'] == '':
            fields['options'] = {'font_size_type': None, 'font_size': None}
        elif size := _font_size(card['font_size'], where, errors):
            fields['options'] = {
                'font_size_type': size[0],
                'font_size': size[1] if size[0] == FontSize.CUSTOM else None,
            }
    fields.update(_link(card, where, errors))
    if 'grid' in card:
        box = _grid(card['grid'], where, errors, grid=grid, tiles=tiles)
        if box is not False:
            fields.update(box)
    return fields


def _link(card, where, errors):
    text, url = card.get('link_text'), card.get('link_url')
    if text is None and url is None:
        return {}
    if not isinstance(text if text is not None else '', str) or not isinstance(url if url is not None else '', str):
        errors.append(f'{where}: link_text and link_url must be text.')
        return {}
    text, url = (text or '').strip(), (url or '').strip()
    if not text and not url:
        return {'link_text': '', 'link_url': ''}
    if not text or not url:
        errors.append(f'{where}: a link needs both link_text and link_url ("" for both takes it off).')
        return {}
    if len(text) > MAX_LINK_TEXT or len(url) > MAX_LINK_URL:
        errors.append(f'{where}: link_text can be at most {MAX_LINK_TEXT} characters, link_url {MAX_LINK_URL}.')
        return {}
    try:
        validate_card_link_url(url)
    except ValidationError:
        errors.append(f'{where}: link_url must start with / for a page on this site, or with https://.')
        return {}
    return {'link_text': text, 'link_url': url}


def _grid(box, where, errors, *, grid, tiles):
    """The grid fields for ``box``, or False with the problem added."""
    if not grid:
        errors.append(f"{where}: grid places a card on a grid dashboard; set the dashboard's layout to grid.")
        return False
    if tiles:
        errors.append(f"{where}: a tile report has a card per tile; place them on the dashboard's grid by hand.")
        return False
    if box is None:
        return {'grid_x': None, 'grid_y': None, 'grid_w': None, 'grid_h': None}
    if not isinstance(box, dict) or not all(_whole(box.get(key)) for key in 'xywh'):
        errors.append(f'{where}: grid needs whole numbers x, y, w and h.')
        return False
    x, y, w, h = (box[key] for key in 'xywh')
    if not (0 <= x < GRID_COLUMNS and 1 <= w <= GRID_COLUMNS and x + w <= GRID_COLUMNS):
        errors.append(
            f'{where}: grid x and w must fit the {GRID_COLUMNS} columns (x from 0, x + w at most {GRID_COLUMNS}).'
        )
        return False
    if y < 0 or not 1 <= h <= MAX_GRID_HEIGHT:
        errors.append(f'{where}: grid y must be 0 or more, and h 1 to {MAX_GRID_HEIGHT}.')
        return False
    return {'grid_x': x, 'grid_y': y, 'grid_w': w, 'grid_h': h}


def apply_card(slots, fields):
    """Give each slot (DashboardReport) the card ``fields``: its options merged, a key set to None taken out."""
    if not fields:
        return
    options = fields.get('options')
    plain = {field: value for field, value in fields.items() if field != 'options'}
    for slot in slots:
        for field, value in plain.items():
            setattr(slot, field, value)
        if options is not None:
            merged = {**(slot.options or {}), **options}
            slot.options = {key: value for key, value in merged.items() if value is not None} or None
        slot.save()


# --- Reading back ---------------------------------------------------------------------------------------
FONT_SIZE_NAMES = {number: name for name, number in FONT_SIZES.items()}
WIDTH_NAMES = {number: name for name, number in WIDTHS.items()}


def _font_size_name(size_type, percentage):
    return percentage if size_type == FontSize.CUSTOM else FONT_SIZE_NAMES.get(size_type, 'standard')


def describe_dashboard(dashboard):
    return {
        'theme': {number: name for name, number in THEMES.items()}.get(dashboard.theme, 'classic'),
        'layout': {number: name for name, number in LAYOUTS.items()}.get(dashboard.layout, 'rows'),
        'font_size': _font_size_name(dashboard.font_size_type, dashboard.font_size),
        'width': WIDTH_NAMES.get(dashboard.display_option, 'half'),
    }


def describe_card(slot, versioned=False):
    """A slot's card settings, only where they differ from what every card has, so a dashboard reads short.
    ``versioned``: its report has saved versions to choose between."""
    card = {}
    if slot.name_override and slot.report_query_id is None:
        card['title'] = slot.name_override
    if slot.size == SIZES['large']:
        card['size'] = 'large'
    size_type = (slot.options or {}).get('font_size_type')
    if size_type:
        card['font_size'] = _font_size_name(size_type, (slot.options or {}).get('font_size'))
    if slot.link_text or slot.link_url:
        card.update(link_text=slot.link_text, link_url=slot.link_url)
    if versioned and not slot.show_versions and slot.report_query_id is None:
        card['show_versions'] = False
    if not slot.show_options:
        card['show_options'] = False
    if slot.grid_w:
        card['grid'] = {'x': slot.grid_x, 'y': slot.grid_y, 'w': slot.grid_w, 'h': slot.grid_h}
    return card
