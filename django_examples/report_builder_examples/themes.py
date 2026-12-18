"""The example's REPORT_BUILDER_THEME: a function, so the theme is decided in code for each request.

Here it's whatever was picked in the menu's Theme dropdown, kept in the session (set_theme). A project would decide it
its own way: a company's option in the database, the user's preference, a feature flag.
"""

from django.http import HttpResponseRedirect
from django.utils.http import url_has_allowed_host_and_scheme

SESSION_KEY = 'report_builder_theme'
# What the Theme dropdown offers: '' leaves each dashboard to choose its own.
CHOICES = (('', 'Each dashboard chooses'), ('modern', 'Modern everywhere'), ('classic', 'Classic everywhere'))


def theme_for_request(request):
    """Called by advanced_report_builder for each page: 'modern', 'classic', or None for the dashboard's own."""
    if request is None:
        return None
    return request.session.get(SESSION_KEY) or None


def set_theme(request, theme):
    """Pick the theme for this session, then go back to the page it was picked on."""
    if theme in dict(CHOICES):
        request.session[SESSION_KEY] = theme
    back = request.GET.get('next', '/')
    if not url_has_allowed_host_and_scheme(back, allowed_hosts={request.get_host()}):
        back = '/'
    return HttpResponseRedirect(back)
