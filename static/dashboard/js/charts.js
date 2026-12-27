// Draws the trend charts from figures the server already rendered.
//
// Each <canvas data-chart="id"> has a <script type="application/json" id="id">
// beside it holding {title, places, labels, values}, rounded exactly as the
// table under it is, so a chart cannot disagree with its table. Colours come
// from the page's CSS custom properties, read when a chart is drawn, so charts
// follow the design system and switch with the system's light or dark mode.

(function () {
  "use strict";

  const charts = new Map();

  function token(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }

  function format(value, places) {
    return value === null || value === undefined ? "-" : value.toFixed(places);
  }

  // A vertical hairline at the hovered period: readers aim at a period, not at a 2px line.
  const crosshair = {
    id: "crosshair",
    afterDatasetsDraw(chart) {
      const active = chart.tooltip && chart.tooltip.getActiveElements();
      if (!active || !active.length) return;
      const x = active[0].element.x;
      const { top, bottom } = chart.chartArea;
      const ctx = chart.ctx;
      ctx.save();
      ctx.strokeStyle = token("--axis");
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(x, top);
      ctx.lineTo(x, bottom);
      ctx.stroke();
      ctx.restore();
    },
  };

  // The latest value, written beside the end of the line, in the text colour.
  const endLabel = {
    id: "endLabel",
    afterDatasetsDraw(chart, _args, options) {
      const points = chart.getDatasetMeta(0).data;
      const values = chart.data.datasets[0].data;
      for (let i = values.length - 1; i >= 0; i--) {
        if (values[i] === null) continue;
        const point = points[i];
        const ctx = chart.ctx;
        ctx.save();
        ctx.fillStyle = token("--ink");
        ctx.font = `600 12px ${token("--font")}`;
        ctx.textAlign = "right";
        ctx.textBaseline = "bottom";
        ctx.fillText(format(values[i], options.places), point.x - 6, point.y - 6);
        ctx.restore();
        return;
      }
    },
  };

  function draw(canvas) {
    const source = document.getElementById(canvas.dataset.chart);
    if (!source || typeof Chart === "undefined") return;
    const data = JSON.parse(source.textContent);
    const accent = token("--accent");
    const surface = token("--surface");

    if (charts.has(canvas)) charts.get(canvas).destroy();
    charts.set(
      canvas,
      new Chart(canvas, {
        type: "line",
        data: {
          labels: data.labels,
          datasets: [
            {
              label: data.title,
              data: data.values,
              borderColor: accent,
              borderWidth: 2,
              borderJoinStyle: "round",
              borderCapStyle: "round",
              backgroundColor: token("--accent-wash"),
              fill: "origin",
              pointRadius: 4,
              pointHoverRadius: 5,
              pointBackgroundColor: accent,
              pointBorderColor: surface,
              pointBorderWidth: 2,
              tension: 0,
              spanGaps: false,
            },
          ],
        },
        plugins: [crosshair, endLabel],
        options: {
          responsive: true,
          maintainAspectRatio: false,
          animation: false,
          layout: { padding: { top: 18, right: 4 } },
          interaction: { mode: "index", intersect: false },
          plugins: {
            legend: { display: false },
            endLabel: { places: data.places },
            tooltip: {
              backgroundColor: surface,
              borderColor: token("--border"),
              borderWidth: 1,
              titleColor: token("--ink-muted"),
              bodyColor: token("--ink"),
              bodyFont: { weight: "600" },
              displayColors: false,
              padding: 8,
              callbacks: {
                label: (item) => `${format(item.raw, data.places)}  ${data.title}`,
                afterLabel: (item) => {
                  const count = data.matches[item.dataIndex];
                  return `${count} ${count === 1 ? "match" : "matches"}`;
                },
              },
            },
          },
          scales: {
            x: {
              grid: { display: false },
              border: { color: token("--axis") },
              ticks: { color: token("--ink-muted"), maxRotation: 0, autoSkip: true },
            },
            y: {
              grid: { color: token("--grid") },
              border: { display: false },
              ticks: { color: token("--ink-muted"), maxTicksLimit: 5 },
            },
          },
        },
      })
    );
  }

  function drawAll(root) {
    root.querySelectorAll("canvas[data-chart]").forEach(draw);
  }

  // Charts that left the page with a swap are dropped, then the new ones drawn.
  function refresh(root) {
    for (const canvas of charts.keys()) {
      if (!canvas.isConnected) {
        charts.get(canvas).destroy();
        charts.delete(canvas);
      }
    }
    drawAll(root);
  }

  document.addEventListener("DOMContentLoaded", () => {
    drawAll(document);
    // htmx may have announced the first page before this ran, so it is drawn
    // above; this catches every block htmx swaps in after it.
    if (window.htmx) htmx.onLoad(refresh);
    window
      .matchMedia("(prefers-color-scheme: dark)")
      .addEventListener("change", () => drawAll(document));
  });
})();
