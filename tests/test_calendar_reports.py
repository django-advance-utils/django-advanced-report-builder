"""A calendar's entries as the page shows them: their text is HTML, with links of its own, in every view."""

import subprocess

import pytest
from conftest import BASE_URL, _get_compose_cmd

SETUP = """
from django.utils import timezone
from advanced_report_builder.models import *
from report_builder_examples.models import Company
Company.objects.filter(name__startswith='Entry &').delete()
company = Company.objects.create(name='Entry & <i>Co</i>')
own = '{"condition": "AND", "valid": true, "rules": [{"id": "name", "field": "name", "type": "string", ' + \\
    '"input": "text", "operator": "begins_with", "value": "Entry &"}]}'
import json
for name, display, text in (
    ('Entry both', 1, 'Name: <b>{{ name }}</b><br>Open: {{ collink_2 }}'),
    ('Entry text only', 2, 'Only <b>{{ name }}</b>'),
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
    print('SLUG', name, report.slug)
print('PK', company.pk)
"""

VIEWS = ('dayGridMonth', 'timeGridWeek', 'timeGridDay', 'listWeek')


@pytest.fixture(scope='module')
def calendars():
    command = [*_get_compose_cmd(), 'exec', '-T', 'django_report_builder', 'python', 'manage.py', 'shell', '-c', SETUP]
    out = subprocess.run(command, check=True, capture_output=True, text=True).stdout.splitlines()
    slugs = {line.rpartition(' ')[0][5:]: line.rpartition(' ')[2] for line in out if line.startswith('SLUG ')}
    return slugs, next(line.split()[1] for line in out if line.startswith('PK '))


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
    slugs, pk = calendars
    found = entry(authenticated_page, slugs['Entry both'], view)
    # The markup of the text is markup; that of a value in it is text.
    assert found.locator('b').inner_text() == 'Entry & <i>Co</i>'
    assert found.locator('i.fa-building').count() == 1
    assert '<br>' not in found.inner_text()
    assert errors == []


def test_a_link_in_the_text_goes_where_it_says(authenticated_page, calendars):
    slugs, pk = calendars
    link = entry(authenticated_page, slugs['Entry both']).locator('b ~ a')
    # Away from where the entry itself goes.
    link.evaluate("link => { link.href = '/dashboards/#from-the-text'; }")
    link.click()
    authenticated_page.wait_for_url('**/dashboards/#from-the-text')


def test_text_shown_without_a_heading_is_html_too(authenticated_page, calendars):
    slugs, _ = calendars
    found = entry(authenticated_page, slugs['Entry text only'])
    assert found.locator('b').inner_text() == 'Entry & <i>Co</i>'
    assert '<b>' not in found.inner_text()


def test_text_saved_as_plain_lines_keeps_them(authenticated_page, calendars):
    slugs, _ = calendars
    lines = entry(authenticated_page, slugs['Entry lines']).inner_text().splitlines()
    assert 'Two' in [line.strip() for line in lines]
