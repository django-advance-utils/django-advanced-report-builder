"""A calendar's entries as the page shows them: their text is HTML, with links of its own, in every view."""

import subprocess

import pytest
from conftest import BASE_URL, _get_compose_cmd

SETUP = """
from django.utils import timezone
from advanced_report_builder.models import *
from report_builder_examples.models import Company
company = Company.objects.order_by('pk').first()
print('WAS', company.pk, company.name, company.created.isoformat(), sep='|')
# Midday today, for the week, day and list views (late on, they would run into tomorrow);
# update(), as saving would leave created as it is.
Company.objects.filter(pk=company.pk).update(name='Entry & <i>Co</i>', created=timezone.now().replace(hour=12))
own = '{"condition": "AND", "valid": true, "rules": [{"id": "name", "field": "name", "type": "string", ' + \\
    '"input": "text", "operator": "begins_with", "value": "Entry &"}]}'
import json
for name, display, text in (
    ('Entry both', 1, 'Name: <b>{{ name }}</b><br>Open: {{ collink_2 }}'),
    ('Entry text only', 2, 'Only <b>{{ name }}</b>'),
    ('Entry many', 1, 'One<br>Two<br>Three<br>Four<br>Five<br>Six'),
    ('Entry lines', 1, 'One: {{ name }}\\nTwo'),
):
    CalendarReport.objects.filter(name=name).delete()
    report = CalendarReport.objects.create(name=name, height=700)
    kind = ReportType.objects.get(name='Company')
    lines = CalendarReportDescription.objects.create(
        calendar_report=report, report_type=kind, name='T', description=text)
    CalendarReportDataSet.objects.create(
        calendar_report=report, name='S', report_type=kind, start_date_field='date_created', end_date_type=3,
        end_duration=3600, display_type=display, heading_field='name', link_field='collink_1',
        calendar_report_description=lines, query_data=json.loads(own))
    if name == 'Entry many':  # five of them, on the one day
        for entries in list(report.calendarreportdataset_set.all()) * 4:
            entries.pk = None
            entries.save()
    print('SLUG', name, report.slug)
"""

# Everything as it was: other tests count the companies and reports.
TEARDOWN = """
from advanced_report_builder.models import CalendarReport
from report_builder_examples.models import Company
CalendarReport.objects.filter(name__in=['Entry both', 'Entry text only', 'Entry many', 'Entry lines']).delete()
Company.objects.filter(pk={pk!r}).update(name={name!r}, created={created!r})
"""

VIEWS = ('dayGridMonth', 'timeGridWeek', 'timeGridDay', 'listWeek')


def in_app(code):
    """Run ``code`` in the app's shell: the lines it prints."""
    command = [*_get_compose_cmd(), 'exec', '-T', 'django_report_builder', 'python', 'manage.py', 'shell', '-c', code]
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout.splitlines()


@pytest.fixture(scope='module')
def calendars():
    out = in_app(SETUP)
    _, pk, name, created = next(line for line in out if line.startswith('WAS|')).split('|')
    yield {line.rpartition(' ')[0][5:]: line.rpartition(' ')[2] for line in out if line.startswith('SLUG ')}
    in_app(TEARDOWN.format(pk=int(pk), name=name, created=created))


def entry(page, slug, view='dayGridMonth'):
    page.goto(f'{BASE_URL}/report/{slug}/')
    page.wait_for_load_state('networkidle')
    page.click(f'.fc-{view}-button')
    found = page.locator('.fc-event, .fc-list-item').first
    found.wait_for()
    return found


@pytest.mark.parametrize('view', VIEWS)
def test_an_entrys_text_is_html_in_every_view(authenticated_page, calendars, view):
    errors = []
    authenticated_page.on('pageerror', lambda error: errors.append(str(error)))
    found = entry(authenticated_page, calendars['Entry both'], view)
    # The markup of the text is markup; that of a value in it is text.
    assert found.locator('b').inner_text() == 'Entry & <i>Co</i>'
    assert found.locator('i.fa-building').count() == 1
    assert '<br>' not in found.inner_text()
    assert errors == []


def test_a_link_in_the_text_goes_where_it_says(authenticated_page, calendars):
    link = entry(authenticated_page, calendars['Entry both']).locator('b ~ a')
    # Away from where the entry itself goes.
    link.evaluate("link => { link.href = '/dashboards/#from-the-text'; }")
    link.click()
    authenticated_page.wait_for_url('**/dashboards/#from-the-text')


def test_text_shown_without_a_heading_is_html_too(authenticated_page, calendars):
    found = entry(authenticated_page, calendars['Entry text only'])
    assert found.locator('b').inner_text() == 'Entry & <i>Co</i>'
    assert '<b>' not in found.inner_text()


def test_text_saved_as_plain_lines_keeps_them(authenticated_page, calendars):
    lines = entry(authenticated_page, calendars['Entry lines']).inner_text().splitlines()
    assert 'Two' in [line.strip() for line in lines]


def test_a_day_with_many_tall_entries_leads_to_them_all(authenticated_page, calendars):
    entry(authenticated_page, calendars['Entry many'])
    shown = authenticated_page.locator('.fc-event:visible')
    # Whole, though each is as tall as a day of the month would be.
    assert 'Six' in shown.first.inner_text()
    more = authenticated_page.locator('.fc-more')
    more.scroll_into_view_if_needed()
    more.click()
    assert authenticated_page.locator('.fc-more-popover .fc-event').count() == 5
