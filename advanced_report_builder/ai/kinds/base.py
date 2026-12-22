"""What building and reading back every kind of report shares: saving its queries, a chart's series, a card's text
and the stored filters it reads back."""

import html
import json
import re

from django.utils.html import escape

from advanced_report_builder.ai.rules import _query, _rules, tangled_fields, version_base, with_rules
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


def _save_query(report, query, name='Standard'):
    return ReportQuery.objects.create(report=report, name=name, query=query)


def _save_queries(report, spec):
    """A new report's query, or one per version: each the report's filters and its own, in order."""
    if not spec.get('versions'):
        _save_query(report, spec['query'])
        return
    for version in spec['versions']:
        _save_query(report, with_rules(spec['query'], version['rules']), name=version['name'])


def _pairs(attributes):
    """``attributes`` (key-value-key-value, as a column or series stores them) as a dict, in order."""
    parts = (attributes or '').split('-')
    return {parts[i]: parts[i + 1] for i in range(0, len(parts) - 1, 2)}


def _series(spec, colour_key, stored=None, negative_key=None):
    """A chart's series as it stores them, one per item: each its label, the field it adds up, its filter and its
    colour. One the chart already has -- found by the label it had (``was``) or has -- keeps all it has besides,
    its colour and what only the editor sets (a split into one series per value, a colour from a field); a new one
    takes the next palette colour. ``negative_key``: where a bar's colour below zero goes."""
    had = {(series.get('title') or '').strip().lower(): series for series in stored or []}
    fields = []
    for number, item in enumerate(spec['items']):
        old = had.get((item.get('was') or item['label']).strip().lower())
        pairs = _pairs(old.get('data_attr')) if old else {colour_key: PALETTE[number % len(PALETTE)]}
        rules_from_old = item.get('keep_filter') and old
        encoded = pairs.pop('filter', None)
        pairs.pop('has_filter', None)
        if item.get('colour'):
            pairs[colour_key] = item['colour']
        if negative_key and item.get('negative_colour'):
            pairs[negative_key] = item['negative_colour']
        if item.get('split') is not None:
            # Split anew, or not at all (an empty split): what it was split by before goes.
            for key in SPLIT_KEYS:
                pairs.pop(key, None)
            pairs.update(item['split'])
        pairs['has_filter'] = '1'
        pairs['filter'] = encoded if rules_from_old and encoded else _encode(item['rules'])
        series = {**(old or {}), 'field': item.get('field') or 'id', 'title': item['label']}
        series['data_attr'] = '-'.join(f'{key}-{value}' for key, value in pairs.items())
        fields.append(series)
    return fields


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


#: A column put into a card's own text: {company__name}.
PLACEHOLDER = re.compile(r'\{(\w+)\}')
#: The most a card's own text can be.
MAX_CARD_TEXT = 1000


def card_template(text, catalogue, where, errors, as_html=True):
    """A card's or entry's own text as the template the report builder renders: each {column} a value, the rest
    text -- escaped on a kanban card (HTML, its newlines as <br>), as it is on a calendar entry. The model writes the
    text, so no template syntax of its own gets through: a brace that is not round a column is refused."""
    if not isinstance(text, str) or not text.strip():
        errors.append(f'{where}: card_text must be text.')
        return None
    if len(text) > MAX_CARD_TEXT:
        errors.append(f'{where}: card_text can be at most {MAX_CARD_TEXT} characters.')
        return None
    parts, at = [], 0
    for match in PLACEHOLDER.finditer(text):
        parts.append(('text', text[at : match.start()]))
        parts.append(('column', match[1]))
        at = match.end()
    parts.append(('text', text[at:]))
    if any(kind == 'text' and ('{' in part or '}' in part) for kind, part in parts):
        errors.append(f'{where}: in card_text, braces go only round a column, as in {{company__name}}.')
        return None
    unknown = [part for kind, part in parts if kind == 'column' and part not in catalogue.columns]
    if unknown:
        errors.append(f'{where}: card_text shows {", ".join(unknown)}, not columns of {catalogue.report_type.name}.')
        return None

    def written(kind, part):
        if kind == 'column':
            return f'{{{{ {part} }}}}'
        return escape(part).replace('\n', '<br>') if as_html else part

    return ''.join(written(kind, part) for kind, part in parts).strip()


#: A template tag or variable the builder does not write: text it can't be given again as.
_TEMPLATE_SYNTAX = re.compile(r'\{%|\{#|\{\{(?!\s*\w+\s*\}\})')


def card_text(template, as_html=True):
    """A card's or entry's own text, from its template, as a plan gives it -- or None where it uses template
    syntax a plan can't give (tags, filters)."""
    if not template or _TEMPLATE_SYNTAX.search(template):
        return None
    text = re.sub(r'\{\{\s*(\w+)\s*\}\}', r'{\1}', template)
    if as_html:
        text = re.sub(r'<br\s*/?>', '\n', text)
        if '<' in text:
            # Markup of its own (bold, a link): a plan's text is escaped, so it could not be given again.
            return None
        text = html.unescape(text)
    return text


def _descriptions(model, owner, name, as_html=True):
    """The description a lane or set of entries uses: one per report type and set of lines (or text of its own),
    shared by every lane that shows the same."""
    made = {}

    def description(lane):
        if not lane['columns'] and not lane.get('card_text'):
            return None
        report_type = lane['catalogue'].report_type
        text = lane.get('card_text') or _description_text(lane['columns'], as_html)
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
    text = card_text(description.description, as_html)
    if text is None:
        # Written in the editor with more than a plan can give: shown as it is, and a rebuild would lose it.
        return {'columns': [], 'card_template': description.description}
    return {'columns': [], 'card_text': text}


def _range_name(range_type):
    return dict(VariableDate.RANGE_TYPE_CHOICES).get(range_type, range_type)


# --- The base of every kind ----------------------------------------------------------------------------
class ReportKind:
    """A kind of report a plan can hold. Inherit from it -- or from :class:`SeriesKind` or :class:`BoardKind` -- to
    give the assistant a kind of your own, and name it in ``ADVANCED_REPORT_BUILDER_AI_KINDS``: plan, builder and
    existing only ever ask the registered kinds, so nothing else needs to change.

    What every kind has -- a name, filters, columns, a width, versions, a change in place, reading back -- is done
    here once. A kind gives what is its own: ``schema`` (the report properties only it takes, as JSON schema) and
    ``item_schema`` (its items' own properties), ``resolve`` (checking a new one), ``resolve_own_change``
    (checking a change to one), ``build`` and ``edit``, and ``read``. A setting given to a kind that does not
    take it is refused, from the kinds' schemas: no kind checks another's settings.
    """

    #: Its name in a plan, and what the report builder calls it (``Report.instance_type``).
    kind = None
    instance_type = None
    #: How a person would call one, and several: "a tile report", "tiles".
    label = None
    plural = None
    #: What it is, for the model, in the plan schema's kind description.
    description = ''
    #: Changed in place by a plan that gives its report_id. Else a change is a new one built with ``replaces``.
    editable = True
    #: What a plan can change of one in place, as ``find`` tells the model; None for everything a plan can give.
    editable_summary = None
    #: The report editor's switches it has, from ``report_settings.FLAGS``, and ``row_link`` for rows that open records.
    flags = ()
    #: Has saved versions (a dropdown of named filters). Not where each item is already its own filter.
    has_versions = True
    #: Why it has none, for the model, when ``has_versions`` is False.
    no_versions_reason = 'Give it items with their own filters instead.'
    #: Has columns (a table's, or what clicking through lists).
    has_columns = True
    #: Whether its columns can be maths columns (``maths:<id>``): a table's.
    maths_columns = False
    #: Its query is on each item (lane, set of entries), not on the report: no versions, no Standard query.
    board = False
    #: Takes options: dropdowns that narrow it to one record of something it belongs to (a company).
    has_options = True
    #: Built on one report type, the plan's report_type. Else it gives its own (a multi value's cells, a custom
    #: report's view) and checks what it is given itself, in its own resolve_new.
    needs_report_type = True
    #: Placed on a dashboard as a slot per saved query (a tile each), not one slot for the report.
    slot_per_query = False
    #: Can take another report's place on a dashboard: not where it takes a slot per item, as tiles do.
    can_replace = True
    #: Its share of a dashboard row unless the plan gives one.
    default_width = 'full'
    #: The render check fetches its rows as its datatable does, besides drawing its page.
    fetches_rows = False
    #: What its columns and its items are, for the model: "the columns, in order.", "one per tile.". None for none.
    columns_use = None
    items_use = None
    #: Report properties only this kind takes, and its items' own: JSON schema properties.
    schema = {}
    item_schema = {}

    def __repr__(self):
        return f'<{type(self).__name__} {self.kind}>'

    # --- Checking a new one ----------------------------------------------------------------------------
    def resolve_new(self, report, catalogue, where, errors, catalogues=None):
        """A new report: what every kind has -- a name, filters, columns, a width, versions -- and then its own
        (``resolve``)."""
        from advanced_report_builder.ai.common import MAX_NAME, WIDTHS, _columns, _text

        name = (report.get('name') or '').strip()
        if not name:
            errors.append(f'{where}: needs a name.')
        if len(name) > MAX_NAME:
            errors.append(f'{where}: a name can be at most {MAX_NAME} characters.')
        if report.get('width') not in (None, '') and _text(report.get('width')) not in WIDTHS:
            errors.append(f'{where}: width must be one of {", ".join(WIDTHS)}.')
        resolved = {
            'kind': self.kind,
            'name': name,
            'catalogue': catalogue,
            'query': _query(catalogue, report.get('filters') or [], where, errors),
            'columns': _columns(report.get('columns') or [], catalogue, where, errors, self.maths_columns),
            'width': WIDTHS.get(_text(report.get('width')), WIDTHS[self.default_width]),
            'top': bool(report.get('top')),
            'versions': self.versions(report, catalogue, where, errors),
            'colour': None,
            'text_colour': None,
        }
        if report.get('columns') and not self.has_columns:
            errors.append(f'{where}: {self.label} has no columns.')
        resolved['column_options'] = self.column_options(report.get('columns'), catalogue, where, errors)
        self.resolve(report, resolved, catalogue, where, errors, catalogues)
        return resolved

    def resolve(self, report, resolved, catalogue, where, errors, catalogues=None):
        """A new one's own settings, into ``resolved``. Nothing by default."""

    # --- Checking a change ----------------------------------------------------------------------------
    def resolve_change(self, report, existing, catalogue, where, errors):
        """A change to an existing report: only what the plan gives is replaced -- a name, filters, columns,
        versions -- and then its own (``resolve_own_change``)."""
        from advanced_report_builder.ai.common import MAX_NAME, _columns

        if report.get('kind') and report['kind'] != self.kind:
            errors.append(
                f'{where}: this report is a {self.kind}; it cannot become a {report["kind"]}. Build a new one.'
            )
        name = (report.get('name') or '').strip()
        if len(name) > MAX_NAME:
            errors.append(f'{where}: a name can be at most {MAX_NAME} characters.')
        resolved = {'kind': self.kind, 'edit': existing, 'catalogue': catalogue, 'name': name or None}
        if report.get('link'):
            errors.append(f'{where}: to add a link to an existing report, give its link column in columns.')
        # Stored filters are kept unless the plan says keep_filters false -- then the given filters (none at all
        # clears them) replace them. Filters without that are a mistake to point out, not a silent replacement of
        # someone's rules.
        keep_filters = report.get('keep_filters', True) is not False
        if keep_filters and report.get('filters'):
            errors.append(
                f"{where}: to replace this report's filters, set keep_filters to false; to keep them, give none."
            )
        resolved['query'] = None if keep_filters else _query(catalogue, report.get('filters') or [], where, errors)
        if resolved['query'] is not None and existing.reportquery_set.count() > 1:
            errors.append(f'{where}: this report has several saved versions; its filters can only be kept.')
        # Present or not, rather than truthy: an empty list is a change -- it clears a bar chart's click-through
        # columns -- where a missing one leaves them alone.
        given = report['columns'] if report.get('columns') is not None else None
        if given and not self.has_columns:
            errors.append(f'{where}: {self.label} has no columns to change.')
            given = None
        resolved['columns'] = (
            _columns(given, catalogue, where, errors, self.maths_columns) if given is not None else None
        )
        resolved['column_options'] = self.column_options(
            [*(report.get('columns') or []), *(report.get('add_columns') or [])], catalogue, where, errors
        )
        self.resolve_own_change(report, existing, resolved, catalogue, where, errors)
        stored = list(existing.reportquery_set.order_by('order', 'pk').values_list('name', 'query'))
        resolved['versions'] = self.versions(report, catalogue, where, errors, taken=[name for name, _ in stored])
        resolved['query_changes'] = self.version_changes(report, existing, resolved, catalogue, where, errors)
        if resolved['versions'] and resolved['query'] is not None:
            errors.append(f'{where}: add versions or replace the filters, not both in one change.')
        elif resolved['versions']:
            base = version_base([query for _, query in stored])
            for version in resolved['versions']:
                if tangled := tangled_fields(base, version['rules']):
                    errors.append(
                        f'{where} version "{version["name"]}": the report\'s filter on {", ".join(sorted(tangled))} '
                        'is one of several alternatives ("any of"), so a version cannot take its place. Filter '
                        'this version on something else, or build a new report.'
                    )
        return resolved

    def resolve_own_change(self, report, existing, resolved, catalogue, where, errors):
        """A change to its own settings, into ``resolved``. Nothing by default."""

    def version_changes(self, report, existing, resolved, catalogue, where, errors):
        """The versions a change renames, re-filters, takes out or reorders (``version_changes``, ``reorder``), as
        :func:`queries.resolve` checks them; None when it gives none."""
        from advanced_report_builder.ai import queries

        given = report.get('version_changes') or []
        order = report.get('reorder') or []
        if not given and not order:
            return None
        if not self.has_versions:
            errors.append(f'{where}: {self.label} has no versions. {self.no_versions_reason}')
            return None
        if resolved['query'] is not None and any(isinstance(entry, dict) and entry.get('filters') is not None
                                                 for entry in given):  # fmt: skip
            errors.append(f"{where}: replace the report's filters or a version's own, not both in one change.")
        entries = [
            {
                'name': entry.get('version'),
                'rename': entry.get('name'),
                'filters': entry.get('filters'),
                'delete': entry.get('delete'),
            }
            for entry in given
            if isinstance(entry, dict)
        ]
        adding = [version['name'] for version in resolved['versions']]
        return queries.resolve(entries, order, existing, catalogue, where, errors, adding=adding)

    # --- What every kind checks the same way --------------------------------------------------------------
    def column_options(self, entries, catalogue, where, errors):
        """{column id: data_attr} for columns given options. Only a table's columns take options: anywhere else they
        are a mistake to point out."""
        from advanced_report_builder.ai.common import COLUMN_OPTIONS, option_given

        for entry in entries or ():
            if not isinstance(entry, dict):
                continue
            given = [key for key in COLUMN_OPTIONS if option_given(entry.get(key))]
            if 'prefix' in entry and entry['prefix'] == '' and 'prefix' not in given:
                given.append('prefix')
            if given and catalogue.is_column(entry.get('column', ''), maths=True):
                errors.append(
                    f'{where} column "{entry["column"]}": {", ".join(given)} are for a table\'s columns only.'
                )
        return {}

    def versions(self, report, catalogue, where, errors, taken=()):
        """A report's named versions, each the rules its filters add. ``taken`` are names already used."""
        from advanced_report_builder.ai.common import MAX_VERSION_NAME, MAX_VERSIONS

        versions = report.get('versions') or []
        if not versions:
            return []
        if not self.has_versions:
            errors.append(f'{where}: {self.label} has no versions. {self.no_versions_reason}')
            return []
        if not isinstance(versions, list) or not all(isinstance(version, dict) for version in versions):
            errors.append(f'{where}: versions must be a list of objects.')
            return []
        if len(taken) + len(versions) > MAX_VERSIONS:
            errors.append(f'{where}: a report can have at most {MAX_VERSIONS} versions.')
        seen = {name.lower() for name in taken}
        resolved = []
        for number, version in enumerate(versions[:MAX_VERSIONS], start=1):
            name = str(version.get('name') or '').strip()
            if not name:
                errors.append(f'{where} version {number}: needs a name.')
            elif len(name) > MAX_VERSION_NAME:
                errors.append(f'{where} version {number}: a name can be at most {MAX_VERSION_NAME} characters.')
            elif name.lower() in seen:
                errors.append(f'{where} version {number}: there is already a version called "{name}".')
            seen.add(name.lower())
            filters = version.get('filters') or []
            if not isinstance(filters, list) or not all(isinstance(reference, dict) for reference in filters):
                errors.append(f'{where} version {number}: filters must be a list of objects.')
                filters = []
            resolved.append({'name': name, 'rules': _rules(catalogue, filters, f'{where} version {number}', errors)})
        return resolved

    @staticmethod
    def field(value, known, key, what, catalogue, where, errors, hint=''):
        """``value`` if it is one of ``known`` -- a catalogue's columns, date fields, number fields -- else None,
        with the problem added: '<key> "<value>" is not <what> of <report type>.' Every kind words it so."""
        if not value:
            return None
        if value not in known:
            errors.append(f'{where}: {key} "{value}" is not {what} of {catalogue.report_type.name}. {hint}'.rstrip())
            return None
        return value

    @staticmethod
    def choice(value, choices, noun, where, errors, default=None):
        """``choices[value]`` for a name a plan gives (a period, a view), else ``default`` with the problem added."""
        if value in (None, ''):
            return default
        if value not in choices:
            errors.append(f'{where}: {noun} must be one of {", ".join(choices)}.')
            return default
        return choices[value]

    # --- Building and changing ------------------------------------------------------------------------
    def build(self, spec, name, note, number=0):
        """Make a new one from its resolved ``spec`` and return it. ``number``: how many of this kind the plan has
        built before it (for a default colour)."""
        raise NotImplementedError(f'{type(self).__name__} must say how it is built.')

    def change(self, spec, typed, prefix=''):
        """Change an existing one in place: its own settings (``edit``), then its query only if replaced, then any
        versions added. Returns the report as saved."""
        from advanced_report_builder.models import Report

        self.edit(spec, typed)
        typed.save()
        # From here on the report as just saved: a query's save() saves its report too, and the copy the plan was
        # checked with still has the old name -- saving that would undo a rename.
        report = Report.objects.get(pk=typed.pk)
        if spec['query'] is not None:
            # Updated in place, never deleted and recreated: a dashboard slot pinned to the query would go with it.
            query = report.reportquery_set.order_by('order', 'pk').first()
            if query is None:
                _save_query(report, spec['query'])
            else:
                query.report = report
                query.query = spec['query']
                query.save()
        # The filters its versions share, as they are before any is added or changed.
        base = version_base([query.query for query in report.reportquery_set.order_by('order', 'pk')])
        if spec.get('versions'):
            # Added after the versions it has, each on the filters they all share -- not on the first version's,
            # which has that version's own filter in it.
            for version in spec['versions']:
                _save_query(Report.objects.get(pk=report.pk), with_rules(base, version['rules']), name=version['name'])
        if spec.get('query_changes'):
            from advanced_report_builder.ai import queries

            queries.apply(Report.objects.get(pk=report.pk), spec['query_changes'], base=base)
        return Report.objects.get(pk=report.pk)

    def edit(self, spec, typed):
        """Its own settings, as the plan changes them, onto ``typed`` (saved after). Nothing by default."""

    # --- Reading back ---------------------------------------------------------------------------------
    def describe(self, report):
        """A report in the plan's shape, with its filters exactly as stored: what every kind has, then its own
        (``read``)."""
        from advanced_report_builder.models import DashboardReport

        typed = getattr(report, report.instance_type)
        described = {
            'report_id': report.pk,
            'kind': self.kind,
            'name': report.name,
            'shared': report.shared,
            'report_type': report.report_type.slug if report.report_type else None,
            'stored_queries': [
                {'name': query.name, 'query': query.query} for query in report.reportquery_set.order_by('order', 'pk')
            ],
            'dashboards': list(
                DashboardReport.objects.filter(report=report).values_list('dashboard__name', flat=True).distinct()
            ),
        }
        if self.has_options:
            from advanced_report_builder.ai.options import describe_options

            described['options'] = describe_options(report)
        from advanced_report_builder.ai import report_settings

        described.update(report_settings.read(report, self))
        described.update(self.read(report, typed))
        return described

    def read(self, report, typed):
        """Its own settings in the plan's shape. Nothing by default."""
        return {}

    def losses(self, report):
        """What building its successor from ``describe`` would lose: settings made in the report editor that a plan
        cannot give. [] when a successor can carry everything over."""
        return []

    def resolve_options(self, report, catalogue, where, errors):
        """Its options as given, checked: None when none are given (a change leaves its own as they are)."""
        from advanced_report_builder.ai.options import resolve_options

        if report.get('options') is None:
            return None
        if not self.has_options:
            errors.append(f'{where}: {self.label} has no options.')
            return None
        return resolve_options(report['options'], catalogue, where, errors)

    def page_problems(self, report, content):
        """What is wrong with its page as drawn (``content``, the HTML), past what every report is checked for:
        a multi value's cell that could not be worked out, say. [] by default."""
        return []


#: What a chart's series take besides a label and filters: a colour, and on a change which series it is.
#: Where a series split into one series per value keeps how: the editor's "multiple columns".
SPLIT_KEYS = (
    'multiple_columns', 'multiple_column_field', 'append_column_title',
    'positive_colour_field', 'negative_colour_field',
)  # fmt: skip
SPLIT_SCHEMA = {
    'split_by': {
        'type': ['string', 'null'],
        'description': (
            'this series split into one per value of what a row belongs to: one of the split_by_fields '
            'search_report_type lists (e.g. "company" for a line per company). "" takes the split off.'
        ),
    },
    'colour_field': {
        'type': ['string', 'null'],
        'description': 'a split series: each takes its colour from this colour_field of what it is split by.',
    },
    'append_title': {
        'type': 'boolean',
        'description': "a split series: each one's name starts with this series' label.",
    },
}

SERIES_SCHEMA = {
    'colour': {'type': ['string', 'null'], 'description': "this series' colour, as #RRGGBB."},
    'was': {
        'type': ['string', 'null'],
        'description': 'changing a chart: the label a series has now, to rename it and keep the rest of it.',
    },
    'keep_filter': {
        'type': 'boolean',
        'description': 'changing a chart: a series it has keeps its own filter (give no filters).',
    },
}


class SeriesKind(ReportKind):
    """A chart whose items are its series or slices: each a label and the filters it adds to the report's, in its
    colour -- ``colour_key``'s, from the palette unless the plan gives one."""

    #: Where a series keeps its colour in the chart's ``fields``; and, for a bar, its colour below zero.
    colour_key = None
    negative_key = None
    max_items = 16  # MAX_SERIES
    #: Whether a series can be split into one per value (SPLIT_SCHEMA): a bar or line chart's.
    splits = False

    def resolve(self, report, resolved, catalogue, where, errors, catalogues=None):
        from advanced_report_builder.ai.common import series_items

        resolved['items'] = series_items(report, catalogue, where, errors, self.max_items)
        self._series_settings(report, resolved['items'], None, where, errors, catalogue)
        self._check_splits(resolved['items'], resolved['query'], catalogue, where, errors)

    def resolve_own_change(self, report, existing, resolved, catalogue, where, errors):
        from advanced_report_builder.ai.common import series_items

        given = report.get('items')
        resolved['items'] = series_items(report, catalogue, where, errors, self.max_items) if given else None
        if resolved['items'] is not None:
            typed = getattr(existing, existing.instance_type)
            self._series_settings(report, resolved['items'], typed.fields or [], where, errors, catalogue)
            stored = existing.reportquery_set.order_by('order', 'pk').first()
            query = resolved['query'] or (stored.query if stored else None)
            self._check_splits(resolved['items'], query, catalogue, where, errors)

    def _check_splits(self, items, query, catalogue, where, errors):
        """Each series split into one per value has few enough values, under the report's filters and its own, to
        read as lines or bars."""
        from advanced_report_builder.ai.common import MAX_SERIES, check_split_size

        for number, item in enumerate(items or [], start=1):
            field = (item.get('split') or {}).get('multiple_column_field')
            if field:
                rules = [*((query or {}).get('rules') or []), *(item.get('rules') or [])]
                combined = {'condition': 'AND', 'valid': True, 'rules': rules}
                check_split_size(catalogue, field, combined, MAX_SERIES, 'series', f'{where} item {number}', errors)

    def _series_settings(self, report, items, stored, where, errors, catalogue):
        """Each item's colour and split, and on a change (``stored``, the series the chart has) the series it is."""
        from advanced_report_builder.ai.common import _colour

        labels = {(series.get('title') or '').strip().lower() for series in stored or []}
        given = [item if isinstance(item, dict) else {} for item in report.get('items') or []]
        for number, (item, entry) in enumerate(zip(items, given, strict=False), start=1):
            here = f'{where} item {number}'
            item['colour'] = _colour(entry.get('colour'), here, 'colour', errors)
            if self.negative_key:
                item['negative_colour'] = _colour(entry.get('negative_colour'), here, 'negative_colour', errors)
            item['split'] = self._split(entry, catalogue, here, errors)
            was = (entry.get('was') or '').strip()
            if (was or entry.get('keep_filter')) and stored is None:
                errors.append(f'{here}: was and keep_filter are for changing a chart; this one is new.')
                continue
            if was and was.lower() not in labels:
                errors.append(f'{here}: the chart has no series "{was}" to rename.')
                continue
            if entry.get('keep_filter'):
                if (was or item['label']).lower() not in labels:
                    errors.append(f'{here}: keep_filter keeps the filter of a series the chart has; it has no '
                                  f'"{was or item["label"]}".')  # fmt: skip
                elif entry.get('filters'):
                    errors.append(f'{here}: give keep_filter or filters, not both.')
            item['was'] = was or None
            item['keep_filter'] = bool(entry.get('keep_filter'))

    def _split(self, entry, catalogue, where, errors):
        """How a series is split into one per value, as its data_attr keeps it: {} for not split, None when the
        plan doesn't say (a series the chart has keeps its own)."""
        keys = ['split_by', 'colour_field', 'append_title', *(['negative_colour_field'] if self.negative_key else [])]
        given = [key for key in keys if entry.get(key) not in (None, False)]
        if not self.splits:
            if given:
                errors.append(f"{where}: {', '.join(given)} are for a bar or line chart's series.")
            return None
        if 'split_by' not in entry or entry['split_by'] is None:
            if given:
                errors.append(f'{where}: {", ".join(given)} need split_by: what the series is split by.')
            return None
        split = entry['split_by']
        if split == '':
            return {}
        if split not in catalogue.split_by_fields:
            errors.append(
                f'{where}: split_by "{split}" is not one of its split_by_fields: '
                f'{", ".join(catalogue.split_by_fields) or "none"}.'
            )
            return None
        pairs = {'multiple_columns': '1', 'multiple_column_field': split}
        if entry.get('append_title'):
            pairs['append_column_title'] = '1'
        for key, stored in (
            ('colour_field', 'positive_colour_field'),
            ('negative_colour_field', 'negative_colour_field'),
        ):
            field = entry.get(key)
            if not field:
                continue
            if field not in catalogue.colour_fields:
                errors.append(f'{where}: {key} "{field}" is not one of its colour_fields. Search for one.')
                continue
            pairs[stored] = field
        return pairs

    def series(self, spec, stored=None):
        return _series(spec, self.colour_key, stored, self.negative_key)

    def edit(self, spec, typed):
        if spec['items'] is not None:
            typed.fields = self.series(spec, typed.fields)

    def read(self, report, typed):
        items = []
        for series in typed.fields or []:
            attributes = _pairs(series.get('data_attr'))
            item = {'label': series.get('title', ''), 'stored_filter': _series_filter(series)}
            if attributes.get(self.colour_key):
                item['colour'] = f'#{attributes[self.colour_key]}'
            if self.negative_key and attributes.get(self.negative_key):
                item['negative_colour'] = f'#{attributes[self.negative_key]}'
            if attributes.get('multiple_columns') == '1' and attributes.get('multiple_column_field'):
                item['split_by'] = attributes['multiple_column_field']
                for key, name in (('positive_colour_field', 'colour_field'),
                                  ('negative_colour_field', 'negative_colour_field')):  # fmt: skip
                    if attributes.get(key):
                        item[name] = attributes[key]
                if attributes.get('append_column_title') == '1':
                    item['append_title'] = True
            items.append(item)
        return {'items': items}
