"""A custom report: one the project draws with a view and template of its own, picked by name from the views it has
told the assistant about (the host's ``custom_views``). A view that draws a report type's rows takes filters and
versions on that type, as any report does; one that does not takes neither.
"""

from advanced_report_builder.ai.common import _catalogue_for
from advanced_report_builder.ai.kinds.base import ReportKind, _save_queries
from advanced_report_builder.models import CustomReport


class CustomKind(ReportKind):
    kind = 'custom'
    instance_type = 'customreport'
    label = 'a custom report'
    plural = 'custom reports'
    description = "the project's own view of something, picked from its custom_views"
    #: Rebuilt (replaces) rather than changed.
    editable = False
    has_columns = False
    has_options = False
    needs_report_type = False
    schema = {
        'view': {
            'type': ['string', 'null'],
            'description': "custom: which of the project's custom views draws it (find_report_types lists them).",
        }
    }

    def resolve_new(self, report, catalogue, where, errors, catalogues=None):
        from advanced_report_builder.ai.host import get_host

        catalogues = {} if catalogues is None else catalogues
        views = get_host().custom_views()
        view = report.get('view')
        if view not in views:
            listed = ', '.join(views) or 'none: the project has told the assistant of no custom views'
            errors.append(f'{where}: view must be one of the custom views ({listed}).')
            return {'kind': self.kind, 'name': '', 'catalogue': None, 'view': None, 'query': None, 'versions': []}
        slug = views[view].get('report_type')
        if slug:
            if catalogue is not None and catalogue.report_type.slug != slug:
                errors.append(f'{where}: the {view} view draws {slug}, not {catalogue.report_type.slug}.')
            catalogue = _catalogue_for(slug, catalogues, where, errors)
        else:
            catalogue = None
            for key in ('filters', 'versions', 'columns'):
                if report.get(key):
                    errors.append(f'{where}: the {view} view draws no report type, so it takes no {key}.')
        if catalogue is None:
            resolved = super().resolve_new(
                {**report, 'filters': [], 'versions': [], 'columns': []}, _NoCatalogue(), where, errors
            )
            resolved['catalogue'] = None
        else:
            resolved = super().resolve_new(report, catalogue, where, errors, catalogues)
        resolved['view'] = view
        return resolved

    def build(self, spec, name, note, number=0):
        report = CustomReport.objects.create(
            name=name,
            notes=note,
            view_name=spec['view'],
            report_type=spec['catalogue'].report_type if spec['catalogue'] else None,
        )
        _save_queries(report, spec)
        return report

    def read(self, report, typed):
        return {'view': typed.view_name}


class _NoCatalogue:
    """Stands in for a catalogue where a view draws no report type: no filters and no versions are given to check."""
