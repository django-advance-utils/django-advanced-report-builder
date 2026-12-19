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

        if (!edit) return;
        var save = function () {
            if (grid.getColumn() !== 12) return;
            var items = grid.save(false).map(function (node) {
                return {id: node.id, x: node.x, y: node.y, w: node.w, h: node.h};
            });
            ajax_helpers.post_json({data: {ajax: 'save_grid', items: items}});
        };
        grid.on('dragstop', function () { setTimeout(save, 0); });
        grid.on('resizestop', function () { setTimeout(function () { save(); redraw_charts(); }, 0); });
    });
});

