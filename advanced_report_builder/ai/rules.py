"""Filters, as the report editor saves them: a plan's filter references turned into its rules, and the rules a
report's versions add to the filters they share."""

from contextlib import suppress

from advanced_report_builder.ai.catalogue import COMPARISON, CatalogueError


# --- Filters --------------------------------------------------------------------------------------
def _query(catalogue, filters, where, errors):
    return {'condition': 'AND', 'valid': True, 'rules': _rules(catalogue, filters, where, errors)}


def _rules(catalogue, filters, where, errors):
    rules = []
    for reference in filters:
        try:
            rules.append(filter_rule(catalogue, reference))
        except CatalogueError as error:
            errors.append(f'{where}: {error}')
    return rules


#: How deep a filter's any_of and all_of can go: past this nobody could read it back in the editor.
MAX_DEPTH = 4


def filter_rule(catalogue, reference, depth=1):
    """The rule the report editor would save for ``reference``, built from its own definition: a filter, or a group
    of them (``any_of``, ``all_of``)."""
    if not isinstance(reference, dict):
        raise CatalogueError('a filter must be an object: a filter_id, operator and value.')
    groups = [key for key in ('any_of', 'all_of') if reference.get(key) is not None]
    if groups:
        return _group(catalogue, reference, groups, depth)
    filter_id = reference.get('filter_id', '')
    if str(filter_id).endswith(COMPARISON) and not reference.get('value_field'):
        # As a stored one reads: the field compared with is its value.
        reference = {**reference, 'value_field': reference.get('value'), 'value': None}
    if reference.get('value_field') or str(filter_id).endswith(COMPARISON):
        return _comparison(catalogue, reference)
    definition = catalogue.filter_definition(filter_id)
    operator = reference.get('operator', '')
    if operator not in definition['operators']:
        raise CatalogueError(f'{filter_id} takes {", ".join(definition["operators"])}, not "{operator}".')

    base = {
        'id': definition['id'],
        'field': definition['field'],
        'type': definition.get('type', 'string'),
        'input': definition.get('input', 'text'),
        'operator': operator,
    }
    value = reference.get('value')
    if operator in ('is_null', 'is_not_null'):
        return {**base, 'value': None}

    choices = definition.get('values')
    if choices and definition.get('multiple'):
        values = value if isinstance(value, list) else [value]
        return {**base, 'value': [_coerce(_choice(filter_id, choices, v), base['type']) for v in values]}

    if isinstance(value, list):
        if not value:
            raise CatalogueError(f'{filter_id}: an empty list matches nothing.')
        # A list on a single-value operator: "any of" these, or for a negative operator "none of".
        rules = [filter_rule(catalogue, {**reference, 'value': v}) for v in value]
        negative = operator.startswith('not_')
        return {'condition': 'AND' if negative else 'OR', 'rules': rules}

    if choices:
        return {**base, 'value': _choice(filter_id, choices, value)}
    if value is None or value == '':
        raise CatalogueError(f'{filter_id} needs a value (use is_null for "is empty").')
    return {**base, 'value': _coerce(value, base['type'])}


def _group(catalogue, reference, groups, depth):
    """A group as the query builder saves one: alternatives (``any_of``) or filters all to be met (``all_of``)."""
    key = groups[0]
    if len(groups) > 1 or any(reference.get(other) is not None for other in ('filter_id', 'value', 'value_field')):
        raise CatalogueError('give any_of or all_of on its own, in place of a filter.')
    inner = reference[key]
    if not isinstance(inner, list) or not inner:
        raise CatalogueError(f'{key} must be a list of filters.')
    if depth >= MAX_DEPTH:
        raise CatalogueError(f'any_of and all_of can go at most {MAX_DEPTH - 1} deep.')
    rules = [filter_rule(catalogue, nested, depth + 1) for nested in inner]
    return {'condition': 'OR' if key == 'any_of' else 'AND', 'rules': rules}


def _comparison(catalogue, reference):
    """One field compared with another of the same sort: the editor's "Field vs Field"."""
    filter_id, other = str(reference.get('filter_id') or ''), str(reference['value_field'] or '')
    if reference.get('value') not in (None, ''):
        raise CatalogueError(f'{filter_id}: give value or value_field, not both.')
    definition = catalogue.comparison(filter_id)
    operator = reference.get('operator', '')
    if operator not in definition['operators']:
        raise CatalogueError(
            f'{filter_id} is compared with another field by {", ".join(definition["operators"])}, not "{operator}".'
        )
    if other not in definition['values']:
        # Not a field at all: refused below, as it was given.
        with suppress(CatalogueError):
            other = catalogue.comparison(other)['id'].removesuffix(COMPARISON)
    if other not in definition['values']:
        listed = ', '.join(list(definition['values'])[:15])
        raise CatalogueError(f'{filter_id} cannot be compared with "{other}". It can with: {listed}.')
    return {
        'id': definition['id'],
        'field': definition['field'],
        'type': definition.get('type', 'string'),
        'input': definition.get('input', 'select'),
        'operator': operator,
        'value': other,
    }


def _choice(filter_id, choices, value):
    """A listed value, given as its key or its label."""
    text = str(value)
    for key in choices:
        # Keys can be numbers (a status is 3) while the model can only send text ("3").
        if str(key) == text:
            return key
    for key, label in choices.items():
        if str(label).lower() == text.lower():
            return key
    listed = ', '.join(f'{label}' for label in list(choices.values())[:15])
    raise CatalogueError(f'{filter_id} has no value "{value}". Its values include: {listed}.')


def _coerce(value, value_type):
    if value_type == 'integer':
        # The query builder types every number field 'integer', decimals too: 4.5 stays 4.5, not 4.
        try:
            number = float(value)
        except (TypeError, ValueError) as error:
            raise CatalogueError(f'"{value}" is not a number.') from error
        return int(number) if number.is_integer() else number
    if value_type == 'double':
        try:
            return float(value)
        except (TypeError, ValueError) as error:
            raise CatalogueError(f'"{value}" is not a number.') from error
    return value


# --- Versions ---------------------------------------------------------------------------------------
def _fields(rule):
    """Every field a rule, or a group of rules, filters on."""
    if 'rules' in rule:
        return {field for nested in rule['rules'] for field in _fields(nested)}
    return {rule.get('field')}


def _parts(query):
    """A query as the rules all of which must be met: an AND's rules, those of any AND inside it too --
    however deep -- and anything else whole (a group of alternatives, a negated group, a filter)."""
    if 'rules' in query and query.get('condition', 'AND') == 'AND' and not query.get('not'):
        return [part for nested in query['rules'] for part in _parts(nested)]
    return [query]


def version_base(queries):
    """The filters a report's versions share, which a version added to it starts from: what every stored
    query must meet. Not simply the first query -- that is the first version, its own filter included,
    and every version added after it would carry that too."""
    queries = [query for query in queries if query]
    if len(queries) < 2:
        return queries[0] if queries else None
    rest = [_parts(query) for query in queries[1:]]
    return {'condition': 'AND', 'valid': True, 'rules': [r for r in _parts(queries[0]) if all(r in o for o in rest)]}


def tangled_fields(query, rules):
    """The fields ``rules`` filter on that ``query`` has among alternatives -- in an OR or negated group
    with other fields. A version cannot take such a filter's place: dropping it would change what the rest
    of its group means, keeping it would keep the filter the version replaces, and replacing the whole
    group with the version's filters would turn its alternatives into requirements."""
    overridden = set().union(*(_fields(rule) for rule in rules)) if rules else set()

    def tangled(rule):
        if 'rules' not in rule:
            return set()
        fields = _fields(rule)
        # A group of alternatives, or a negated group, over more than one field: replacing any of its fields --
        # even all of them -- would change what it means ((A OR B) is not A' AND B').
        whole = rule.get('condition', 'AND') != 'AND' or rule.get('not')
        if whole and len(fields) > 1 and fields & overridden:
            return fields & overridden
        return set().union(*(tangled(nested) for nested in rule['rules']))

    return tangled(query) if query and overridden else set()


def _without(rule, fields):
    """``rule`` with every filter on ``fields`` taken out, or None if nothing is left. A group of
    alternatives goes whole when all of it is on ``fields``, and stays whole when only part is (see
    :func:`tangled_fields`, which the plan is checked with)."""
    if 'rules' not in rule:
        return None if rule.get('field') in fields else rule
    if rule.get('condition', 'AND') != 'AND' or rule.get('not'):
        return None if _fields(rule) <= fields else rule
    kept = [kept for nested in rule['rules'] if (kept := _without(nested, fields)) is not None]
    return {**rule, 'rules': kept} if kept else None


def with_rules(query, rules):
    """``query`` with ``rules`` added, all of them to be met -- a version's own filter on a field taking
    the place of the report's on that field, however deep in its groups, so "Last 6 months" is not cut to
    the report's "Last 28 days". Filters on other fields are kept alongside."""
    query = query or {'condition': 'AND', 'valid': True, 'rules': []}
    if not rules:
        return query
    base = _without(query, set().union(*(_fields(rule) for rule in rules)))
    if base is None:
        # Nothing of it left: every filter it had was on a field the version replaces.
        return {**query, 'condition': 'AND', 'rules': list(rules)}
    if base.get('condition', 'AND') == 'AND':
        return {**base, 'rules': [*base['rules'], *rules]}
    return {'condition': 'AND', 'valid': True, 'rules': [base, *rules]}
