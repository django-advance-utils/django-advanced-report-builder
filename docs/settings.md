# Settings

All settings are optional and have sensible defaults.

## Report builder settings

### REPORT_BUILDER_DETAIL_URL_NAME

The Django URL name for the view that renders an individual report.

```python
REPORT_BUILDER_DETAIL_URL_NAME = 'myapp:view_report'
```

### ADVANCED_REPORT_BUILDER_AI_HOST

The `ReportAssistantHost` the report assistant helpers use: an import path, a class or an instance. See
[Report assistant helpers](report-assistant.md).

```python
ADVANCED_REPORT_BUILDER_AI_HOST = 'myproject.reports.MyReportAssistantHost'
```

### ADVANCED_REPORT_BUILDER_AI_KINDS

Kinds of report of your own for the report assistant, or replacements for its own: import paths of
`ReportKind` subclasses. A kind with the name of one already there takes its place. See
[Report assistant helpers](report-assistant.md#kinds-of-your-own).

```python
ADVANCED_REPORT_BUILDER_AI_KINDS = ['myproject.reports.LineKind']
```

### REPORT_BUILDER_DASHBOARD_URL_NAME

The Django URL name for the view that renders a dashboard.

```python
REPORT_BUILDER_DASHBOARD_URL_NAME = 'myapp:view_dashboard'
```

### REPORT_BUILDER_THEME

One theme for every dashboard and report page: `'modern'` or `'classic'`. Dashboards then have no Theme of their own
to choose, and a report's own page is drawn in the theme too. Unset (the default), each dashboard chooses its own.

```python
REPORT_BUILDER_THEME = 'modern'
```

To decide it in code instead, give a function, by its dotted path (or the function itself). It's called with the
request for each page and returns `'modern'`, `'classic'`, or `None` to let each dashboard choose:

```python
REPORT_BUILDER_THEME = 'myapp.themes.report_builder_theme'
```

```python
# myapp/themes.py
def report_builder_theme(request):
    company = getattr(request.user, 'company', None) if request else None
    return company.report_theme if company else None
```

The example app's function (`report_builder_examples/themes.py`) gives what was picked in its menu's Theme dropdown.

A report page shows the theme when its template puts `report_theme_class` on an element around the report and loads
the `dashboard` include (see [Dashboards](dashboards.md#themes)).

### REPORT_BUILDER_ICONS

The Font Awesome classes for the icons a single value can choose from the list, by name. Reports save the name, not
the classes, so moving to another Font Awesome version means changing them here, not every report. A name that isn't
in the built-in list (`SINGLE_VALUE_ICONS` in `globals.py`) adds an icon.

```python
REPORT_BUILDER_ICONS = {
    'money_pound': 'fa-solid fa-sterling-sign',  # Font Awesome 6
    'tasks': 'fa-solid fa-list-check',
    'van': 'fa-solid fa-van-shuttle',  # a new one
}
```

### REPORT_BUILDER_UNOFFERED_FIELD_PATHS

A report may use only the field paths its report type's pickers offer: the `ReportBuilder`'s `fields`,
`field_classes`, pivots and `includes`, the maths columns and the model's key. Every path a saved report names -- in a
column, a filter, a sort order, a chart, a value, a calendar, a kanban lane, a report option or a data merge -- is
checked before it reaches a query, and a report naming one that is not offered shows an error instead of its data.

A `ReportBuilder` can stop offering a field that saved reports still name, because it was renamed or moved behind
another include. To keep such reports drawing, name a callable here (a dotted path, or the callable itself). It is
called as `hook(model=..., path=..., kind=...)` for each path that is not offered, `kind` being `'field'` or
`'filter'`, and a true answer lets that path through. It is never called for a path that is offered.

```python
# Default: refuse every path that is not offered
REPORT_BUILDER_UNOFFERED_FIELD_PATHS = None

REPORT_BUILDER_UNOFFERED_FIELD_PATHS = 'myapp.reports.allow_unoffered_path'
```

Keep the answer narrow: a `ReportBuilder` leaves relations and columns out on purpose.

### REPORT_BUILDER_CUSTOMISATION

Dotted path to a customisation class. Override this to provide custom initialisation hooks.

```python
# Default
REPORT_BUILDER_CUSTOMISATION = 'report_builder.customise.CustomiseReportBuilder'
```

### REPORT_BUILDER_VIEW_TYPES_CLASS

Dotted path to the class that defines available view types. Override this to add or remove report types.

```python
# Default
REPORT_BUILDER_VIEW_TYPES_CLASS = 'advanced_report_builder.view_types.ViewTypes'
```

The default `ViewTypes` class maps report types to their views:

```python
class ViewTypes:
    views = {
        'tablereport': TableView,
        'singlevaluereport': SingleValueView,
        'barchartreport': BarChartView,
        'linechartreport': LineChartView,
        'piechartreport': PieChartView,
        'funnelchartreport': FunnelChartView,
        'kanbanreport': KanbanView,
        'calendarreport': CalendarView,
        'multivaluereport': MultiValueView,
        'error': ErrorPodView,
    }
    custom_views = {}
```

### REPORT_BUILDER_TEMPLATE_TYPES_CLASS

Dotted path to the class that defines available template types. Override this to customise templates for report rendering.

```python
# Default
REPORT_BUILDER_TEMPLATE_TYPES_CLASS = 'advanced_report_builder.template_types.TemplateTypes'
```

### REPORT_BUILDER_RECORD_NAV_DEFAULT

Controls the default value of the **Record Nav** toggle when creating new reports. See [Record navigation](record-nav.md) for details.

```python
# Default: True (record nav enabled for new reports)
REPORT_BUILDER_RECORD_NAV_DEFAULT = False
```

### REPORT_BUILDER_BREAKDOWN_MODAL_SIZE

The size of the modal that opens when a figure with **Show breakdown** is clicked (a single value, a bar, a multi-value cell): the records behind it. The value becomes the dialog's `modal-<size>` class, so it can name one of Bootstrap's sizes or a class the host styles itself, for breakdowns that need more room than `xl` gives them.

```python
# Default: 'xl'
REPORT_BUILDER_BREAKDOWN_MODAL_SIZE = 'xxl'  # with .modal-xxl { max-width: 95vw; } in the host's CSS
```

### REPORT_BUILDER_SINGLE_VALUE_BREAKDOWN_MODAL_SIZE

The same, for a single value's breakdown only; read before `REPORT_BUILDER_BREAKDOWN_MODAL_SIZE`.
### ADVANCED_REPORT_BUILDER_RESTRICT_QUERYSET

A callable, or the dotted path of one, taking `(queryset, request)` and returning the rows that request's user may see. Use it when some users must not see some rows at all (one brand of a group, a sales team's own customers). The report builder calls it on every queryset it reads report rows from, so tables, charts, single values, multi-value cells, kanban and calendar lanes, custom reports, breakdowns, report options and the query builder's filter-by-value lists all leave those rows out. Report rows can no longer be edited through the table's row-edit request. Not set, nothing changes.

Add `ReportBuilderRequestMiddleware` too, so querysets built away from a view (a column's option list) still know whose they are. If the hook is set and no request can be found (the middleware is missing, or a report is built in a background task), the hook is called with `None` and a warning is logged: **return no rows then**, so a missing request can never show everything.

```python
ADVANCED_REPORT_BUILDER_RESTRICT_QUERYSET = 'myapp.reports.restrict'

MIDDLEWARE = [
    # ...
    'advanced_report_builder.restrict.ReportBuilderRequestMiddleware',
]


# myapp/reports.py
def restrict(queryset, request):
    if queryset.model is not Order:
        return queryset
    if request is None:
        return queryset.none()  # fail closed
    if request.user.is_superuser:
        return queryset
    return queryset.filter(team_id__in=request.user.team_ids())
```

Write the filter on the model's own fields or a single-valued relation, or as `pk__in=<subquery>`. The hook runs after the report has added its totals and annotations, so a filter across a many-valued relation would add a join and inflate sums and counts.

It narrows the report's own rows. A column that aggregates a *related* model's rows (a reverse foreign key column, or a sum across a relation) counts every related row of each visible row; if the restriction is on that related model, restrict it there as well.

### ADVANCED_REPORT_BUILDER_FIELD_EXTENSIONS

A dict mapping short keys to dotted paths of `FieldExtension` subclasses. Registered extensions can inject extra fields into the column edit modal on an opt-in per-render basis. See [Field extensions](field-extensions.md) for the full interface.

```python
ADVANCED_REPORT_BUILDER_FIELD_EXTENSIONS = {
    'my_extension': 'myapp.arb_extensions.MyExtension',
}
```

Registering an extension alone has no effect on existing modals; the owning modal must opt in by appending `extensions-<key>` to its `select_column_url` slug.

## Other settings

### FINANCIAL_YEAR_START_MONTH

The month number (1--12) when the financial year starts. Used by variable date range filters for financial year and quarter calculations.

```python
# Default: calendar year (January)
FINANCIAL_YEAR_START_MONTH = 3  # Financial year starts in March
```

### CRISPY_TEMPLATE_PACK

Required by `crispy_forms` for form rendering.

```python
CRISPY_TEMPLATE_PACK = 'bootstrap4'
```
