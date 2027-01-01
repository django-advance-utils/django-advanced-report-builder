# Report assistant helpers

`advanced_report_builder.ai` holds what an AI assistant needs in order to build reports, short of the AI itself. A
model never writes a report. It looks things up through the catalogue, fills in a plan and hands it back. The plan is
checked, then built, then every report it made is drawn, all inside one transaction. If anything goes wrong, the
problems go back to the model to fix and nothing is kept.

The package does not call a model and does not depend on any AI library. The tool loop, which model to use, what it
costs, and running requests in the background belong to your project. They sit on top of these helpers.

| Module | What it does |
|---|---|
| `catalogue` | Lists the report types and, for each, the columns, pivots, date, number, link and colour fields and filters its editor offers, and the targets a tile can be measured against. Also counts rows and lists the values a field actually holds. |
| `plan` | `PLAN_SCHEMA`, the shape the model fills in, and `resolve_plan()`, which checks every name in a plan against the catalogue. It turns each filter into the rule the editor would save, and refuses reports too big to draw, such as a pivot with hundreds of values or a kanban lane with thousands of cards. It returns every problem at once, as `PlanErrors`. |
| `builder` | `build()` makes the tables, tiles, bar, line, pie and funnel charts, kanbans, calendars, multi value and custom reports, adds versions to reports, and places, moves and replaces reports on a dashboard. `undo()` puts all of that back; `discard()` deletes what was built. |
| `verify` | `check_reports()` draws each report as the person would see it, and fetches a table's rows the way its datatable does. It returns what failed to draw, a multi value report's cells included. |
| `existing` | Finds, reads and safely changes reports and dashboards that already exist. |

## Table columns

A table's columns can carry the same options as in the table editor. `search_report_type` (`catalogue.search`)
lists which columns are `number_columns`, `currency_columns`, `date_columns` and `link_columns`, and which are
`many_columns` (a column listing several records' values: text, yes/no or dates). `worked_out_columns` come with a sum
or count of their own (a company's payments, its people), so they take no `sum_by`. `many_filters` says where to find the
filters of a many column's records, and `extra_total_columns` lists those the project gives extra total rows.

| Option | Column | What it does |
|---|---|---|
| `sum_by` | number, currency | `sum`, `max`, `min`, `count` or `average` over the rows that share every other column |
| `group_by` | date | Shows the date as its `year`, `quarter`, `month`, `week` or `day`, so rows group by it |
| `total` | number, currency, worked out | A total under the table |
| `extra_total` | one the project gives extra total rows | Shows those rows; `false` takes them off |
| `decimal_places` | number | 0 to 6 (a currency column is always shown to 2) |
| `align` | number, currency | `left`, `centre` or `right` |
| `prefix` | currency | `"auto"` for the site's own sign, `""` for none, or the text, e.g. `"$"` |
| `filters` | number, currency, with `sum_by` or worked out; many | Count, add up or list only what these filters match; `[]` takes them off |
| `heading` | any | `false` hides its heading, `true` shows it again |
| `max_width` | any | Its widest, in pixels (longer text is cut short); `0` for no limit |
| `date_format` | date, many dates | A format as the editor names it, e.g. `dd/mm/yyyy` or `mm yyyy` (the `hh:mm` ones for a date and time); `auto` for the default |
| `link_text`, `link_css`, `icon` | link | The link's text (plain text, or an icon's classes with `icon: true`) and its CSS classes; `""` for the default |
| `delimiter` | many text, many dates | `comma`, `semicolon`, `pipe`, `dash` or `space` between the values |
| `combine` | many yes/no, many dates | Yes/no: `any`, `all` or `list`. Dates: `list`, `earliest` or `latest` |
| `id` | number, currency, with `sum_by` | A name for the column that maths columns use in `of` |
| `split_by` | number, currency, with `sum_by` or worked out | One column per value of a `split_by_field`, e.g. payments per account manager; `""` takes the split off |
| `maths`, `of` | maths | The sum (`add`, `subtract`, `times`, `divide` or `percent`) and the two columns it works on, in order |
| `hidden` | maths | Worked out but not shown, for another maths column to use |

A maths column is given as `"column": "maths:<a name for it>"`, and its `of` names two columns of the table. Each is
the `id` of a summed column, the name of another maths column, or a number column whose id is its own database path
(`quantity`, but not a worked-out one such as `currency_amount`). For example, average payment per person is
`{"column": "maths:average", "maths": "divide", "of": ["taken", "how_many"]}`, beside
`{"column": "currency_amount", "sum_by": "sum", "id": "taken"}` and `{"column": "quantity", "sum_by": "count",
"id": "how_many"}`. Maths columns also take `total`, `decimal_places` and `align`. A maths column works on a currency
column's amounts as the table shows them (pounds, when they are held in pence), and shows the currency sign when its
result is money. `read_report` gives them back the same way, and they're changed and removed by that name.

A table can show a number or currency column more than once, each adding it up its own way: a count and a sum of the
payments' amount, say. The first is given by its id and each other one with a name after it, `"<column id>#<name>"`:
`{"column": "currency_amount", "sum_by": "count"}` beside `{"column": "currency_amount#total", "sum_by": "sum"}`. The
name is the column's `id` too, so maths columns use it in `of`. `read_report` names them the same way when a table has
several of a field (each by its `id`, or by its place if the table editor gave it none), and they're changed, moved and
removed by that name. The table sorts by the last column of a field, so `order_by` must name that one, and a change
that would sort the table by another column is refused.

In a table that adds up its rows, each text column is one the rows are grouped by. This is the editor's
"Annotation label", and the builder turns it on. A number or date column there needs its own `sum_by` or `group_by`,
and a link column can't be in it, because either would make every record a row of its own.

To change an existing table, give `columns` (the whole list), or `add_columns` and `remove_columns`. An `add_columns`
entry can give `after_column` or `first`. If the column is one the table already has, it is changed where it is (its
title, plus the options given), or moved if it gives `after_column` or `first`. What it adds up or groups by (its
`sum_by`, `group_by`, `split_by` or `filters`) is changed only with `change: true`: without it the plan is refused, so
that adding a column can't replace one. The options given are merged with the
ones the column has: anything else it has, including settings a plan cannot give, such as a date format or a width, is
kept.
`read_report` (`existing.read`) gives each column's options. `page_length` sets the rows per page.

A total line adds up the page showing. A list of more than one page has a second line below it, "All pages", for the
whole list. The total of a money column has its sign and thousands commas, as its rows do. A currency column gets a total line at the foot of the table unless it's given `total: false`, which also takes a
total off a column that has one. On a change, only currency columns new to the table get one: columns already there
keep what they have. A currency column with any options always records its prefix, the site's own sign unless it
says otherwise, as the table editor does: the table draws one with options and no prefix setting with no sign.

A tile's breakdown and a bar chart's click-through columns go through the same code as a table's columns, with the same
options except those that add rows up (`sum_by`, `group_by`, `filters`), and the same `add_columns` and
`remove_columns`.

## Tiles

A tile report (`kind: "tiles"`) is a single value report. Each of its `items` is a tile of its own: one saved query,
with its own place on a dashboard. A plan can give everything the single value editor sets.

| Setting | What it does |
|---|---|
| `value` | `count` (the default), `sum`, `count_and_sum`, `percent`, `percent_of_count`, `average` (the sum over the count), `average_over_time` or `average_over_working_days` |
| `field` | The number it sums or averages: one of the type's `number_fields`. Every value but `count` and `percent_of_count` needs one |
| `numerator` | `percent`: the number field put over `field` |
| `part_filters` | `percent` and `percent_of_count`: the filters for the part, such as the paid invoices of all of them. They are saved on every tile's query, as the editor's numerator query, except a tile whose item gives `part_filters` of its own. `percent_of_count` can't do without them: the assistant is told to ask which records are meant, not to choose |
| `denominator_filters` | `percent`: filters that narrow what the numerator is a percentage of |
| `average_per`, `average_from`, `average_to` | An average over time: per `day`, `week`, `month`, `quarter` or `year`, between two date ranges such as `"Last 12 months"` and `"This month"` |
| `prefix` | `"auto"` (a currency sign for money), `"none"`, or the text itself |
| `decimal_places` | 0 to 6 |
| `icon` | `"auto"`, `"none"`, a name from the icon list, or Font Awesome classes such as `"fas fa-truck"` |
| `style` | `standard`, `gauge`, `progress`, `icon_badge` or `segments`, the styles your project offers. `description` is the line the last three show; `segment_field` (one of `split_fields`) splits a segments tile; `first_item`, `first_by` and `first_descending` (from `model_fields`) choose an icon badge's first record |
| `columns`, `breakdown_order_by`, `breakdown_descending` | What clicking through lists, and in what order. A column can give `total`, `decimal_places`, `prefix` and `align`, as a table's can; a currency column gets a total line unless given `total: false`. A bar chart's click-through columns take the same |
| `colour`, `text_colour` | The tile's colours |

Each item can also give a `target`, by its slug, and a `colour` of its own. `catalogue.targets()` lists the targets:
offer it to the model as `list_targets`. A percentage is measured against a percentage target, and every other value
against a count or money target. `catalogue.search` lists a type's `number_fields`, `split_fields` and `model_fields`.

An existing tile report can have any of these settings changed in place, and its tiles, with `items` naming them by
their label:

- a tile's `target` and `colour`, and its own `part_filters` where it's a percentage;
- its own `filters`: those given replace its own, on top of the filters all its tiles share. None keeps them;
- a new `label`, with the label it has as `was`;
- `delete: true` takes a tile out, and its places on dashboards with it;
- `new: true` adds a tile, with its own filters, target and colour. Wherever the report's tiles are on a dashboard, it
  gets a place straight after the last of them, sized as that one is;
- `reorder`, on the report, lists tile labels in the order wanted.

Its `tags`, `notes` and `record_nav` change as any report's do. Undo puts all of it back, the tiles' places on
dashboards too. `read_report` gives every setting and each tile.

## Filters

A plan's filters must all be met. Each is a `filter_id`, an `operator` and a `value`; a list of values means any of
them. As in the editor's query builder, one can also be:

- a group of alternatives, `{"any_of": [filters]}`: contracts over £500 or hot ones. `{"all_of": [filters]}` inside it
  makes one alternative of several filters together. Groups can go three deep;
- one field against another of the same sort, with `value_field` in place of `value`: `{"filter_id": "end_date",
  "operator": "less", "value_field": "start_date"}`. `search` lists what can be compared in `field_comparisons`.

An amount held in pence is filtered in pence, as in the editor: `search` gives its filter a `unit` saying so,
and so does a saved report when it's read.

A version can't filter on a field that is one of the report's alternatives, because it couldn't take its place.

## Versions

A table, chart or other report with versions can have them changed in place too. `version_changes` names each by the
name it has, with a new `name`, its own `filters` in place of the ones it has (the filters all its versions share
stay), or `delete: true`. `reorder` lists the version names in the order wanted; any left out follow. A change can add
versions (`versions`) at the same time, and `reorder` may name those. A report keeps at least one version, and a
dashboard place showing a version taken out goes with it. Undo puts both back.

## Charts

A chart's `items` are its series: a bar chart's coloured bars, a line chart's lines, a pie's slices or a funnel's
stages, widest first. Each is a label and the filters it adds to the report's. Every chart takes:

| Setting | What it does |
|---|---|
| `value` | What each series adds up: `count` of the rows (the default), or the `sum`, `average`, `max` or `min` of `field` |
| `field` | The number field added up: one of the type's `number_fields`. An item can give a `field` of its own, to put two amounts on one chart |

| Chart | Its own settings |
|---|---|
| `bar` | `date_field` and `period` (a bar per `day`, `week`, `month`, `quarter` or `year`), or `category_field` for a bar per value of a field (one of the type's `bar_fields`: choices, what a row belongs to, yes/no). `end_date_field` counts each row in every period from `date_field` to it. `stacked`, `orientation` (`vertical` or `horizontal`), `x_label`, `y_label`, `show_totals`, `show_blank_dates`. `columns` are what clicking a bar for dates lists |
| `line` | `date_field` and `period` (`month` by default), `x_label`, `y_label`, `show_totals`, and `targets`: monthly targets drawn as lines, by their slugs from `list_targets`, on a line by the month |
| `pie` | `style`: `doughnut` (the default) or `pie` |
| `funnel` | Nothing more |

An existing chart can have any of these changed in place. Given a new `value` or `field` without `items`, its series
keep their labels, filters and colours and add up the new way. `read_report` gives every setting, and each series'
`field` when it adds one up.

A chart's series (a pie's slice, a funnel's stage) can give `split_by`, one of the type's `split_by_fields`, to
become one per value: a line or a slice per account manager, say. A split series can take each one's colour from a `colour_field` of what it is
split by (a bar's below zero from `negative_colour_field`), and `append_title` starts each one's name with the
series' label. `split_by: ""` takes a split off; a series given again without `split_by` keeps its own.

Each series (or slice, or stage) can give `colour` as `#RRGGBB`; a bar's can give `negative_colour` too, for its
bars below zero. One with none takes the next palette colour. A change that gives `items` gives the whole list, and
each series the chart already has is found by its label, or by the label it had, given as `was`, to rename it. It
keeps its colour and what only the editor sets, such as a split into one series per value, unless the plan gives a
new colour. `keep_filter: true` keeps its own filter, so the plan doesn't need to give it again.

## Dashboards

A plan's `dashboard` object sets the dashboard's own settings: on the new dashboard it makes (`dashboard_name`), or
on the one it gives (`dashboard_id`). Only the settings given change.

| Setting | What it does |
|---|---|
| `name` | Renames an existing dashboard. Its address stays the same |
| `theme` | `classic` or `modern` |
| `layout` | `rows`, where each report takes a share of a row, or `grid`, where each card can be given its own box. A new dashboard is a grid unless given `rows` |
| `font_size` | `extra_small`, `small`, `standard`, `large` or `extra_large`, or a percentage of the normal size from 25 to 300 |
| `width` | The share of a row each report takes unless it has a width of its own |

Each report's `card` sets how it shows on the dashboard. A new report can give one, and `arrange` gives one for a
report already there:

| Setting | What it does |
|---|---|
| `title` | A title on this dashboard instead of the report's name. Not for tiles, whose titles are their items' labels |
| `size` | `large` doubles its share of a row |
| `font_size` | Its own text size, as the dashboard's; `""` goes back to the dashboard's |
| `link_text`, `link_url` | A link at the foot of the card, to a page on the site (`/...`) or a web address (`https://...`); `""` for both takes it off |
| `fill`, `colour`, `text_colour` | Tiles only: how the tile's colour fills it on this dashboard (`theme`, `pale` or `solid`; the modern theme is pale unless told otherwise), and its colour and text colour there, as `#RRGGBB` (`""` takes one off). As the tile's Fill, Colour and Text colour on the dashboard |
| `show_versions`, `show_options` | Whether its versions and report options dropdowns show |
| `version` | The version it shows on this dashboard, by name (`""` for its first). Not for tiles, each of which is a version |
| `option_values` | The value each of its report options has here, `{option name: a record's id or name}`, as the card's Options; `null` for N/A. Only those given change. A record is found by its name as the option's dropdown shows it |
| `calendar_view` | A calendar's view here: `month`, `week`, `list_week`, `day` or `year` (`""` for its own) |
| `grid` | On a grid dashboard: its box as `x`, `y`, `w` and `h` in grid cells, 12 columns across. A tiles report's tiles share the box, side by side |

On a grid dashboard, a report with a box is drawn where its box is, and one without comes after all of those, so
`top` alone can't lift a report above the others. Putting reports at the top of a grid dashboard (`top` on a new
report, or in `arrange`) gives them boxes in a band along the top, side by side (tiles share it evenly, anything else takes its `width`), and moves the boxes already there
down just enough to make room. Undo puts them all back.

`find_existing` (`existing.find`) gives each dashboard's settings, and each card's settings where they differ from
the defaults. Undo puts a dashboard's settings back only while they're still as the run left them. A setting someone
has changed since is theirs, and stays.

A plan's `place` puts reports that already exist on its dashboard as they are, not copies: each by `report_id`, with
`after` (a report on the dashboard), `top`, `width` and `card`, as a new report takes them. A tile report gets a
place per tile. A new dashboard (`dashboard_name`) can be made to hold only placed reports. Undo takes each one off
again, unless someone has moved or changed it since.

## Tags, notes and the editor's switches

Any report can give `tags`, by name, the tags it's filed under in the list of reports. They replace the ones it has,
and `[]` takes them all off. Tags are made in the report builder, not by the assistant: `report_settings.tag_names()`
lists them (offer it to the model as `list_tags`), and a tag that isn't there is refused. `notes` are the notes its
editor shows. A report the assistant builds keeps the line saying which request built it, after them.

A kind's `flags` say which of the editor's switches it has:

| Setting | Kinds | What it does |
|---|---|---|
| `record_nav` | tables, tiles, bar charts | Previous and next buttons on a record opened from its rows |
| `allow_new_version` | tables | A New Version button on its page |
| `row_link` | tables | A link field whose record a click anywhere on a row opens, or `false` to turn it off |

A table's `collapsed_pivots` names which of its pivots start collapsed; the rest start open. A pivot it keeps keeps
the title its editor gave it. `read_report` gives all of these back, and Undo puts them back.

## Shared or only on a dashboard

A report's `shared` says whether it's in the list of reports (`true`) or only on its dashboards (`false`), as the
dashboard's report editor offers. A new report made for a dashboard (the plan gives `dashboard_name` or
`dashboard_id`) is only on it unless the plan gives `shared: true`. One that takes another's place is as that one
was. One made with no dashboard is always shared. On an existing report, `shared` changes it, and Undo puts it back.
A report that would be on no dashboard can't be unshared, since nothing would show it.

## Targets

A plan's `target_changes` makes targets, or changes them (`target`: its slug), as the targets editor does: its `name`,
`type` (`count`, `money` or `percentage`), `period` (`none`, `day`, `week`, `month`, `quarter` or `year`), `value`,
`colour`, and `colours` by how far towards it a value is (each `up_to`, a percentage, and its `colour`; they replace
the ones it has). A new target's slug comes from its name, and the run's result gives it, so a tile in the next plan
can be measured against it. Undo deletes a target the run made, unless a tile uses it by then, and puts back one it
changed, while each is still as the run left it.

## Report options

A report's `options` are dropdowns on it, and on its dashboard card, that narrow it to one record of something it
belongs to, such as a company. Each is a `name` and a `field` from the report type's `option_fields`, the same list
the report option editor offers. Tables, tiles and the charts take them. Kanbans, calendars, multi value and custom
reports don't.

On a new report they're made with it. On an existing report the list given replaces its options, and `[]` takes them
all off. Left out, they stay as they are. Undo puts them back. `read_report` gives a report's options.

An option given again, of the same name and field, is kept with its id. A card's `option_values` are stored by that
id, so they stay set.

## Kanbans and calendars

A kanban or calendar isn't changed in place. A change builds a new one with `replaces`, which takes the old one's
place on its dashboards. `read_report` gives everything a successor needs, so nothing set in the editor is lost:

| Setting | Where | What it does |
|---|---|---|
| `card_text` | the report, or one lane or set | Instead of `columns`: the text under each heading, written out, with each `{column}` put in as its value, as in `"Due {end_date}, for {company__name}"`. The model's text is escaped, and a brace that isn't round a column is refused, so it can't write template tags |
| `colour_field`, `heading_colour_field` | kanban | What each card's background, and its heading, are coloured by |
| `height` | calendar | How tall it is, in pixels |
| `display` | calendar set | What each entry shows: `both` (heading and lines), `lines` or `heading`. Lines kept hidden stay saved, as the editor keeps them |
| `duration_minutes`, `duration_field` | calendar set | Instead of `end_date_field`: each entry lasts a fixed time, or the seconds a number field holds |

Only card text with template tags written in the editor, and filters a plan can't give, still stop a replacement.

## Multi value reports

A multi value report (`kind: "multi"`) is a grid of `cells`, given row by row. Each cell is fixed `text`, or a
`value` worked out on a report type of its own: the cell's `report_type`, or the report's when it gives none. So
contracts and payments can sit side by side in one grid.

| `value` | What the cell shows |
|---|---|
| `count` | How many rows its `filters` match |
| `sum`, `average` | The sum, or the average per row, of `field`, one of the type's number fields |
| `percent` | `numerator` summed over `field` summed, as a percentage; `part_filters` narrow the numerator |
| `percent_of_count` | The share of those rows that `part_filters` also match |
| `average_over_time`, `average_over_working_days` | The sum of `field` per `average_per` (`day` to `year`), between `average_from` and `average_to` (date ranges by name) |

Instead of a value, a cell can give an `equation` between other cells by name, as in `"B2 / B3 * 100"`: cells,
numbers, `+ - * /` and brackets only. One that divides by a cell holding 0 draws blank.

A cell can also give:

- `prefix` (`auto`, `none` or the text) and `decimal_places`;
- `span`, `{columns, rows}`: the cells it covers from its own place, which are left empty (`{}`);
- `bold`, `italic`, `align` (`left`, `centre` or `right`), `font_size` in pixels, `colour` and `background`;
- `breakdown_columns`: the columns of the list of its rows that a click on it opens, with the same options as a tile's
  breakdown. A currency column gets a total line. `label` titles the list, and `record_nav: false` takes the next and
  previous buttons off a record opened from it;
- `held_query`: one of the report's `held_queries` (each a `name`, `filters` and `report_type`), whose filters it adds
  to its own.

`repeat_rows` makes a row of cells repeat: once per `period` of a date, or once per value of any other of the type's
`repeat_fields`. Each entry gives the `row` (from 1) and the `field`, and can give `report_type`, `filters`, `limit`,
`descending` and, for a date, `label_format` (strftime, e.g. `"%b %Y"`) and `show_blanks`. Each value in the row covers
only that period or value, and its text can show it as `{{ value }}`. A cell on another report type than its row gives
`repeat_field`, the field of its own to match. The report draws no equations or row spans in a grid with a repeating
row, so a plan can't give them together.

The report's `column_widths` gives each column's width, left to right: a percentage, or pixels (`"120px"`). A shorter
row is filled with empty cells. Text can't contain `<`, since the report draws a cell's text as it is.

The render check reads each cell. A cell the report builder couldn't work out is a problem, named by its place in the
grid (`B2`). A grid is rebuilt rather than changed in place, and `read_report` gives everything a rebuild needs.

## Custom reports

A custom report (`kind: "custom"`) is drawn by a view of the project's own, given as `view`. The assistant only knows
the views you list in `ADVANCED_REPORT_BUILDER_AI_CUSTOM_VIEWS` (or in your host's `custom_views()`), each with what
it shows and the report type it draws, if any:

```python
ADVANCED_REPORT_BUILDER_AI_CUSTOM_VIEWS = {
    'custom_with_query': {'description': 'Companies in a table of our own.', 'report_type': 'company'},
    'custom1': {'description': 'A placeholder tile.', 'report_type': None},
}
```

A view that draws a report type takes filters and versions on it, as any report does, and `sort`: the order of
its rows, as a list of `{"column", "descending"}`, the editor's Query Order. It goes on every version. One that
doesn't draw a report type takes none of these.
The views still have to be registered where the report page finds them (`custom_views` on your report view or your
`ViewTypes` class). The setting only tells the assistant they're there. The example app's `list_report_types` tool
lists them beside the report types.

## A run, in outline

```python
from django.db import transaction

from advanced_report_builder.ai import builder, plan, verify

with transaction.atomic():
    resolved = plan.resolve_plan(model_plan, user=request.user)  # PlanErrors: back to the model
    made = builder.build(resolved, request_id=run_id)
    problems = verify.check_reports(made['reports'], user=request.user, host=request.get_host())
    if problems:
        transaction.set_rollback(True)  # back to the model, nothing kept
```

Keep `made['snapshots']`, `made['layout_changes']` and the ids of `made['reports']` to undo the run later with
`builder.undo()`. It refuses (`existing.UndoConflict`) if someone has changed any of it since. `layout_changes`
covers the dashboard's own settings too, so there is nothing more to keep.

## Where each part lives

| Module | What it holds |
| --- | --- |
| `ai/plan.py` | `PLAN_SCHEMA`, `resolve_plan`, and the checks every report shares (name, filters, columns, versions, width), plus what a plan does to a dashboard |
| `ai/builder.py` | `build`, `undo`, `discard`, and placing, replacing and arranging on a dashboard |
| `ai/existing.py` | finding reports and dashboards, `read`, snapshots and undo |
| `ai/rules.py` | filters: turning a plan's filter into a stored query rule, and versions |
| `ai/common.py` | the plan's shared limits, schema parts and helpers |
| `ai/kinds/` | the kinds of report, each a `ReportKind`: `TableKind`, `TilesKind`, `BarKind`, `PieKind`, `KanbanKind` and `CalendarKind`, and the registry that plan, builder and existing ask |

## Kinds of your own

Every kind of report is a `ReportKind` (`advanced_report_builder.ai.kinds.base`). The base does what every kind
has: a name, filters, columns, a width, versions, a change in place, reading back, and refusing settings a kind
doesn't take. A kind gives only its own part. Two in-between bases hold what pairs of kinds share: `SeriesKind`,
whose items are a chart's series or slices, with `ChartKind` under it for what every chart adds up (bar, line,
pie, funnel), and `BoardKind`, whose items are lanes or sets of entries
with their own report type (kanban, calendar).

| A kind gives | What it is |
| --- | --- |
| `kind`, `instance_type`, `label`, `plural`, `description` | Its name in a plan, the report builder's `instance_type`, how to call one and several ("a line chart", "line charts"), and what it is, for the model |
| `schema`, `item_schema` | The report and item properties only it takes, as JSON schema. The plan schema is put together from every kind's; a property several kinds take is described by each. Given to a kind that doesn't take it, a property is refused |
| `columns_use`, `items_use` | What its columns and items are, for the model |
| `editable`, `has_versions`, `has_columns`, `can_replace`, `slot_per_query`, `default_width`, `fetches_rows` | What it can do: be changed in place, have versions, have columns, take another report's place on a dashboard, take a dashboard slot per saved query, its default width, and whether the render check fetches its rows |
| `resolve()`, `resolve_own_change()` | Checking its own settings on a new one, and on a change to one |
| `build()`, `edit()` | Making a new one, and changing its own settings in place |
| `read()`, `losses()` | Its own settings, read back in the plan's shape, and what a successor built from them would lose |

A kind can override more than this. `TilesKind` has its own `resolve_change()` and `change()`, because its saved
queries are its tiles, and `BoardKind` has its own `describe()`. `field()` and `choice()` check a catalogue field or
a named choice with the same wording for every kind.

The report builder has its own line kind (`advanced_report_builder.ai.kinds.line.LineKind`); this simpler one,
registered as `line`, takes its place, to show how little a kind needs:

```python
from advanced_report_builder.ai.kinds.base import COUNT, SeriesKind, _save_queries, _series
from advanced_report_builder.models import LineChartReport


class LineKind(SeriesKind):
    kind = 'line'
    instance_type = 'linechartreport'
    label, plural = 'a line chart', 'line charts'
    description = 'counts over time, a line per series'
    items_use = 'one per line.'
    colour_key = 'line_colour'
    has_columns = False
    schema = {'date_field': {'type': 'string', 'description': 'the date each line is counted by.'}}

    def resolve(self, report, resolved, catalogue, where, errors, catalogues=None):
        super().resolve(report, resolved, catalogue, where, errors, catalogues)
        resolved['date_field'] = self.field(
            report.get('date_field'), catalogue.date_fields, 'date_field', 'a date field', catalogue, where, errors
        )

    def build(self, spec, name, note, number=0):
        report = LineChartReport.objects.create(
            name=name,
            report_type=spec['catalogue'].report_type,
            notes=note,
            axis_scale=3,
            date_field=spec['date_field'],
            axis_value_type=COUNT,
            fields=_series(spec, self.colour_key),
        )
        _save_queries(report, spec)
        return report
```

Name it in `ADVANCED_REPORT_BUILDER_AI_KINDS`, or call `kinds.register(LineKind)`; then use `plan.plan_schema()`,
which is built afresh, rather than `PLAN_SCHEMA`, which is built when `plan` is imported. A kind with the name of
one already registered takes its place, so `class MyTable(TableKind)` registered as `table` changes the tables.

## Fitting it to your project: `ADVANCED_REPORT_BUILDER_AI_HOST`

Anything that depends on your project comes from a `ReportAssistantHost`. The defaults suit a project with no rules of
its own:

| Method or attribute | Default |
|---|---|
| `visible_reports(user)`, `visible_dashboards(user)` | Every report and dashboard. Override these to apply your permissions. |
| `queryset(model)` | The model's rows, narrowed by `ADVANCED_REPORT_BUILDER_RESTRICT_QUERYSET` when that is set. |
| `filter_query_class`, `financial_month()` | `FilterQueryMixin`, which reads `FINANCIAL_YEAR_START_MONTH`. |
| `default_link(links)` | The link column used when a plan gives none: the record's own (`link`), else the nearest thing it belongs to. |
| `carry_over(old_report, report)` | A report built to replace another takes its tags. Carry your own permissions over here too. |
| `snapshot`, `fingerprint`, `restore` | A copy of the report's own rows, queries and options, put back as they were. |
| `custom_views()` | The `ADVANCED_REPORT_BUILDER_AI_CUSTOM_VIEWS` setting: the custom views a plan may build on. |
| `report_url(report, query=None)`, `report_url_name` | Uses `REPORT_BUILDER_DETAIL_URL_NAME`. A version is drawn from the `pk-<slug>-query<report>-<query>` slug. |
| `refused_statuses` | `301, 302, 401, 403`: the page would not show the person the report, so the check stops. |
| `user_agent` | `Report assistant`. |

To change any of these, subclass the host and name your class in settings:

```python
# myproject/reports.py
from advanced_report_builder.ai.host import ReportAssistantHost


class MyReportAssistantHost(ReportAssistantHost):
    def visible_reports(self, user):
        return super().visible_reports(user).filter(owner=user)


# settings.py
ADVANCED_REPORT_BUILDER_AI_HOST = 'myproject.reports.MyReportAssistantHost'
```

The render check runs requests through your middleware in the same process and on the same database connection as
the run. That way it can see reports that haven't been committed yet. With django-tenants, a host name that belongs to
another tenant raises `verify.WrongTenant`. If sentry-sdk is installed, a report that raises while it is drawn is
counted as one of the problems and is not reported to Sentry.

## The example app's assistant

The example app has a working assistant built on these helpers: **Assistant** in its menu. It is one way to do the
part this package leaves to you, in `report_builder_examples/assistant.py`:

- **AI settings** (staff only) takes an Anthropic API key, the model and the effort. The key is kept in the example's
  database, never in a file, so it can't be committed; the page shows only its last four characters. With no key
  saved, the `ANTHROPIC_API_KEY` environment variable is used.
- Each message is answered on a thread of its own, which the page polls. The model is offered the lookups
  (`list_report_types`, `search_report_type`, `list_values`, `count_rows`, `list_targets`, `find_existing`,
  `read_report`) and `submit_plan`, whose input is `plan.plan_schema()`. A plan is checked, built and drawn in one
  transaction. If anything fails, the problems go back to the model as the tool's error and nothing is kept.
- Each plan built is shown with links to what it made and changed, and an **Undo** button (`builder.undo()`). The
  model hears of an undo with the next message.
- `run_turn(chat_id, text, host)` knows nothing of pages, so a dashboard pod can answer messages the same way.

The example needs the `anthropic` package (in `requirements.txt`): rebuild the image with
`docker compose up -d --build` after pulling.
