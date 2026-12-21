"""A multi value report: a grid of cells, each fixed text or a value worked out on a report type of its own -- a
count of the rows its filters match, a sum or average of a number field, or the share of them that more filters
match. Several report types can sit side by side in one grid (contracts by temperature beside payments received).

What the multi value editor also has -- equations between cells, rows that repeat per period or value, held queries,
cells spanning others, colours and sizes -- a plan cannot give; ``losses`` names it before one is rebuilt.
"""

import re

from advanced_report_builder.ai.common import MAX_NAME, WIDTHS, _catalogue_for, _text
from advanced_report_builder.ai.kinds.base import ReportKind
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
    'percent_of_count': Type.PERCENT_FROM_COUNT,
}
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
        'bold': {'type': ['boolean', 'null']},
        'align': {'type': ['string', 'null'], 'enum': [*ALIGNS, None]},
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
        'cells': {
            'type': ['array', 'null'],
            'items': {'type': 'array', 'items': CELL_SCHEMA},
            'description': (
                f'Its grid, row by row (at most {MAX_ROWS} rows of {MAX_COLUMNS}): each cell fixed text, or a value '
                "worked out on the report type given (its own, or the report's report_type). A shorter row is "
                'filled with empty cells.'
            ),
        }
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
            'cells': self._cells(report.get('cells'), catalogue, catalogues, where, errors),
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
        return grid

    def _cell(self, cell, default, catalogues, where, errors):
        if not isinstance(cell, dict):
            errors.append(f'{where}: a cell is an object (text, or a value).')
            return {'text': ''}
        style = {
            'bold': bool(cell.get('bold')),
            'align': self.choice(cell.get('align'), ALIGNS, 'align', where, errors),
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
            for key in ('filters', 'field', 'part_filters', 'report_type'):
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
        if value in (Type.SUM, Type.AVERAGE_SUM_FROM_COUNT):
            resolved['field'] = self.field(
                cell.get('field'), catalogue.number_fields, 'field', 'a number field', catalogue, where, errors,
                'Use one of its number_fields.',
            )  # fmt: skip
            if not cell.get('field'):
                errors.append(f"{where}: a {VALUE_NAMES[value]} needs field: one of the type's number_fields.")
        elif cell.get('field'):
            errors.append(f'{where}: field is for a sum or an average.')
        if value == Type.PERCENT_FROM_COUNT:
            if not cell.get('part_filters'):
                errors.append(f'{where}: percent_of_count needs part_filters: which rows it is the share of.')
            else:
                resolved['part_query'] = _query(catalogue, cell['part_filters'], f'{where} part_filters', errors)
        elif cell.get('part_filters'):
            errors.append(f'{where}: part_filters are for percent_of_count.')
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
        for column in range(1, columns + 1):
            MultiValueReportColumn.objects.create(multi_value_report=report, column=column, width=100 // columns)
        styles = {}

        def style(cell):
            key = (cell['bold'], cell['align'] or ALIGNS['left'])
            if key == (False, ALIGNS['left']):
                return None
            if key not in styles:
                words = [*(['Bold'] if key[0] else []), *([ALIGN_NAMES[key[1]].capitalize()] if key[1] else [])]
                styles[key] = MultiCellStyle.objects.create(
                    multi_value_report=report, name=', '.join(words), bold=key[0], align_type=key[1]
                )
            return styles[key]

        for row_number, row in enumerate(grid, start=1):
            for column_number, cell in enumerate(row, start=1):
                common = {
                    'multi_value_report': report,
                    'row': row_number,
                    'column': column_number,
                    'multi_cell_style': style(cell) if 'bold' in cell else None,
                }
                if 'value' not in cell:
                    MultiValueReportCell.objects.create(**common, text=cell['text'])
                    continue
                MultiValueReportCell.objects.create(
                    **common,
                    multi_value_type=cell['value'],
                    report_type=cell['catalogue'].report_type,
                    query_data=cell['query'],
                    field=cell['field'],
                    extra_query_data=cell['part_query'],
                    prefix_type=cell['prefix_type'],
                    prefix=cell['prefix'],
                    decimal_places=cell['decimal_places'],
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
        return {'cells': grid}

    def losses(self, report):
        typed = report.multivaluereport
        losses = []
        if typed.multivaluereportrow_set.exists():
            losses.append('it has rows that repeat per period or value')
        if typed.multivalueheldquery_set.exists():
            losses.append('it has held queries')
        for cell in typed.multivaluereportcell_set.select_related('multi_cell_style').order_by('row', 'column'):
            here = f'cell {_cell_name(cell.row, cell.column)}'
            if cell.multi_value_type not in (Type.STATIC_TEXT, *VALUES.values()):
                losses.append(f'{here} is {cell.get_multi_value_type_display().lower()}')
            if cell.col_span > 1 or cell.row_span > 1:
                losses.append(f'{here} spans other cells')
            if cell.show_breakdown:
                losses.append(f'{here} lists its rows when clicked')
            style = cell.multi_cell_style
            if style and (style.italic or style.font_size or style.font_colour or style.background_colour):
                losses.append(f'{here} has a style of its own ("{style.name}")')
        return losses


def _cell_name(row, column):
    """A cell as the editor and its errors name it: B2 is the second column of the second row."""
    return f'{chr(ord("A") + column - 1)}{row}'


def _describe_cell(cell):
    if cell is None:
        return {'text': ''}
    described = {}
    if cell.multi_value_type == Type.STATIC_TEXT:
        described['text'] = cell.text or ''
    else:
        described.update(
            value=VALUE_NAMES.get(cell.multi_value_type, cell.get_multi_value_type_display().lower()),
            report_type=cell.report_type.slug if cell.report_type else None,
            stored_filter=cell.query_data,
        )
        if cell.field:
            described['field'] = cell.field
        if cell.extra_query_data:
            described['stored_part_filter'] = cell.extra_query_data
        if cell.decimal_places:
            described['decimal_places'] = cell.decimal_places
        if cell.prefix_type == PREFIX_TYPE_NONE:
            described['prefix'] = 'none'
        elif cell.prefix_type == PREFIX_TYPE_CUSTOM:
            described['prefix'] = cell.prefix
    style = cell.multi_cell_style
    if style and style.bold:
        described['bold'] = True
    if style and style.align_type:
        described['align'] = ALIGN_NAMES.get(style.align_type)
    return described
