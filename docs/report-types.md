# Report types

The report builder supports ten report types out of the box. Each type has its own modal-based editor and rendering view.

## Table report

Displays data in a paginated, sortable table powered by DataTables. Supports:

- Column selection and ordering
- Pivot columns (dynamic columns based on field values)
- Configurable page length
- CSV and Excel export
- Column alignment and formatting
- **[Record navigation](record-nav.md)** for stepping through records from clickable rows

## Single value report

Displays a single aggregated metric as a tile or gauge.

### Aggregation types

| Type | Description |
|---|---|
| Sum | Total of all values |
| Count | Number of records |
| Average | Mean value |
| Maximum | Highest value |
| Minimum | Lowest value |

### Display options

- **Tile colour** and **font colour** for styling
- **Decimal places** for numeric precision
- **Prefix** and **suffix** text
- **Percentage mode** using a numerator query
- **Breakdown** modal to show the underlying data
- **[Record navigation](record-nav.md)** for stepping through breakdown records
- **Gauge** template style as an alternative to the default tile

## Bar chart report

Renders data as a bar chart using Chart.js.

### Options

- **Orientation** -- vertical or horizontal
- **Stacking** -- stack bars or display side by side
- **Bars for** -- **Dates** (a bar for each year, quarter, month, week or day) or **A field** (a bar for each value
  of one field)
- **Axis scale** -- time-based grouping by year, quarter, month, week or day (Dates only)
- **Date field** -- the field used for time-based grouping (Dates only)
- **Field** -- with **A field**: a field with choices (such as a status), a related record (such as a company) or a
  yes/no field. Each bar is labelled with the choice's name, the record's name, or Yes and No
- **Breakdown** modal to show the underlying data
- **[Record navigation](record-nav.md)** for stepping through breakdown records

## Line chart report

Renders data as a line chart, typically used for time-series data.

### Options

- **Axis scale** -- time-based grouping by year, quarter, month, week or day
- **Date field** -- the field used for time-based grouping
- **Targets** -- optional target lines for KPI tracking

## Pie chart report

Renders data as a pie or doughnut chart.

### Styles

- Pie
- Doughnut

## Funnel chart report

Renders data as a funnel visualisation, useful for conversion pipelines.

## Multi-value report

A grid-based layout where each cell is independently configured. Useful for dashboards, scorecards and summary panels.

### Features

- Configurable rows and columns
- Individual cell formulas and aggregations
- Cell styling (alignment, bold, italic, font size, font colour, background colour)
- Shared queries across cells (held queries)
- Column width configuration
- Copy cells to duplicate configuration
- **[Record navigation](record-nav.md)** for stepping through breakdown records

## Kanban report

Displays data as a kanban board with configurable lanes.

### Configuration

- **Lanes** -- define columns on the board, each with its own query
- **Descriptions** -- event type definitions for card content
- Lanes can be duplicated for quick setup

## Calendar report

Displays data on a calendar powered by FullCalendar.

### View types

- Month
- Grid week
- List week
- Day
- Year

### Configuration

- **Data sets** -- each data set maps a query to calendar events with start date, end date or duration. An end date
  with no time is the entry's last day, so the entry is shown up to and including it. A record with no start date
  is left off
- **Descriptions** -- event type definitions for display formatting
- **Height** -- calendar height in pixels

## Custom report

A report type backed by a custom Django view. Use this when none of the built-in report types fit your needs.

### Configuration

- **View name** -- the Django URL name for your custom view
- **Output type** -- the type of output your view produces
- **Settings** -- a JSON field for arbitrary configuration

## Report options

A table, a single value and the charts (bar, line, pie and funnel) can have **options**: a related record to narrow the
report to, picked from its page's toolbar or a dashboard card's settings (a company, a salesperson). In the report's
editor, under its query versions, **Add Option** names one and picks its field, such as *Company*. The picked record
then filters every version of the report, and its name is added to the report's title.

The records offered come from that model's report builder class: `options_filter`, `option_label` and
`option_ajax_search` ([model configuration](model-configuration.md)). A kanban, calendar, multi value or custom report
has none, as its data isn't from a single report type.

## A report type's label and icon

Each report type's class declares a `report_type_label` and a `report_type_icon`, the icon as markup
(`'<i class="fas fa-table"></i>'`). The Reports list shows both, the icon in a column of its own.
`Report.get_output_type_icon()` hands the icon over marked safe, so it is drawn as the icon even where the tables
escape their cells (django-advanced-datatables 2.1.0, `DATATABLES_ESCAPE_CELLS`). A report type of your own declares
its icon the same way: put only the icon's markup there, never text someone typed.

## Live preview while editing

A report's editor shows a **Preview** beside its form: the report drawn by its own view from what is in the form,
without saving it, redrawn a moment after each change. It is drawn in the theme the report will be seen in (its
dashboard's, when the editor was opened from one, or `REPORT_BUILDER_THEME`'s). A new report has one too: it is saved
for the preview inside a database transaction that is always rolled back, so nothing is kept, and
`model_report_save` is not sent for it. A table's rows come with the preview rather than being fetched, as a fetch
would reach the saved report.

## A new report: one Save

**Save** on a new report saves it and goes on to its page (`REPORT_BUILDER_DETAIL_URL_NAME`), or reloads the dashboard
it was added from. What belongs to a saved report can be added before it has been saved:

- **Add Query Version** and **Add Option**;
- a kanban's **Add Lane** and **Add Description**;
- a calendar's **Add Data Set** and **Add Description**;
- a multi value's **Add Cell Style**, **Add Held Query** and **Edit Cells**.

The report is saved first, its form checked as Save would check it, as a *draft*: one with no name yet is called
"New <its type>". The editor reopens on it with the part's editor on top. Save keeps it; **Cancel** or the × throws the
draft away, with everything added to it, as if it had never been started. While a draft's editor is open, leaving the
page asks first. Only the user who made a draft can throw it away, within a day, and only while it is on no dashboard
but the one it was made from: its slug carries a check made from the report's id and the user's.

A draft is marked on the report (`Report.draft`) until its editor's Save. One left a day, its editor closed without
Save or Cancel (the browser closed, say), is deleted as the next draft is made, or by
`python manage.py delete_abandoned_drafts` (for a daily cron job, on a site where few reports are made). A draft that
has been put on more than one dashboard is kept.

An editor gets this from `DraftFlowMixin` (`advanced_report_builder.views.draft`): `child_editors` names each part's
editor (`{button: (url name, slug key)}`), `button_<button>` calls `open_child_editor(button)`, a new report's form
shows `child_editor_button(...)` for each, and its save ends with `finish_save(created)`.

