"""A dashboard's own settings -- its theme, rows or a grid, its text size and the share of a row its reports take --
and each report's card on it: its place and size on a grid, its title, its text size, the link at its foot, and
whether it shows its versions and options. Checked here, applied by the builder, read back by ``existing``.

A change to an existing dashboard is recorded among a build's ``layout_changes`` (``{'dashboard_id', 'before',
'after'}``), so a project that keeps those to undo a run undoes it too, with nothing new to keep.
"""

from django.core.exceptions import ValidationError

from advanced_report_builder.ai.common import HEX, MAX_NAME, WIDTHS, _text
from advanced_report_builder.globals import (
    CALENDAR_VIEW_TYPE_DAY,
    CALENDAR_VIEW_TYPE_GRID_WEEK,
    CALENDAR_VIEW_TYPE_LIST_WEEK,
    CALENDAR_VIEW_TYPE_MONTH,
    CALENDAR_VIEW_TYPE_YEAR,
    FONT_SIZE_MAX,
    FONT_SIZE_MIN,
    GRID_COLUMNS,
    GRID_DEFAULT_HEIGHT,
    GRID_DEFAULT_HEIGHTS,
    GRID_FIT_TYPES,
    DashboardLayout,
    DashboardTheme,
    DisplaySizeOption,
    FontSize,
    TileFill,
)
from advanced_report_builder.models import Dashboard, DashboardReport, validate_card_link_url

THEMES = {'classic': DashboardTheme.CLASSIC.value, 'modern': DashboardTheme.MODERN.value}
LAYOUTS = {'rows': DashboardLayout.ROWS.value, 'grid': DashboardLayout.GRID.value}
#: A new dashboard's layout unless the plan gives one: a grid, whose cards can be moved and resized.
NEW_LAYOUT = LAYOUTS['grid']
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
            'description': (
                'rows (each report a share of a row) or grid (12 columns; each card can be given its box). A new '
                'dashboard is a grid unless given rows.'
            ),
        },
        'font_size': {**_FONT_SIZE, 'description': f"The size of its reports' text: {_FONT_SIZE['description']}"},
        'width': {
            'type': ['string', 'null'],
            'enum': [*WIDTHS, None],
            'description': 'The share of a row each report takes unless it has a width of its own.',
        },
    },
}

#: How a tile's colour fills it on a dashboard (DashboardReport.options['tile_fill']); theme is the default, kept out.
FILLS = {'theme': None, 'pale': TileFill.PALE.value, 'solid': TileFill.SOLID.value}
FILL_NAMES = {number: name for name, number in FILLS.items()}

#: The views a calendar can open in on a dashboard: the editor's view types.
CALENDAR_VIEWS = {
    'month': CALENDAR_VIEW_TYPE_MONTH,
    'week': CALENDAR_VIEW_TYPE_GRID_WEEK,
    'list_week': CALENDAR_VIEW_TYPE_LIST_WEEK,
    'day': CALENDAR_VIEW_TYPE_DAY,
    'year': CALENDAR_VIEW_TYPE_YEAR,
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
        'fill': {
            'type': ['string', 'null'],
            'enum': [*FILLS, None],
            'description': (
                "Tiles only: how the tile's colour fills it here. pale: a light wash of the colour, the number in it "
                '(the modern theme does this unless told otherwise). solid: the colour behind the number, the text '
                "white. theme: as the dashboard's theme does."
            ),
        },
        'colour': {
            'type': ['string', 'null'],
            'description': 'Tiles only: the tile\'s colour on this dashboard, as #RRGGBB ("" for its report\'s).',
        },
        'text_colour': {
            'type': ['string', 'null'],
            'description': 'Tiles only: its text colour here, as #RRGGBB ("" for one that shows up on the colour).',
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
        'version': {
            'type': ['string', 'null'],
            'description': (
                'The version it shows here, by name ("" for its first). Not for tiles, each of which is a version.'
            ),
        },
        'option_values': {
            'type': ['object', 'null'],
            'description': (
                "The value each of its report options has here: {option name: a record's id or name}, null for none "
                '(N/A). Only the options given change.'
            ),
        },
        'calendar_view': {
            'type': ['string', 'null'],
            'enum': [*CALENDAR_VIEWS, '', None],
            'description': 'A calendar only: the view it opens in here ("" for its own).',
        },
        'show_options': {'type': ['boolean', 'null'], 'description': 'Show the dropdown of its report options.'},
        'grid': {
            'type': ['object', 'null'],
            'description': (
                f'A grid dashboard only: its box, in grid cells -- x (0 to {GRID_COLUMNS - 1}, from the left), y (rows '
                f'from the top), w (1 to {GRID_COLUMNS} columns) and h (rows). null puts it back where rows would. '
                "A tile report's tiles share the box, side by side."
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
def resolve_card(card, where, errors, *, grid, tiles=False, report=None):
    """The slot fields ``card`` changes, as {field: value} -- and ``options`` as {key: value or None} to merge into
    the slot's options. ``grid``: the dashboard is, or will be, a grid. ``tiles``: a report with a card per tile.
    ``report``: what the card is of, for its version, option values and calendar view -- {'kind', 'versions': names,
    'options': {name: model}} (a new report's, from its plan), or the Report itself."""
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
    if tile_options := _tile(card, where, errors, tiles=tiles):
        fields['options'] = {**fields.get('options', {}), **tile_options}
    fields.update(_link(card, where, errors))
    fields.update(_report_card(card, where, errors, tiles=tiles, report=report))
    if 'grid' in card:
        box = _grid(card['grid'], where, errors, grid=grid, tiles=tiles)
        if box is not False:
            fields.update(box)
    return fields


def _about(report):
    """What a card's report has: its kind, its versions' names and its options, {name: model path}."""
    if report is None or isinstance(report, dict):
        return report or {}
    return {
        'kind': report.instance_type,
        'versions': list(report.reportquery_set.order_by('order', 'pk').values_list('name', flat=True)),
        'options': {
            option.name: '.'.join(
                (option.content_type.app_label, option.content_type.model, option.report_builder_class_name)
            )
            for option in report.reportoption_set.select_related('content_type')
        },
    }


def _report_card(card, where, errors, *, tiles, report):
    """The card settings that depend on its report: the version it shows, its options' values and a calendar's
    view. The version and options are kept by name (``_version``, ``_options``), found on the slot's report when the
    card is applied: a new report has no ids yet."""
    about = _about(report)
    fields = {}
    version = card.get('version')
    if version is not None:
        names = about.get('versions') or []
        if tiles:
            errors.append(f'{where}: version is not for tiles: each tile is a version of its own.')
        elif not isinstance(version, str):
            errors.append(f'{where}: version must be the name of one of its versions.')
        elif version.strip() and version.strip().lower() not in {name.lower() for name in names}:
            errors.append(f'{where}: it has no version "{version}" (its versions: {", ".join(names) or "none"}).')
        else:
            fields['_version'] = version.strip()
    values = card.get('option_values')
    if values is not None:
        options = about.get('options') or {}
        if not isinstance(values, dict):
            errors.append(f'{where}: option_values must be an object, {{option name: value}}.')
        else:
            chosen = {}
            by_name = {name.lower(): name for name in options}
            for name, value in values.items():
                option = by_name.get(str(name).strip().lower())
                if option is None:
                    errors.append(f'{where}: it has no option "{name}" (its options: {", ".join(options) or "none"}).')
                    continue
                chosen[option] = (
                    None if value in (None, '', 0) else _option_value(options[option], value, where, errors)
                )
            fields['_options'] = chosen
    view = card.get('calendar_view')
    if view is not None:
        if about.get('kind') not in ('calendarreport', 'calendar'):
            errors.append(f'{where}: calendar_view is for a calendar.')
        elif view != '' and view not in CALENDAR_VIEWS:
            errors.append(f'{where}: calendar_view must be one of {", ".join(CALENDAR_VIEWS)}, or "".')
        else:
            fields['options'] = {'calendar_view_type': str(CALENDAR_VIEWS[view]) if view else None}
    return fields


#: The most records an option's value is looked for among, by name.
MAX_OPTION_RECORDS = 2000


def _option_value(model_path, value, where, errors):
    """The id of the record ``value`` names -- by its id, or its name as the option's dropdown shows it."""
    from django.apps import apps

    from advanced_report_builder.ai.host import get_host
    from advanced_report_builder.utils import get_report_builder_class

    app_label, model_name, class_name = model_path.split('.')
    model = apps.get_model(app_label, model_name)
    builder = get_report_builder_class(model=model, class_name=class_name)
    records = get_host().queryset(model).filter(builder.options_filter)
    if isinstance(value, int) and not isinstance(value, bool):
        if records.filter(pk=value).exists():
            return value
        errors.append(f'{where}: there is no {model._meta.verbose_name} {value} to choose.')
        return None
    text = str(value).strip().lower()
    found = []
    for record in records[:MAX_OPTION_RECORDS]:
        method = getattr(record, builder.option_label, None)
        label = method() if callable(method) else str(record)
        if str(label).strip().lower() == text:
            found.append(record.pk)
    if len(found) == 1:
        return found[0]
    errors.append(
        f'{where}: {"several" if found else "no"} {model._meta.verbose_name_plural} are called "{value}"'
        f'{"; give its id" if found else ""}.'
    )
    return None


def _tile(card, where, errors, *, tiles):
    """A tile's fill and colours on this dashboard, as {option: value or None} for its slot's options."""
    options = {}
    if card.get('fill') is not None:
        if not tiles:
            errors.append(f"{where}: fill is for a tile's card.")
        elif card['fill'] not in FILLS:
            errors.append(f'{where}: fill must be one of {", ".join(FILLS)}.')
        else:
            options['tile_fill'] = FILLS[card['fill']]
    for key, option in (('colour', 'tile_colour'), ('text_colour', 'tile_text_colour')):
        value = card.get(key)
        if value is None:
            continue
        if not tiles:
            errors.append(f"{where}: {key} is for a tile's card; a report's own colour is set on the report.")
        elif value == '':
            options[option] = None
        elif isinstance(value, str) and HEX.match(value.strip()):
            options[option] = value.strip().lstrip('#').upper()
        else:
            errors.append(f'{where}: {key} must be a colour as #RRGGBB ("" to take it off).')
    return options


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
    """Give each slot (DashboardReport) the card ``fields``: its options merged, a key set to None taken out. A grid
    box given to a report with several slots (its tiles) is shared by them, side by side."""
    if not fields:
        return
    options = fields.get('options')
    plain = {field: value for field, value in fields.items() if field not in ('options', '_version', '_options')}
    slots = list(slots)
    boxes = {}
    if plain.get('grid_w') and len(slots) > 1:
        boxes = dict(zip((slot.pk for slot in slots), share_box(plain, len(slots)), strict=True))
    for slot in slots:
        for field, value in {**plain, **boxes.get(slot.pk, {})}.items():
            setattr(slot, field, value)
        given = {**(options or {}), **_by_id(slot.report, fields.get('_options'))}
        if '_version' in fields:
            name = fields['_version'].lower()
            slot.report_query = (
                next((q for q in slot.report.reportquery_set.all() if q.name.lower() == name), None) if name else None
            )
        if given:
            merged = {**(slot.options or {}), **given}
            slot.options = {key: value for key, value in merged.items() if value is not None} or None
        slot.save()


def _by_id(report, chosen):
    """``chosen`` ({option name: record id or None}) as a slot's options store them: by the option's id."""
    if not chosen:
        return {}
    ids = {option.name: option.pk for option in report.reportoption_set.all()}
    return {f'option{ids[name]}': value for name, value in chosen.items() if name in ids}


def share_box(box, count):
    """``box`` (grid_x, grid_y, grid_w, grid_h) split into ``count`` boxes side by side, in rows of as many as fit
    at least 2 columns wide; the last in a row takes what is left over."""
    per_row = max(1, min(count, box['grid_w'] // 2))
    rows = -(-count // per_row)
    height = max(1, box['grid_h'] // rows)
    shared = []
    for number in range(count):
        row, column = divmod(number, per_row)
        in_row = min(per_row, count - row * per_row)
        width = box['grid_w'] // in_row
        last = column == in_row - 1
        shared.append(
            {
                'grid_x': box['grid_x'] + column * width,
                'grid_y': box['grid_y'] + row * height,
                'grid_w': box['grid_w'] - width * (in_row - 1) if last else width,
                'grid_h': height,
            }
        )
    return shared


def raise_to_top(dashboard_id, report_ids):
    """On a grid dashboard, put the top reports in a band along its top, each with a box of its own, and move the
    boxes already there down just enough to make room.

    A grid draws a report with a box where its box is, and one without after all of those: top alone cannot lift
    one above reports that have boxes. ``report_ids``: the reports a plan has just put at the top -- given a box in
    the band even if they had one. The dashboard's other top reports join them when they have none. Nothing changes
    on a dashboard laid out in rows, nor on a grid where nothing has a box yet (it draws its top reports first)."""
    dashboard = Dashboard.objects.get(pk=dashboard_id)
    if dashboard.layout != LAYOUTS['grid']:
        return
    slots = list(
        DashboardReport.objects.filter(dashboard=dashboard).select_related('report').order_by('-top', 'order', 'pk')
    )
    top = [slot for slot in slots if slot.top and (slot.report_id in report_ids or not slot.grid_w)]
    others = [slot for slot in slots if slot not in top and slot.grid_w]
    if not top or not any(slot.grid_w for slot in slots):
        return
    # Those with no width of their own share the band evenly, four to a row, the last taking what is left of its row.
    widths = {slot.pk: slot.own_top_width() for slot in top}
    sharing = [slot for slot in top if not widths[slot.pk]]
    per_row = max(1, min(len(sharing), 4))
    for number, slot in enumerate(sharing):
        width = GRID_COLUMNS // per_row
        last = number == len(sharing) - 1
        widths[slot.pk] = GRID_COLUMNS - width * (number % per_row) if last else width
    x, y, row_height = 0, 0, 0
    for slot in top:
        instance_type = slot.report.instance_type
        height = GRID_DEFAULT_HEIGHTS.get(instance_type, GRID_DEFAULT_HEIGHT)
        width = widths[slot.pk]
        if x + width > GRID_COLUMNS:
            x, y, row_height = 0, y + row_height, 0
        slot.grid_x, slot.grid_y, slot.grid_w = x, y, width
        # A single value with no height of its own grows to fit what it shows.
        slot.grid_h = None if instance_type in GRID_FIT_TYPES else height
        slot.save(update_fields=['grid_x', 'grid_y', 'grid_w', 'grid_h'])
        x += width
        row_height = max(row_height, height)
    y += row_height
    shift = max(0, y - min((slot.grid_y or 0 for slot in others), default=y))
    if shift:
        for slot in others:
            slot.grid_y = (slot.grid_y or 0) + shift
            slot.save(update_fields=['grid_y'])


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
    options = slot.options or {}
    fill = options.get('tile_fill')
    if fill is not None and fill in FILL_NAMES:
        card['fill'] = FILL_NAMES[fill]
    for key, option in (('colour', 'tile_colour'), ('text_colour', 'tile_text_colour')):
        if options.get(option):
            card[key] = f'#{options[option]}'
    # Pinned to one version: a tile is its own, and its title says which.
    if slot.report_query_id and not (slot.name_override and slot.name_override == slot.report_query.name):
        card['version'] = slot.report_query.name
    names = {f'option{option.pk}': option.name for option in slot.report.reportoption_set.all()}
    chosen = {names[key]: value for key, value in options.items() if key in names and value}
    if chosen:
        card['option_values'] = chosen
    view = options.get('calendar_view_type')
    if view and str(view) != '0':
        card['calendar_view'] = next((name for name, code in CALENDAR_VIEWS.items() if str(code) == str(view)), view)
    return card
