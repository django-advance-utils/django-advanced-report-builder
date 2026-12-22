"""A report's options: dropdowns on the report, and on its dashboard card, that narrow it to one record of something
it belongs to -- a company, a user. Each is a name and an include field of the report's type (the catalogue's
``option_fields``), as the report option editor saves it.

On a new report they are made with it. On a change, the list given replaces the report's options ([] takes them
all off); left out, they stay. A change is snapshotted with them, so Undo puts them back.
"""

from django.contrib.contenttypes.models import ContentType

from advanced_report_builder.models import ReportOption

#: More than this and the toolbar is a wall of dropdowns.
MAX_OPTIONS = 6
MAX_OPTION_NAME = 256

OPTIONS_SCHEMA = {
    'type': ['array', 'null'],
    'description': (
        'Dropdowns on the report and its dashboard card that narrow it to one record of something it belongs to, '
        "such as a company: each a name and a field from the type's option_fields. On an existing report the whole "
        'list ([] for none); left out, its options stay.'
    ),
    'items': {
        'type': 'object',
        'properties': {'name': {'type': 'string'}, 'field': {'type': 'string'}},
        'required': ['name', 'field'],
    },
}


def resolve_options(given, catalogue, where, errors):
    """The options ``given``, checked: [{name, field, model}], or None when none are given."""
    if given is None:
        return None
    if not isinstance(given, list) or not all(isinstance(option, dict) for option in given):
        errors.append(f'{where}: options must be a list of objects, each a name and a field.')
        return None
    if len(given) > MAX_OPTIONS:
        errors.append(f'{where}: at most {MAX_OPTIONS} options.')
    resolved, seen = [], set()
    for number, option in enumerate(given[:MAX_OPTIONS], start=1):
        here = f'{where} option {number}'
        field = option.get('field')
        name = option.get('name')
        if not isinstance(name, str) or not name.strip():
            errors.append(f'{here}: needs a name.')
            continue
        name = name.strip()
        if len(name) > MAX_OPTION_NAME:
            errors.append(f'{here}: a name can be at most {MAX_OPTION_NAME} characters.')
            continue
        if field not in catalogue.option_fields:
            errors.append(
                f'{here}: field "{field}" is not something {catalogue.report_type.name} belongs to. Use one of its '
                'option_fields.'
            )
            continue
        if field in seen:
            errors.append(f'{here}: there is already an option on {field}.')
            continue
        seen.add(field)
        resolved.append({'name': name, 'field': field, 'model': catalogue.option_fields[field]['model']})
    return resolved


def save_options(report, options):
    """Give ``report`` exactly ``options`` (None leaves its own alone)."""
    if options is None:
        return
    # One it has already, of the same name and field, is kept -- with its id, which the value a dashboard card
    # chose for it is stored by.
    had = {(option.name, option.field): option for option in report.reportoption_set.all()}
    kept = []
    for order, option in enumerate(options, start=1):
        app_label, model_name, builder_class_name = option['model'].split('.')
        row = had.get((option['name'], option['field'])) or ReportOption(report=report)
        row.name = option['name']
        row.field = option['field']
        row.content_type = ContentType.objects.get(app_label=app_label, model=model_name.lower())
        row.report_builder_class_name = builder_class_name
        row.order = order
        row.save()
        kept.append(row.pk)
    report.reportoption_set.exclude(pk__in=kept).delete()


def describe_options(report):
    return [{'name': option.name, 'field': option.field} for option in report.reportoption_set.order_by('order', 'pk')]
