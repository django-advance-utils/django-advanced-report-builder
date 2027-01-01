"""Who may edit reports, as opposed to only look at them and lay out their dashboards.

Each editor (a modal) asks the app's DJANGO_ADVANCED_PERMISSION_CHECK about itself, by its url name, as every modal
does. Every one that makes or changes a report (its own editor, a version, a field, a lane, a data set, a cell...)
also asks about one name for them all, EDIT_REPORTS_PERMISSION: refuse that and they're all refused, without listing
each. The dashboard's own quick edits (its settings, a report's settings on it, adding a report already made, moving
and resizing) don't ask it, so stay open.

A refused editor isn't offered: menu items to it are hidden (its view_permission), and so are the buttons the report
builder makes for it (modal_permitted)."""

from django.urls import NoReverseMatch, resolve, reverse
from django_modals.permissions import is_permitted

EDIT_REPORTS_PERMISSION = 'advanced_report_builder:edit_reports'


def may_edit_reports(request):
    """Whether the app lets this user make or change reports at all (EDIT_REPORTS_PERMISSION)."""
    return is_permitted(request, 'modal', EDIT_REPORTS_PERMISSION)


class EditReportsPermissionMixin:
    """For a modal that makes or changes a report: refused, and not offered, to someone who may not edit reports.

    The fields and filters of QueryBuilderModalBase suit more than reports: one of an app's own that edits something
    else sets ``edits_reports = False``, and asks only about itself."""

    edits_reports = True

    @classmethod
    def view_permission(cls, request, menu_item):
        return (not cls.edits_reports or may_edit_reports(request)) and super().view_permission(request, menu_item)

    def modal_permission(self):
        return (not self.edits_reports or may_edit_reports(self.request)) and super().modal_permission()


def modal_permitted(request, url_name):
    """Whether this user may open the modal at url_name (one taking a slug): the check a menu item to it makes, its
    own permission and, for one that edits reports, EDIT_REPORTS_PERMISSION."""
    try:
        view_class = resolve(reverse(url_name, kwargs={'slug': '-'})).func.view_class
    except NoReverseMatch:
        return False  # a name that isn't a modal here (mistyped, say): not offered
    except AttributeError:
        return True  # a function view: no permission of its own to ask
    if getattr(view_class, 'edits_reports', False) and not may_edit_reports(request):
        return False
    permission_checked = getattr(view_class, 'permission_checked', None)
    if permission_checked is None or not permission_checked():
        return True
    return is_permitted(request, 'modal', view_class.permission_name or url_name, view_class)
