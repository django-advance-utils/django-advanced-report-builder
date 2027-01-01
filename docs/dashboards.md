# Dashboards

Dashboards combine multiple reports into a single page with a configurable layout.

## Dashboard model

A dashboard is a container that holds one or more `DashboardReport` entries, each linking to a report with layout options.

## Creating a dashboard

Dashboards are created and edited through the modal-based UI. You can:

- Set a **name** and **slug** for the dashboard
- Choose a **display option** to control the number of reports per row
- Add reports from the existing report library
- Reorder reports using the **order** field

## Layout options

The `display_option` field controls how reports are arranged:

| Option | Description |
|---|---|
| None / Default | Inherits from individual report settings |
| 1 per row | Full-width reports |
| 2 per row | Two reports side by side |
| 3 per row | Three reports per row |
| 4 per row | Four reports per row |
| 6 per row | Six reports per row |

Each dashboard report can also override the dashboard-level display option with its own `display_option` setting.

## Grid layout

A dashboard's **Layout** is **Rows** (the default, as dashboards have always been) or **Grid**.

- **Grid:** the reports sit on a 12-column grid. In edit mode, drag a report to move it and drag its bottom-right
  corner to resize it. The others move up to fill gaps. Each move or resize is saved straight away, on that report's
  place on the dashboard (`DashboardReport.grid_x`, `grid_y`, `grid_w`, `grid_h`).
- **Fixed in view mode:** outside edit mode the grid can't be changed.
- **First switch to Grid:** a report that hasn't been moved yet is placed as it is in Rows. That is its share of a
  row, Large is double, and top reports sit in a row along the top. Single values there share the row evenly;
  anything else there keeps its own width, if it has one.
- **Charts** fill their box and redraw when it's resized. Anything taller than its box scrolls inside it.
- **Single values** that haven't been resized grow to fit what they show, such as a Progress or Segments bar and its
  caption, a description or a bigger font, so they never need a scroll. Once resized, a box keeps the size it was
  given.
- **Narrow screens:** below 768px the grid is one column, and nothing is saved there.
- **Back to Rows:** the grid positions are kept, so switching back to Grid restores them.
- **Reset layout:** in the dashboard's settings (`advanced_report_builder:dashboard_modal`), once a report has been
  moved or resized. After asking, it clears every report's grid position, so each goes back to where Rows would put
  it.

It uses [gridstack.js](https://gridstackjs.com/) (MIT), which is included in the `dashboard` lib include. A dashboard
template shows a Grid dashboard with the library's template:

```django
{% if dashboard_grid %}
    {% include 'advanced_report_builder/dashboard/grid.html' %}
{% else %}
    ... the rows, as before ...
{% endif %}
```

## Themes

A dashboard's **Theme** is Classic (the look dashboards have always had, and the default) or Modern: white rounded
cards on a soft grey page, bold titles, and single values as a large number in the tile's colour. The
`REPORT_BUILDER_THEME` setting can fix one theme for every dashboard and report page (see [Settings](settings.md)).

The dashboard's template puts the theme's class on an element around its reports, and loads the `dashboard` include,
which brings the themes' CSS:

```django
{% load ajax_helpers %}
{% block head %}{% lib_include 'dashboard' module='advanced_report_builder.includes' %}{% endblock %}

<div class="arb-dashboard {{ dashboard_theme_class }}">
    ... the dashboard's reports ...
</div>
```

A report's own page does the same with `report_theme_class`, which is empty unless `REPORT_BUILDER_THEME` is set.

**Font size** scales the text of the dashboard's reports: Extra small, Small, Standard, Large, Extra large, or Custom
with a percentage. Each report on the dashboard can have its own.

### Single values

A single value can also have, in its own settings:

| Option | Description |
|---|---|
| Style | Standard, Gauge, **Icon with badge** (the value as a badge on the icon, a description and the first record by a field), **Progress** (a bar of how many out of how many, with a caption) or **Segments** (a bar split by a field, with a caption of the parts) |
| Icon | None, Automatic (by what the value is), one from the list, any Font Awesome classes, or an uploaded image, kept in the database |
| Colour per version | Each query version can have its own tile colour |

and on a dashboard, a **Colour** over its version's and its own, and a **Fill**: Pale (a wash of the colour behind the
number) or Solid (the colour itself), or the theme's: Modern is pale, Classic solid.

## Adding reports from a dashboard

In edit mode, **Add Report** (`advanced_report_builder:add_dashboard_report`, with the dashboard's id) puts an
existing report on the dashboard. Its **Other…** button swaps to a list of the kinds of report there are
(`NEW_REPORT_TYPES`), to make a new one for the dashboard.

A report made this way goes onto the dashboard, and saving it stays on the dashboard. Its modal (and the report's
own editor, from **Edit the report** in a report's dashboard Edit) offers **Shared**: whether it is also in the list of reports (`Report.shared`). It is off
for a new report, so a report made for a dashboard is only on that dashboard until it is shared. A report on more than
one dashboard isn't offered it (it stays as it is), though it can be on the same dashboard more than once (with
different versions, say). **Other…** offers shared reports and this dashboard's own unshared ones. A report made
anywhere else is shared and isn't offered the option; reports made before it existed are shared. Your list of reports
shows the shared ones with `table.filter = {'shared': True}`.

### Duplicate

A report's dashboard **Edit** also offers **Duplicate**, among the buttons at the foot of its settings, for example to
try another version of a report next to it.
After asking, it does this:
- copies the report (as the Reports list's Duplicate does, named "Copy …"), with its own copy of each of its options;
- puts the copy right after the original, with the same settings on this dashboard: size, version shown, font, link,
  the options picked on its options bar, and so on;
- reloads the page.

The copy isn't shared: it's this dashboard's own, as a report made from the dashboard is. On a Grid it gets a box as
an unmoved report does. It's offered to whoever may open `advanced_report_builder:duplicate_report_modal`, so not to
someone refused `edit_reports`.

Anything your app keeps of its own about a report, such as who may see it, isn't copied. Connect to
`advanced_report_builder.signals.report_duplicated` (`report`, `new_report`), sent for every copy, to copy it.

## Who may edit reports

Every editor asks your `DJANGO_ADVANCED_PERMISSION_CHECK` (a django_modals setting: a function
`(request, kind, name, obj=None)` returning whether it's allowed) about itself, with `kind` `'modal'` and its url name
as `name`, such as `'advanced_report_builder:bar_chart_modal'`. Refuse one, and it isn't offered:
- not in the report's toolbar;
- not as **Edit the report** in a report's dashboard Edit;
- not in **Other…**'s list;
- not as a part's button (**Add Lane**, **Add Data Set**, **Add Cell Style**...) on a new report.

Opening it anyway says the user has no permission.

Every editor that makes or changes a report also asks about one name for them all,
`'advanced_report_builder:edit_reports'` (`advanced_report_builder.permissions.EDIT_REPORTS_PERMISSION`). It covers:
- a report's own editor;
- a version;
- a field, lane, data set, description, cell or cell style;
- duplicating a report;
- **Other…**.

Refuse it for someone who may look at reports and lay out dashboards, but not edit reports:

```python
# settings.py
DJANGO_ADVANCED_PERMISSION_CHECK = 'myapp.permissions.check'


# myapp/permissions.py
def check(request, kind, name, obj=None):
    if name == 'advanced_report_builder:edit_reports':
        return request.user.has_perm('myapp.edit_reports')
    return True
```

A modal of your own built on `QueryBuilderModalBase` asks it too. If it doesn't edit reports, set
`edits_reports = False` on it.

The quick edits on a dashboard don't ask it, so they stay open:
- the dashboard's own settings;
- a report's settings on it (its name there, size, versions shown...);
- **Add Report** with a report already made;
- taking a report off the dashboard;
- moving and resizing on a Grid.

Taking an unshared report off its last dashboard deletes it completely only for someone who may edit it. For anyone
else, it's only taken off.

## Dashboard report options

Each report within a dashboard supports:

| Option | Description |
|---|---|
| `name_override` | Override the report's name for this dashboard |
| `order` | Position within the dashboard |
| `display_option` | Layout override for this report |
| `size` | Standard or Large |
| `show_versions` | Show version selector for the report |
| `report_query` | Use a specific query version |
| `show_options` | Show options selector |
| `options` | Pre-selected option |
| `grid_x`, `grid_y`, `grid_w`, `grid_h` | Its box on a Grid dashboard (blank until it's moved or resized) |
| `link_text`, `link_url` | A link at the foot of the report's card, such as "Open the lead board" to the page its numbers come from. Shown only when both are set. The address is a page on this site (starting with `/`) or a web address (starting with `https://` or `http://`) |

## Settings

Configure the URL names for your report and dashboard views in Django settings:

```python
REPORT_BUILDER_DETAIL_URL_NAME = 'myapp:view_report'
REPORT_BUILDER_DASHBOARD_URL_NAME = 'myapp:view_dashboard'
```
