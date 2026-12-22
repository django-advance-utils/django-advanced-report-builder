"""A multi value report: a grid of cells, each fixed text or a value worked out on a report type of its own -- a
count of the rows its filters match, a sum or average of a number field, or the share of them that more filters
match. Several report types can sit side by side in one grid (contracts by temperature beside payments received).

A cell can also be an equation between other cells, span the cells beside or under it, have a style of its own
(bold, italic, a size and colours), and list its rows when clicked. Rows that repeat per period or value, and held
queries, a plan cannot give; ``losses`` names them before one is rebuilt.
"""

import re

from advanced_report_builder.ai.common import HEX, MAX_NAME, WIDTHS, _catalogue_for, _columns, _text, range_type
from advanced_report_builder.ai.kinds.base import ReportKind, _range_name
from advanced_report_builder.ai.kinds.single_value import AVERAGE_PER, AVERAGE_PER_NAMES
from advanced_report_builder.ai.kinds.table import new_columns, with_currency_totals
from advanced_report_builder.ai.rules import _query
from advanced_report_builder.globals import PREFIX_TYPE_AUTOMATIC, PREFIX_TYPE_CUSTOM, PREFIX_TYPE_NONE
from advanced_report_builder.models import (
    MultiCellStyle,
    MultiValueReport,
    MultiValueReportCell,
    MultiValueReportColumn,
)

Type = MultiValueReportCell.MultiValueType

#: What a cell can show, as a plan names it.
VALUES = {
    'count': Type.COUNT,
    'sum': Type.SUM,
    'average': Type.AVERAGE_SUM_FROM_COUNT,
    'percent': Type.PERCENT,
    'percent_of_count': Type.PERCENT_FROM_COUNT,
    'average_over_time': Type.AVERAGE_SUM_OVER_TIME,
    'average_over_working_days': Type.AVERAGE_SUM_OVER_TIME_EXCLUDING_WEEKENDS,
}
WITH_FIELD = (Type.SUM, Type.AVERAGE_SUM_FROM_COUNT, Type.PERCENT, *(OVER_TIME := (
    Type.AVERAGE_SUM_OVER_TIME, Type.AVERAGE_SUM_OVER_TIME_EXCLUDING_WEEKENDS,
)))  # fmt: skip
#: An equation: cells by name (B2), numbers, + - * / and brackets.
EQUATION = re.compile(r'^[A-Z]{1,2}[0-9]{1,3}$|^[0-9.]+$|^[-+*/()]$')
EQUATION_TOKEN = re.compile(r'[A-Z]{1,2}[0-9]{1,3}|[0-9]+(?:\.[0-9]+)?|[-+*/()]|\s+|.')
MAX_EQUATION = 200
MAX_FONT_SIZE = (8, 72)
VALUE_NAMES = {number: name for name, number in VALUES.items()}
ALIGNS = {
    'left': MultiCellStyle.AlignType.LEFT,
    'centre': MultiCellStyle.AlignType.CENTRE,
    'right': MultiCellStyle.AlignType.RIGHT,
}
ALIGN_NAMES = {number: name for name, number in ALIGNS.items()}

MAX_ROWS = 12
MAX_COLUMNS = 8
MAX_TEXT = 500
MAX_PREFIX = 64
MAX_DECIMALS = 6

#: A cell the report builder could not work out, as its page marks it (MultiValueView._cell_error).
CELL_ERROR = re.compile(rb'<span class="arb-cell-error">(?P<message>.*?)</span>', re.S)

_FILTERS = {'type': 'array', 'items': {'type': 'object'}}

CELL_SCHEMA = {
    'type': 'object',
    'properties': {
        'text': {'type': ['string', 'null'], 'description': 'Fixed text: a heading or a label.'},
        'value': {
            'type': ['string', 'null'],
            'enum': [*VALUES, None],
            'description': (
                'count (the rows its filters match), sum or average (of field), or percent_of_count (the share of '
                'those rows part_filters match). Leave out for a text cell.'
            ),
        },
        'report_type': {
            'type': ['string', 'null'],
            'description': "The cell's own report type; the report's report_type when left out.",
        },
        'filters': {**_FILTERS, 'description': 'The rows it is worked out on, as a plan gives filters.'},
        'field': {'type': ['string', 'null'], 'description': "sum and average: one of the type's number_fields."},
        'part_filters': {**_FILTERS, 'description': 'percent_of_count: the part of the rows it is the share of.'},
        'prefix': {'type': ['string', 'null'], 'description': '"auto" (money gets its sign), "none", or the text.'},
        'decimal_places': {'type': ['integer', 'null'], 'description': f'0 to {MAX_DECIMALS}.'},
        'numerator': {'type': ['string', 'null'], 'description': 'percent: the number field put over field.'},
        'average_per': {
            'type': ['string', 'null'],
            'enum': [*AVERAGE_PER, None],
            'description': 'an average over time: per what.',
        },
        'average_from': {
            'type': ['string', 'null'],
            'description': 'an average over time: from this date range, e.g. "Last 12 months".',
        },
        'average_to': {
            'type': ['string', 'null'],
            'description': 'an average over time: to this date range, e.g. "This month".',
        },
        'equation': {
            'type': ['string', 'null'],
            'description': 'instead of value: worked out from other cells by name, e.g. "B2 / B3 * 100".',
        },
        'breakdown_columns': {
            'type': ['array', 'null'],
            'items': {'type': 'string'},
            'description': 'a value cell: the columns of the list of its rows a click on it opens.',
        },
        'span': {
            'type': ['object', 'null'],
            'description': 'how many columns and rows it covers, from its own place: those it covers are left empty.',
            'properties': {'columns': {'type': 'integer'}, 'rows': {'type': 'integer'}},
        },
        'bold': {'type': ['boolean', 'null']},
        'italic': {'type': ['boolean', 'null']},
        'align': {'type': ['string', 'null'], 'enum': [*ALIGNS, None]},
        'font_size': {
            'type': ['integer', 'null'],
            'description': f'in pixels, {MAX_FONT_SIZE[0]} to {MAX_FONT_SIZE[1]}.',
        },
        'colour': {'type': ['string', 'null'], 'description': 'its text colour, #RRGGBB.'},
        'background': {'type': ['string', 'null'], 'description': 'its background colour, #RRGGBB.'},
    },
}


class MultiValueKind(ReportKind):
    kind = 'multi'
    instance_type = 'multivaluereport'
    label = 'a multi value report'
    plural = 'multi value reports'
    description = 'a grid of cells, each fixed text or a count, sum, average or percentage on its own report type'
    #: Rebuilt (replaces) rather than changed: its cells are rows of their own.
    editable = False
    has_versions = False
    no_versions_reason = 'Give each cell its own filters instead.'
    has_columns = False
    has_options = False
    needs_report_type = False
    schema = {
        'column_widths': {
            'type': ['array', 'null'],
            'items': {'type': ['integer', 'string']},
            'description': 'each column\'s width, left to right: a percentage (40), or pixels ("120px").',
        },
        'cells': {
            'type': ['array', 'null'],
            'items': {'type': 'array', 'items': CELL_SCHEMA},
            'description': (
                f'Its grid, row by row (at most {MAX_ROWS} rows of {MAX_COLUMNS}): each cell fixed text, or a value '
                "worked out on the report type given (its own, or the report's report_type). A shorter row is "
                'filled with empty cells.'
            ),
        },
    }

    # --- Checking -------------------------------------------------------------------------------------
    def resolve_new(self, report, catalogue, where, errors, catalogues=None):
        catalogues = {} if catalogues is None else catalogues
        name = (report.get('name') or '').strip()
        if not name:
            errors.append(f'{where}: needs a name.')
        if len(name) > MAX_NAME:
            errors.append(f'{where}: a name can be at most {MAX_NAME} characters.')
        for key, instead in (('filters', 'filters'), ('items', 'cells'), ('versions', 'filters'), ('columns', 'cells')):
            if report.get(key):
                errors.append(f'{where}: a multi value report has no {key}; give each cell its {instead}.')
        if report.get('width') not in (None, '') and _text(report.get('width')) not in WIDTHS:
            errors.append(f'{where}: width must be one of {", ".join(WIDTHS)}.')
        return {
            'kind': self.kind,
            'name': name,
            'catalogue': catalogue,
            'query': None,
            'columns': [],
            'column_options': {},
            'width': WIDTHS.get(_text(report.get('width')), WIDTHS[self.default_width]),
            'top': bool(report.get('top')),
            'versions': [],
            'colour': None,
            'text_colour': None,
            'cells': (grid := self._cells(report.get('cells'), catalogue, catalogues, where, errors)),
            'column_widths': _widths(report.get('column_widths'), len(grid[0]) if grid else 0, where, errors),
        }

    def _cells(self, given, default, catalogues, where, errors):
        if not isinstance(given, list) or not given:
            errors.append(f'{where}: a multi value report needs cells: a list of rows, each a list of cells.')
            return []
        if not all(isinstance(row, list) for row in given):
            errors.append(f'{where}: cells must be a list of rows, each a list of cells.')
            return []
        columns = max(len(row) for row in given)
        if len(given) > MAX_ROWS or columns > MAX_COLUMNS:
            errors.append(f'{where}: at most {MAX_ROWS} rows of {MAX_COLUMNS} cells.')
            return []
        if columns == 0:
            errors.append(f'{where}: its rows have no cells.')
            return []
        grid = []
        for row_number, row in enumerate(given, start=1):
            cells = []
            for column_number in range(1, columns + 1):
                cell = row[column_number - 1] if column_number <= len(row) else {}
                here = f'{where} cell {_cell_name(row_number, column_number)}'
                cells.append(self._cell(cell, default, catalogues, here, errors))
            grid.append(cells)
        _check_spans(grid, where, errors)
        return grid

    def _cell(self, cell, default, catalogues, where, errors):
        if not isinstance(cell, dict):
            errors.append(f'{where}: a cell is an object (text, or a value).')
            return {'text': ''}
        style = _style(cell, self.choice(cell.get('align'), ALIGNS, 'align', where, errors), where, errors)
        span = _span(cell.get('span'), where, errors)
        if span != (1, 1):
            style['span'] = span
        if cell.get('equation') not in (None, ''):
            if cell.get('value') not in (None, '') or cell.get('text'):
                errors.append(f'{where}: an equation cell has no value or text of its own.')
            return {
                'equation': _equation(cell['equation'], where, errors),
                **style,
                **self._prefix(cell, where, errors),
            }
        if cell.get('value') in (None, ''):
            text = cell.get('text')
            if text is not None and not isinstance(text, str | int | float):
                errors.append(f'{where}: text must be text.')
                text = ''
            text = '' if text is None else str(text)
            if '<' in text:
                # The report draws a cell's text as it is, HTML and all.
                errors.append(f'{where}: text cannot have "<" in it.')
                text = text.replace('<', '')
            if len(text) > MAX_TEXT:
                errors.append(f'{where}: text can be at most {MAX_TEXT} characters.')
            for key in ('filters', 'field', 'part_filters', 'report_type', 'numerator', 'breakdown_columns'):
                if cell.get(key):
                    errors.append(f'{where}: {key} is for a cell with a value; give it value (count, sum...).')
            return {'text': text[:MAX_TEXT], **style}
        value = self.choice(cell.get('value'), VALUES, 'value', where, errors)
        if value is None:
            return {'text': '', **style}
        slug = cell.get('report_type') or (default.report_type.slug if default else None)
        if not slug:
            errors.append(f"{where}: a value needs a report_type, its own or the report's.")
            return {'text': '', **style}
        catalogue = _catalogue_for(slug, catalogues, where, errors)
        if catalogue is None:
            return {'text': '', **style}
        filters = cell.get('filters') or []
        if not isinstance(filters, list):
            errors.append(f'{where}: filters must be a list.')
            filters = []
        resolved = {
            'value': value,
            'catalogue': catalogue,
            'query': _query(catalogue, filters, where, errors),
            'field': None,
            'part_query': None,
            **style,
            **self._prefix(cell, where, errors),
        }
        for key, needed in (('field', value in WITH_FIELD), ('numerator', value == Type.PERCENT)):
            if not needed:
                if cell.get(key):
                    errors.append(f'{where}: {key} is not used by a {VALUE_NAMES[value]} value.')
                continue
            resolved[key] = self.field(
                cell.get(key), catalogue.number_fields, key, 'a number field', catalogue, where, errors,
                'Use one of its number_fields.',
            )  # fmt: skip
            if not cell.get(key):
                errors.append(f"{where}: a {VALUE_NAMES[value]} needs {key}: one of the type's number_fields.")
        if value == Type.PERCENT_FROM_COUNT and not cell.get('part_filters'):
            errors.append(f'{where}: percent_of_count needs part_filters: which rows it is the share of.')
        if value in (Type.PERCENT_FROM_COUNT, Type.PERCENT) and cell.get('part_filters'):
            resolved['part_query'] = _query(catalogue, cell['part_filters'], f'{where} part_filters', errors)
        elif cell.get('part_filters'):
            errors.append(f'{where}: part_filters are for percent or percent_of_count.')
        resolved.update(_average(cell, value in OVER_TIME, where, errors))
        breakdown = cell.get('breakdown_columns')
        if breakdown:
            columns = _columns(breakdown, catalogue, f'{where} breakdown_columns', errors)
            options = with_currency_totals({}, breakdown, catalogue)
            resolved['breakdown'] = new_columns({'columns': columns, 'column_options': options, 'catalogue': catalogue})
        return resolved

    @staticmethod
    def _prefix(cell, where, errors):
        decimals = cell.get('decimal_places')
        if decimals is None:
            decimals = 0
        if not isinstance(decimals, int) or isinstance(decimals, bool) or not 0 <= decimals <= MAX_DECIMALS:
            errors.append(f'{where}: decimal_places must be a whole number from 0 to {MAX_DECIMALS}.')
            decimals = 0
        prefix = str(cell.get('prefix') or 'auto').strip()
        if prefix.lower() == 'auto':
            return {'prefix_type': PREFIX_TYPE_AUTOMATIC, 'prefix': None, 'decimal_places': decimals}
        if prefix.lower() == 'none':
            return {'prefix_type': PREFIX_TYPE_NONE, 'prefix': None, 'decimal_places': decimals}
        if len(prefix) > MAX_PREFIX:
            errors.append(f'{where}: a prefix can be at most {MAX_PREFIX} characters.')
        return {'prefix_type': PREFIX_TYPE_CUSTOM, 'prefix': prefix[:MAX_PREFIX], 'decimal_places': decimals}

    # --- Building -------------------------------------------------------------------------------------
    def build(self, spec, name, note, number=0):
        grid = spec['cells']
        columns = len(grid[0])
        report = MultiValueReport.objects.create(name=name, notes=note, rows=len(grid), columns=columns)
        widths = spec.get('column_widths') or [(MultiValueReportColumn.WidthType.PERCENTAGE, 100 // columns)] * columns
        for column, (width_type, width) in enumerate(widths, start=1):
            MultiValueReportColumn.objects.create(
                multi_value_report=report, column=column, width_type=width_type, width=width
            )
        styles = {}

        def style(cell):
            key = tuple(cell.get(field) or STYLE_DEFAULTS[field] for field in STYLE_FIELDS)
            if key == tuple(STYLE_DEFAULTS[field] for field in STYLE_FIELDS):
                return None
            if key not in styles:
                styles[key] = MultiCellStyle.objects.create(
                    multi_value_report=report, name=_style_name(dict(zip(STYLE_FIELDS, key, strict=True))),
                    **dict(zip(STYLE_FIELDS, key, strict=True)),
                )  # fmt: skip
            return styles[key]

        covered = _covered(grid)
        for row_number, row in enumerate(grid, start=1):
            for column_number, cell in enumerate(row, start=1):
                if (row_number, column_number) in covered:
                    # Under a cell that spans it, as the editor leaves it: no cell of its own.
                    continue
                columns_spanned, rows_spanned = cell.get('span', (1, 1))
                common = {
                    'multi_value_report': report,
                    'row': row_number,
                    'column': column_number,
                    'multi_cell_style': style(cell),
                    'col_span': columns_spanned,
                    'row_span': rows_spanned,
                }
                if 'equation' in cell:
                    MultiValueReportCell.objects.create(
                        **common, multi_value_type=Type.EQUATION, text=cell['equation'],
                        prefix_type=cell['prefix_type'], prefix=cell['prefix'], decimal_places=cell['decimal_places'],
                    )  # fmt: skip
                    continue
                if 'value' not in cell:
                    MultiValueReportCell.objects.create(**common, text=cell['text'])
                    continue
                MultiValueReportCell.objects.create(
                    **common,
                    multi_value_type=cell['value'],
                    report_type=cell['catalogue'].report_type,
                    query_data=cell['query'],
                    field=cell['field'],
                    numerator=cell.get('numerator'),
                    extra_query_data=cell['part_query'],
                    prefix_type=cell['prefix_type'],
                    prefix=cell['prefix'],
                    decimal_places=cell['decimal_places'],
                    average_scale=cell.get('average_scale'),
                    average_start_period=cell.get('average_start_period'),
                    average_end_period=cell.get('average_end_period'),
                    show_breakdown=bool(cell.get('breakdown')),
                    breakdown_fields=cell.get('breakdown') or None,
                )
        return report

    # --- Checking it drew -----------------------------------------------------------------------------
    def page_problems(self, report, content):
        return [
            f'{report.name}: cell {match["message"].decode("utf-8", "replace")}'
            for match in CELL_ERROR.finditer(content)
        ]

    # --- Reading back ---------------------------------------------------------------------------------
    def read(self, report, typed):
        stored = typed.multivaluereportcell_set.select_related('report_type', 'multi_cell_style')
        cells = {(cell.row, cell.column): cell for cell in stored}
        grid = []
        for row in range(1, typed.rows + 1):
            grid.append([_describe_cell(cells.get((row, column))) for column in range(1, typed.columns + 1)])
        widths = [
            f'{column.width}px' if column.width_type == MultiValueReportColumn.WidthType.PIXELS else column.width
            for column in typed.multivaluereportcolumn_set.order_by('column')
        ]
        return {'cells': grid, 'column_widths': widths}

    def losses(self, report):
        typed = report.multivaluereport
        losses = []
        if typed.multivaluereportrow_set.exists():
            losses.append('it has rows that repeat per period or value')
        if typed.multivalueheldquery_set.exists():
            losses.append('it has held queries')
        for cell in typed.multivaluereportcell_set.select_related('multi_cell_style').order_by('row', 'column'):
            here = f'cell {_cell_name(cell.row, cell.column)}'
            if cell.multi_value_held_query_id:
                losses.append(f'{here} uses a held query')
            if cell.show_breakdown and not cell.breakdown_fields:
                losses.append(f'{here} lists its rows when clicked, with no columns chosen')
        return losses


#: A cell style's settings, and what each is when it has none.
STYLE_FIELDS = ('bold', 'italic', 'align_type', 'font_size', 'font_colour', 'background_colour')
STYLE_DEFAULTS = {'bold': False, 'italic': False, 'align_type': ALIGNS['left'], 'font_size': None,
                  'font_colour': None, 'background_colour': None}  # fmt: skip


def _style(cell, align, where, errors):
    """A cell's style as the plan gives it, in the style model's fields."""
    style = {'bold': bool(cell.get('bold')), 'italic': bool(cell.get('italic')), 'align_type': align}
    size = cell.get('font_size')
    if size is not None:
        if not isinstance(size, int) or isinstance(size, bool) or not MAX_FONT_SIZE[0] <= size <= MAX_FONT_SIZE[1]:
            errors.append(f'{where}: font_size must be {MAX_FONT_SIZE[0]} to {MAX_FONT_SIZE[1]} pixels.')
        else:
            style['font_size'] = size
    for key, field in (('colour', 'font_colour'), ('background', 'background_colour')):
        if cell.get(key):
            colour = str(cell[key]).strip()
            if not HEX.fullmatch(colour if colour.startswith('#') else f'#{colour}'):
                errors.append(f'{where}: {key} must be #RRGGBB.')
            else:
                style[field] = colour.lstrip('#').upper()
    return style


def _style_name(style):
    words = [word for field, word in (('bold', 'Bold'), ('italic', 'Italic')) if style[field]]
    if style['align_type']:
        words.append(ALIGN_NAMES[style['align_type']].capitalize())
    if style['font_size']:
        words.append(f'{style["font_size"]}px')
    words += [f'#{style[field]}' for field in ('font_colour', 'background_colour') if style[field]]
    return ', '.join(words)[:200]


def _span(span, where, errors):
    """(columns, rows) a cell covers, from its own place."""
    if span in (None, {}):
        return (1, 1)
    if not isinstance(span, dict):
        errors.append(f'{where}: span must be an object, columns and rows.')
        return (1, 1)
    sizes = []
    for key in ('columns', 'rows'):
        value = span.get(key, 1)
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            errors.append(f'{where}: span {key} must be 1 or more.')
            value = 1
        sizes.append(value)
    return tuple(sizes)


def _check_spans(grid, where, errors):
    """Each span inside the grid, over cells left empty, and no cell covered twice; each equation's cells in it."""
    seen = set()
    for row_number, row in enumerate(grid, start=1):
        for column_number, cell in enumerate(row, start=1):
            here = f'{where} cell {_cell_name(row_number, column_number)}'
            columns, rows = cell.get('span', (1, 1))
            if row_number + rows - 1 > len(grid) or column_number + columns - 1 > len(row):
                errors.append(f'{here}: its span goes past the edge of the grid.')
                continue
            for down in range(rows):
                for across in range(columns):
                    if not (down or across):
                        continue
                    place = (row_number + down, column_number + across)
                    other = grid[place[0] - 1][place[1] - 1]
                    if (
                        place in seen
                        or other.get('span')
                        or other.get('text')
                        or 'value' in other
                        or 'equation' in other
                    ):
                        errors.append(f'{here}: it spans {_cell_name(*place)}, which must be left empty ({{}}) for it.')
                    seen.add(place)
            if 'equation' in cell:
                for name in re.findall(r'[A-Z]{1,2}[0-9]{1,3}', cell['equation']):
                    letters, number = re.match(r'([A-Z]+)([0-9]+)', name).groups()
                    column = sum((ord(c) - 64) * 26**i for i, c in enumerate(reversed(letters)))
                    if not (1 <= int(number) <= len(grid) and 1 <= column <= len(row)):
                        errors.append(f'{here}: its equation names {name}, outside the grid.')


def _covered(grid):
    """The (row, column) of each cell another one spans."""
    covered = set()
    for row_number, row in enumerate(grid, start=1):
        for column_number, cell in enumerate(row, start=1):
            columns, rows = cell.get('span', (1, 1))
            covered |= {
                (row_number + down, column_number + across)
                for down in range(rows)
                for across in range(columns)
                if down or across
            }
    return covered


def _equation(text, where, errors):
    """An equation as the report builder works it out: cells by name, numbers, + - * / and brackets."""
    text = str(text).strip().upper()
    if len(text) > MAX_EQUATION:
        errors.append(f'{where}: an equation can be at most {MAX_EQUATION} characters.')
    tokens = [token for token in EQUATION_TOKEN.findall(text) if not token.isspace()]
    if not tokens or not all(EQUATION.match(token) for token in tokens):
        errors.append(f'{where}: an equation is cells by name (B2), numbers, + - * / and brackets, as "B2 / B3 * 100".')
    return text


def _average(cell, over_time, where, errors):
    """An average over time's period and range, in the cell's fields."""
    stored = {}
    for key in ('average_per', 'average_from', 'average_to'):
        if not over_time:
            if cell.get(key):
                errors.append(f'{where}: {key} is only for an average over time.')
            continue
        if not cell.get(key):
            errors.append(f'{where}: an average over time needs {key}.')
    if over_time:
        if cell.get('average_per'):
            if cell['average_per'] not in AVERAGE_PER:
                errors.append(f'{where}: average_per must be one of {", ".join(AVERAGE_PER)}.')
            stored['average_scale'] = AVERAGE_PER.get(cell['average_per'])
        if cell.get('average_from'):
            stored['average_start_period'] = range_type(cell['average_from'], where, 'average_from', errors)
        if cell.get('average_to'):
            stored['average_end_period'] = range_type(cell['average_to'], where, 'average_to', errors)
    return stored


def _widths(widths, columns, where, errors):
    """Each column's (width type, width), from percentages and "120px"; None for even shares."""
    if widths is None:
        return None
    if not isinstance(widths, list) or len(widths) != columns:
        errors.append(f'{where}: column_widths gives one width per column: {columns}.')
        return None
    stored = []
    for width in widths:
        text = str(width).strip().lower()
        pixels = text.endswith('px')
        number = text[:-2].strip() if pixels else text.rstrip('%')
        if not number.isdigit() or not 1 <= int(number) <= (2000 if pixels else 100):
            errors.append(f'{where}: a column width is a percentage (1 to 100) or pixels ("120px").')
            return None
        kind = MultiValueReportColumn.WidthType.PIXELS if pixels else MultiValueReportColumn.WidthType.PERCENTAGE
        stored.append((kind, int(number)))
    return stored


def _cell_name(row, column):
    """A cell as the editor and its errors name it: B2 is the second column of the second row."""
    return f'{chr(ord("A") + column - 1)}{row}'


def _describe_cell(cell):
    if cell is None:
        return {'text': ''}
    described = {}
    if cell.multi_value_type == Type.STATIC_TEXT:
        described['text'] = cell.text or ''
    elif cell.multi_value_type == Type.EQUATION:
        described['equation'] = cell.text or ''
    else:
        described.update(
            value=VALUE_NAMES.get(cell.multi_value_type, cell.get_multi_value_type_display().lower()),
            report_type=cell.report_type.slug if cell.report_type else None,
            stored_filter=cell.query_data,
        )
        if cell.field:
            described['field'] = cell.field
        if cell.numerator:
            described['numerator'] = cell.numerator
        if cell.average_scale:
            described.update(
                average_per=AVERAGE_PER_NAMES.get(cell.average_scale),
                average_from=_range_name(cell.average_start_period),
                average_to=_range_name(cell.average_end_period),
            )
        if cell.show_breakdown and cell.breakdown_fields:
            described['breakdown_columns'] = [field['field'] for field in cell.breakdown_fields]
        if cell.extra_query_data:
            described['stored_part_filter'] = cell.extra_query_data
        if cell.decimal_places:
            described['decimal_places'] = cell.decimal_places
        if cell.prefix_type == PREFIX_TYPE_NONE:
            described['prefix'] = 'none'
        elif cell.prefix_type == PREFIX_TYPE_CUSTOM:
            described['prefix'] = cell.prefix
    if cell.col_span > 1 or cell.row_span > 1:
        described['span'] = {'columns': cell.col_span, 'rows': cell.row_span}
    style = cell.multi_cell_style
    if style:
        for key, field in (('bold', 'bold'), ('italic', 'italic'), ('font_size', 'font_size')):
            if getattr(style, field):
                described[key] = getattr(style, field)
        if style.align_type:
            described['align'] = ALIGN_NAMES.get(style.align_type)
        for key, field in (('colour', 'font_colour'), ('background', 'background_colour')):
            if getattr(style, field):
                described[key] = f'#{getattr(style, field)}'
    return described
