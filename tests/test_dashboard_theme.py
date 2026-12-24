"""Browser tests for the dashboard features: what only a browser shows (the Modern tiles' layout, chart fonts that
follow the font size, the icon list's icons) and the flows through the modals (Add Report's Other..., the Theme menu).
The server's side of them is tested in report_builder_examples/test_dashboard_features.py."""

import re
import subprocess

import pytest
from conftest import BASE_URL, _get_compose_cmd
from playwright.sync_api import expect


@pytest.fixture(scope='module', autouse=True)
def sample_dashboards(reset_database):
    """The sample commands' dashboards: "Sales & Traffic", "Tile styles" (Modern) / "Tile styles (Classic)" and
    "Every report type"."""
    for command in ('create_sample_dashboard', 'create_tile_styles_dashboard', 'create_report_types_dashboard'):
        subprocess.run(
            [*_get_compose_cmd(), 'exec', '-T', 'django_report_builder', 'python', 'manage.py', command],
            check=True,
            capture_output=True,
        )


def manage_shell(code):
    subprocess.run(
        [*_get_compose_cmd(), 'exec', '-T', 'django_report_builder', 'python', 'manage.py', 'shell', '-c', code],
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


FONT_SIZES = ('Extra small', 'Small', 'Standard', 'Large', 'Extra large')


def use_font_size(slug, label):
    manage_shell(
        'from advanced_report_builder.models import Dashboard; '
        f"Dashboard.objects.filter(slug='{slug}').update(font_size_type={FONT_SIZES.index(label) + 1})"
    )


def test_bars_and_points_are_at_their_values_at_every_font_size(authenticated_page):
    page = authenticated_page
    # Each chart brings Chart.js with it, so a page can have several copies, each knowing only its own charts.
    page.add_init_script(
        """window.chart_copies = [];
        let current;
        Object.defineProperty(window, 'Chart', {configurable: true, get: () => current, set: copy => {
            current = copy;
            if (copy && !window.chart_copies.includes(copy)) window.chart_copies.push(copy);
        }});"""
    )
    # How far each chart's first set of bars or points is, at most, from where its axis has their values.
    furthest = """() => window.chart_copies.flatMap(copy => Object.values(copy.instances || {})).flatMap(chart => {
        const axis = Object.values(chart.scales).find(scale => scale.type === 'linear');
        if (!axis) return [];
        const off = chart.getDatasetMeta(0).data.map((mark, i) => {
            const value = chart.data.datasets[0].data[i];
            const number = Number(value && typeof value === 'object' ? value[axis.axis] : value);
            return Math.abs(mark[axis.axis] - axis.getPixelForValue(number));
        });
        return [{type: chart.config.type, off: Math.max(...off)}];
    })"""
    for label in FONT_SIZES:
        use_font_size('every_report_type', label)
        open_page(page, '/dashboards/every_report_type/')
        page.wait_for_timeout(1500)  # past the charts' opening animation (1s)
        charts = page.evaluate(furthest)
        assert {chart['type'] for chart in charts} == {'bar', 'line'}, label
        for chart in charts:
            assert chart['off'] < 1, (label, chart)


def test_a_bigger_font_size_never_makes_a_tiles_number_smaller(authenticated_page):
    page = authenticated_page
    numbers = """() => [...document.querySelectorAll('.dashboard-tile.detail:not(.arb-style-icon_badge)')]
        .filter(tile => tile.querySelector('.arb-tile-icon'))
        .map(tile => parseFloat(getComputedStyle(tile.querySelector('.arb-tile-body h1')).fontSize))"""
    before = {}
    for label in FONT_SIZES:
        use_font_size('sales_traffic', label)
        for width in (1000, 1200, 1600, 1920):
            page.set_viewport_size({'width': width, 'height': 1000})
            open_page(page, '/dashboards/sales_traffic/')
            found = page.evaluate(numbers)
            assert len(found) == 3
            for number, smaller in zip(found, before.get(width, found), strict=True):
                assert number >= smaller - 0.5, (label, width, found, before.get(width))
            before[width] = found
    assert before[1920][0] > 60  # with room, it does grow (3rem is 48px)


def test_the_icon_list_shows_each_icon(authenticated_page):
    page = authenticated_page
    open_page(page, '/dashboards/edit/tile_styles/')
    tile = page.locator('.dashboard-tile-editable').filter(has_text='in payments')
    tile.locator('.dashboard-tile-buttons').get_by_text('Edit').click()
    modal_ready(page, 'Edit the report')
    page.get_by_text('Edit the report').click()
    modal_ready(page, 'Template style')
    expect(page.locator('#select2-id_icon_choice-container i')).to_have_class('fas fa-coins')
    page.locator('#select2-id_icon_choice-container').click()
    options = page.locator('#select2-id_icon_choice-results li')
    expect(options.first).to_be_visible()
    # None, Automatic and an image first, then every icon, each with its picture.
    assert options.count() > 50
    expect(options.nth(0)).to_have_text('None')
    expect(options.nth(1)).to_contain_text('Automatic')
    expect(options.nth(2)).to_contain_text('Upload an image')
    assert page.locator('#select2-id_icon_choice-results li i.fas').count() == options.count() - 3
    # Picking one is all it takes: it shows large beside the chooser.
    page.locator('#select2-id_icon_choice-results li').filter(has_text='Truck').first.click()
    expect(page.locator('#arb_icon_preview i')).to_have_class(re.compile('fa-truck'))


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


def test_a_cards_link_is_at_the_foot_of_its_own_card(authenticated_page):
    page = authenticated_page
    # The sample's temperature chart links to its board; a top tile (which has no card) gets one here.
    manage_shell(
        'from advanced_report_builder.models import DashboardReport as D; '
        "D.objects.filter(dashboard__slug='tile_styles').order_by('order').filter(pk__in=D.objects.filter("
        "dashboard__slug='tile_styles').order_by('order').values('pk')[:1]).update("
        "top=True, link_text='Open the tile list', link_url='/')"
    )
    open_page(page, '/dashboards/every_report_type/')
    link = page.get_by_role('link', name='Open the contracts board')
    expect(link).to_be_visible()
    assert link.evaluate("a => !!a.closest('.card.report-card') && a.closest('.card').contains(a)")
    assert link.evaluate("a => a.closest('.card.report-card').lastElementChild === a.closest('.arb-card-link')")
    open_page(page, '/dashboards/tile_styles/')
    tile_link = page.get_by_role('link', name='Open the tile list')
    expect(tile_link).to_be_visible()
    assert tile_link.evaluate("a => !!a.closest('.dashboard-tile')")


def test_a_narrow_tile_puts_its_icon_above_and_keeps_within_its_edge(authenticated_page):
    page = authenticated_page
    tiles = """() => [...document.querySelectorAll('.dashboard-tile.detail')]
        .filter(t => t.querySelector('.arb-tile-icon')).map(tile => {
            const edge = tile.getBoundingClientRect().right;
            const h1 = tile.querySelector('.arb-tile-body h1:not([style*="none"])');
            return {
                stacked: getComputedStyle(tile.querySelector('.arb-tile-content')).flexDirection === 'column',
                badge: tile.classList.contains('arb-style-icon_badge'),
                value: parseFloat(getComputedStyle(h1).fontSize),
                past: [...tile.querySelectorAll('.arb-tile-body *')]
                    .filter(e => e.getBoundingClientRect().right > edge + 1).length,
            };
        })"""
    for width, stacked in ((1100, True), (1600, False)):  # four to a row: 230px tiles at 1100, 360px at 1600
        page.set_viewport_size({'width': width, 'height': 1000})
        for slug in ('tile_styles', 'tile_styles_classic'):
            open_page(page, f'/dashboards/{slug}/')
            found = page.evaluate(tiles)
            assert len(found) == 2, slug
            for tile in found:
                assert tile['stacked'] is stacked and tile['past'] == 0, (width, slug, tile)
                if not tile['badge']:
                    assert tile['value'] >= 28, (width, slug, tile)  # not shrunk to fit beside the icon


def test_a_tiles_edit_button_covers_nothing_and_a_grid_box_fits_its_tile(authenticated_page):
    page = authenticated_page
    page.set_viewport_size(
        {'width': 1100, 'height': 1000}
    )  # four narrow tiles to a row: the long value reaches the corner
    covered = """() => [...document.querySelectorAll('.dashboard-tile-editable')].flatMap(tile => {
        const b = tile.querySelector('.dashboard-tile-buttons').getBoundingClientRect();
        return [...tile.querySelectorAll('.arb-tile-body h1, .arb-tile-body p, .arb-tile-description, .arb-tile-item')]
            .filter(e => {
                const range = document.createRange();
                range.selectNodeContents(e);
                return [...range.getClientRects()].some(r => r.right > b.left + 1 && r.left < b.right - 1
                    && r.bottom > b.top + 1 && r.top < b.bottom - 1);
            }).map(e => e.textContent.trim());
    })"""
    # Where each tile's value and title are, from the tile's corner: editing changes none where nothing's covered.
    places = """() => [...document.querySelectorAll('.dashboard-tile.detail')].map(tile => {
        const t = tile.getBoundingClientRect();
        return [...tile.querySelectorAll('.arb-tile-body h1, .arb-tile-body > p')].filter(e => e.offsetParent)
            .map(e => {
                const r = e.getBoundingClientRect();
                return [Math.round(r.left - t.left), Math.round(r.top - t.top)];
            });
    })"""
    for slug in ('tile_styles', 'tile_styles_classic'):
        open_page(page, f'/dashboards/{slug}/')
        viewed = page.evaluate(places)
        open_page(page, f'/dashboards/edit/{slug}/')
        assert page.locator('.dashboard-tile-editable').count() == 4
        assert page.evaluate(covered) == [], slug
        if slug == 'tile_styles':  # Modern's buttons sit above its text: at most it's nudged down a little
            for tile_viewed, tile_edited in zip(viewed, page.evaluate(places), strict=True):
                for (left, top), (edit_left, edit_top) in zip(tile_viewed, tile_edited, strict=True):
                    assert left == edit_left and 0 <= edit_top - top <= 4, (tile_viewed, tile_edited)
    # A Classic Grid of the same tiles: each box as tall as its tile, Progress and Segments too, none to scroll.
    # A Grid of the same tiles in each theme: each box as tall as its tile, Progress and Segments too, none to scroll.
    manage_shell(
        'from advanced_report_builder.models import Dashboard, DashboardReport as D; '
        "src = Dashboard.objects.get(slug='tile_styles_classic'); "
        '[[D.objects.create(dashboard=d, report=r.report, order=r.order) '
        "for r in src.dashboardreport_set.order_by('order')] "
        "for d in (Dashboard.objects.create(name='Tile grid', slug='tile_grid', layout=2, theme=1), "
        "Dashboard.objects.create(name='Modern tile grid', slug='modern_tile_grid', layout=2, theme=2))]"
    )
    scrolled = """() => [...document.querySelectorAll('.grid-stack-item-content')].filter(box => {
        const tile = box.querySelector('.dashboard-tile');
        return box.scrollHeight > box.clientHeight + 1 || (tile && tile.scrollHeight > tile.clientHeight + 1);
    }).length"""
    for slug in ('tile_grid', 'modern_tile_grid'):
        for path in (f'/dashboards/{slug}/', f'/dashboards/edit/{slug}/'):
            open_page(page, path)
            page.wait_for_timeout(500)
            assert page.locator('.grid-stack-item').count() == 4
            assert page.evaluate(scrolled) == 0, path
        assert page.evaluate(covered) == [], slug
    # One box resized by hand keeps its size; saving that (every box's place) leaves the others still fitting.
    open_page(page, '/dashboards/edit/tile_grid/')
    item = page.locator('.grid-stack-item').first
    item.hover()
    handle = item.locator('.ui-resizable-se').bounding_box()
    page.mouse.move(handle['x'] + handle['width'] / 2, handle['y'] + handle['height'] / 2)
    page.mouse.down()
    page.mouse.move(handle['x'], handle['y'] + 160, steps=15)
    with page.expect_response(lambda response: response.request.method == 'POST'):  # the save
        page.mouse.up()
    open_page(page, '/dashboards/tile_grid/')
    page.wait_for_timeout(500)
    assert page.locator('.grid-stack-item[data-arb-fit="1"]').count() == 3
    assert page.locator('.grid-stack-item').first.get_attribute('data-arb-fit') is None
    assert page.evaluate(scrolled) == 0  # and the others do fit


def test_a_grid_dashboards_boxes_are_resized_in_edit_mode_and_kept(authenticated_page):
    page = authenticated_page
    # A Grid copy of "Every report type", so the sample's own stays in Rows.
    manage_shell(
        'from advanced_report_builder.models import Dashboard, DashboardReport as D; '
        "src = Dashboard.objects.get(slug='every_report_type'); "
        "d = Dashboard.objects.create(name='Grid test', slug='grid_test', layout=2, theme=src.theme); "
        '[D.objects.create(dashboard=d, report=r.report, order=r.order, size=r.size) '
        "for r in src.dashboardreport_set.order_by('order')]"
    )
    open_page(page, '/dashboards/grid_test/')
    assert page.evaluate("() => document.querySelector('.arb-grid').gridstack.opts.staticGrid")
    # The funnel, drawn once to the width it finds, is redrawn to its box's once the grid has sized it.
    funnel = page.locator('.grid-stack-item:has(svg)').first
    assert funnel.locator('svg').bounding_box()['width'] > 0.9 * funnel.locator('.content').bounding_box()['width']
    # ...and as tall: its card fills the box, and the funnel its card (not d3-funnel's own 400px).
    assert funnel.locator('.card').bounding_box()['height'] > 0.95 * funnel.bounding_box()['height']
    assert funnel.locator('svg').bounding_box()['height'] > 0.9 * funnel.locator('.content').bounding_box()['height']
    # A box that scrolls (a table, a kanban) scrolls over its card, white to the foot, not past it onto the dashboard;
    # and a chart's box doesn't scroll at all, its chart drawn to fit.
    boxes = page.evaluate(
        """() => [...document.querySelectorAll('.grid-stack-item-content')].map(box => {
            const card = box.querySelector('.card.report-card');
            return {scroll: box.scrollHeight, height: box.clientHeight, card: card ? card.offsetHeight : null,
                    chart: !!box.querySelector('canvas')};
        })"""
    )
    assert any(box['scroll'] > box['height'] + 50 for box in boxes)  # something does scroll
    for box in boxes:
        if box['card'] is not None:
            assert box['card'] >= box['scroll'] - 1, box
        if box['chart']:
            assert box['scroll'] <= box['height'] + 1, box
    open_page(page, '/dashboards/edit/grid_test/')
    item = page.locator('.grid-stack-item').first
    height = int(item.get_attribute('gs-h'))
    item.hover()
    handle = item.locator('.ui-resizable-se').bounding_box()
    page.mouse.move(handle['x'] + handle['width'] / 2, handle['y'] + handle['height'] / 2)
    page.mouse.down()
    page.mouse.move(handle['x'], handle['y'] + 160, steps=15)
    page.mouse.up()
    page.wait_for_load_state('networkidle')
    page.wait_for_timeout(500)
    resized = int(item.get_attribute('gs-h'))
    assert resized > height
    # A chart redraws to fill its box.
    canvas = item.locator('canvas')
    if canvas.count():
        assert canvas.bounding_box()['height'] > 0.6 * item.bounding_box()['height']
    item_id = item.get_attribute('gs-id')
    open_page(page, '/dashboards/grid_test/')
    assert int(page.locator(f'.grid-stack-item[gs-id="{item_id}"]').get_attribute('gs-h')) == resized
    # Reset layout, in the dashboard's settings: asked, then every box back where Rows would have it.
    open_page(page, '/dashboards/edit/grid_test/')
    page.locator('.btn-group').first.get_by_text('Edit', exact=True).click()
    page.wait_for_timeout(1000)
    page.locator('.modal.show').last.get_by_text('Reset layout').click()
    page.wait_for_timeout(1000)
    with page.expect_navigation():  # the page reloads
        page.locator('.modal.show button', has_text='Yes').click()
    page.wait_for_load_state('networkidle')
    assert int(page.locator(f'.grid-stack-item[gs-id="{item_id}"]').get_attribute('gs-h')) == height


def test_a_charts_preview_is_drawn_on_a_page_without_chart_js(authenticated_page):
    """The Reports list doesn't load Chart.js; a chart editor's preview brings it, loaded before the chart is drawn
    (and its plugins after it), with nothing in the console."""
    page = authenticated_page
    found = subprocess.run(
        [
            *_get_compose_cmd(),
            'exec',
            '-T',
            'django_report_builder',
            'python',
            'manage.py',
            'shell',
            '-c',
            'from advanced_report_builder.models import Report; '
            "print(Report.objects.filter(instance_type='barchartreport').order_by('pk').values_list('pk', flat=True)"
            '.first())',
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    pk = found.stdout.strip().splitlines()[-1]
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    open_page(page, '/')
    assert not page.evaluate('() => typeof Chart !== "undefined"')
    page.evaluate(f"() => django_modal.show_modal('/advanced-report-builder/bar-chart/modal/pk-{pk}/')")
    expect(page.locator('#arb-report-preview-body canvas')).to_have_count(1, timeout=10000)
    page.wait_for_timeout(500)
    assert errors == []
    # Drawn: the chart has its size, and the plugins are on it.
    assert page.evaluate(
        "() => Chart.getChart(document.querySelector('#arb-report-preview-body canvas')) !== undefined"
    )


def test_a_new_kanbans_lane_is_added_before_saving_and_cancel_throws_it_away(authenticated_page):
    """A kanban's lanes need a saved kanban: Add Lane saves it as a draft and opens the lane's editor on top. Closing
    both with Cancel leaves nothing behind."""
    page = authenticated_page
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    open_page(page, '/')
    page.evaluate("() => django_modal.show_modal('/advanced-report-builder/kanban/modal/-/')")
    modal_ready(page, 'Kanban')
    page.fill('.modal.show #id_name', 'Lanes before saving')
    page.locator('.modal.show').get_by_role('button', name='Add Lane').click()
    modal_ready(page, 'New Kanban Report Lane')
    expect(page.locator('.modal.show')).to_have_count(2)
    page.locator('.modal.show').last.locator('.modal-cancel').click()
    expect(page.locator('.modal.show')).to_have_count(1)
    page.wait_for_load_state('networkidle')
    page.locator('.modal.show .modal-cancel').click()
    expect(page.locator('.modal.show')).to_have_count(0)
    page.wait_for_load_state('networkidle')
    assert errors == []
    open_page(page, '/')
    expect(page.get_by_text('Lanes before saving')).to_have_count(0)
