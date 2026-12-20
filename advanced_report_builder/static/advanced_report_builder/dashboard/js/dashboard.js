$(document).ready(function () {
    function add_sortable(selector) {
        $(selector).sortable({
        revert: true,
        opacity: 0.5,
        stop: function (evt, ui) {
            let ids = [];
            $(selector + " .dashboard_item").each(function() {
                ids.push($(this).data("id"));
            });
            ajax_helpers.post_json({"data": {"ajax": "change_placement", 'ids': ids}});
        }
    });
         $(selector).disableSelection();
    }

    add_sortable(".dashboard_top");
    add_sortable(".dashboard_bottom");
});

// A tile on a dashboard being edited keeps room in its top right corner for its buttons (single_values/report.html):
// as much as they take, measured from its body's corner, as they wrap on a narrow tile.
function arb_tile_button_room() {
    $('.dashboard-tile-editable').each(function () {
        var buttons = $(this).children('.dashboard-tile-buttons')[0];
        var body = $(this).find('.arb-tile-body')[0];
        if (!buttons || !body) return;
        var b = buttons.getBoundingClientRect(), r = body.getBoundingClientRect();
        body.style.setProperty('--arb-tile-buttons-width', Math.max(0, r.right - b.left + 4) + 'px');
        body.style.setProperty('--arb-tile-buttons-height', Math.max(0, b.bottom - r.top + 2) + 'px');
    });
}
$(document).ready(arb_tile_button_room);
$(window).on('load resize', arb_tile_button_room);

// A Grid dashboard (dashboard/grid.html): its boxes, fixed in view mode; in edit mode dragged to move them and resized
// from their corner, each change saved at once. One column on a narrow screen, where nothing is saved: that order
// is the grid's own, not one anyone chose.
$(document).ready(function () {
    if (typeof GridStack === 'undefined') return;
    $('.arb-grid').each(function () {
        var edit = String($(this).data('arbGridEdit')) === '1';
        var grid = GridStack.init({
            column: 12,
            cellHeight: 70,
            margin: 6,
            float: false,
            staticGrid: !edit,
            animate: true,
            columnOpts: {breakpoints: [{w: 768, c: 1}]},
            draggable: {cancel: 'a, button, input, select, textarea, option, label, .dropdown-menu, .dataTables_wrapper'},
            resizable: {handles: 'se'}
        }, this);

        var redraw_charts = function () {
            // Chart.js redraws to its box's new width on a window resize.
            window.dispatchEvent(new Event('resize'));
        };
        // Charts drawn before the grid sized their boxes (a funnel draws once, to the width it finds) are redrawn to
        // their box now.
        redraw_charts();

        // A box that grows to fit what it shows (data-arb-fit: a single value not sized by hand) is made as many rows
        // tall as its tile needs, never shorter than it starts; boxes below move down. Again once the page (fonts,
        // icons) has loaded, and when the window's width changes what wraps.
        var fit = function () {
            var cell = grid.getCellHeight();
            var margin = parseFloat(grid.opts.marginTop !== undefined ? grid.opts.marginTop : grid.opts.margin) || 0;
            grid.batchUpdate();
            $(this).find('.grid-stack-item[data-arb-fit="1"]').each(function () {
                var content = $(this).children('.grid-stack-item-content')[0];
                var node = this.gridstackNode;
                if (!content || !node || !cell || content.scrollHeight <= content.clientHeight + 1) return;
                var rows = Math.ceil((content.scrollHeight + 2 * margin) / cell);
                if (rows > node.h) grid.update(this, {h: rows});
            });
            grid.batchUpdate(false);
        }.bind(this);
        fit();
        $(window).on('load', fit);
        var fit_timer;
        $(window).on('resize', function () { clearTimeout(fit_timer); fit_timer = setTimeout(fit, 150); });

        if (!edit) return;
        var save = function () {
            if (grid.getColumn() !== 12) return;
            var items = grid.save(false).map(function (node) {
                return {id: node.id, x: node.x, y: node.y, w: node.w, h: node.h};
            });
            ajax_helpers.post_json({data: {ajax: 'save_grid', items: items}});
        };
        grid.on('dragstop', function () { setTimeout(save, 0); });
        grid.on('resizestop', function (event, el) {
            el.removeAttribute('data-arb-fit');  // sized by hand: kept as it is
            setTimeout(function () { save(); redraw_charts(); }, 0);
        });
    });
});

