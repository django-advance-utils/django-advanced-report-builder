from django.apps import apps
from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.forms import CharField, ChoiceField
from django.utils.dates import MONTHS
from django.utils.safestring import mark_safe
from django_datatables.columns import DatatableColumn, ManyToManyColumn
from django_datatables.model_def import DatatableModel
from django_modals.model_fields.colour import ColourField
from django_modals.widgets.colour_picker import ColourPickerWidget
from django_modals.widgets.select2 import Select2
from time_stamped_model.models import TimeStampedModel

from advanced_report_builder.globals import (
    ANNOTATION_CHART_SCALE,
    ANNOTATION_CHOICE_COUNT,
    ANNOTATION_VALUE_CHOICES,
    ANNOTATION_VALUE_WEEK,
    ANNOTATIONS_CHOICES,
    CALENDAR_VIEW_TYPE_CHOICES,
    CALENDAR_VIEW_TYPE_DAY,
    CALENDAR_VIEW_TYPE_GRID_WEEK,
    CALENDAR_VIEW_TYPE_LIST_WEEK,
    CALENDAR_VIEW_TYPE_MONTH,
    CALENDAR_VIEW_TYPE_YEAR,
    FONT_SIZE_MAX,
    FONT_SIZE_MIN,
    GRID_COLUMNS,
    GRID_FIT_TYPES,
    PREFIX_TYPE_AUTOMATIC,
    PREFIX_TYPE_CHOICES,
    DashboardLayout,
    DashboardTheme,
    DisplayOption,
    DisplaySizeOption,
    FontSize,
    PeriodType,
    TileFill,
)
from advanced_report_builder.signals import model_report_save


class Target(TimeStampedModel):
    class TargetType(models.IntegerChoices):
        COUNT = 1, 'Count'
        MONEY = 2, 'Money'
        PERCENTAGE = 3, 'Percentage'

    slug = models.SlugField(unique=True)
    name = models.CharField(max_length=64)
    target_type = models.PositiveSmallIntegerField(choices=TargetType.choices)
    period_type = models.PositiveSmallIntegerField(choices=PeriodType.choices, default=PeriodType.MONTHLY)
    default_colour = ColourField(null=True, blank=True, help_text='The colour when it gets displayed on a report')
    default_value = models.IntegerField(blank=True, null=True)
    default_percentage = models.FloatField(blank=True, null=True)
    overridden = models.BooleanField(default=False)
    override_data = models.JSONField(null=True, blank=True)

    def get_value(self):
        if self.target_type == self.TargetType.PERCENTAGE:
            return self.default_percentage
        return self.default_value

    def __str__(self):
        return self.name

    def get_override_data(self):
        override_data = self.override_data if self.override_data else {}

        ordered_value_dict = {}

        for year, data in override_data.items():
            if not ordered_value_dict.get(year):
                ordered_value_dict[year] = {}
            for month in MONTHS.values():
                if data.get(str(month)):
                    ordered_value_dict[year][month] = data[month]
                else:
                    ordered_value_dict[year][month] = self.default_value

        return ordered_value_dict

    def add_year(self, year):
        override_data = self.override_data if self.override_data else {}
        if not override_data.get(str(year)):
            override_data[str(year)] = {}
        temp = {}
        # Create a temp dict that has the keys as integers.
        for key, value in override_data.items():
            temp[int(key)] = value
        sorted_dict = {}
        for key in sorted(temp):
            sorted_dict[str(key)] = temp[key]
        if sorted_dict:
            self.override_data = sorted_dict
            self.save()

    def get_colour_from_percentage(self, percentage):
        """
        Returns a colour based on percentage thresholds.
        Falls back to default_colour if no rule matches.
        """

        if percentage is None:
            return self.default_colour

        rule = (
            self.targetcolour_set.filter(percentage__gte=percentage)
            .exclude(colour__isnull=True)
            .order_by('percentage')
            .first()
        )

        if rule and rule.colour:
            return rule.colour

        return self.default_colour

    def save(self, *args, **kwargs):
        """
        Overrides the save so that a new slug is generated
        :param args:
        :param kwargs:
        """
        self.make_new_slug()
        super().save(*args, **kwargs)


class TargetColour(TimeStampedModel):
    target = models.ForeignKey('Target', on_delete=models.CASCADE)
    percentage = models.FloatField(blank=True, null=True, help_text='Less than or equal.')
    colour = ColourField(null=True, blank=True)

    def __str__(self):
        if self.percentage is None:
            return 'No percentage'
        return f'≤ {self.percentage}%'


class ReportTag(TimeStampedModel):
    name = models.CharField(max_length=128, unique=True)
    slug = models.SlugField(unique=True)
    order = models.PositiveSmallIntegerField()

    class Meta:
        ordering = ('order',)

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.make_new_slug(allow_dashes=False, on_edit=True)
        self.set_order_field()
        return super().save(*args, **kwargs)


class ReportType(TimeStampedModel):
    name = models.CharField(max_length=200)
    slug = models.SlugField(unique=True)
    content_type = models.ForeignKey(ContentType, null=False, blank=False, on_delete=models.PROTECT)
    report_builder_class_name = models.CharField(max_length=200)
    # Keep this type out of the report-type pickers without deleting it. For a type that exists
    # only to give some other feature a distinct report builder -- a second builder over the same
    # model, told apart by an attribute that means nothing to a report -- the picker offers the
    # reader two entries that behave identically and no way to tell which they want.
    #
    # Reading is unaffected: every by-id and by-slug lookup still finds a hidden type, an existing
    # report goes on rendering, and a consumer's own FK (without the limit_choices_to below) still
    # offers it. What filters is the choice lists.
    #
    # Which is the catch, and it is on the WRITE path: report_type is a live ModelForm field on
    # the report modals and in the admin, and ModelChoiceField drops the instance's current value
    # when the queryset excludes it -- so a report already built on a type you hide renders with
    # its type unselected and refuses to save with "Select a valid choice", without anyone having
    # touched it. Re-point existing reports off a type BEFORE hiding it. (A consumer that must
    # keep them there should union the current value into the field's queryset in form_setup:
    # Q(hidden=False) | Q(pk=form.instance.report_type_id).)
    hidden = models.BooleanField(default=False)

    def __str__(self):
        return self.name

    class Meta:
        ordering = ['name']

    def save(self, *args, **kwargs):
        self.make_new_slug(allow_dashes=False, on_edit=True)
        return super().save(*args, **kwargs)


class Report(TimeStampedModel):
    report_type_label = 'N/A'
    report_type_icon = '<i class="far fa-file"></i>'

    def get_child_model_class(self):
        try:
            if '.' in self.instance_type:
                model = apps.get_model(*self.instance_type.split('.'))
            else:
                model = apps.get_model('advanced_report_builder', self.instance_type)
        except LookupError:
            return None

        return model()

    def get_output_type_name(self):
        child_model_class = self.get_child_model_class()
        if child_model_class is None:
            return self.report_type_label
        else:
            return child_model_class.report_type_label

    def get_output_type_icon(self):
        """This report's type's icon: markup its class declares (``report_type_icon``), marked safe.

        The Reports list draws it in its icon column, and a table that escapes its cells (django-advanced-datatables
        2.1.0, ``DATATABLES_ESCAPE_CELLS``) shows an unmarked string as its tags. Marked here, where every caller gets
        it, so a report type an app declares is drawn as its icon too.
        """
        child_model_class = self.get_child_model_class()
        if child_model_class is None:
            return mark_safe(self.report_type_icon)
        else:
            return mark_safe(child_model_class.report_type_icon)

    name = models.CharField(max_length=200)
    slug = models.SlugField(unique=True)
    slug_alias = models.SlugField(blank=True, null=True)  # used if the slug changes
    report_type = models.ForeignKey(
        ReportType, limit_choices_to={'hidden': False}, null=True, blank=False, on_delete=models.PROTECT
    )
    instance_type = models.CharField(null=True, max_length=255)
    template_style = models.CharField(blank=True, null=True, max_length=255)
    report_tags = models.ManyToManyField(ReportTag, blank=True)
    notes = models.TextField(null=True, blank=True)
    # Shown in the list of reports. A report made from a dashboard can be left off it, there only; one made in the
    # reports area always is (the option is only offered on a dashboard).
    shared = models.BooleanField(default=True)
    # Saved only so that a part could be added (DraftFlowMixin.save_then), and not yet saved by its editor's Save. One
    # left a day (its editor closed with the browser) is deleted: delete_abandoned_drafts.
    draft = models.BooleanField(default=False, db_index=True)
    version = models.PositiveSmallIntegerField(default=0)
    user_created = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='report_user_created_set',
    )
    user_updated = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='report_user_updated_set',
    )

    def __str__(self):
        return self.name

    class Meta:
        ordering = ['name']

    def get_report(self):
        return getattr(self, self.instance_type)

    def get_title(self):
        return self.name

    def save(self, *args, **kwargs):
        current_user = getattr(self, '_current_user', None)
        if current_user is not None and current_user.is_authenticated:
            self.user_updated = current_user
            if self.user_created is None:
                self.user_created = current_user
        is_new = self.pk is None
        if self.version is not None:
            self.version += 1
        slug_alias = self.slug
        self.make_new_slug(obj=Report, allow_dashes=False, on_edit=True)
        if slug_alias != self.slug:
            self.slug_alias = slug_alias
        if self.instance_type is None:
            instance_type_data = self._meta.label_lower.split('.')
            if instance_type_data[0] == 'advanced_report_builder':
                self.instance_type = instance_type_data[1]
            else:
                self.instance_type = self._meta.label_lower
        result = super().save(*args, **kwargs)
        if not getattr(self, '_preview_only', False):  # a new report saved for its preview, and rolled back
            model_report_save.send(sender=self.__class__, instance=self, created=is_new, user=current_user)
        return result

    def get_base_model(self):
        if self.report_type is None:
            return None
        return self.report_type.content_type.model_class()

    def show_dashboard_query(self):
        return True

    def show_options(self):
        return True

    def dashboard_fields(self, form, dashboard_report, layout):
        pass

    def save_extra_dashboard_fields(self, form, dashboard_report):
        pass

    class Datatable(DatatableModel):
        class OutputTypeBase(DatatableColumn):
            def setup_results(self, request, all_results):
                if 'type_labels' not in all_results or 'type_icons' not in all_results:
                    instance_types = Report.objects.values_list('instance_type', flat=True).distinct()

                    type_labels = {}
                    type_icons = {}

                    for instance_type in instance_types:
                        report = Report(instance_type=instance_type)
                        type_labels[instance_type] = report.get_output_type_name()
                        type_icons[instance_type] = report.get_output_type_icon()

                    all_results['type_labels'] = type_labels
                    all_results['type_icons'] = type_icons

        class OutputType(OutputTypeBase):
            def col_setup(self):
                self.field = ['instance_type', 'customreport__output_type']

            # noinspection PyMethodMayBeStatic
            def row_result(self, data, _page_data):
                instance_type = data[self.model_path + 'instance_type']
                if instance_type == 'customreport':
                    output_type = data[self.model_path + 'customreport__output_type']
                    if output_type:
                        return output_type
                return _page_data['type_labels'].get(instance_type, '')

        class OutputTypeIcon(OutputTypeBase):
            def __init__(self, **kwargs):
                kwargs['title'] = ''
                kwargs['no_col_search'] = True
                kwargs['column_defs'] = {'orderable': False}
                super().__init__(**kwargs)

            def col_setup(self):
                self.field = ['instance_type']

            # noinspection PyMethodMayBeStatic
            def row_result(self, data, _page_data):
                instance_type = data[self.model_path + 'instance_type']
                return _page_data['type_icons'].get(instance_type, '')

        report_tags_badge = ManyToManyColumn(
            field='report_tags__name',
            html='<span class="badge badge-primary"> %1% </span>',
            title='Tags',
        )


class ReportOption(TimeStampedModel):
    report = models.ForeignKey(Report, on_delete=models.CASCADE)
    slug = models.SlugField()
    name = models.CharField(max_length=256)
    field = models.CharField(max_length=200)
    content_type = models.ForeignKey(ContentType, null=False, blank=False, on_delete=models.PROTECT)
    report_builder_class_name = models.CharField(max_length=200)
    order = models.PositiveSmallIntegerField()

    class Meta:
        ordering = ['order']

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.set_order_field(extra_filters={'report': self.report})
        self.make_new_slug(allow_dashes=False, extra_filters={'report': self.report})
        return super().save(*args, **kwargs)


class ReportQuery(TimeStampedModel):
    report = models.ForeignKey(Report, on_delete=models.CASCADE)
    name = models.CharField(max_length=256, default='Standard')
    query = models.JSONField(null=True, blank=True)
    extra_query = models.JSONField(null=True, blank=True)  # used for single value Numerator
    denominator_query = models.JSONField(null=True, blank=True)  # used for single value Denominator
    target = models.ForeignKey(Target, blank=True, null=True, on_delete=models.SET_NULL)
    # A single value's colour while this version of it is showing. Blank: the report's own tile colour.
    colour = ColourField(blank=True, null=True)
    order = models.PositiveSmallIntegerField()

    def save(self, *args, **kwargs):
        self.set_order_field(extra_filters={'report': self.report})
        result = super().save(*args, **kwargs)
        self.report._current_user = getattr(self, '_current_user', None)  # this is to update the users
        self.report.save()
        return result

    class Meta:
        ordering = ['order']
        verbose_name_plural = 'Report queries'

    def __str__(self):
        return self.name


class ReportQueryOrder(TimeStampedModel):
    report_query = models.ForeignKey(ReportQuery, on_delete=models.CASCADE)
    order_by_field = models.CharField(max_length=200, blank=True, null=True)
    order_by_ascending = models.BooleanField(default=True)
    order = models.PositiveSmallIntegerField()

    class Meta:
        ordering = ['order']

    def save(self, *args, **kwargs):
        self.set_order_field(extra_filters={'report_query': self.report_query})
        return super().save(*args, **kwargs)


class TableReport(Report):
    report_type_label = 'Table'
    report_type_icon = '<i class="fas fa-table"></i>'

    table_fields = models.JSONField(null=True, blank=True)
    has_clickable_rows = models.BooleanField(default=False)
    link_field = models.CharField(max_length=200, blank=True, null=True)
    pivot_fields = models.JSONField(null=True, blank=True)
    order_by_field = models.CharField(max_length=200, blank=True, null=True)
    order_by_ascending = models.BooleanField(default=True)
    page_length = models.PositiveSmallIntegerField(
        choices=(
            (10, '10'),
            (25, '25'),
            (50, '50'),
            (100, '100'),
            (150, '150'),
            (200, '200'),
        ),
        default=100,
    )
    record_nav = models.BooleanField(default=True)

    # If true, the report viewer shows a top-level "New Version" button that
    # opens the query modal so users can save a new ReportQuery (a saved
    # query / version) without going into the report-edit flow.
    allow_new_version = models.BooleanField(default=False)


class SingleValueReport(Report):
    report_type_label = 'Single Value'
    report_type_icon = '<i class="fas fa-box-open"></i>'

    class SingleValueType(models.IntegerChoices):
        COUNT = 1, 'Count'
        SUM = 2, 'Sum'
        COUNT_AND_SUM = 3, 'Count & Sum'
        PERCENT = 4, 'Percent'
        PERCENT_FROM_COUNT = 5, 'Percent from Count'
        AVERAGE_SUM_FROM_COUNT = 6, 'Average Sum from Count'
        AVERAGE_SUM_OVER_TIME = 7, 'Average Sum over Time'
        AVERAGE_SUM_OVER_TIME_EXCLUDING_WEEKENDS = 8, 'Average Sum over Time (Excluding Weekends)'

        @classmethod
        def is_percentage(cls, value):
            return value in {
                cls.PERCENT,
                cls.PERCENT_FROM_COUNT,
            }

    class IconType(models.IntegerChoices):
        NONE = 0, 'None'
        AUTOMATIC = 1, 'Automatic'  # by what the value is: money, a percentage, an average, a count
        LIST = 2, 'Icon from the list'  # icon_name, from SINGLE_VALUE_ICONS
        CUSTOM = 3, 'Font Awesome classes'  # icon
        IMAGE = 4, 'Image'  # icon_image

    tile_colour = ColourField(blank=True, null=True)
    font_colour = ColourField(blank=True, null=True)
    # An icon on the tile: picked by what the value is, one from the list, any Font Awesome icon, or an image.
    icon_type = models.PositiveSmallIntegerField(choices=IconType.choices, default=IconType.NONE, verbose_name='Icon')
    # A name from SINGLE_VALUE_ICONS (not its classes, so a new Font Awesome version only changes the list).
    icon_name = models.CharField(max_length=64, blank=True, null=True, verbose_name='Icon from the list')
    icon = models.CharField(
        max_length=64,
        blank=True,
        null=True,
        verbose_name='Font Awesome classes',
        help_text='e.g. "fas fa-truck".',
    )
    # Kept in the database as a data URL, so it needs no file storage.
    icon_image = models.TextField(blank=True, null=True)
    # For the styles from template_types.py beyond Standard and Gauge:
    # a line under the title (Icon with badge), or the caption under the bar (Progress, Segments).
    description = models.CharField(max_length=200, blank=True, null=True)
    # Segments: the field the bar is split by (a field with choices, a foreign key or a yes/no).
    segment_field = models.CharField(max_length=200, blank=True, null=True)
    # Icon with badge: the first record's item_field, in item_order_field's order, e.g. "Little Yellow Cottage +30".
    item_field = models.CharField(max_length=200, blank=True, null=True, verbose_name='First item')
    item_order_field = models.CharField(max_length=200, blank=True, null=True, verbose_name='First by')
    item_order_ascending = models.BooleanField(default=True, verbose_name='Ascending')
    field = models.CharField(max_length=200, blank=True, null=True)  # denominator
    numerator = models.CharField(max_length=200, blank=True, null=True)
    single_value_type = models.PositiveSmallIntegerField(choices=SingleValueType.choices, default=SingleValueType.COUNT)
    prefix = models.CharField(max_length=64, blank=True, null=True)
    prefix_type = models.PositiveSmallIntegerField(choices=PREFIX_TYPE_CHOICES, default=PREFIX_TYPE_AUTOMATIC)
    decimal_places = models.IntegerField(default=0)

    show_breakdown = models.BooleanField(default=False)
    breakdown_fields = models.JSONField(null=True, blank=True)
    breakdown_order_by_field = models.CharField(max_length=200, blank=True, null=True)
    breakdown_order_by_ascending = models.BooleanField(default=True)
    record_nav = models.BooleanField(default=True)

    average_scale = models.PositiveSmallIntegerField(choices=ANNOTATION_VALUE_CHOICES, blank=True, null=True)
    average_start_period = models.PositiveSmallIntegerField(blank=True, null=True)
    average_end_period = models.PositiveSmallIntegerField(blank=True, null=True)

    def is_percentage(self):
        return self.SingleValueType.is_percentage(self.single_value_type)

    def dashboard_fields(self, form, dashboard_report, layout):
        """Its colour on this dashboard, over its version's and its own, its text colour (worked out from the colour,
        unless one is chosen) and how the colour fills the tile."""
        options = dashboard_report.options or {}
        form.fields['tile_colour'] = CharField(
            required=False,
            widget=ColourPickerWidget,
            initial=options.get('tile_colour'),
            label='Colour',
            help_text="Leave blank to use the version's colour, or the report's.",
        )
        form.fields['tile_fill'] = ChoiceField(
            required=False, choices=TileFill.choices, initial=options.get('tile_fill', TileFill.THEME), label='Fill'
        )
        form.fields['tile_text_colour'] = CharField(
            required=False,
            widget=ColourPickerWidget,
            initial=options.get('tile_text_colour'),
            label='Text colour',
            help_text='Leave blank for one that shows up on the colour.',
        )
        layout += ['tile_colour', 'tile_text_colour', 'tile_fill']

    def save_extra_dashboard_fields(self, form, dashboard_report):
        options = dashboard_report.options or {}
        colour = (form.cleaned_data.get('tile_colour') or '').lstrip('#')
        fill = int(form.cleaned_data.get('tile_fill') or TileFill.THEME)
        text_colour = (form.cleaned_data.get('tile_text_colour') or '').lstrip('#')
        options.pop('tile_colour', None)
        options.pop('tile_text_colour', None)
        options.pop('tile_fill', None)
        if colour:
            options['tile_colour'] = colour
        if text_colour:
            options['tile_text_colour'] = text_colour
        if fill != TileFill.THEME:
            options['tile_fill'] = fill
        dashboard_report.options = options


class BarChartReport(Report):
    report_type_label = 'Bar Chart'
    report_type_icon = '<i class="fas fa-chart-bar"></i>'

    class BarChartOrientation(models.IntegerChoices):
        VERTICAL = 1, 'Vertical'
        HORIZONTAL = 2, 'Horizontal'

    class AxisType(models.IntegerChoices):
        DATE = 1, 'Dates'  # a bar for each day, week, month... of date_field
        FIELD = 2, 'A field'  # a bar for each value of category_field: each stage, each temperature...

    DATE_FIELD_SINGLE = 1
    DATE_FIELD_RANGE = 2

    DATE_FIELD_CHOICES = ((DATE_FIELD_SINGLE, 'Single'), (DATE_FIELD_RANGE, 'Range'))

    axis_type = models.PositiveSmallIntegerField(
        choices=AxisType.choices, default=AxisType.DATE, verbose_name='Bars for'
    )
    # With axis_type FIELD: the field whose values the bars are (one with choices, a foreign key, a yes/no...).
    category_field = models.CharField(max_length=200, blank=True, null=True, verbose_name='Field')

    axis_scale = models.PositiveSmallIntegerField(choices=ANNOTATION_VALUE_CHOICES)

    date_field_type = models.PositiveSmallIntegerField(choices=DATE_FIELD_CHOICES, default=DATE_FIELD_SINGLE)

    date_field = models.CharField(max_length=200)
    end_date_field = models.CharField(max_length=200, blank=True, null=True)

    axis_value_type = models.PositiveSmallIntegerField(
        choices=ANNOTATIONS_CHOICES,
        default=ANNOTATION_CHOICE_COUNT,
        null=True,
        blank=True,
    )
    fields = models.JSONField(null=True, blank=True)
    x_label = models.CharField(max_length=200, blank=True, null=True)
    y_label = models.CharField(max_length=200, blank=True, null=True)

    bar_chart_orientation = models.PositiveSmallIntegerField(
        choices=BarChartOrientation.choices, default=BarChartOrientation.VERTICAL
    )
    stacked = models.BooleanField(default=False)
    show_totals = models.BooleanField(default=False)
    show_blank_dates = models.BooleanField(default=True)

    show_breakdown = models.BooleanField(default=False)
    breakdown_fields = models.JSONField(null=True, blank=True)
    record_nav = models.BooleanField(default=True)

    def is_orientation_vertical(self):
        return self.bar_chart_orientation == self.BarChartOrientation.VERTICAL

    def is_by_field(self):
        return self.axis_type == self.AxisType.FIELD

    def get_chart_scale(self):
        return ANNOTATION_CHART_SCALE[self.axis_scale]


class LineChartReport(Report):
    report_type_label = 'Line Chart'
    report_type_icon = '<i class="fas fa-chart-line"></i>'

    axis_scale = models.PositiveSmallIntegerField(choices=ANNOTATION_VALUE_CHOICES)
    date_field = models.CharField(max_length=200)
    axis_value_type = models.PositiveSmallIntegerField(
        choices=ANNOTATIONS_CHOICES,
        default=ANNOTATION_CHOICE_COUNT,
        null=True,
        blank=True,
    )
    fields = models.JSONField(null=True, blank=True)
    x_label = models.CharField(max_length=200, blank=True, null=True)
    y_label = models.CharField(max_length=200, blank=True, null=True)
    show_totals = models.BooleanField(default=False)

    has_targets = models.BooleanField(default=False)
    targets = models.ManyToManyField(Target, blank=True)

    def get_chart_scale(self):
        return ANNOTATION_CHART_SCALE[self.axis_scale]


class PieChartReport(Report):
    report_type_label = 'Pie Chart'
    report_type_icon = '<i class="fas fa-chart-pie"></i>'

    class PieChartStyle(models.IntegerChoices):
        PIE = 1, 'Pie'
        DOUGHNUT = 2, 'Doughnut'

    axis_value_type = models.PositiveSmallIntegerField(
        choices=ANNOTATIONS_CHOICES,
        default=ANNOTATION_CHOICE_COUNT,
        null=True,
        blank=True,
    )
    fields = models.JSONField(null=True, blank=True)
    style = models.PositiveSmallIntegerField(choices=PieChartStyle.choices, default=PieChartStyle.PIE)

    def is_pie_chart(self):
        return self.style == self.PieChartStyle.PIE


class FunnelChartReport(Report):
    report_type_label = 'Funnel'
    report_type_icon = '<i class="fas fa-filter"></i>'

    axis_value_type = models.PositiveSmallIntegerField(
        choices=ANNOTATIONS_CHOICES,
        default=ANNOTATION_CHOICE_COUNT,
        null=True,
        blank=True,
    )
    fields = models.JSONField(null=True, blank=True)


class KanbanReport(Report):
    report_type_label = 'Kanban Report'
    report_type_icon = '<i class="fas fa-chart-bar fa-flip-vertical"></i>'

    def show_dashboard_query(self):
        return False  # show queries if true


class KanbanReportDescription(TimeStampedModel):
    kanban_report = models.ForeignKey(KanbanReport, on_delete=models.CASCADE)
    name = models.CharField(max_length=200)
    report_type = models.ForeignKey(
        ReportType, limit_choices_to={'hidden': False}, null=True, blank=False, on_delete=models.PROTECT
    )
    description = models.TextField(blank=True, null=True)
    order = models.PositiveSmallIntegerField()

    def save(self, *args, **kwargs):
        self.set_order_field(extra_filters={'kanban_report': self.kanban_report})
        result = super().save(*args, **kwargs)
        self.kanban_report._current_user = getattr(self, '_current_user', None)  # this is to update the users
        self.kanban_report.save()
        return result

    def get_base_model(self):
        return self.report_type.content_type.model_class()

    def __str__(self):
        return self.name

    class Meta:
        ordering = ('order',)


class KanbanReportLane(TimeStampedModel):
    MULTIPLE_TYPE_NA = 0
    MULTIPLE_TYPE_DAILY = 1
    MULTIPLE_TYPE_DAILY_WITHIN = 2
    MULTIPLE_TYPE_WEEKLY = 3
    MULTIPLE_TYPE_WEEKLY_WITHIN = 4
    MULTIPLE_TYPE_MONTHLY = 5
    MULTIPLE_TYPE_MONTHLY_WITHIN = 6

    MULTIPLE_TYPE_CHOICES = [
        (MULTIPLE_TYPE_NA, 'N/A'),
        (MULTIPLE_TYPE_DAILY, 'Daily (single date)'),
        (MULTIPLE_TYPE_DAILY_WITHIN, 'Daily (within two date)'),
        (MULTIPLE_TYPE_WEEKLY, 'Weekly (single date)'),
        (MULTIPLE_TYPE_WEEKLY_WITHIN, 'Weekly (within two date)'),
        (MULTIPLE_TYPE_MONTHLY, 'Monthly (single date)'),
        (MULTIPLE_TYPE_MONTHLY_WITHIN, 'Monthly (within two date)'),
    ]

    kanban_report = models.ForeignKey(KanbanReport, on_delete=models.CASCADE)
    name = models.CharField(max_length=200)
    order = models.PositiveSmallIntegerField()
    report_type = models.ForeignKey(
        ReportType, limit_choices_to={'hidden': False}, null=True, blank=False, on_delete=models.PROTECT
    )
    heading_field = models.CharField(max_length=200, blank=True, null=True)
    link_field = models.CharField(max_length=200, blank=True, null=True)
    order_by_field = models.CharField(max_length=200, blank=True, null=True)
    order_by_ascending = models.BooleanField(default=True)
    kanban_report_description = models.ForeignKey(
        KanbanReportDescription, null=True, blank=False, on_delete=models.CASCADE
    )

    multiple_type = models.PositiveIntegerField(choices=MULTIPLE_TYPE_CHOICES, default=MULTIPLE_TYPE_NA)
    multiple_type_label = models.CharField(max_length=200, blank=True, null=True)
    multiple_type_date_field = models.CharField(max_length=200, blank=True, null=True)
    multiple_type_end_date_field = models.CharField(max_length=200, blank=True, null=True)

    # this could be choice field from RANGE_TYPE_CHOICES however if one adds a new one it creates a new migration!
    multiple_start_period = models.PositiveSmallIntegerField(blank=True, null=True)
    multiple_end_period = models.PositiveSmallIntegerField(blank=True, null=True)
    background_colour_field = models.CharField(max_length=200, blank=True, null=True)
    heading_colour_field = models.CharField(max_length=200, blank=True, null=True)

    query_data = models.JSONField(null=True, blank=True)

    def save(self, *args, **kwargs):
        self.set_order_field(extra_filters={'kanban_report': self.kanban_report})
        result = super().save(*args, **kwargs)
        self.kanban_report._current_user = getattr(self, '_current_user', None)  # this is to update the users
        self.kanban_report.save()
        return result

    def get_base_model(self):
        return self.report_type.content_type.model_class()

    class Meta:
        ordering = ('order',)


class MultiValueReport(Report):
    report_type_label = 'Multi Values'
    report_type_icon = '<i class="fas fa-grip-horizontal"></i>'

    rows = models.PositiveSmallIntegerField()
    columns = models.PositiveSmallIntegerField()
    default_multi_cell_style = models.ForeignKey('MultiCellStyle', on_delete=models.PROTECT, null=True, blank=True)


class MultiValueReportRow(TimeStampedModel):
    """Marks a grid row as dynamic: instead of rendering once, its cells are the template for one
    generated row per distinct value of ``group_field``. A date group field gives one row per period
    (week/month/... per ``period``); any other field (user, type, ...) gives one row per distinct
    value. The presence of this record is what makes ``row`` dynamic; deleting it makes the row
    static again. Each cell is limited to the row's value on its own ``group_field`` (or this row's
    when the cell shares this report type); Static Text cells can show it via the ``{{ value }}`` (and
    for dates ``{{ period }}`` / ``{{ period_end }}``) merge variables (the row label)."""

    multi_value_report = models.ForeignKey(MultiValueReport, on_delete=models.CASCADE)
    row = models.PositiveSmallIntegerField()
    report_type = models.ForeignKey(
        ReportType, limit_choices_to={'hidden': False}, on_delete=models.PROTECT, null=True, blank=True
    )
    group_field = models.CharField(max_length=200, blank=True, null=True)
    period = models.PositiveSmallIntegerField(choices=ANNOTATION_VALUE_CHOICES, default=ANNOTATION_VALUE_WEEK)
    base_query = models.JSONField(null=True, blank=True)
    label_format = models.CharField(max_length=32, default='%d/%m/%Y')
    limit = models.PositiveSmallIntegerField(default=60)
    descending = models.BooleanField(default=False)
    # Show every period between the first and last that have data, including empty ones (blank rows),
    # rather than only periods that contain records.
    show_blank_dates = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['multi_value_report', 'row'], name='multi_value_report_row_unique'),
        ]

    def get_base_model(self):
        if self.report_type is None:
            return None
        return self.report_type.content_type.model_class()


class MultiCellStyle(TimeStampedModel):
    class AlignType(models.IntegerChoices):
        LEFT = 0, 'Left'
        CENTRE = 1, 'Centre'
        RIGHT = 2, 'Right'

    multi_value_report = models.ForeignKey(MultiValueReport, on_delete=models.CASCADE)
    name = models.CharField(max_length=200)
    align_type = models.IntegerField(choices=AlignType.choices, default=AlignType.LEFT)
    bold = models.BooleanField(default=False)
    italic = models.BooleanField(default=False)
    font_size = models.PositiveSmallIntegerField(null=True, blank=True)
    font_colour = ColourField(null=True, blank=True)
    background_colour = ColourField(null=True, blank=True)

    def __str__(self):
        return self.name

    def get_td_class(self):
        results = []
        if self.align_type == self.AlignType.CENTRE:
            results.append('text-center')
        elif self.align_type == self.AlignType.RIGHT:
            results.append('text-right')
        if self.bold:
            results.append('font-weight-bold')
        if self.italic:
            results.append('font-italic')
        return ' '.join(results)

    def get_td_style(self):
        results = []
        if self.font_size:
            # Scaled by the dashboard's font size for the report (--arb-font-scale, see dashboard.css).
            results.append(f'font-size: calc({self.font_size}px * var(--arb-font-scale, 1));')
        if self.font_colour:
            results.append(f'color: #{self.font_colour};')
        if self.background_colour:
            results.append(f'background-color: #{self.background_colour};')
        return ';'.join(results)


class MultiValueHeldQuery(TimeStampedModel):
    multi_value_report = models.ForeignKey(MultiValueReport, on_delete=models.CASCADE)
    name = models.CharField(max_length=200)
    report_type = models.ForeignKey(
        ReportType, limit_choices_to={'hidden': False}, null=True, blank=True, on_delete=models.PROTECT
    )
    query = models.JSONField(null=True, blank=True)

    def __str__(self):
        return self.name


class MultiValueReportColumn(TimeStampedModel):
    class WidthType(models.IntegerChoices):
        PERCENTAGE = 0, '%'
        PIXELS = 1, 'Pixels'

    multi_value_report = models.ForeignKey(MultiValueReport, on_delete=models.CASCADE)
    column = models.PositiveSmallIntegerField()
    width_type = models.PositiveSmallIntegerField(choices=WidthType.choices, default=WidthType.PERCENTAGE)
    width = models.PositiveSmallIntegerField()

    def get_td_style(self):
        if self.width_type == self.WidthType.PERCENTAGE:
            return f'width: {self.width}%'
        elif self.width_type == self.WidthType.PIXELS:
            return f'width: {self.width}px'
        return ''


class MultiValueReportCell(TimeStampedModel):
    class MultiValueType(models.IntegerChoices):
        STATIC_TEXT = 0, 'Static Text'
        COUNT = 1, 'Count'
        SUM = 2, 'Sum'
        PERCENT = 4, 'Percent'
        PERCENT_FROM_COUNT = 5, 'Percent from Count'
        AVERAGE_SUM_FROM_COUNT = 6, 'Average Sum from Count'
        AVERAGE_SUM_OVER_TIME = 7, 'Average Sum over Time'
        AVERAGE_SUM_OVER_TIME_EXCLUDING_WEEKENDS = 8, 'Average Sum over Time (Excluding Weekends)'
        EQUATION = 9, 'Equation'

        @classmethod
        def is_percentage(cls, value):
            return value in {
                cls.PERCENT,
                cls.PERCENT_FROM_COUNT,
            }

    multi_value_report = models.ForeignKey(MultiValueReport, on_delete=models.CASCADE)
    row = models.PositiveSmallIntegerField()
    column = models.PositiveSmallIntegerField()
    col_span = models.PositiveSmallIntegerField(default=1)
    row_span = models.PositiveSmallIntegerField(default=1)
    multi_value_type = models.IntegerField(choices=MultiValueType.choices, default=MultiValueType.STATIC_TEXT)
    text = models.TextField(blank=True, null=True)
    multi_cell_style = models.ForeignKey('MultiCellStyle', on_delete=models.SET_NULL, null=True, blank=True)
    report_type = models.ForeignKey(
        ReportType, limit_choices_to={'hidden': False}, null=True, blank=True, on_delete=models.PROTECT
    )

    field = models.CharField(max_length=200, blank=True, null=True)  # denominator
    numerator = models.CharField(max_length=200, blank=True, null=True)
    # When this cell is on a dynamic row, limit it to that row's value using this field. Leave blank
    # to fall back to the dynamic row's own group field (works when the cell shares the row's report
    # type); set it for a cell on a different model, e.g. project_batch__customer_deadline_date.
    group_field = models.CharField(max_length=200, blank=True, null=True)
    prefix = models.CharField(max_length=64, blank=True, null=True)
    prefix_type = models.PositiveSmallIntegerField(choices=PREFIX_TYPE_CHOICES, default=PREFIX_TYPE_AUTOMATIC)
    decimal_places = models.IntegerField(default=0)

    show_breakdown = models.BooleanField(default=False)
    breakdown_fields = models.JSONField(null=True, blank=True)
    record_nav = models.BooleanField(default=True)

    average_scale = models.PositiveSmallIntegerField(choices=ANNOTATION_VALUE_CHOICES, blank=True, null=True)
    average_start_period = models.PositiveSmallIntegerField(blank=True, null=True)
    average_end_period = models.PositiveSmallIntegerField(blank=True, null=True)
    label = models.CharField(max_length=256, blank=True, null=True)

    multi_value_held_query = models.ForeignKey('MultiValueHeldQuery', on_delete=models.SET_NULL, null=True, blank=True)

    query_data = models.JSONField(null=True, blank=True)
    extra_query_data = models.JSONField(null=True, blank=True)  # used for single value Numerator
    denominator_query_data = models.JSONField(null=True, blank=True)  # used for single value Denominator

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['multi_value_report', 'row', 'column'], name='multi_value_report_cell_unique'
            ),
        ]

    def get_base_model(self):
        if self.report_type is None:
            return None
        return self.report_type.content_type.model_class()


class CalendarReport(Report):
    report_type_label = 'Calendar'
    report_type_icon = '<i class="fas fa-calendar"></i>'

    VIEW_TYPE_CODES = {
        CALENDAR_VIEW_TYPE_MONTH: 'dayGridMonth',
        CALENDAR_VIEW_TYPE_GRID_WEEK: 'timeGridWeek',
        CALENDAR_VIEW_TYPE_LIST_WEEK: 'listWeek',
        CALENDAR_VIEW_TYPE_DAY: 'timeGridDay',
        CALENDAR_VIEW_TYPE_YEAR: 'year',
    }

    height = models.PositiveSmallIntegerField(default=600)
    view_type = models.PositiveSmallIntegerField(
        choices=CALENDAR_VIEW_TYPE_CHOICES,
        default=CALENDAR_VIEW_TYPE_MONTH,
    )

    def get_view_type_for_calendar(self, view_type=None):
        if view_type is None:
            view_type = self.view_type
        return self.VIEW_TYPE_CODES.get(view_type)

    def show_dashboard_query(self):
        return False

    def show_options(self):
        return False

    def dashboard_fields(self, form, dashboard_report, layout):
        choices = [(0, f'Default ({self.view_type})'), *CALENDAR_VIEW_TYPE_CHOICES]
        calendar_view_type = dashboard_report.options.get('calendar_view_type') if dashboard_report.options else None
        form.fields['calendar_view_type'] = ChoiceField(
            choices=choices, required=False, widget=Select2(), initial=calendar_view_type
        )
        layout.append('calendar_view_type')

    def save_extra_dashboard_fields(self, form, dashboard_report):
        options = {'calendar_view_type': form.cleaned_data['calendar_view_type']}
        dashboard_report.options = options


class CalendarReportDescription(TimeStampedModel):
    calendar_report = models.ForeignKey(CalendarReport, on_delete=models.CASCADE)
    name = models.CharField(max_length=200)
    report_type = models.ForeignKey(
        ReportType, limit_choices_to={'hidden': False}, null=True, blank=False, on_delete=models.PROTECT
    )
    description = models.TextField(blank=True, null=True)
    order = models.PositiveSmallIntegerField()

    def save(self, *args, **kwargs):
        self.set_order_field(extra_filters={'calendar_report': self.calendar_report})
        return super().save(*args, **kwargs)

    def get_base_model(self):
        return self.report_type.content_type.model_class()

    def __str__(self):
        return self.name

    class Meta:
        ordering = ('order',)


class CalendarReportDataSet(TimeStampedModel):
    DISPLAY_TYPE_NAME_AND_DESCRIPTION = 1
    DISPLAY_TYPE_DESCRIPTION_ONLY = 2
    DISPLAY_TYPE_HEADING_ONLY = 3

    DISPLAY_TYPE_CHOICES = (
        (DISPLAY_TYPE_NAME_AND_DESCRIPTION, 'Name and Description'),
        (DISPLAY_TYPE_DESCRIPTION_ONLY, 'Description Only'),
        (DISPLAY_TYPE_HEADING_ONLY, 'Heading Only'),
    )

    END_DATE_TYPE_FIELD = 1
    END_DATE_TYPE_DURATION_FIELD = 2
    END_DATE_TYPE_DURATION_FIXED = 3

    END_DATE_TYPE_CHOICES = (
        (END_DATE_TYPE_FIELD, 'Field'),
        (END_DATE_TYPE_DURATION_FIELD, 'Duration Field'),
        (END_DATE_TYPE_DURATION_FIXED, 'Duration Fixed'),
    )

    calendar_report = models.ForeignKey(CalendarReport, on_delete=models.CASCADE)
    order = models.PositiveSmallIntegerField()
    report_type = models.ForeignKey(
        ReportType, limit_choices_to={'hidden': False}, null=True, blank=False, on_delete=models.PROTECT
    )
    heading_field = models.CharField(max_length=200, blank=True, null=True)
    name = models.CharField(max_length=200)
    display_type = models.PositiveSmallIntegerField(
        choices=DISPLAY_TYPE_CHOICES,
        default=DISPLAY_TYPE_NAME_AND_DESCRIPTION,
    )
    start_date_field = models.CharField(max_length=200, blank=True, null=True)
    end_date_type = models.PositiveSmallIntegerField(
        choices=END_DATE_TYPE_CHOICES,
        default=END_DATE_TYPE_FIELD,
    )
    end_date_field = models.CharField(max_length=200, blank=True, null=True)
    end_duration_field = models.CharField(max_length=200, blank=True, null=True)
    end_duration = models.PositiveSmallIntegerField(blank=True, null=True)
    background_colour_field = models.CharField(max_length=200, blank=True, null=True)
    link_field = models.CharField(max_length=200, blank=True, null=True)
    calendar_report_description = models.ForeignKey(
        CalendarReportDescription, null=True, blank=False, on_delete=models.CASCADE
    )
    query_data = models.JSONField(null=True, blank=True)

    def save(self, *args, **kwargs):
        self.set_order_field(extra_filters={'calendar_report': self.calendar_report})
        return super().save(*args, **kwargs)

    def get_base_model(self):
        return self.report_type.content_type.model_class()

    class Meta:
        ordering = ('order',)


class CustomReport(Report):
    report_type_label = 'Custom'
    report_type_icon = '<i class="fas fa-file"></i>'

    output_type = models.CharField(max_length=200, blank=True, null=True)
    view_name = models.CharField(max_length=200)
    settings = models.JSONField(null=True, blank=True)


class Dashboard(TimeStampedModel):
    slug = models.SlugField(unique=True)
    slug_alias = models.SlugField(blank=True, null=True)  # used if the slug changes
    name = models.CharField(max_length=200)
    display_option = models.PositiveIntegerField(
        choices=[(e.value, e.label) for e in DisplayOption if e != DisplayOption.NONE],
        default=DisplayOption.TWO_PER_ROW,
    )
    theme = models.PositiveSmallIntegerField(choices=DashboardTheme.choices, default=DashboardTheme.CLASSIC)
    # Rows, as dashboards have always been, or a grid its reports are moved and resized on (DashboardReport.grid_*).
    layout = models.PositiveSmallIntegerField(
        choices=DashboardLayout.choices,
        default=DashboardLayout.ROWS,
        help_text='Grid: drag the reports to move them and drag a corner to resize them, in edit mode.',
    )
    # How big the text of its reports is. A report on the dashboard can have its own (DashboardReport.font_size()).
    font_size_type = models.PositiveSmallIntegerField(
        choices=FontSize.choices, default=FontSize.STANDARD, verbose_name='Font size'
    )
    # The percentage of the normal size, when font_size_type is Custom.
    font_size = models.PositiveSmallIntegerField(
        default=100,
        validators=[MinValueValidator(FONT_SIZE_MIN), MaxValueValidator(FONT_SIZE_MAX)],
        verbose_name='Custom font size',
        help_text='100 is Standard.',
    )
    # Where the dashboard comes in a list of them. Dashboards made before it existed all have 0, so they keep to
    # their names until someone orders them; a new one goes last.
    order = models.PositiveSmallIntegerField(default=0)

    class Meta(TimeStampedModel.Meta):
        ordering = ('order', 'name', 'id')

    def __str__(self):
        return self.name

    def effective_theme(self, request=None):
        """Its theme: the one REPORT_BUILDER_THEME gives (for this request) if it gives one, else its own."""
        from advanced_report_builder.utils import get_forced_theme

        return get_forced_theme(request) or self.theme

    def theme_class(self, request=None):
        return DashboardTheme.css_class(self.effective_theme(request))

    def font_size_percentage(self):
        return FontSize.percentage(self.font_size_type, custom=self.font_size)

    def save(self, *args, **kwargs):
        if self._state.adding and not self.order:
            self.order = None
            self.set_order_field()
        slug_alias = self.slug
        self.make_new_slug(allow_dashes=False, on_edit=True)
        if slug_alias != self.slug:
            self.slug_alias = slug_alias
        return super().save(*args, **kwargs)


def validate_card_link_url(value):
    """A card's link goes to a page on this site or a web address: nothing else (no javascript: and the like)."""
    on_site = value.startswith('/') and not value.startswith(('//', '/\\'))
    if value and (
        any(c.isspace() or ord(c) < 32 for c in value) or not (on_site or value.startswith(('https://', 'http://')))
    ):
        raise ValidationError('Start it with / for a page on this site, or with https:// for a web address.')


class DashboardReport(TimeStampedModel):
    dashboard = models.ForeignKey(Dashboard, on_delete=models.CASCADE)
    order = models.PositiveSmallIntegerField()
    report = models.ForeignKey(Report, on_delete=models.CASCADE)
    top = models.BooleanField(default=False)
    name_override = models.CharField(max_length=200, blank=True, null=True)
    display_option = models.PositiveIntegerField(choices=DisplayOption.choices, default=DisplayOption.NONE)
    size = models.PositiveIntegerField(choices=DisplaySizeOption.choices, default=DisplaySizeOption.STANDARD)
    show_versions = models.BooleanField(default=True)
    report_query = models.ForeignKey(ReportQuery, blank=True, null=True, on_delete=models.CASCADE)
    show_options = models.BooleanField(default=True)
    options = models.JSONField(null=True, blank=True)
    # A link at the foot of its card, to where its numbers come from (a list, a board...). Only shown with both.
    # Where its box is on a Grid dashboard, in grid columns and rows. Blank until it's moved or resized: until then it's
    # placed as it is in Rows. Kept when the dashboard goes back to Rows.
    grid_x = models.PositiveSmallIntegerField(null=True, blank=True)
    grid_y = models.PositiveSmallIntegerField(null=True, blank=True)
    grid_w = models.PositiveSmallIntegerField(null=True, blank=True)
    grid_h = models.PositiveSmallIntegerField(null=True, blank=True)
    link_text = models.CharField(max_length=100, blank=True, default='', help_text='Such as "Open the lead board".')
    link_url = models.CharField(
        max_length=500,
        blank=True,
        default='',
        validators=[validate_card_link_url],
        help_text='A page on this site (starting with /) or a web address (starting with https://).',
    )

    def has_card_link(self):
        """Its card shows its link only with both its text and an address that passes the check again here: a row
        written without the form (fixtures, an import) never got it."""
        if not (self.link_text and self.link_url):
            return False
        try:
            validate_card_link_url(self.link_url)
        except ValidationError:
            return False
        return True

    def in_grid(self):
        return self.dashboard.layout == DashboardLayout.GRID

    def shown_as_tile(self):
        """Drawn bare, without its card's header (title and buttons): a report along the top of a Rows dashboard. A
        Grid dashboard has no top (its Top switch is hidden): there every single value is a tile, its title beside
        its number, and everything else keeps its card."""
        if self.in_grid():
            return self.report.instance_type == 'singlevaluereport'
        return self.top

    def font_size(self):
        """The size of this report's text, as a percentage: its own if it has one, or the dashboard's."""
        options = self.options or {}
        size_type = options.get('font_size_type')
        if size_type:
            return FontSize.percentage(size_type, custom=options.get('font_size'))
        return self.dashboard.font_size_percentage()

    def own_top_width(self):
        """The columns a report put at the top takes on a Grid by a width of its own, or None to share the row evenly
        with the others there, as a row of single values does."""
        if self.report.instance_type in GRID_FIT_TYPES or not self.display_option:
            return None
        width = GRID_COLUMNS // self.display_option
        return min(GRID_COLUMNS, width * 2) if self.size == DisplaySizeOption.LARGE else width

    def get_class(self, extra_class_name=None):
        if self.display_option != DisplayOption.NONE:
            display_value = self.display_option
        else:
            display_value = self.dashboard.display_option

        class_names = DisplayOption.css_class(display_value, double=self.size == DisplaySizeOption.LARGE)

        if extra_class_name:
            class_names += f' {extra_class_name}'

        return class_names

    def save(self, *args, **kwargs):
        self.set_order_field(extra_filters={'dashboard': self.dashboard, 'top': self.top})
        return super().save(*args, **kwargs)

    class Meta:
        ordering = ['order']
