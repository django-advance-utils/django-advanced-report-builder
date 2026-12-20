from enum import Enum

from django.db import models
from django.db.models import Avg, Count, Max, Min, Sum
from django.db.models.functions import (
    TruncDay,
    TruncMonth,
    TruncQuarter,
    TruncWeek,
    TruncYear,
)

REVERSE_FOREIGN_KEY_DELIMITER_COMMA = 1
REVERSE_FOREIGN_KEY_DELIMITER_SEMICOLON = 2
REVERSE_FOREIGN_KEY_DELIMITER_PIPE = 3
REVERSE_FOREIGN_KEY_DELIMITER_DASH = 4
REVERSE_FOREIGN_KEY_DELIMITER_SPACE = 5

REVERSE_FOREIGN_KEY_DELIMITER_CHOICES = [
    (REVERSE_FOREIGN_KEY_DELIMITER_COMMA, ', '),
    (REVERSE_FOREIGN_KEY_DELIMITER_SEMICOLON, ';'),
    (REVERSE_FOREIGN_KEY_DELIMITER_PIPE, ' | '),
    (REVERSE_FOREIGN_KEY_DELIMITER_DASH, ' - '),
    (REVERSE_FOREIGN_KEY_DELIMITER_SPACE, 'Space'),
]

REVERSE_FOREIGN_KEY_DELIMITER_VALUES = {
    REVERSE_FOREIGN_KEY_DELIMITER_COMMA: ', ',
    REVERSE_FOREIGN_KEY_DELIMITER_SEMICOLON: ';',
    REVERSE_FOREIGN_KEY_DELIMITER_PIPE: ' | ',
    REVERSE_FOREIGN_KEY_DELIMITER_DASH: ' - ',
    REVERSE_FOREIGN_KEY_DELIMITER_SPACE: ' ',
}

ANNOTATION_VALUE_YEAR = 1
ANNOTATION_VALUE_QUARTER = 2
ANNOTATION_VALUE_MONTH = 3
ANNOTATION_VALUE_WEEK = 4
ANNOTATION_VALUE_DAY = 5
ANNOTATION_VALUE_FINANCIAL_QUARTER = 6  # not used yet

ANNOTATION_VALUE_CHOICES = [
    (ANNOTATION_VALUE_YEAR, 'Year'),
    (ANNOTATION_VALUE_QUARTER, 'Quarter'),
    # (ANNOTATION_VALUE_FINANCIAL_QUARTER, 'Financial Quarter'),
    (ANNOTATION_VALUE_MONTH, 'Month'),
    (ANNOTATION_VALUE_WEEK, 'Week'),
    (ANNOTATION_VALUE_DAY, 'Day'),
]

ANNOTATION_VALUE_FUNCTIONS = {
    ANNOTATION_VALUE_YEAR: TruncYear,
    ANNOTATION_VALUE_QUARTER: TruncQuarter,
    ANNOTATION_VALUE_MONTH: TruncMonth,
    ANNOTATION_VALUE_WEEK: TruncWeek,
    ANNOTATION_VALUE_DAY: TruncDay,
}

REVERSE_FOREIGN_KEY_ANNOTATION_BOOLEAN_XOR = 1
REVERSE_FOREIGN_KEY_ANNOTATION_BOOLEAN_AND = 2
REVERSE_FOREIGN_KEY_ANNOTATION_BOOLEAN_ARRAY = 3

REVERSE_FOREIGN_KEY_ANNOTATION_BOOLEAN_CHOICES = [
    (REVERSE_FOREIGN_KEY_ANNOTATION_BOOLEAN_XOR, 'XOR'),
    (REVERSE_FOREIGN_KEY_ANNOTATION_BOOLEAN_AND, 'And'),
    (REVERSE_FOREIGN_KEY_ANNOTATION_BOOLEAN_ARRAY, 'Array'),
]

REVERSE_FOREIGN_KEY_ANNOTATION_DATE_ARRAY = 1
REVERSE_FOREIGN_KEY_ANNOTATION_DATE_MIN = 2
REVERSE_FOREIGN_KEY_ANNOTATION_DATE_MAX = 3

REVERSE_FOREIGN_KEY_ANNOTATION_DATE_CHOICES = [
    (REVERSE_FOREIGN_KEY_ANNOTATION_DATE_ARRAY, 'Array'),
    (REVERSE_FOREIGN_KEY_ANNOTATION_DATE_MIN, 'Min'),
    (REVERSE_FOREIGN_KEY_ANNOTATION_DATE_MAX, 'Max'),
]

ANNOTATION_CHART_SCALE = {
    ANNOTATION_VALUE_YEAR: 'year',
    ANNOTATION_VALUE_QUARTER: 'quarter',
    ANNOTATION_VALUE_MONTH: 'month',
    ANNOTATION_VALUE_WEEK: 'week',
    ANNOTATION_VALUE_DAY: 'day',
}

GENERATE_SERIES_INTERVALS = {
    ANNOTATION_VALUE_YEAR: '1 year',
    ANNOTATION_VALUE_QUARTER: '3 month',
    ANNOTATION_VALUE_MONTH: '1 month',
    ANNOTATION_VALUE_WEEK: '1 week',
    ANNOTATION_VALUE_DAY: '1 day',
}

ANNOTATION_CHOICE_NA = 0
ANNOTATION_CHOICE_SUM = 1
ANNOTATION_CHOICE_MAXIMUM = 2
ANNOTATION_CHOICE_MINIMUM = 3
ANNOTATION_CHOICE_COUNT = 4
ANNOTATION_CHOICE_AVERAGE_SUM_FROM_COUNT = 5

ANNOTATIONS_CHOICES = [
    (ANNOTATION_CHOICE_SUM, 'Sum'),
    (ANNOTATION_CHOICE_MAXIMUM, 'Maximum'),
    (ANNOTATION_CHOICE_MINIMUM, 'Minimum'),
    (ANNOTATION_CHOICE_COUNT, 'Count'),
    (ANNOTATION_CHOICE_AVERAGE_SUM_FROM_COUNT, 'Average Sum from Count'),
]

ANNOTATION_FUNCTIONS = {
    ANNOTATION_CHOICE_SUM: Sum,
    ANNOTATION_CHOICE_MAXIMUM: Max,
    ANNOTATION_CHOICE_MINIMUM: Min,
    ANNOTATION_CHOICE_COUNT: Count,
    ANNOTATION_CHOICE_AVERAGE_SUM_FROM_COUNT: Avg,
}

AGGREGATE_CLASSES = (Sum, Avg, Max, Min, Count)

ALIGNMENT_CHOICE_LEFT = 0
ALIGNMENT_CHOICE_CENTRE = 1
ALIGNMENT_CHOICE_RIGHT = 2

ALIGNMENT_CHOICES = [
    (ALIGNMENT_CHOICE_LEFT, 'Left'),
    (ALIGNMENT_CHOICE_CENTRE, 'Centre'),
    (ALIGNMENT_CHOICE_RIGHT, 'Right'),
]

ALIGNMENT_CLASS = {
    ALIGNMENT_CHOICE_LEFT: '',
    ALIGNMENT_CHOICE_CENTRE: 'dt-center',
    ALIGNMENT_CHOICE_RIGHT: 'dt-right',
}

DATE_FORMAT_TYPE_DD_MM_YY_SLASH = 1
DATE_FORMAT_TYPE_DD_MM_YYYY_SLASH = 2
DATE_FORMAT_TYPE_MM_DD_YY_SLASH = 3
DATE_FORMAT_TYPE_MM_DD_YYYY_SLASH = 4
DATE_FORMAT_TYPE_DD_MM_YY_DASH = 5
DATE_FORMAT_TYPE_DD_MM_YYYY_DASH = 6
DATE_FORMAT_TYPE_MM_DD_YY_DASH = 7
DATE_FORMAT_TYPE_MM_DD_YYYY_DASH = 8
DATE_FORMAT_TYPE_WORDS_MM_DD_YYYY = 9
DATE_FORMAT_TYPE_WORDS_DD_MM_YYYY = 10
DATE_FORMAT_TYPE_SHORT_WORDS_MM_DD_YYYY = 11
DATE_FORMAT_TYPE_SHORT_WORDS_DD_MM_YYYY = 12
DATE_FORMAT_TYPE_YYYY = 13
DATE_FORMAT_TYPE_YY = 14
DATE_FORMAT_TYPE_MM_YY = 15
DATE_FORMAT_TYPE_MM_YYYY = 16
DATE_FORMAT_TYPE_WORDS_MM_YY = 17
DATE_FORMAT_TYPE_WORDS_MM_YYYY = 18
DATE_FORMAT_TYPE_SHORT_WORDS_MM_YY = 19
DATE_FORMAT_TYPE_SHORT_WORDS_MM_YYYY = 20
DATE_FORMAT_TYPE_MM = 21
DATE_FORMAT_TYPE_WORDS_MM = 22
DATE_FORMAT_TYPE_SHORT_WORDS_MM = 23
DATE_FORMAT_TYPE_WW = 24
DATE_FORMAT_TYPE_WW_YYYY_DASH = 25
DATE_FORMAT_TYPE_WW_YY_DASH = 26
DATE_FORMAT_TYPE_YYYY_MM = 27
# With the time of day, offered only for a date-time field.
DATE_FORMAT_TYPE_DD_MM_YY_HH_MM_SLASH = 28
DATE_FORMAT_TYPE_DD_MM_YYYY_HH_MM_SLASH = 29
DATE_FORMAT_TYPE_MM_DD_YYYY_HH_MM_SLASH = 30


DATE_FORMAT_TYPES_DJANGO_FORMAT = {
    DATE_FORMAT_TYPE_DD_MM_YY_SLASH: '%d/%m/%y',
    DATE_FORMAT_TYPE_DD_MM_YYYY_SLASH: '%d/%m/%Y',
    DATE_FORMAT_TYPE_MM_DD_YY_SLASH: '%m/%d/%y',
    DATE_FORMAT_TYPE_MM_DD_YYYY_SLASH: '%m/%d/%Y',
    DATE_FORMAT_TYPE_DD_MM_YY_DASH: '%d-%m-%y',
    DATE_FORMAT_TYPE_DD_MM_YYYY_DASH: '%d-%m-%Y',
    DATE_FORMAT_TYPE_MM_DD_YY_DASH: '%m-%d-%y',
    DATE_FORMAT_TYPE_MM_DD_YYYY_DASH: '%m-%d-%Y',
    DATE_FORMAT_TYPE_WORDS_MM_DD_YYYY: '%B %d %Y',
    DATE_FORMAT_TYPE_WORDS_DD_MM_YYYY: '%d %B %Y',
    DATE_FORMAT_TYPE_SHORT_WORDS_MM_DD_YYYY: '%b %d %Y',
    DATE_FORMAT_TYPE_SHORT_WORDS_DD_MM_YYYY: '%d %b %Y',
    DATE_FORMAT_TYPE_YYYY: '%Y',
    DATE_FORMAT_TYPE_YY: '%y',
    DATE_FORMAT_TYPE_MM_YY: '%m %y',
    DATE_FORMAT_TYPE_YYYY_MM: '%Y %m',
    DATE_FORMAT_TYPE_MM_YYYY: '%m %Y',
    DATE_FORMAT_TYPE_WORDS_MM_YY: '%B %y',
    DATE_FORMAT_TYPE_WORDS_MM_YYYY: '%B %Y',
    DATE_FORMAT_TYPE_SHORT_WORDS_MM_YY: '%b %y',
    DATE_FORMAT_TYPE_SHORT_WORDS_MM_YYYY: '%b %Y',
    DATE_FORMAT_TYPE_MM: '%m',
    DATE_FORMAT_TYPE_WORDS_MM: '%B',
    DATE_FORMAT_TYPE_SHORT_WORDS_MM: '%b',
    DATE_FORMAT_TYPE_WW: '%W',
    DATE_FORMAT_TYPE_WW_YYYY_DASH: '%W-%Y',
    DATE_FORMAT_TYPE_WW_YY_DASH: '%W-%y',
    DATE_FORMAT_TYPE_DD_MM_YY_HH_MM_SLASH: '%d/%m/%y %H:%M',
    DATE_FORMAT_TYPE_DD_MM_YYYY_HH_MM_SLASH: '%d/%m/%Y %H:%M',
    DATE_FORMAT_TYPE_MM_DD_YYYY_HH_MM_SLASH: '%m/%d/%Y %H:%M',
}

DATE_FORMAT_TYPES = [
    (DATE_FORMAT_TYPE_DD_MM_YY_SLASH, 'dd/mm/yy'),
    (DATE_FORMAT_TYPE_DD_MM_YYYY_SLASH, 'dd/mm/yyyy'),
    (DATE_FORMAT_TYPE_MM_DD_YY_SLASH, 'mm/dd/yy'),
    (DATE_FORMAT_TYPE_MM_DD_YYYY_SLASH, 'mm/dd/yyyy'),
    (DATE_FORMAT_TYPE_DD_MM_YY_DASH, 'dd-mm-yy'),
    (DATE_FORMAT_TYPE_DD_MM_YYYY_DASH, 'dd-mm-yyyy'),
    (DATE_FORMAT_TYPE_MM_DD_YY_DASH, 'mm-dd-yy'),
    (DATE_FORMAT_TYPE_MM_DD_YYYY_DASH, 'mm-dd-yyyy'),
    (DATE_FORMAT_TYPE_WORDS_MM_DD_YYYY, 'MM d yyyy'),
    (DATE_FORMAT_TYPE_WORDS_DD_MM_YYYY, 'd MM yyyy'),
    (DATE_FORMAT_TYPE_SHORT_WORDS_MM_DD_YYYY, 'M d yyyy'),
    (DATE_FORMAT_TYPE_SHORT_WORDS_DD_MM_YYYY, 'd M yyyy'),
    (DATE_FORMAT_TYPE_YYYY, 'yyyy'),
    (DATE_FORMAT_TYPE_YY, 'yy'),
    (DATE_FORMAT_TYPE_MM_YY, 'mm yy'),
    (DATE_FORMAT_TYPE_MM_YYYY, 'mm yyyy'),
    (DATE_FORMAT_TYPE_YYYY_MM, 'yyyy mm'),
    (DATE_FORMAT_TYPE_WORDS_MM_YY, 'MM yy'),
    (DATE_FORMAT_TYPE_WORDS_MM_YYYY, 'MM yyyy'),
    (DATE_FORMAT_TYPE_SHORT_WORDS_MM_YY, 'b yy'),
    (DATE_FORMAT_TYPE_SHORT_WORDS_MM_YYYY, 'b yyyy'),
    (DATE_FORMAT_TYPE_MM, 'mm'),
    (DATE_FORMAT_TYPE_WORDS_MM, 'MM'),
    (DATE_FORMAT_TYPE_SHORT_WORDS_MM, 'd'),
    (DATE_FORMAT_TYPE_WW, 'WW'),
    (DATE_FORMAT_TYPE_WW_YYYY_DASH, 'WW-YYYY'),
    (DATE_FORMAT_TYPE_WW_YY_DASH, 'WW-YY'),
]

# The formats that show the time of day: offered beside DATE_FORMAT_TYPES for a date-time field, where a date-only
# field would always read 00:00.
DATE_TIME_FORMAT_TYPES = [
    (DATE_FORMAT_TYPE_DD_MM_YY_HH_MM_SLASH, 'dd/mm/yy hh:mm'),
    (DATE_FORMAT_TYPE_DD_MM_YYYY_HH_MM_SLASH, 'dd/mm/yyyy hh:mm'),
    (DATE_FORMAT_TYPE_MM_DD_YYYY_HH_MM_SLASH, 'mm/dd/yyyy hh:mm'),
]


class DisplayOption(models.IntegerChoices):
    NONE = 0, 'None / Default'
    ONE_PER_ROW = 1, '1 Report per Row'
    TWO_PER_ROW = 2, '2 Reports per Row'
    THREE_PER_ROW = 3, '3 Reports per Row'
    FOUR_PER_ROW = 4, '4 Reports per Row'
    SIX_PER_ROW = 6, '6 Reports per Row'

    @classmethod
    def css_class(cls, value, double=False):
        if double:
            return DISPLAY_OPTION_DOUBLE_CLASSES.get(value, '')
        return DISPLAY_OPTION_BASE_CLASSES.get(value, '')


DISPLAY_OPTION_BASE_CLASSES = {
    DisplayOption.ONE_PER_ROW.value: 'col-12',
    DisplayOption.TWO_PER_ROW.value: 'col-12 col-md-12 col-lg-6',
    DisplayOption.THREE_PER_ROW.value: 'col-12 col-md-12 col-lg-4',
    DisplayOption.FOUR_PER_ROW.value: 'col-12 col-md-12 col-lg-3',
    DisplayOption.SIX_PER_ROW.value: 'col-12 col-md-12 col-lg-2',
}

DISPLAY_OPTION_DOUBLE_CLASSES = {
    DisplayOption.TWO_PER_ROW.value: 'col-12 col-md-12 col-lg-12',
    DisplayOption.THREE_PER_ROW.value: 'col-12 col-md-12 col-lg-8',
    DisplayOption.FOUR_PER_ROW.value: 'col-12 col-md-12 col-lg-6',
    DisplayOption.SIX_PER_ROW.value: 'col-12 col-md-12 col-lg-4',
}


class DashboardLayout(models.IntegerChoices):
    """How a dashboard's reports are laid out. Rows is how dashboards have always been: each report a share of a row.
    Grid: a 12-column grid, each report a box that can be moved and resized in edit mode."""

    ROWS = 1, 'Rows'
    GRID = 2, 'Grid'


# The grid: its columns, and the size of a report's box until it's moved or resized (by what it shows).
GRID_COLUMNS = 12
GRID_DEFAULT_HEIGHTS = {'singlevaluereport': 2, 'multivaluereport': 4}
GRID_DEFAULT_HEIGHT = 5
# Those that grow to fit what they show until they're sized by hand (a chart fills its box; a table scrolls in it).
GRID_FIT_TYPES = {'singlevaluereport'}


class DisplaySizeOption(models.IntegerChoices):
    STANDARD = 1, 'Standard'
    LARGE = 2, 'Large'


class DashboardTheme(models.IntegerChoices):
    """How a dashboard and the reports on it look. Classic is the look dashboards have always had."""

    CLASSIC = 1, 'Classic'
    MODERN = 2, 'Modern'

    @classmethod
    def css_class(cls, value):
        return DASHBOARD_THEME_CLASSES.get(value, '')


# Put on the element around a dashboard's reports: dashboard/css/dashboard.css styles everything inside it.
DASHBOARD_THEME_CLASSES = {
    DashboardTheme.CLASSIC.value: 'arb-theme-classic',
    DashboardTheme.MODERN.value: 'arb-theme-modern',
}


class FontSize(models.IntegerChoices):
    """How big the text of the reports on a dashboard is. Custom takes a percentage of its own."""

    EXTRA_SMALL = 1, 'Extra small'
    SMALL = 2, 'Small'
    STANDARD = 3, 'Standard'
    LARGE = 4, 'Large'
    EXTRA_LARGE = 5, 'Extra large'
    CUSTOM = 6, 'Custom'

    @classmethod
    def percentage(cls, value, custom=None):
        """The size as a percentage of the normal size: the choice's own, or for Custom the percentage given."""
        if value == cls.CUSTOM:
            return custom or 100
        return FONT_SIZE_PERCENTAGES.get(value, 100)


FONT_SIZE_PERCENTAGES = {
    FontSize.EXTRA_SMALL.value: 60,
    FontSize.SMALL.value: 80,
    FontSize.STANDARD.value: 100,
    FontSize.LARGE.value: 125,
    FontSize.EXTRA_LARGE.value: 150,
}

# The range a Custom font size can be, as a percentage.
FONT_SIZE_MIN = 25
FONT_SIZE_MAX = 300


class TileFill(models.IntegerChoices):
    """How a single value's colour fills its tile on a dashboard."""

    THEME = 0, 'Theme default'  # Modern: Pale. Classic: Solid.
    PALE = 1, 'Pale'  # a pale wash of the colour behind the number, the number in the colour
    SOLID = 2, 'Solid'  # the colour behind the number, the number in white


# The icons a single value can have, by a name of our own: (name, label, Font Awesome classes). Reports save the name,
# never the classes, so moving to another Font Awesome version means changing the classes here (or in the
# REPORT_BUILDER_ICONS setting, a dict of name: classes), not every report. Font Awesome 5 free (solid) names.
SINGLE_VALUE_ICONS = [
    # money
    ('money_pound', 'Pound', 'fas fa-pound-sign'),
    ('money_dollar', 'Dollar', 'fas fa-dollar-sign'),
    ('money_euro', 'Euro', 'fas fa-euro-sign'),
    ('coins', 'Coins', 'fas fa-coins'),
    ('banknotes', 'Banknotes', 'fas fa-money-bill-wave'),
    ('wallet', 'Wallet', 'fas fa-wallet'),
    ('card', 'Card', 'fas fa-credit-card'),
    ('piggy_bank', 'Piggy bank', 'fas fa-piggy-bank'),
    ('receipt', 'Receipt', 'fas fa-receipt'),
    ('invoice', 'Invoice', 'fas fa-file-invoice'),
    ('invoice_money', 'Invoice (money)', 'fas fa-file-invoice-dollar'),
    # work
    ('quote', 'Quote / document', 'fas fa-file-alt'),
    ('contract', 'Contract', 'fas fa-file-contract'),
    ('signature', 'Signed', 'fas fa-file-signature'),
    ('handshake', 'Handshake', 'fas fa-handshake'),
    ('briefcase', 'Briefcase', 'fas fa-briefcase'),
    ('clipboard', 'Clipboard', 'fas fa-clipboard-list'),
    ('tasks', 'Tasks', 'fas fa-tasks'),
    ('calendar', 'Calendar', 'fas fa-calendar-check'),
    ('clock', 'Clock', 'fas fa-clock'),
    ('hourglass', 'Hourglass', 'fas fa-hourglass-half'),
    # people
    ('person', 'Person', 'fas fa-user'),
    ('people', 'People', 'fas fa-users'),
    ('customer', 'Customer', 'fas fa-user-tie'),
    ('contacts', 'Contacts', 'fas fa-address-book'),
    ('phone', 'Phone', 'fas fa-phone'),
    ('email', 'Email', 'fas fa-envelope'),
    # making and moving things
    ('box', 'Box', 'fas fa-box'),
    ('boxes', 'Boxes', 'fas fa-boxes'),
    ('truck', 'Truck', 'fas fa-truck'),
    ('delivery', 'Delivery', 'fas fa-shipping-fast'),
    ('warehouse', 'Warehouse', 'fas fa-warehouse'),
    ('factory', 'Factory', 'fas fa-industry'),
    ('tools', 'Tools', 'fas fa-tools'),
    ('hammer', 'Hammer', 'fas fa-hammer'),
    ('ruler', 'Ruler', 'fas fa-ruler-combined'),
    ('door', 'Door', 'fas fa-door-open'),
    ('house', 'House', 'fas fa-home'),
    ('building', 'Building', 'fas fa-building'),
    ('shop', 'Shop', 'fas fa-store'),
    # how things stand
    ('done', 'Done', 'fas fa-check-circle'),
    ('warning', 'Warning', 'fas fa-exclamation-triangle'),
    ('hot', 'Hot / fire', 'fas fa-fire'),
    ('star', 'Star', 'fas fa-star'),
    ('flag', 'Flag', 'fas fa-flag'),
    ('target', 'Target', 'fas fa-bullseye'),
    ('trophy', 'Trophy', 'fas fa-trophy'),
    ('bell', 'Bell', 'fas fa-bell'),
    # numbers
    ('number', 'Number', 'fas fa-hashtag'),
    ('percent', 'Percent', 'fas fa-percent'),
    ('calculator', 'Calculator', 'fas fa-calculator'),
    ('trend', 'Line chart', 'fas fa-chart-line'),
    ('bar_chart', 'Bar chart', 'fas fa-chart-bar'),
    ('pie_chart', 'Pie chart', 'fas fa-chart-pie'),
    ('up', 'Up', 'fas fa-arrow-up'),
    ('down', 'Down', 'fas fa-arrow-down'),
]

# The largest image a single value can have, in bytes. It's kept in the database, as a data URL.
SINGLE_VALUE_IMAGE_MAX_BYTES = 256 * 1024
SINGLE_VALUE_IMAGE_TYPES = {'image/png', 'image/jpeg', 'image/gif', 'image/webp'}


DEFAULT_DATE_FORMAT = {
    ANNOTATION_VALUE_YEAR: DATE_FORMAT_TYPE_YYYY,
    ANNOTATION_VALUE_QUARTER: DATE_FORMAT_TYPE_WORDS_MM_YY,
    ANNOTATION_VALUE_MONTH: DATE_FORMAT_TYPE_WORDS_MM_YY,
    ANNOTATION_VALUE_WEEK: DATE_FORMAT_TYPE_WW_YY_DASH,
    ANNOTATION_VALUE_DAY: DATE_FORMAT_TYPE_DD_MM_YY_SLASH,
}


class PeriodType(models.IntegerChoices):
    NO_PERIOD = 0, 'No Period'
    DAILY = 1, 'Daily'
    WEEKLY = 2, 'Weekly'
    MONTHLY = 3, 'Monthly'
    QUARTER = 4, 'Quarterly'
    YEARLY = 5, 'Yearly'


CALENDAR_VIEW_TYPE_MONTH = 1
CALENDAR_VIEW_TYPE_GRID_WEEK = 2
CALENDAR_VIEW_TYPE_LIST_WEEK = 3
CALENDAR_VIEW_TYPE_DAY = 4
CALENDAR_VIEW_TYPE_YEAR = 5

CALENDAR_VIEW_TYPE_CHOICES = (
    (CALENDAR_VIEW_TYPE_MONTH, 'Month'),
    (CALENDAR_VIEW_TYPE_GRID_WEEK, 'Grid Week'),
    (CALENDAR_VIEW_TYPE_LIST_WEEK, 'List Week'),
    (CALENDAR_VIEW_TYPE_DAY, 'Day'),
    (CALENDAR_VIEW_TYPE_YEAR, 'Year'),
)


DATE_FORMAT_TYPES_MOMENT_FORMAT = {
    DATE_FORMAT_TYPE_DD_MM_YY_SLASH: 'DD/MM/YY',
    DATE_FORMAT_TYPE_DD_MM_YYYY_SLASH: 'DD/MM/YYYY',
    DATE_FORMAT_TYPE_MM_DD_YY_SLASH: 'MM/DD/YY',
    DATE_FORMAT_TYPE_MM_DD_YYYY_SLASH: 'MM/DD/YYYY',
    DATE_FORMAT_TYPE_DD_MM_YY_DASH: 'DD-MM-YY',
    DATE_FORMAT_TYPE_DD_MM_YYYY_DASH: 'DD-MM-YYYY',
    DATE_FORMAT_TYPE_MM_DD_YY_DASH: 'MM-DD-YY',
    DATE_FORMAT_TYPE_MM_DD_YYYY_DASH: 'MM-DD-YYYY',
    DATE_FORMAT_TYPE_WORDS_MM_DD_YYYY: 'MMMM DD YYYY',
    DATE_FORMAT_TYPE_WORDS_DD_MM_YYYY: 'DD MMMM YYYY',
    DATE_FORMAT_TYPE_SHORT_WORDS_MM_DD_YYYY: 'MMM DD YYYY',
    DATE_FORMAT_TYPE_SHORT_WORDS_DD_MM_YYYY: 'DD MMM YYYY',
    DATE_FORMAT_TYPE_YYYY: 'YYYY',
    DATE_FORMAT_TYPE_YY: 'YY',
    DATE_FORMAT_TYPE_MM_YY: 'MM YY',
    DATE_FORMAT_TYPE_YYYY_MM: 'YYYY MM',
    DATE_FORMAT_TYPE_MM_YYYY: 'MM YYYY',
    DATE_FORMAT_TYPE_WORDS_MM_YY: 'MMMM YY',
    DATE_FORMAT_TYPE_WORDS_MM_YYYY: 'MMMM YYYY',
    DATE_FORMAT_TYPE_SHORT_WORDS_MM_YY: 'MMM YY',
    DATE_FORMAT_TYPE_SHORT_WORDS_MM_YYYY: 'MMM YYYY',
    DATE_FORMAT_TYPE_MM: 'MM',
    DATE_FORMAT_TYPE_WORDS_MM: 'MMMM',
    DATE_FORMAT_TYPE_SHORT_WORDS_MM: 'MMM',
    DATE_FORMAT_TYPE_WW: 'WW',
    DATE_FORMAT_TYPE_WW_YYYY_DASH: 'WW-YYYY',
    DATE_FORMAT_TYPE_WW_YY_DASH: 'WW-YY',
    DATE_FORMAT_TYPE_DD_MM_YY_HH_MM_SLASH: 'DD/MM/YY HH:mm',
    DATE_FORMAT_TYPE_DD_MM_YYYY_HH_MM_SLASH: 'DD/MM/YYYY HH:mm',
    DATE_FORMAT_TYPE_MM_DD_YYYY_HH_MM_SLASH: 'MM/DD/YYYY HH:mm',
}

PREFIX_TYPE_AUTOMATIC = 0
PREFIX_TYPE_NONE = 1
PREFIX_TYPE_CUSTOM = 2

PREFIX_TYPE_CHOICES = [
    (PREFIX_TYPE_AUTOMATIC, 'Automatic'),
    (PREFIX_TYPE_NONE, 'None'),
    (PREFIX_TYPE_CUSTOM, 'Custom'),
]


class FieldType(Enum):
    NULL_FIELD = 1
    ABSTRACT_USER = 2
    FILTER_FOREIGN_KEY = 3
    STRING = 4
    NUMBER = 5
    BOOLEAN = 6
    DATE = 7
    MANY_TO_MANY = 8


# The kinds of report that can be made, in the order the Add Report menus list them: (label, modal url name, icon).
NEW_REPORT_TYPES = [
    ('Table', 'advanced_report_builder:table_modal', 'fas fa-table'),
    ('Single Value', 'advanced_report_builder:single_value_modal', 'fas fa-box-open'),
    ('Bar Chart', 'advanced_report_builder:bar_chart_modal', 'fas fa-chart-bar'),
    ('Line Chart', 'advanced_report_builder:line_chart_modal', 'fas fa-chart-line'),
    ('Pie Chart', 'advanced_report_builder:pie_chart_modal', 'fas fa-chart-pie'),
    ('Funnel Chart', 'advanced_report_builder:funnel_chart_modal', 'fas fa-filter'),
    ('Kanban', 'advanced_report_builder:kanban_modal', 'fas fa-chart-bar fa-flip-vertical'),
    ('Calendar', 'advanced_report_builder:calendar_modal', 'fas fa-calendar fa-flip-vertical'),
    ('Multiple Values', 'advanced_report_builder:multi_value_modal', 'fas fa-grip-horizontal'),
]

# Each kind of report's own editor (a custom report has none), by Report.instance_type.
REPORT_EDIT_MODALS = {
    'tablereport': 'advanced_report_builder:table_modal',
    'singlevaluereport': 'advanced_report_builder:single_value_modal',
    'barchartreport': 'advanced_report_builder:bar_chart_modal',
    'linechartreport': 'advanced_report_builder:line_chart_modal',
    'piechartreport': 'advanced_report_builder:pie_chart_modal',
    'funnelchartreport': 'advanced_report_builder:funnel_chart_modal',
    'kanbanreport': 'advanced_report_builder:kanban_modal',
    'calendarreport': 'advanced_report_builder:calendar_modal',
    'multivaluereport': 'advanced_report_builder:multi_value_modal',
}
