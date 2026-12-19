"""Browser tests for the dashboard features: what only a browser shows (the Modern tiles' layout, chart fonts that
follow the font size, the icon list's icons) and the flows through the modals (Add Report's Other..., the Theme menu).
The server's side of them is tested in report_builder_examples/test_dashboard_features.py."""

import subprocess

import pytest
from conftest import BASE_URL, _get_compose_cmd
from playwright.sync_api import expect


@pytest.fixture(scope='module', autouse=True)
def sample_dashboards(reset_database):
    """The two sample commands' dashboards: "Sales & Traffic" and "Tile styles" (Modern) / "Tile styles (Classic)"."""
    for command in ('create_sample_dashboard', 'create_tile_styles_dashboard'):
        subprocess.run(
            [*_get_compose_cmd(), 'exec', '-T', 'django_report_builder', 'python', 'manage.py', command],
            check=True,
            capture_output=True,
        )


def open_page(page, path):
    page.goto(f'{BASE_URL}{path}')
    page.wait_for_load_state('networkidle')


def modal_ready(page, title):
    """Wait until the modal titled so has opened and finished loading: a button pressed while it's still fading in
    can be lost."""
    page.locator('.modal.show', has_text=title).first.wait_for(state='visible')
    page.wait_for_load_state('networkidle')
    page.wait_for_timeout(500)


def test_the_modern_tiles_are_laid_out_as_their_styles_say(authenticated_page):
    page = authenticated_page
    open_page(page, '/dashboards/tile_styles/')
    expect(page.locator('.arb-dashboard.arb-theme-modern')).to_be_visible()
    # Icon with badge: the number sits on the icon as a badge.
    badge = page.locator('.arb-style-icon_badge .arb-tile-body h1').first
    expect(badge).to_be_visible()
    assert badge.evaluate('h => getComputedStyle(h).position') == 'absolute'
    # Progress: a bar, filled part way, and its caption.
    expect(page.locator('.arb-style-progress .arb-tile-bar-fill')).to_be_visible()
    expect(page.locator('.arb-style-progress .arb-tile-caption')).to_contain_text(' of ')
    # Segments: one part for each temperature.
    expect(page.locator('.arb-style-segments .arb-tile-segments > div')).to_have_count(3)


def chart_tick_sizes(page):
    """The x axis tick font size of every chart this page's Chart.js knows."""
    return page.evaluate(
        """() => Array.from(document.querySelectorAll('canvas')).map(c => Chart.getChart(c))
            .filter(Boolean).map(chart => chart.options.scales.x.ticks.font.size)"""
    )


def set_dashboard_font_size(page, slug, label):
    """In the dashboard's own Edit (the first button group's, not a tile's)."""
    open_page(page, f'/dashboards/edit/{slug}/')
    page.locator('.btn-group').first.get_by_text('Edit', exact=True).click()
    modal_ready(page, 'Font size')
    page.locator('#id_font_size_type').select_option(label=label)
    page.locator('.modal.show .modal-submit').click()
    page.wait_for_load_state('networkidle')
    open_page(page, f'/dashboards/{slug}/')


def test_a_charts_fonts_follow_the_dashboards_font_size(authenticated_page):
    page = authenticated_page
    set_dashboard_font_size(page, 'sales_traffic', 'Standard')
    standard = chart_tick_sizes(page)
    assert standard
    set_dashboard_font_size(page, 'sales_traffic', 'Large')
    assert chart_tick_sizes(page) == pytest.approx([size * 1.25 for size in standard])


def test_the_icon_list_shows_each_icon(authenticated_page):
    page = authenticated_page
    open_page(page, '/dashboards/edit/tile_styles/')
    tile = page.locator('.dashboard-tile-editable').filter(has_text='in payments')
    tile.locator('.dashboard-tile-buttons').get_by_text('Edit').click()
    modal_ready(page, 'Edit the report')
    page.get_by_text('Edit the report').click()
    modal_ready(page, 'Choose icon')
    expect(page.locator('#select2-id_icon_name-container i')).to_have_class('fas fa-coins')
    page.locator('#select2-id_icon_name-container').click()
    options = page.locator('#select2-id_icon_name-results li')
    expect(options.first).to_be_visible()
    assert options.count() > 50
    assert page.locator('#select2-id_icon_name-results li i').count() == options.count()  # each with its icon


def test_other_makes_a_new_report_on_the_dashboard(authenticated_page):
    page = authenticated_page
    open_page(page, '/dashboards/edit/tile_styles/')
    page.get_by_role('link', name='Add Report').click()
    modal_ready(page, 'Other…')
    page.get_by_text('Other…').click()
    modal_ready(page, 'What kind of report?')
    page.locator('.modal.show').get_by_role('button', name='Single Value').click()
    modal_ready(page, 'Shared')
    expect(page.locator('#id_shared')).not_to_be_checked()  # made for a dashboard: not shared until said
    page.fill('#id_name', 'Made on the dashboard')
    page.locator('#id_report_type').select_option(label='Contract')
    page.locator('.modal-submit').click()  # one Save: there's no second step
    page.wait_for_load_state('networkidle')
    expect(page).to_have_url(f'{BASE_URL}/dashboards/edit/tile_styles/')
    expect(page.locator('.dashboard_item', has_text='Made on the dashboard')).to_be_visible()
    # Not shared, so not in the list of reports.
    open_page(page, '/')
    expect(page.locator('.dataTable').first).to_be_visible()
    expect(page.get_by_text('Made on the dashboard')).to_have_count(0)


def test_a_new_report_is_previewed_and_given_a_version_before_saving_and_cancel_throws_it_away(authenticated_page):
    page = authenticated_page
    open_page(page, '/dashboards/edit/tile_styles/')
    page.get_by_role('link', name='Add Report').click()
    modal_ready(page, 'Other…')
    page.get_by_text('Other…').click()
    modal_ready(page, 'What kind of report?')
    page.locator('.modal.show').get_by_role('button', name='Single Value').click()
    modal_ready(page, 'Shared')
    page.fill('#id_name', 'Drafted on the dashboard')
    page.locator('#id_report_type').select_option(label='Contract')
    # Its preview, before it has been saved.
    expect(page.locator('#arb-report-preview-body')).to_contain_text('Drafted on the dashboard', timeout=10000)
    page.locator('.modal.show').get_by_text('Add Query Version').click()
    modal_ready(page, 'New Report Query')
    version = page.locator('.modal.show').last
    version.locator('#id_name').fill('Its version')
    version.locator('.modal-submit').click()
    page.wait_for_load_state('networkidle')
    expect(page.locator('.modal.show')).to_have_count(1)
    expect(page.locator('.modal.show')).to_contain_text('Its version')
    # Reloading or leaving now would keep the draft: the browser asks first.
    asks = (
        "() => { var e = new Event('beforeunload', {cancelable: true});"
        ' window.dispatchEvent(e); return e.defaultPrevented; }'
    )
    assert page.evaluate(asks)
    dialogs = []
    page.on('dialog', lambda dialog: (dialogs.append(dialog.type), dialog.accept()))
    # Cancel: the draft (saved only so the version could be added) is thrown away, and so is its tile.
    page.locator('.modal.show .modal-cancel').click()
    page.wait_for_load_state('networkidle')
    expect(page.locator('.modal.show')).to_have_count(0)
    # Once it's been thrown away (the dashboard reloads), nothing is asked.
    assert 'beforeunload' not in dialogs
    assert not page.evaluate(asks)
    open_page(page, '/dashboards/edit/tile_styles/')
    expect(page.locator('.dashboard_item', has_text='Drafted on the dashboard')).to_have_count(0)


def test_the_theme_menu_gives_every_page_its_theme(authenticated_page):
    page = authenticated_page
    open_page(page, '/dashboards/tile_styles_classic/')
    expect(page.locator('.arb-dashboard')).to_have_class('arb-dashboard arb-theme-classic')
    page.get_by_text('Theme', exact=True).click()
    page.get_by_text('Modern everywhere').click()
    page.wait_for_load_state('networkidle')
    expect(page.locator('.arb-dashboard')).to_have_class('arb-dashboard arb-theme-modern')
    page.get_by_text('Theme', exact=True).click()
    page.get_by_text('Each dashboard chooses').click()
    page.wait_for_load_state('networkidle')
    expect(page.locator('.arb-dashboard')).to_have_class('arb-dashboard arb-theme-classic')
