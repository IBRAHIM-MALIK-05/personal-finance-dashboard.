/* Accessible chart reader (progressive enhancement: every chart also has a table).
   Arrow keys or the pointer move a cursor over the SVG cash-flow chart.  The value under it
   is written to an aria-live region for screen readers, and shown in a small tooltip next to
   the point for sighted users (the tooltip is aria-hidden: the live region already speaks it).

   Keys: Left/Right one day, PageUp/PageDown one week, Home/End first/last day, Escape hides
   the tooltip. */
(function () {
  "use strict";

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text) node.textContent = text;  // textContent only: labels never become HTML
    return node;
  }

  function initChart(figure) {
    var data;
    try { data = JSON.parse(figure.getAttribute("data-points")); } catch (e) { return; }
    if (!data || !data.points || !data.points.length) return;

    var id = figure.getAttribute("data-chart");
    var wrap = figure.querySelector(".chart-wrap");
    var svg = figure.querySelector("svg.chart");
    var cursor = document.getElementById(id + "-cursor");
    var readout = document.getElementById(id + "-readout");
    if (!wrap || !svg || !cursor || !readout) return;

    var line = cursor.querySelector("line");
    var dot = cursor.querySelector("circle");
    var points = data.points;
    var tip = el("div", "chart-tip");
    tip.setAttribute("aria-hidden", "true");
    tip.hidden = true;
    wrap.appendChild(tip);

    // Start at the "as of" boundary: the last actual point.
    var index = 0;
    points.forEach(function (p, i) { if (p.k === "Actual") index = i; });

    function fillTip(p) {
      tip.textContent = "";
      tip.appendChild(el("p", "tip-date", p.d || ""));
      var main = el("p", "tip-value");
      main.appendChild(el("span", "tip-kind tip-" + (p.k || "").toLowerCase(), p.k || ""));
      main.appendChild(el("strong", "", p.v));
      tip.appendChild(main);
      if (p.r) tip.appendChild(el("p", "tip-row", "Likely " + p.r));
      if (p.w) tip.appendChild(el("p", "tip-row", "What-if " + p.w));
      (p.e || []).forEach(function (e) { tip.appendChild(el("p", "tip-event", e)); });
    }

    function placeTip(p) {
      var ctm = svg.getScreenCTM();
      if (!ctm) return;
      var pt = svg.createSVGPoint();
      pt.x = p.x + data.ml;
      pt.y = p.y + data.mt;
      var screen = pt.matrixTransform(ctm);
      var box = wrap.getBoundingClientRect();
      var x = screen.x - box.left, y = screen.y - box.top;
      tip.hidden = false;
      var w = tip.offsetWidth, h = tip.offsetHeight, gap = 12;
      var left = x + gap + w > box.width ? x - gap - w : x + gap;   // flip to the left near the right edge
      var top = Math.max(0, Math.min(y - h - gap, box.height - h));
      tip.style.left = Math.max(0, left) + "px";
      tip.style.top = top + "px";
    }

    function show(i) {
      index = Math.max(0, Math.min(points.length - 1, i));
      var p = points[index];
      cursor.setAttribute("visibility", "visible");
      line.setAttribute("x1", p.x);
      line.setAttribute("x2", p.x);
      dot.setAttribute("cx", p.x);
      dot.setAttribute("cy", p.y);
      readout.textContent = p.t;
      fillTip(p);
      placeTip(p);
    }

    function hideTip() {
      tip.hidden = true;
      cursor.setAttribute("visibility", "hidden");
    }

    var STEPS = {
      ArrowRight: 1,
      ArrowUp: 1,
      ArrowLeft: -1,
      ArrowDown: -1,
      PageUp: -7,
      PageDown: 7
    };
    wrap.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape") { hideTip(); return; }
      if (ev.key === "Home") { ev.preventDefault(); show(0); return; }
      if (ev.key === "End") { ev.preventDefault(); show(points.length - 1); return; }
      if (!(ev.key in STEPS)) return;
      ev.preventDefault();
      show(index + STEPS[ev.key]);
    });
    wrap.addEventListener("focus", function () { show(index); });
    wrap.addEventListener("blur", hideTip);

    function fromPointer(ev) {
      var ctm = svg.getScreenCTM();
      if (!ctm) return;
      var pt = svg.createSVGPoint();
      pt.x = ev.clientX;
      pt.y = ev.clientY;
      // screen -> SVG user space (inverse of the current transformation matrix), minus the plot margin
      var inv;
      try { inv = ctm.inverse(); } catch (e) { return; }
      var x = pt.matrixTransform(inv).x - data.ml;
      var best = 0, bestDistance = Infinity;
      points.forEach(function (p, i) {
        var d = Math.abs(p.x - x);
        if (d < bestDistance) { bestDistance = d; best = i; }
      });
      show(best);
    }
    svg.addEventListener("pointermove", fromPointer);
    svg.addEventListener("pointerdown", fromPointer);
    svg.addEventListener("pointerleave", function () { if (document.activeElement !== wrap) hideTip(); });
    window.addEventListener("resize", hideTip);
  }

  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("figure[data-chart]").forEach(initChart);
  });
})();
