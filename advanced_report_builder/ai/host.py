"""What the report assistant's helpers need from the project they run in.

The helpers (:mod:`.catalogue`, :mod:`.plan`, :mod:`.builder`, :mod:`.verify`) know only the report builder. Who
may see which reports, how a report is drawn at a URL, the financial year, what a replacement carries over from
the report it replaces and how a changed report is put back: those are the project's, and come from a
:class:`ReportAssistantHost`.

The defaults suit a project with no rules of its own: everyone sees every report and dashboard, data is narrowed
by ``ADVANCED_REPORT_BUILDER_RESTRICT_QUERYSET`` when that is set, and a changed report is put back from a copy of
its own rows. A project with more subclasses it and names the subclass in ``ADVANCED_REPORT_BUILDER_AI_HOST``::

    ADVANCED_REPORT_BUILDER_AI_HOST = 'myproject.reports.ReportAssistantHost'

The setting may also be the class itself, or an instance.
"""

import hashlib
import json
from functools import cache

from django.conf import settings
from django.core import serializers
from django.urls import reverse
from django.utils.module_loading import import_string

from advanced_report_builder.filter_query import FilterQueryMixin
from advanced_report_builder.models import Dashboard, DashboardReport, Report, ReportOption, ReportQuery
from advanced_report_builder.restrict import get_restrict_hook


class ReportAssistantHost:
    #: The URL name of the page that draws one report from its slug, e.g. ``'reports:view_report'``; None for
    #: ``REPORT_BUILDER_DETAIL_URL_NAME``. The render check requests each built report there; override
    #: :meth:`report_url` for a page that takes more.
    report_url_name = None
    #: The User-Agent the render check sends.
    user_agent = 'Report assistant'
    #: What the report page answers when it will not show the person a report -- signed out, or refused. The
    #: render check then stops: no change to the plan would get past it. A 404 is not among them, as a report
    #: that is not there answers that too.
    refused_statuses = (301, 302, 401, 403)
    #: The FilterQueryMixin filters are applied through, which gives the financial year.
    filter_query_class = FilterQueryMixin

    # --- What the person may see ---------------------------------------------------------------------
    def visible_reports(self, user):
        """The reports ``user`` may find, read, change and replace."""
        return Report.objects.all()

    def visible_dashboards(self, user):
        """The dashboards ``user`` may add reports to and lay out."""
        return Dashboard.objects.all()

    def queryset(self, model):
        """The rows of ``model`` the assistant may look at to count, list values and check sizes: the project's
        ``ADVANCED_REPORT_BUILDER_RESTRICT_QUERYSET`` hook applied, with no request (a run has none)."""
        queryset = model._default_manager.all()
        hook = get_restrict_hook()
        return hook(queryset, None) if hook else queryset

    # --- Filters --------------------------------------------------------------------------------------
    def filter_query(self):
        return self.filter_query_class()

    def financial_month(self):
        """The month the financial year starts in, as the project's report pages read it."""
        return self.filter_query().get_financial_month()

    # --- Links ----------------------------------------------------------------------------------------
    def default_link(self, links):
        """The link column a table, card or entry opens when the plan gives none: one of ``links``, the report type's
        link fields (never empty). The record's own, else the nearest thing it belongs to: a row's company is a better
        link than its company's account manager. Override it where rows are better opened by something further off."""
        if 'link' in links:
            return 'link'
        return min(links, key=lambda key: (key.count('__'), len(key)))

    # --- Building -------------------------------------------------------------------------------------
    def carry_over(self, old_report, report):
        """Give ``report``, built to take ``old_report``'s place on a dashboard, what goes with that place: its tags
        here. A project with permissions of its own on reports carries those over too, or anyone could open it."""
        report.report_tags.set(old_report.report_tags.all())

    # --- Changing a report in place, and putting it back ------------------------------------------------
    def _rows(self, report):
        """The rows a change in place touches: the report, its own kind's row, its queries and its options."""
        report = Report.objects.get(pk=report.pk)
        typed = getattr(report, report.instance_type)
        return [report, typed, *report.reportquery_set.order_by('pk'), *report.reportoption_set.order_by('pk')]

    def snapshot(self, report):
        """Everything needed to put ``report`` back as it is now (see :meth:`restore`)."""
        return {
            'report_id': report.pk,
            'name': report.name,
            'payload': json.loads(serializers.serialize('json', self._rows(report))),
            # Its options are in it: one taken before they were has none, and must not take them all off.
            'options': True,
        }

    #: Changed on every save, by anyone, without changing the report: left out of a fingerprint.
    FINGERPRINT_IGNORED = ('version', 'modified', 'created')

    def _owned_rows(self, report):
        """Every other row that is part of ``report``: its options, its queries' orders, and its kind's own rows --
        a calendar's data sets, a kanban's lanes, a multi value's cells. Not snapshotted (a change in place never
        touches them), but a fingerprint covers them, so that a report edited there since is seen to be someone's."""
        rows = self._rows(report)
        seen = {(type(row), row.pk) for row in rows}
        owned = []
        for row in rows:
            for relation in row._meta.related_objects:
                if not relation.one_to_many or relation.related_model in (ReportQuery, DashboardReport):
                    continue
                for child in relation.related_model._default_manager.filter(**{relation.field.name: row}).order_by(
                    'pk'
                ):
                    if (type(child), child.pk) not in seen:
                        seen.add((type(child), child.pk))
                        owned.append(child)
        return owned

    def fingerprint(self, report):
        """A digest of ``report`` and every row that is part of it, but for what every save changes."""
        rows = json.loads(serializers.serialize('json', self._rows(report) + self._owned_rows(report)))
        for row in rows:
            for field in self.FINGERPRINT_IGNORED:
                row['fields'].pop(field, None)
        return hashlib.sha256(json.dumps(rows, sort_keys=True, default=str).encode('utf-8')).hexdigest()

    def snapshot_query_names(self, saved):
        """The names of the queries a :meth:`snapshot` holds."""
        return [
            row['fields']['name'] for row in saved['payload'] if row['model'] == 'advanced_report_builder.reportquery'
        ]

    def restore(self, saved, query_ids=None):
        """Put a report back from its :meth:`snapshot`: its rows as they were, and any query added since deleted.

        The queries keep their ids, so the dashboard slots pinned to them stay pinned. ``query_ids`` is for a
        project whose own snapshots re-create queries: it maps each old id to its new one. Nothing is re-created
        here, so it is left as it is. Returns whether there was a report to put back."""
        if not Report.objects.filter(pk=saved['report_id']).exists():
            return False
        rows = list(serializers.deserialize('json', json.dumps(saved['payload'])))
        kept = [row.object.pk for row in rows if isinstance(row.object, ReportQuery)]
        ReportQuery.objects.filter(report_id=saved['report_id']).exclude(pk__in=kept).delete()
        if saved.get('options'):
            kept_options = [row.object.pk for row in rows if isinstance(row.object, ReportOption)]
            ReportOption.objects.filter(report_id=saved['report_id']).exclude(pk__in=kept_options).delete()
        for row in rows:
            row.save()
        return True

    # --- Custom reports -------------------------------------------------------------------------------
    def custom_views(self):
        """The custom report views a plan may build on: {view_name: {'description', 'report_type'}}, report_type
        the slug of the type the view draws (it then takes filters), or None. By default the
        ADVANCED_REPORT_BUILDER_AI_CUSTOM_VIEWS setting; none when it is not set, since a view is only known by name
        and nothing says what it draws."""
        views = getattr(settings, 'ADVANCED_REPORT_BUILDER_AI_CUSTOM_VIEWS', None) or {}
        return {
            name: {'description': view.get('description', ''), 'report_type': view.get('report_type')}
            for name, view in views.items()
        }

    # --- Drawing --------------------------------------------------------------------------------------
    def report_url(self, report, query=None):
        """Where ``report`` is drawn, showing ``query`` (one of its versions) when given."""
        url_name = self.report_url_name or getattr(settings, 'REPORT_BUILDER_DETAIL_URL_NAME', '')
        if not url_name:
            raise NotImplementedError(
                'Set REPORT_BUILDER_DETAIL_URL_NAME (or report_url_name on the ADVANCED_REPORT_BUILDER_AI_HOST '
                'class) so the report assistant can draw the reports it builds.'
            )
        slug = report.slug if query is None else f'pk-{report.slug}-query{report.pk}-{query.pk}'
        return reverse(url_name, kwargs={'slug': slug})


@cache
def _configured():
    host = getattr(settings, 'ADVANCED_REPORT_BUILDER_AI_HOST', None) or ReportAssistantHost
    if isinstance(host, str):
        host = import_string(host)
    return host() if isinstance(host, type) else host


def get_host():
    """The project's :class:`ReportAssistantHost`, made once."""
    return _configured()


def reset_host():
    """Forget the host made from the setting: for tests that change it."""
    _configured.cache_clear()
