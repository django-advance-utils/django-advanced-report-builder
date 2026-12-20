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

// A tile on a dashboard being edited keeps its buttons clear of its text (single_values/report.html), only where they'd
// cover it: a body that's a block (Classic) gets a float as big as the buttons in its corner (arb-tile-room), which
// its text flows round; one that's a flex row or column (Modern, Progress) can't flow round a float, so its text
// starts just below them instead (in Modern, a pixel or two). Measured again on load and resize, as they wrap.
function arb_tile_button_room() {
    $('.dashboard-tile-editable').each(function () {
        var buttons = $(this).children('.dashboard-tile-buttons')[0];
        var body = $(this).find('.arb-tile-body')[0];
        if (!buttons || !body) return;
        body.classList.remove('arb-tile-room');
        body.style.paddingTop = '';
        var texts = $(body).find('h1, p, .arb-tile-description, .arb-tile-item, .arb-tile-caption').filter(function () {
            return this.getClientRects().length > 0;
        });
        // With a little to spare (2px): a line's box can start a pixel or two above its element's.
        var b = buttons.getBoundingClientRect(), r = body.getBoundingClientRect(), spare = 2;
        var top = r.top;
        texts.each(function () { top = Math.min(top, this.getBoundingClientRect().top); });
        if (b.bottom + spare <= top || b.left >= r.right - 1) return;  // clear of its text already
        if (getComputedStyle(body).display.indexOf('flex') === -1) {
            body.style.setProperty('--arb-tile-buttons-width', (r.right - b.left + 4) + 'px');
            body.style.setProperty('--arb-tile-buttons-height', (b.bottom - r.top + 2) + 'px');
            body.classList.add('arb-tile-room');
            return;
        }
        var covered = texts.filter(function () {
            var e = this.getBoundingClientRect();
            return e.top < b.bottom + spare && e.bottom > b.top && e.right > b.left;
        }).length;
        if (covered) body.style.paddingTop = (b.bottom + spare - top) + 'px';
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
                if (!content || !node || !cell) return;
                // The tile fills the box, so the box's scroll height leaves out the tile's own bottom padding: what the
                // tile needs is where it starts in the box plus its own scroll height (which has its padding).
                // Its borders too (scrollHeight leaves them out).
                var tile = content.querySelector('.dashboard-tile');
                var needed = content.scrollHeight;
                if (tile) {
                    var offset = tile.getBoundingClientRect().top - content.getBoundingClientRect().top + content.scrollTop;
                    needed = Math.max(needed, offset + tile.scrollHeight + tile.offsetHeight - tile.clientHeight);
                }
                if (needed <= content.clientHeight + 1) return;
                var rows = Math.ceil((needed + 2 * margin) / cell);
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
            // A box still fitting its tile is saved with no height (0), so it goes on fitting (to a new style, a
            // description, a bigger font, a narrower screen) rather than keep the height it had here.
            // (grid.save's nodes are plain copies, without their element: which fit is read from the page.)
            var fitting = {};
            $(grid.el).find('.grid-stack-item[data-arb-fit="1"]').each(function () {
                fitting[this.getAttribute('gs-id')] = true;
            });
            // (and leave out a width or height of 1, their default: one row sized by hand is 1, not 0.)
            var items = grid.save(false).map(function (node) {
                var h = fitting[String(node.id)] ? 0 : node.h || 1;
                return {id: node.id, x: node.x || 0, y: node.y || 0, w: node.w || 1, h: h};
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

