"""A calendar's entries as the page shows them: their text is HTML, with links of its own, in every view."""

import subprocess
from datetime import date, timedelta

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

# Contracts, from one date to another: three days in the middle of this month, one day, an end before its start,
# and the last date there is, as some have for no end.
from datetime import date
from report_builder_examples.models import Contract
middle = date.today().replace(day=10)
for number, (name, end) in enumerate((
    ('Entry three days', middle.replace(day=12)), ('Entry one day', middle),
    ('Entry backwards', middle.replace(day=8)), ('Entry no end', date.max),
)):
    CalendarReport.objects.filter(name=name).delete()
    Contract.objects.create(company=company, notes=name, amount=987654300 + number, start_date=middle,
                            end_date=end)
    report = CalendarReport.objects.create(name=name, height=700)
    CalendarReportDataSet.objects.create(
        calendar_report=report, name='S', report_type=ReportType.objects.get(name='Contract'),
        start_date_field='start_date', end_date_type=1, end_date_field='end_date', display_type=3,
        heading_field='currency_amount', query_data={'condition': 'AND', 'valid': True, 'rules': [
            {'id': 'currency_amount', 'field': 'amount', 'type': 'integer', 'input': 'text', 'operator': 'equal',
             'value': 987654300 + number}]})
    print('SLUG', name, report.slug)

# Two contracts, one of them with no start date, their ends worked out from their starts.
for start in (middle, None):
    Contract.objects.create(company=company, notes='Entry no start', amount=987654390, start_date=start)
for name, ends in (
    ('Entry no start, set time', {'end_date_type': 3, 'end_duration': 3600}),
    ('Entry no start, time from a field', {'end_date_type': 2, 'end_duration_field': 'temperature'}),
):
    CalendarReport.objects.filter(name=name).delete()
    report = CalendarReport.objects.create(name=name, height=700)
    CalendarReportDataSet.objects.create(
        calendar_report=report, name='S', report_type=ReportType.objects.get(name='Contract'),
        start_date_field='start_date', display_type=3, heading_field='currency_amount', **ends,
        query_data={'condition': 'AND', 'valid': True, 'rules': [
            {'id': 'currency_amount', 'field': 'amount', 'type': 'integer', 'input': 'text', 'operator': 'equal',
             'value': 987654390}]})
    print('SLUG', name, report.slug)
"""

# Everything as it was: other tests count the companies and reports.
TEARDOWN = """
from advanced_report_builder.models import CalendarReport
from report_builder_examples.models import Company, Contract
CalendarReport.objects.filter(name__startswith='Entry ').delete()
Contract.objects.filter(notes__startswith='Entry ').delete()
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


def drawn(page):
    """The first column an entry is drawn in, and how many days it's drawn over: in a piece for each week (or month, in
    a year) it's in, each as wide as its days."""
    return page.locator('.fc-event-container:has(.fc-event)').evaluate_all(
        """cells => [
            [...cells[0].parentNode.children].slice(0, cells[0].cellIndex).reduce((sum, cell) => sum + cell.colSpan, 0),
            cells.reduce((sum, cell) => sum + cell.colSpan, 0),
        ]"""
    )


@pytest.mark.parametrize('view', ['dayGridMonth', 'year'])
@pytest.mark.parametrize(
    ('name', 'days'), [('Entry three days', 3), ('Entry one day', 1), ('Entry backwards', 1), ('Entry no end', None)]
)
def test_an_entry_is_shown_up_to_and_including_its_end_date(authenticated_page, calendars, name, days, view):
    entry(authenticated_page, calendars[name], view)
    start = date.today().replace(day=10)
    first = start.replace(day=1)
    if view == 'year':
        column, last = 9, date(start.year, 12, 31)
    else:  # six weeks, from the Sunday the 1st is in the week of
        column = start.isoweekday() % 7
        last = first + timedelta(days=41 - first.isoweekday() % 7)
    assert drawn(authenticated_page) == [column, days or (last - start).days + 1]


@pytest.mark.parametrize('view', ['dayGridMonth', 'year'])
def test_an_entry_of_an_hour_is_shown_on_its_own_day(authenticated_page, calendars, view):
    entry(authenticated_page, calendars['Entry both'], view)
    assert drawn(authenticated_page)[1] == 1


@pytest.mark.parametrize(
    'zone',
    [
        pytest.param(zone, marks=pytest.mark.browser_context_args(timezone_id=zone))
        for zone in ('America/Los_Angeles', 'Europe/London', 'Pacific/Auckland')
    ],
)
def test_a_year_is_laid_out_the_same_in_every_time_zone(authenticated_page, calendars, zone):
    page = authenticated_page
    entry(page, calendars['Entry three days'], 'year')
    assert page.evaluate('Intl.DateTimeFormat().resolvedOptions().timeZone') == zone
    year = date.today().year
    # Each day in its month's row and its own column, and a number and weekday that say so.
    days = page.evaluate(
        """() => [...document.querySelectorAll('.fc-day-grid .fc-row')].flatMap((row, month) =>
            [...row.querySelectorAll('.fc-day[data-date]')].map(cell => [cell.dataset.date, month, cell.cellIndex]))"""
    )
    every = [date(year, 1, 1) + timedelta(days=n) for n in range((date(year + 1, 1, 1) - date(year, 1, 1)).days)]
    assert days == [[day.isoformat(), day.month - 1, day.day - 1] for day in every]
    labels = page.locator('.fc-day-top[data-date]').evaluate_all('cells => cells.map(cell => cell.innerText.trim())')
    assert labels == [f'{day:%a}'[:2] + str(day.day) for day in every]
    months = [text.strip() for text in page.locator('.fc-row-monthname').all_inner_texts()]
    assert months == [f'{date(year, month, 1):%b}' for month in range(1, 13)]
    # The entry on its own days, in this month's row.
    assert drawn(page) == [9, 3]
    rows = page.locator('.fc-day-grid .fc-row').evaluate_all(
        "rows => rows.map(row => !!row.querySelector('.fc-event'))"
    )
    assert rows.index(True) == date.today().month - 1 and sum(rows) == 1


@pytest.mark.parametrize('name', ['Entry no start, set time', 'Entry no start, time from a field'])
def test_a_record_with_no_start_date_is_left_off(authenticated_page, calendars, name):
    page = authenticated_page
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto(f'{BASE_URL}/report/{calendars[name]}/')
    page.wait_for_load_state('networkidle')
    assert 'unsupported operand' not in page.locator('body').inner_text()
    # The other record is still there, on its own day.
    entry(page, calendars[name])
    assert page.locator('.fc-event').count() == 1
    assert drawn(page) == [date.today().replace(day=10).isoweekday() % 7, 1]
    assert errors == []
