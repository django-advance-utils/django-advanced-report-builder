from crispy_forms.layout import HTML, Div
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django_modals.helper import modal_button_method

from advanced_report_builder.models import DashboardReport, MultiValueReport, Report
from advanced_report_builder.permissions import EditReportsPermissionMixin, modal_permitted

# How long a draft is kept: its editor is open for minutes, not days.
DRAFT_LIFETIME = timezone.timedelta(days=1)


def delete_abandoned_drafts():
    """Delete the drafts left a day: their editor closed without Save or Cancel (the browser or tab closed, say), so
    nothing else would. One put on a dashboard with Add Report is no longer a draft; one on two dashboards is kept.
    Run as a new draft is made, and by "python manage.py delete_abandoned_drafts". Returns how many it deleted."""
    abandoned = Report.objects.filter(draft=True, created__lt=timezone.now() - DRAFT_LIFETIME)
    deleted = 0
    for report in abandoned:
        if report.dashboardreport_set.values('dashboard_id').distinct().count() > 1:
            continue
        # A multi value's default cell style is one of its own, and protected: let go of it first.
        MultiValueReport.objects.filter(pk=report.pk).update(default_multi_cell_style=None)
        report.delete()
        deleted += 1
    return deleted


class DraftFlowMixin(EditReportsPermissionMixin):
    """A new report's editor, with one Save. What belongs to a saved report (a version, a single value's option, a
    kanban's lane, a calendar's data set, a multi value's cell style...) can be added before it has been: its Add
    button saves the report first, just as Save would (its form checked, its errors shown if it has any), as a draft.
    The editor reopens on it (draft-<check> in its slug) and opens that button's editor on top (then-<button>). Save
    there keeps it; Cancel or the x throws the draft away (button_discard_draft), as if it had never been started.
    Save on a new report that has had nothing added finishes in one go (finish_save).

    child_editors: {button: (url name, slug key)}, for an editor that opens another for its report's parts, at
    <url name> with slug <slug key>-<report id>: its button_<button> calls open_child_editor(button), and its form
    shows child_editor_button(button, ...) on a new report."""

    child_editors = {}
    then_buttons = ()

    def get_then_buttons(self):
        return (*self.then_buttons, *self.child_editors)

    # {then button: url name of the editor it opens}, for a then button that isn't a child editor's: checked as a
    # child editor's is, before a draft's made for it.
    then_editors = {}

    def get_form(self, *args, **kwargs):
        form = super().get_form(*args, **kwargs)
        if (
            self.request.method == 'POST'
            and getattr(form, 'instance', None) is not None
            and hasattr(form.instance, 'draft')
        ):
            # Its Save keeps it: no longer a draft. A save for a part to be added (save_then) marks it one again.
            form.instance.draft = False
        return form

    def save_then(self, button):
        url_name = self.child_editors[button][0] if button in self.child_editors else self.then_editors.get(button)
        if url_name and not modal_permitted(self.request, url_name):
            raise PermissionDenied  # before a draft's made for it
        form = self.get_form()
        # A name isn't needed yet: a draft not given one is called "New <its type>" (shown as it reopens, to change).
        if 'name' in form.fields:
            form.fields['name'].required = False
        if not form.is_valid():
            return self.form_invalid(form)
        if 'name' in form.fields and not form.cleaned_data.get('name'):
            form.instance.name = f'New {form.instance.report_type_label}'
        self._then = button
        if not form.instance.pk:
            form.instance.draft = True
            delete_abandoned_drafts()
        return self.form_valid(form)

    # How long a draft can be thrown away for: a draft's editor is open for minutes, not days.
    draft_lifetime = DRAFT_LIFETIME

    @staticmethod
    def draft_check(report_id, user_id):
        """In a draft's slug: only the user who made the draft can throw it away, not a slug made up for any
        report."""
        return salted_hmac('advanced_report_builder.draft', f'{report_id}:{user_id}').hexdigest()[:20]

    def is_draft(self):
        report_id = getattr(getattr(self, 'object', None), 'id', None)
        draft = self.slug.get('draft')
        return bool(report_id and draft) and constant_time_compare(
            draft, self.draft_check(report_id, self.request.user.pk)
        )

    def may_discard_draft(self):
        """Still a draft: made by this user (is_draft), lately, and on no dashboard but the one it was made from. Not a
        report since saved and put to use, whose old draft slug turns up again (say from the browser's history)."""
        if not self.is_draft():
            return False
        created = getattr(self.object, 'created', None)
        if created and created < timezone.now() - self.draft_lifetime:
            return False
        elsewhere = DashboardReport.objects.filter(report_id=self.object.id)
        if self.slug.get('dashboard'):
            elsewhere = elsewhere.exclude(dashboard_id=self.slug['dashboard'])
        return not elsewhere.exists()

    def modal_redirect(self, modal_name, slug='-'):
        then = getattr(self, '_then', None)
        if then and self.object.id and 'draft-' not in slug:
            extra = f'draft-{self.draft_check(self.object.id, self.request.user.pk)}-then-{then}'
            slug = f'{slug}-{extra}' if slug != '-' else extra
        return super().modal_redirect(modal_name, slug=slug)

    def get_page_commands(self):
        commands = super().get_page_commands()
        # Only as it first opens: not when it's redrawn by a post of its own.
        if self.request.method == 'GET' and self.is_draft() and self.slug.get('then') in self.get_then_buttons():
            commands.append({'function': 'post_modal', 'button': {'button': self.slug['then']}})
        return commands

    def draft_script(self):
        """Cancel and the x on a draft's editor throw it away, before the editor closes (its only ways to close). Its
        script finds the editor by the marker beside it: jQuery runs a modal's scripts from the page's head.

        Reloading or leaving the page while a draft's editor is open would keep the draft without a word: the browser
        asks first (beforeunload), until its Save, Cancel or x is clicked. A failed Save redraws the form, marker and
        all, so the question is asked again after it."""
        return HTML(
            '<span class="arb-draft-marker d-none"></span><script>(function () {'
            "var marker = $('.arb-draft-marker').last();"
            "var modal = marker.closest('.modal');"
            'if (!window.arbDraftLeaveWarning) {'
            'window.arbDraftLeaveWarning = true;'
            "window.addEventListener('beforeunload', function (e) {"
            "var open = $('.arb-draft-marker').filter(function () { return !$(this).data('leaving'); });"
            "if (open.length) { e.preventDefault(); e.returnValue = ''; }"
            '});'
            '}'
            "modal.find('.modal-submit').on('click', function () { marker.data('leaving', true); });"
            # Cancel closes by its onclick, the x by data-dismiss: both taken off, so that it closes once discarded.
            "modal.find('.modal-cancel, [data-dismiss=\"modal\"]').removeAttr('onclick').removeAttr('data-dismiss')"
            ".on('click', function (e) {"
            'e.preventDefault();'
            "marker.data('leaving', true);"
            "django_modal.process_commands_lock([{function: 'post_modal', button: {button: 'discard_draft'}}]);"
            '});'
            '})();</script>'
        )

    def button_discard_draft(self, **_kwargs):
        if self.may_discard_draft():
            self.object.delete()
            if self.slug.get('dashboard'):
                return self.command_response('reload')
        return self.command_response('close')

    def open_child_editor(self, button):
        """The editor for one of its parts (child_editors), on top of this one: saved as a draft first if it's new."""
        if not modal_permitted(self.request, self.child_editors[button][0]):
            raise PermissionDenied  # before a draft's made for it
        if not self.object.id:
            return self.save_then(button)
        url_name, slug_key = self.child_editors[button]
        return self.command_response(
            'show_modal', modal=reverse(url_name, kwargs={'slug': f'{slug_key}-{self.object.id}'})
        )

    def child_editor_button(self, button, text, font_awesome='fa fa-plus'):
        """On a new report, in place of a link to the part's editor (there's no report for it yet): posts button. Not
        shown to someone who may not open that editor."""
        if not modal_permitted(self.request, self.child_editors[button][0]):
            return HTML('')
        return Div(HTML(modal_button_method(text, button, 'btn-primary', font_awesome)), css_class='form-buttons')

    def finish_save(self, created):
        """After Save: a draft made for a part reopens, on to that part's editor; a new report (or a draft), finished,
        goes to its page if the app has one (REPORT_BUILDER_DETAIL_URL_NAME), else reopens on itself to carry on.
        Returns True if it has said where to go."""
        url_name = getattr(settings, 'REPORT_BUILDER_DETAIL_URL_NAME', '')
        if created and getattr(self, '_then', None):
            self.modal_redirect(self.request.resolver_match.view_name, slug=f'pk-{self.object.id}-new-True')
        elif url_name and (created or self.slug.get('new')):
            self.add_command('redirect', url=reverse(url_name, kwargs={'slug': self.object.slug}))
        elif created:
            self.modal_redirect(self.request.resolver_match.view_name, slug=f'pk-{self.object.id}-new-True')
        else:
            return False
        return True
