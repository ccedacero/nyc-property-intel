/* NYC subway crime by station — map, filters, sortable table.
   Data: /assets/subway-crime/data.json, built by scripts/subway_crime/build.py */
(function () {
  'use strict';
  var OFF = [['All', [0, 1, 2, 3, 4, 5]], ['Assault', [4, 5]], ['Robbery', [3]], ['Sex crimes', [1, 2]]];
  var MIXN = ['Murder', 'Rape', 'Sex crimes', 'Robbery', 'Felony assault', 'Misd. assault'];
  var LC = { 1: '#ee352e', 2: '#ee352e', 3: '#ee352e', 4: '#00933c', 5: '#00933c', 6: '#00933c', 7: '#b933ad', A: '#0039a6', C: '#0039a6', E: '#0039a6', B: '#ff6319', D: '#ff6319', F: '#ff6319', M: '#ff6319', G: '#6cbe45', J: '#996633', Z: '#996633', L: '#a7a9ac', N: '#fccc0a', Q: '#fccc0a', R: '#fccc0a', W: '#fccc0a' };
  var $ = function (id) { return document.getElementById(id); };
  var esc = function (s) { return String(s).replace(/[&<>"']/g, function (m) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[m]; }); };
  var fmt = function (n) { return Math.round(n).toLocaleString('en-US'); };
  var short = function (n) { return n.replace(/\s*\([^)]*\)/g, '').replace('/Port Authority Bus Terminal', ''); };
  var linesOf = function (n) {
    var out = [], m, re = /\(([^)]*)\)/g;
    while ((m = re.exec(n))) m[1].split(',').forEach(function (x) { x = x.trim(); if (LC[x] && out.indexOf(x) < 0) out.push(x); });
    return out;
  };
  var bul = function (l) { return '<span class="sc-bul" style="background:' + LC[l] + ';color:' + (LC[l] === '#fccc0a' ? '#111' : '#fff') + '">' + esc(l) + '</span>'; };

  /* ── sortable, filterable full table (works without the map data) ── */
  var table = $('sc-table');
  if (table) {
    var tb = table.tBodies[0], ths = table.tHead.rows[0].cells;
    Array.prototype.forEach.call(ths, function (th, ci) {
      th.querySelector('button').addEventListener('click', function () {
        var asc = th.getAttribute('aria-sort') === 'descending' ? true : (th.getAttribute('aria-sort') === 'ascending' ? false : ci < 2);
        Array.prototype.forEach.call(ths, function (h) { h.removeAttribute('aria-sort'); });
        th.setAttribute('aria-sort', asc ? 'ascending' : 'descending');
        var rows = Array.prototype.slice.call(tb.rows);
        rows.sort(function (a, b) {
          var x = a.cells[ci], y = b.cells[ci];
          var v = x.dataset.v !== undefined ? (+x.dataset.v - +y.dataset.v) : x.textContent.localeCompare(y.textContent);
          return asc ? v : -v;
        });
        rows.forEach(function (r) { tb.appendChild(r); });
      });
    });
    var filt = function () {
      var b = $('sc-boro').value, q = $('sc-q').value.trim().toLowerCase();
      Array.prototype.forEach.call(tb.rows, function (r) {
        r.hidden = (!!b && r.dataset.b !== b) || (!!q && r.cells[0].textContent.toLowerCase().indexOf(q) < 0);
      });
    };
    $('sc-boro').addEventListener('change', filt);
    $('sc-q').addEventListener('input', filt);
  }

  var svg = $('sc-map');
  if (!svg) return;

  fetch(svg.dataset.src || '/assets/subway-crime/data.json').then(function (r) { return r.json(); }).then(start).catch(function () {
    $('sc-loading').textContent = 'The map could not load. The lists and table below have the same data.';
  });

  function start(D) {
    $('sc-loading').remove();
    var S = D.stations, off = 0, sel = null, A = {}, base, vb;
    S.forEach(function (s, i) { s.i = i; });
    var K = Math.cos(40.7 * Math.PI / 180);
    var P = function (x, y) { return [(x + 74.26) * K * 1000, (40.92 - y) * 1000]; };
    var path = function (pts) { return pts.map(function (p, i) { var q = P(p[0], p[1]); return (i ? 'L' : 'M') + q[0].toFixed(1) + ' ' + q[1].toFixed(1); }).join(''); };
    var cnt = function (s) { return OFF[off][1].reduce(function (a, i) { return a + s.m[i]; }, 0); };
    function calc() {
      var tot = S.reduce(function (a, s) { return a + cnt(s); }, 0);
      A = { tot: tot, avg: D.totalRides / Math.max(1, tot) };
      S.forEach(function (s) { s.k = cnt(s); s.per = s.k ? s.r / s.k : Infinity; s.xr = s.k ? A.avg / s.per : 0; });
    }
    var col = function (s) { return s.k < 3 ? '#6b7280' : s.xr >= 4 ? '#b91c1c' : s.xr >= 2 ? '#ef4444' : s.xr >= 1 ? '#f4846d' : '#6b7280'; };
    var minN = function () { return off ? 3 : 10; };
    var rankList = function () { return S.filter(function (s) { return s.k >= minN(); }).sort(function (a, b) { return a.per - b.per; }); };

    svg.innerHTML =
      '<g>' + D.boros.map(function (b) { return b.p.map(function (r) { return '<path d="' + path(r) + 'Z" fill="#1f2937" stroke="#374151" stroke-width="0.6"/>'; }).join(''); }).join('') + '</g>' +
      '<g fill="none" stroke-linecap="round" opacity=".55">' + D.lines.map(function (l) { return l.g.map(function (g) { return '<path d="' + path(g) + '" stroke="' + (LC[l.s] || '#808183') + '" stroke-width="1.6" vector-effect="non-scaling-stroke"/>'; }).join(''); }).join('') + '</g>' +
      '<g id="sc-sts"></g><g id="sc-lbl"></g>';
    var p0 = P(-74.06, 40.905), p1 = P(-73.74, 40.57);
    base = [p0[0], p0[1], p1[0] - p0[0], p1[1] - p0[1]];
    vb = base.slice();
    var u = function () { return vb[2] / svg.clientWidth; };
    var rad = function (s) { return (2.2 + Math.sqrt(s.k) * 1.9) * u(); };

    function draw() {
      svg.setAttribute('viewBox', vb.map(function (v) { return v.toFixed(2); }).join(' '));
      var k = u();
      $('sc-sts').innerHTML = S.slice().sort(function (a, b) { return b.k - a.k; }).map(function (s) {
        var q = P(s.x, s.y), on = sel === s;
        return '<circle data-i="' + s.i + '" cx="' + q[0].toFixed(1) + '" cy="' + q[1].toFixed(1) + '" r="' + rad(s).toFixed(2) + '" fill="' + col(s) + '" fill-opacity="' + (s.k ? 0.88 : 0.4) + '" stroke="' + (on ? '#fff' : '#0f172a') + '" stroke-width="' + ((on ? 2.5 : 0.8) * k) + '"><title>' + esc(s.n) + ': ' + s.k + ' crimes</title></circle>';
      }).join('');
      var top = rankList().slice(0, 8); if (sel && top.indexOf(sel) < 0) top.push(sel);
      var placed = [];
      $('sc-lbl').innerHTML = top.map(function (s) {
        var q = P(s.x, s.y), r = rad(s), t = short(s.n), w = t.length * 7.2 * k, h = 15 * k;
        for (var side = 1; side >= -1; side -= 2) {
          var x = side > 0 ? q[0] + r + 4 * k : q[0] - r - 4 * k - w, y = q[1] - h / 2;
          if (placed.some(function (p) { return x < p[0] + p[2] && x + w > p[0] && y < p[1] + p[3] && y + h > p[1]; })) continue;
          placed.push([x, y, w, h]);
          return '<text x="' + x.toFixed(1) + '" y="' + (q[1] + 4.5 * k).toFixed(1) + '" font-size="' + 13 * k + '" font-weight="700" fill="#f1f5f9" stroke="#111827" stroke-width="' + 3 * k + '" paint-order="stroke">' + esc(t) + '</text>';
        }
        return '';
      }).join('');
    }
    function fit() {
      var a = svg.clientWidth / svg.clientHeight, b = base[2] / base[3];
      if (a > b) { var w = base[3] * a; base = [base[0] - (w - base[2]) / 2, base[1], w, base[3]]; }
      vb = base.slice(); draw();
    }
    function zoomAt(f, cx, cy) {
      var w = vb[2] * f; if (w < base[2] / 14 || w > base[2] * 1.3) return;
      vb = [cx - (cx - vb[0]) * f, cy - (cy - vb[1]) * f, w, vb[3] * f]; draw();
    }
    var drag = null;
    svg.addEventListener('pointerdown', function (e) { drag = { x: e.clientX, y: e.clientY, v: vb.slice(), m: false }; svg.setPointerCapture(e.pointerId); });
    svg.addEventListener('pointermove', function (e) {
      if (!drag) return;
      var dx = e.clientX - drag.x, dy = e.clientY - drag.y;
      if (Math.abs(dx) + Math.abs(dy) > 4) { drag.m = true; svg.classList.add('drag'); }
      if (drag.m) { var k = u(); vb = [drag.v[0] - dx * k, drag.v[1] - dy * k, vb[2], vb[3]]; svg.setAttribute('viewBox', vb.join(' ')); }
    });
    svg.addEventListener('pointerup', function (e) {
      var moved = drag && drag.m; drag = null; svg.classList.remove('drag');
      if (moved) return;
      var t = document.elementFromPoint(e.clientX, e.clientY);
      if (t && t.dataset && t.dataset.i) pick(S[+t.dataset.i], false);
    });
    svg.addEventListener('wheel', function (e) {
      e.preventDefault();
      var r = svg.getBoundingClientRect(), k = u();
      zoomAt(e.deltaY > 0 ? 1.2 : 1 / 1.2, vb[0] + (e.clientX - r.left) * k, vb[1] + (e.clientY - r.top) * k);
    }, { passive: false });
    var ctr = function () { return [vb[0] + vb[2] / 2, vb[1] + vb[3] / 2]; };
    $('sc-zin').addEventListener('click', function () { var c = ctr(); zoomAt(1 / 1.5, c[0], c[1]); });
    $('sc-zout').addEventListener('click', function () { var c = ctr(); zoomAt(1.5, c[0], c[1]); });
    $('sc-zre').addEventListener('click', function () { vb = base.slice(); draw(); });

    function pick(s, fly) {
      sel = s;
      if (fly) {
        var q = P(s.x, s.y), w = base[2] / 5, h = base[3] / 5;
        vb = [q[0] - w / 2, q[1] - h / 2, w, h];
        document.querySelector('.sc-mapbox').scrollIntoView({ behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'center' });
      }
      draw(); panel();
    }
    function panel() {
      var s = sel, p = $('sc-panel');
      if (!s) return;
      var mx = Math.max.apply(null, [1].concat(s.m));
      p.innerHTML = '<h3>' + esc(short(s.n)) + '</h3><div class="sc-sub">' + linesOf(s.n).map(bul).join('') + ' ' + esc(s.b) + '</div>' +
        '<div class="sc-big">' + (s.k ? s.xr.toFixed(1) + '×' : '0') + '</div><div class="sc-sub">' + (s.k ? 'the subway-wide rate' : 'no matching crimes reported') + '</div>' +
        '<div class="sc-stat"><span>Crimes (' + esc(OFF[off][0].toLowerCase()) + ')</span><b>' + s.k + '</b></div>' +
        '<div class="sc-stat"><span>Entries</span><b>' + fmt(s.r) + '</b></div>' +
        '<div class="sc-stat"><span>One crime per</span><b>' + (s.k ? fmt(s.per) + ' entries' : '—') + '</b></div>' +
        '<div style="margin-top:.6rem">' + s.m.map(function (v, i) { return i === 0 ? '' : '<div class="sc-row"><span>' + MIXN[i] + '</span><div class="sc-bar"><i style="width:' + (v / mx * 100) + '%"></i></div><b>' + v + '</b></div>'; }).join('') + '</div>' +
        '<p class="sc-sub" style="margin-top:.6rem">Murders aren\'t shown: NYPD publishes them without station locations.</p>';
    }
    function li(s, i, val, lab, max) {
      return '<li tabindex="0" data-i="' + s.i + '"><span class="sc-n">' + (i + 1) + '</span><div><div class="sc-nm">' + esc(short(s.n)) + ' ' + linesOf(s.n).map(bul).join('') + '</div><div class="sc-meta">' + esc(s.b) + ' · ' + s.k + ' crimes · 1 per ' + fmt(s.per) + ' entries</div><div class="sc-bar"><i style="width:' + (val / max * 100).toFixed(1) + '%"></i></div></div><span class="sc-x">' + lab + '</span></li>';
    }
    function lists() {
      var r = rankList().slice(0, 25), mr = r.length ? r[0].xr : 1;
      $('sc-rate').innerHTML = r.map(function (s, i) { return li(s, i, s.xr, s.xr.toFixed(1) + '×', mr); }).join('') || '<li>Too few crimes of this type to rank stations.</li>';
      var w = S.slice().sort(function (a, b) { return b.k - a.k; }).slice(0, 12), mw = w[0].k || 1;
      $('sc-raw').innerHTML = w.map(function (s, i) { return li(s, i, s.k, s.k, mw); }).join('');
      $('sc-ratenote').textContent = off ? 'Showing ' + OFF[off][0].toLowerCase() + ' only, stations with at least 3.' : '';
    }
    $('sc-chips').innerHTML = '<span class="sc-sub">Offense</span> ' + OFF.map(function (o, i) { return '<button class="sc-chip" data-o="' + i + '" aria-pressed="' + (i === 0) + '">' + o[0] + '</button>'; }).join(' ');
    $('sc-chips').addEventListener('click', function (e) {
      var b = e.target.closest('button[data-o]'); if (!b) return;
      off = +b.dataset.o;
      document.querySelectorAll('.sc-chip').forEach(function (c) { c.setAttribute('aria-pressed', c === b); });
      calc(); lists(); draw(); panel();
    });
    var onRow = function (e) { var t = e.target.closest('li[data-i]'); if (t) pick(S[+t.dataset.i], true); };
    ['sc-rate', 'sc-raw'].forEach(function (id) {
      $(id).addEventListener('click', onRow);
      $(id).addEventListener('keydown', function (e) { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onRow(e); } });
    });
    var label = function (s) { return short(s.n) + ' (' + linesOf(s.n).join(',') + ') · ' + s.b; };
    $('sc-names').innerHTML = S.slice().sort(function (a, b) { return a.n.localeCompare(b.n); }).map(function (s) { return '<option value="' + esc(label(s)) + '">'; }).join('');
    var find = function () {
      var v = $('sc-find').value.trim().toLowerCase(); if (!v) return;
      var hit = S.filter(function (s) { return label(s).toLowerCase() === v; })[0] ||
        S.filter(function (s) { return short(s.n).toLowerCase().indexOf(v) === 0; }).sort(function (a, b) { return b.r - a.r; })[0];
      if (hit) pick(hit, true);
    };
    $('sc-find').addEventListener('change', find);
    $('sc-find').addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); find(); } });
    calc(); lists(); sel = rankList()[0];
    new ResizeObserver(fit).observe(svg);
    panel();
  }
})();
