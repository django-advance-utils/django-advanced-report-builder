import base64
import re
from datetime import date, timedelta

from crispy_forms.layout import HTML, Div
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.utils.module_loading import import_string
from django_modals.helper import show_modal


def split_attr(data):
    if 'data_attr' not in data:
        return {}
    _attr = {}
    s = data['data_attr'].split('-')
    _attr.update({s[k]: s[k + 1] for k in range(0, int(len(s) - 1), 2)})
    return _attr


def split_slug(slug_str):
    s = slug_str.split('-')
    slug = {}
    if len(s) == 1:
        slug['pk'] = s[0]
    else:
        slug.update({s[k]: s[k + 1] for k in range(0, int(len(s) - 1), 2)})
    return slug


def make_slug_str(slug, overrides=None, excludes=None):
    overrides = overrides or {}
    excludes = set(excludes or [])

    if len(slug) == 1 and 'pk' in slug and not overrides:
        return slug['pk']

    # 1. Start from base slug
    final = {k: v for k, v in slug.items() if k not in excludes}

    # 2. Apply overrides (replace or add)
    for k, v in overrides.items():
        if k not in excludes:
            final[k] = v

    # 3. Serialize
    return '-'.join(f'{k}-{v}' for k, v in final.items())


def get_custom_report_builder():
    return import_string(
        getattr(
            settings,
            'REPORT_BUILDER_CUSTOMISATION',
            'report_builder.customise.CustomiseReportBuilder',
        )
    )


def crispy_modal_link_args(
    modal_name,
    text,
    *args,
    div=False,
    div_classes='',
    button_classes='',
    font_awesome=None,
):
    link = HTML(
        show_modal(
            modal_name,
            *args,
            button=text,
            button_classes=button_classes,
            font_awesome=font_awesome,
        )
    )
    if div:
        link = Div(link, css_class=div_classes)
    return link


def encode_attribute(string_in):
    _data = string_in.encode('utf-8', 'ignore')
    _data = base64.urlsafe_b64encode(_data).decode('utf-8', 'ignore')
    return _data.replace('-', '@')


def decode_attribute(data_attr):
    data_attr = data_attr.replace('@', '-')
    _data = base64.urlsafe_b64decode(data_attr)
    return _data.decode('utf-8', 'ignore')


def get_report_builder_class(model, report_type=None, class_name=None):
    if class_name is None:
        class_name = report_type.report_builder_class_name

    report_builder_class = getattr(model, class_name, None)
    if report_builder_class is not None:
        report_builder_class = report_builder_class()
    return report_builder_class


def get_query_js(button_name, field_id):
    return (
        'django_modal.process_commands_lock([{"function": "post_modal", "button": {"button": "'
        + button_name
        + '", "'
        + field_id
        + "\": $(this).closest('tr').attr('id')}}])"
    )


def count_days(
    start_date: date, end_date: date, exclude_weekdays: list[int] = None, exclude_dates: list[date] = None
) -> int:
    if start_date > end_date:
        start_date, end_date = end_date, start_date

    exclude_weekdays = set(exclude_weekdays or [])
    exclude_dates = set(exclude_dates or [])

    current = start_date
    count = 0
    while current < end_date:
        weekday = ((current.weekday() + 1) % 7) + 1  # Django-style Sunday=1
        if weekday not in exclude_weekdays and current not in exclude_dates:
            count += 1
        current += timedelta(days=1)
    return count


def excel_column_name(n: int, row: int | None = None) -> str:
    """Convert a 1-based column index to an Excel column name, with optional row."""
    col = []
    c = n
    while c > 0:
        c -= 1
        col.append(chr((c % 26) + ord('A')))
        c //= 26
    col = ''.join(reversed(col))

    if row is not None:
        return f'{col}{row}'
    return col


def try_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return value


def get_view_type_class():
    cls_path = getattr(
        settings,
        'REPORT_BUILDER_VIEW_TYPES_CLASS',
        'advanced_report_builder.view_types.ViewTypes',
    )
    cls = import_string(cls_path)
    return cls()


def get_template_type_class():
    cls_path = getattr(
        settings,
        'REPORT_BUILDER_TEMPLATE_TYPES_CLASS',
        'advanced_report_builder.template_types.TemplateTypes',
    )
    cls = import_string(cls_path)
    return cls()


def get_single_value_icons():
    """The icons a single value can choose from: {name: (label, Font Awesome classes)}. REPORT_BUILDER_ICONS, a dict
    of name: classes, changes the classes (for another Font Awesome version) or adds icons, named as the label."""
    from advanced_report_builder.globals import SINGLE_VALUE_ICONS

    icons = {name: (label, classes) for name, label, classes in SINGLE_VALUE_ICONS}
    for name, classes in getattr(settings, 'REPORT_BUILDER_ICONS', {}).items():
        label = icons[name][0] if name in icons else name.replace('_', ' ').capitalize()
        icons[name] = (label, classes)
    return icons


def get_forced_theme(request=None):
    """The theme every dashboard and report page has, or None when each dashboard chooses its own (the default).

    REPORT_BUILDER_THEME gives it: 'modern' or 'classic' (or a DashboardTheme) for everyone, or a function, by its
    dotted path or itself, that's called with the request each time and returns one of those or None. A project can
    then decide it in code: per user, per company, from a database option."""
    from advanced_report_builder.globals import DashboardTheme

    theme = getattr(settings, 'REPORT_BUILDER_THEME', None)
    if isinstance(theme, str) and '.' in theme:
        theme = import_string(theme)
    if callable(theme):
        theme = theme(request)
    if theme in (None, ''):
        return None
    if isinstance(theme, str):
        try:
            return DashboardTheme[theme.upper()]
        except KeyError:
            raise ImproperlyConfigured(
                f'REPORT_BUILDER_THEME gave {theme!r}: use one of {[t.name.lower() for t in DashboardTheme]}, or None.'
            ) from None
    return DashboardTheme(theme)


# ---- a single value tile's text, readable on any colour ----

TILE_DARK_TEXT = '26222b'
TILE_LIGHT_TEXT = 'ffffff'
# The contrast white needs with a tile's colour to be its text: WCAG's for large text.
TILE_LIGHT_TEXT_CONTRAST = 3


def parse_hex_colour(colour):
    """(r, g, b) from 'rrggbb' or 'rgb', with or without '#'; None if it isn't one."""
    colour = (colour or '').strip().lstrip('#')
    if not re.fullmatch(r'[0-9a-fA-F]{3}|[0-9a-fA-F]{6}', colour):
        return None
    if len(colour) == 3:
        colour = ''.join(c * 2 for c in colour)
    return tuple(int(colour[i : i + 2], 16) for i in (0, 2, 4))


def hex_colour(rgb):
    return ''.join(f'{value:02x}' for value in rgb)


def relative_luminance(rgb):
    def channel(value):
        value /= 255
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(v) for v in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(first, second):
    lighter, darker = sorted((relative_luminance(first), relative_luminance(second)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def readable_on_white(rgb):
    """The colour, or a darker shade of it, that can be read on white (or near it): 4.5:1 at least."""
    white = (255, 255, 255)
    ink = rgb
    for step in range(1, 11):
        if contrast_ratio(ink, white) >= 4.5:
            break
        ink = tuple(round(v * (1 - step / 10)) for v in rgb)
    return ink


# How near a target bar's colour can be to a solid tile's own before it can't be told from it (distance in RGB): a
# full bar is then the tile's colour all over and looks empty. Further off, a colour shows by its hue whatever its
# lightness (a target's green or red on a blue tile), and keeps its meaning.
TARGET_BAR_NEAR = 64
# On a pale tile's wash (near white) a colour this light or lighter can't be seen.
TARGET_BAR_PALE_CONTRAST = 1.5


def target_bar_colour(colour, tile_colour, fill, tile_text):
    """A single value's target bar fill, as 'rrggbb': the target's colour for how far it's got (Target), unless it
    can't be seen on the tile. On a solid tile that's one too near the tile's own colour: then the tile's text colour.
    On a pale one it's one too light for the wash: then a darker shade of it."""
    rgb = parse_hex_colour(colour)
    if rgb is None:
        return colour
    if fill == 'solid':
        tile = parse_hex_colour(tile_colour)
        if tile is not None and sum((a - b) ** 2 for a, b in zip(rgb, tile, strict=True)) ** 0.5 < TARGET_BAR_NEAR:
            return tile_text
        return colour
    if contrast_ratio(rgb, (255, 255, 255)) < TARGET_BAR_PALE_CONTRAST:
        return hex_colour(readable_on_white(rgb))
    return colour


def tile_text_colours(colour, text_colour=None):
    """A single value tile's text colours, as 'rrggbb': (text, ink). text: on the colour itself (a solid tile), white
    wherever it reads (3:1, as large text), else dark. ink: the number, icon and bar on a pale wash of the colour,
    near white: the colour itself, or a darker shade of it if it's too light to read there (white, yellow...). A text
    colour chosen for the tile (text_colour) is the text, and the ink too, darkened the same way if it's too light for
    the wash: a tile can be solid for one viewer and pale for another (its fill can follow the theme)."""
    chosen = parse_hex_colour(text_colour)
    if chosen is not None:
        return hex_colour(chosen), hex_colour(readable_on_white(chosen))
    rgb = parse_hex_colour(colour)
    if rgb is None:
        return TILE_LIGHT_TEXT, TILE_DARK_TEXT
    # White wherever it reads as large text does (3:1): the tile's number is large, and a mid-tone tile (green, teal,
    # blue) keeps the white it has always had. Dark only on light colours (yellow, orange...), where white wouldn't.
    text = TILE_LIGHT_TEXT if contrast_ratio(rgb, (255, 255, 255)) >= TILE_LIGHT_TEXT_CONTRAST else TILE_DARK_TEXT
    return text, hex_colour(readable_on_white(rgb))
