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
// A chart is drawn on a canvas, so the font size a dashboard gives a report (--arb-font-scale on the .arb-report
// around it: see dashboard.css) can't reach its text through CSS. Each chart template calls this once it has made
// its chart: it scales the sizes the chart was given (or Chart.js's default) and redraws it.
window.arb_scale_chart_fonts = function (chart) {
    var holder = chart.canvas.closest('.arb-report');
    if (!holder) {
        return;
    }
    var scale = parseFloat(getComputedStyle(holder).getPropertyValue('--arb-font-scale')) || 1;
    if (scale === 1) {
        return;
    }
    var base = Chart.defaults.font.size || 12;

    function scaled(font) {
        font = font || {};
        return Object.assign({}, font, {size: (font.size || base) * scale});
    }

    var options = chart.config.options;
    options.plugins = options.plugins || {};
    Object.keys(options.scales || {}).forEach(function (id) {
        var axis = options.scales[id];
        axis.ticks = Object.assign({}, axis.ticks, {font: scaled(axis.ticks && axis.ticks.font)});
        if (axis.title) {
            axis.title = Object.assign({}, axis.title, {font: scaled(axis.title.font)});
        }
    });
    var legend = options.plugins.legend = options.plugins.legend || {};
    legend.labels = Object.assign({}, legend.labels, {font: scaled(legend.labels && legend.labels.font)});
    var tooltip = options.plugins.tooltip = options.plugins.tooltip || {};
    tooltip.titleFont = scaled(tooltip.titleFont);
    tooltip.bodyFont = scaled(tooltip.bodyFont);
    var datalabels = options.plugins.datalabels = options.plugins.datalabels || {};
    datalabels.font = scaled(datalabels.font);
    chart.config.data.datasets.forEach(function (dataset) {
        if (dataset.datalabels) {
            dataset.datalabels = Object.assign({}, dataset.datalabels, {font: scaled(dataset.datalabels.font)});
        }
    });
    chart.update('none');
};
