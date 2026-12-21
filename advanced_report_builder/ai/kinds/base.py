"""What building and reading back every kind of report shares: saving its queries, a chart's series, a card's text
and the stored filters it reads back."""

import html
import json
import re

from django.utils.html import escape

from advanced_report_builder.ai.rules import with_rules
from advanced_report_builder.models import ReportQuery
from advanced_report_builder.utils import decode_attribute, encode_attribute, split_attr
from advanced_report_builder.variable_date import VariableDate

COUNT = 4  # ANNOTATION_CHOICE_COUNT

#: Series and slice colours, in order. Distinct next to each other and readable on white.
PALETTE = [
    '3B708A', 'D97A1F', '2D8360', '7A4FBF', 'BA536C', '2F8FBF', 'C25E2A', 'E7AD63',
    '34B1A6', '9B4FA8', 'A95D5D', '5336BE', '2AA0A0', '801C70', '6B8E23', '8A8D8F',
]  # fmt: skip


TILE_COLOURS = ['3B708A', 'D97A1F', '2D8360', '7A4FBF', 'BA536C', '2F8FBF']

PERIOD_NAMES = {5: 'day', 4: 'week', 3: 'month', 2: 'quarter', 1: 'year'}


# --- Building ----------------------------------------------------------------------------------------
def _column(field, title, data_attr=None):
    column = {'field': field, 'title': title}
    if data_attr:
        column['data_attr'] = data_attr
    return column


def stored_columns(spec):
    """The plan's columns as a report stores them (a table's, with their options, are the table's own)."""
    return [_column(field, title) for field, title in spec['columns']]


def _save_query(report, query, name='Standard'):
    return ReportQuery.objects.create(report=report, name=name, query=query)


def _save_queries(report, spec):
    """A new report's query, or one per version: each the report's filters and its own, in order."""
    if not spec.get('versions'):
        _save_query(report, spec['query'])
        return
    for version in spec['versions']:
        _save_query(report, with_rules(spec['query'], version['rules']), name=version['name'])


def _series(spec, colour_key):
    return [
        {
            'field': 'id',
            'title': item['label'],
            'data_attr': f'{colour_key}-{PALETTE[number % len(PALETTE)]}-has_filter-1-filter-{_encode(item["rules"])}',
        }
        for number, item in enumerate(spec['items'])
    ]


def _encode(rules):
    """A series' own filter as a field's data_attr carries it, encoded the report builder's own way."""
    return encode_attribute(json.dumps({'condition': 'AND', 'valid': True, 'rules': rules}))


def _description_text(columns, as_html=True):
    """What a card or entry shows under its heading: a line per column, each titled. Written here from the plan's
    columns, never by the model -- the report builder renders it as a template, so a title can hold no template
    delimiters. A kanban card shows it as HTML, its titles escaped and its lines broken with <br>; a calendar entry
    as text, its titles as they are and its lines broken with newlines."""

    def line(field, title):
        title = title.replace('{', '(').replace('}', ')').replace('%', '')
        return f'{escape(title) if as_html else title}: {{{{ {field} }}}}'

    return ('<br>' if as_html else '\n').join(line(field, title) for field, title in columns)


def _descriptions(model, owner, name, as_html=True):
    """The description a lane or set of entries uses: one per report type and set of lines, shared by every lane
    that shows the same."""
    made = {}

    def description(lane):
        if not lane['columns']:
            return None
        report_type = lane['catalogue'].report_type
        text = _description_text(lane['columns'], as_html)
        if (report_type.pk, text) not in made:
            made[report_type.pk, text] = model.objects.create(
                **owner, name=f'{name} {len(made) + 1}' if made else name, report_type=report_type, description=text
            )
        return made[report_type.pk, text]

    return description


def _lane_query(lane):
    """A lane's or a set of entries' whole query -- a kanban or calendar has no query of its own."""
    return {'condition': 'AND', 'valid': True, 'rules': lane['rules']}


# --- Reading back ------------------------------------------------------------------------------------
def _series_filter(field):
    """A chart series' own filter, read back out of its data_attr the report builder's own way."""
    encoded = split_attr(field).get('filter')
    if not encoded:
        return None
    try:
        return json.loads(decode_attribute(encoded))
    except ValueError:
        return None


#: One line of the card text the builder writes: "Title: {{ field }}".
CARD_LINE = re.compile(r'^(?P<title>.*?): \{\{ (?P<field>[\w]+) \}\}$')


def _card_columns(description, as_html=True):
    """The columns a lane's or a set's card text shows, read back from the text the builder writes for them: a
    kanban card's titles escaped (``as_html``), a calendar entry's as plain text. A description written by hand in
    the editor is not that shape, and is given as its text instead -- a rebuild could not keep it."""
    if description is None:
        return {'columns': []}
    lines = re.split(r'<br>|\n', description.description or '')
    matched = [CARD_LINE.match(line.strip()) for line in lines if line.strip()]
    if matched and all(matched):
        return {
            'columns': [
                {'column': m['field'], 'title': html.unescape(m['title']) if as_html else m['title']} for m in matched
            ]
        }
    return {'columns': [], 'card_text': description.description}


def _range_name(range_type):
    return dict(VariableDate.RANGE_TYPE_CHOICES).get(range_type, range_type)
