/* TankerWatch — world map (Leaflet + vector land + single-canvas glyph layer).
 *
 * Global: TWMap
 *   init(elId, opts)          create the map in #elId. opts: {onSelect(mmsi), osm:false, countries:true, zoom:2}
 *   setVessels(list)          list of {mmsi,name,lat,lon,sog_kn,cog_deg,state,vessel_class,cargo_bbl,laden_fraction,confidence}
 *   setAircraft(list)         list of {icao24,callsign,lat,lon,heading_deg,velocity_ms,alt_m,on_ground}
 *   setTrack(mmsi, points, opts)  points: [{lat,lon,ts}] or [[lat,lon]]; opts {color}. clearTrack(mmsi) / clearTracks()
 *   focus(mmsi)               pan/zoom to a vessel, select it, show its track (if set)
 *   setLayer(name, bool)      'laden','ballast','partial','unknown','aircraft','osm','track','countries'
 *   fitWorld(), count(), select(mmsi), onSelect(fn), redraw(), getMap(), destroy()
 *
 * Rendering: all vessels + aircraft are drawn on ONE canvas by a custom L.Layer (no DOM per marker), using a
 * pre-rendered sprite atlas (square = stationary, triangle rotated by COG = moving, magenta plane = aircraft).
 * Positions are projected once per zoom level and translated per frame, so 5,000+ glyphs pan at 60 fps.
 * Vector land comes from the vendored TopoJSON world atlas (land-110m), drawn on a Leaflet canvas renderer,
 * repeated at ±360° so the world wraps seamlessly with worldCopyJump.
 */
(function (global) {
  'use strict';

  var MAX_CACHED_TRACKS = 6;      // tracks kept for vessels that are neither selected nor pinned (`show`)
  var COLORS = {
    laden: '#C00000', ballast: '#008080', partial: '#FFB000', unknown: '#808080', aircraft: '#800080',
    land: '#C0C0C0', sea: '#008080', ink: '#000000', navy: '#000080', white: '#FFFFFF', grey: '#C0C0C0',
    greyDark: '#808080', greyLight: '#DFDFDF'
  };
  var STATES = ['laden', 'ballast', 'partial', 'unknown'];
  var STATE_CODE = { laden: 0, ballast: 1, partial: 2, unknown: 3 };
  var DIRS = 16;                 // heading quantisation steps for the sprite atlas
  var SPRITE = 12;               // sprite cell size in CSS px
  var HALF = SPRITE / 2;
  var LAND_URL = '/vendor/world-atlas-2.0.2/land-110m.json';
  var COUNTRIES_URL = '/vendor/world-atlas-2.0.2/countries-110m.json';
  var OSM_URL = 'https://tile.openstreetmap.org/{z}/{x}/{y}.png';
  var COUNTRY_MIN_ZOOM = 4;

  var CSS = [
    '.tw-map{background:' + COLORS.sea + ';image-rendering:pixelated;}',
    '.tw-map .leaflet-container{font-family:Tahoma,Verdana,"MS Sans Serif","Segoe UI",sans-serif;font-size:1rem;}',
    '.tw-map .tw-glyph-canvas{pointer-events:none;}',
    '.tw-popup .leaflet-popup-content-wrapper{border-radius:0;background:#C0C0C0;color:#000;padding:0;',
    'border:2px solid;border-color:#fff #808080 #808080 #fff;box-shadow:none;}',
    '.tw-popup .leaflet-popup-content{margin:0;line-height:1.35;min-width:240px;}',
    '.tw-popup .leaflet-popup-tip{background:#C0C0C0;border:1px solid #808080;box-shadow:none;border-radius:0;}',
    '.leaflet-container .tw-popup a.leaflet-popup-close-button{color:#000;font:bold 1rem/16px Tahoma,Verdana,sans-serif;top:4px;right:4px;',
    'width:18px;height:16px;background:#C0C0C0;border:1px solid;border-color:#fff #808080 #808080 #fff;padding:0;text-align:center;text-decoration:none;}',
    '.tw-popup-title{background:#000080;color:#fff;font:bold 1rem/1.3 Tahoma,Verdana,sans-serif;',
    'padding:3px 26px 3px 6px;white-space:normal;overflow-wrap:anywhere;}',
    '.tw-popup-title small{display:block;font-weight:normal;font-size:1rem;}',
    '.tw-popup-body{padding:6px;}',
    '.tw-popup-table{border-collapse:collapse;width:100%;font:1rem Tahoma,Verdana,sans-serif;}',
    '.tw-popup-table td{padding:2px 4px;border-bottom:1px dotted #808080;}',
    '.tw-popup-table td:first-child{color:#4A4A4A;}',
    '.tw-popup-table td:last-child{text-align:right;font-family:"Courier New","Lucida Console",monospace;}',
    '.tw-popup-state{display:inline-block;width:8px;height:8px;border:1px solid #000;margin-right:4px;vertical-align:middle;}'
  ].join('\n');

  function injectCss() {
    if (document.getElementById('tw-map-style')) return;
    var s = document.createElement('style');
    s.id = 'tw-map-style';
    s.textContent = CSS;
    document.head.appendChild(s);
  }

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
    });
  }

  function num(v, d) {
    if (v == null || !isFinite(v)) return '—';
    return Number(v).toFixed(d == null ? 1 : d);
  }

  // ---------------------------------------------------------------- sprite atlas
  function Atlas(dpr) {
    this.dpr = dpr;
    this.cache = {};
  }
  Atlas.prototype.get = function (kind, color, dir) {
    var key = kind + '|' + color + '|' + dir;
    var c = this.cache[key];
    if (c) return c;
    c = document.createElement('canvas');
    c.width = c.height = SPRITE * this.dpr;
    var ctx = c.getContext('2d');
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    ctx.imageSmoothingEnabled = false;
    ctx.translate(HALF, HALF);
    ctx.lineWidth = 1;
    ctx.strokeStyle = COLORS.ink;
    ctx.fillStyle = color;
    if (kind === 'sq') {
      ctx.fillRect(-3, -3, 6, 6);
      ctx.strokeRect(-3.5, -3.5, 7, 7);
    } else {
      ctx.rotate((dir / DIRS) * Math.PI * 2);
      ctx.beginPath();
      if (kind === 'tri') {
        ctx.moveTo(0, -4.5); ctx.lineTo(3.5, 3.5); ctx.lineTo(0, 1.5); ctx.lineTo(-3.5, 3.5); ctx.closePath();
      } else { // plane
        ctx.moveTo(0, -5); ctx.lineTo(1, -3); ctx.lineTo(1, -1); ctx.lineTo(5, 1); ctx.lineTo(5, 2);
        ctx.lineTo(1, 1); ctx.lineTo(1, 3); ctx.lineTo(2.5, 4); ctx.lineTo(2.5, 5); ctx.lineTo(0, 4.3);
        ctx.lineTo(-2.5, 5); ctx.lineTo(-2.5, 4); ctx.lineTo(-1, 3); ctx.lineTo(-1, 1); ctx.lineTo(-5, 2);
        ctx.lineTo(-5, 1); ctx.lineTo(-1, -1); ctx.lineTo(-1, -3); ctx.closePath();
      }
      ctx.fill();
      ctx.stroke();
    }
    this.cache[key] = c;
    return c;
  };

  // ---------------------------------------------------------------- glyph layer
  var GlyphLayer = null;
  function glyphLayerClass() {
    if (GlyphLayer) return GlyphLayer;
    GlyphLayer = L.Layer.extend({
    initialize: function (owner) { this._o = owner; },

    onAdd: function (map) {
      this._map = map;
      var pane = map.getPane('tw-glyphs') || map.createPane('tw-glyphs');
      pane.style.zIndex = 450;
      this._canvas = L.DomUtil.create('canvas', 'tw-glyph-canvas leaflet-zoom-animated', pane);
      this._ctx = this._canvas.getContext('2d');
      this._dpr = Math.min(global.devicePixelRatio || 1, 2);
      this._atlas = new Atlas(this._dpr);
      map.on('move', this._onMove, this);
      map.on('moveend zoomend viewreset resize', this._reset, this);
      if (map.options.zoomAnimation && L.Browser.any3d) map.on('zoomanim', this._animateZoom, this);
      this._reset();
    },

    onRemove: function (map) {
      map.off('move', this._onMove, this);
      map.off('moveend zoomend viewreset resize', this._reset, this);
      map.off('zoomanim', this._animateZoom, this);
      L.DomUtil.remove(this._canvas);
      this._canvas = this._ctx = null;
    },

    _animateZoom: function (e) {
      var map = this._map;
      if (!map._latLngBoundsToNewLayerBounds) { this._canvas.style.visibility = 'hidden'; return; }
      var scale = map.getZoomScale(e.zoom);
      var offset = map._latLngBoundsToNewLayerBounds(map.getBounds(), e.zoom, e.center).min;
      L.DomUtil.setTransform(this._canvas, offset, scale);
    },

    _resize: function () {
      var size = this._map.getSize();
      var c = this._canvas;
      var w = Math.max(1, size.x), h = Math.max(1, size.y);
      if (c.width !== w * this._dpr || c.height !== h * this._dpr) {
        c.width = w * this._dpr; c.height = h * this._dpr;
        c.style.width = w + 'px'; c.style.height = h + 'px';
      }
    },

    _reset: function () {
      this._canvas.style.visibility = '';
      this._resize();
      this._zoom = this._map.getZoom();
      this._o._project(this._zoom);
      this._onMove();
    },

    _onMove: function () {
      if (this._raf) return;
      var self = this;
      this._raf = global.requestAnimationFrame(function () { self._raf = 0; self.draw(); });
    },

    draw: function () {
      var map = this._map, c = this._canvas;
      if (!map || !c) return;
      if (map.getZoom() !== this._zoom) { this._zoom = map.getZoom(); this._o._project(this._zoom); }
      var tl = map.containerPointToLayerPoint([0, 0]);
      L.DomUtil.setPosition(c, tl);
      var ctx = this._ctx, dpr = this._dpr;
      var w = c.width / dpr, h = c.height / dpr;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.imageSmoothingEnabled = false;
      ctx.clearRect(0, 0, w, h);
      this._o._paint(ctx, map, this._atlas, w, h);
    }
    });
    return GlyphLayer;
  }

  // ---------------------------------------------------------------- TWMap
  var TWMap = {
    map: null,
    _el: null,
    _opts: {},
    _layers: { laden: true, ballast: true, partial: true, unknown: true, aircraft: true, osm: false, track: true, countries: true },
    _vessels: [], _byMmsi: {}, _vx: null, _vy: null, _vState: null, _vDir: null, _vMoving: null, _vLat: null, _vLon: null,
    _vSx: null, _vSy: null,
    _aircraft: [], _ax: null, _ay: null, _aDir: null, _aSx: null, _aSy: null,
    _tracks: {}, _trackLayer: null, _trackRenderer: null,
    _selected: null, _popup: null, _glyphs: null, _land: null, _countries: null, _osm: null, _ro: null,
    _onSelect: null, _projZoom: null,

    /** Create the map inside element `elId`. Safe to call once; returns the Leaflet map (or null without Leaflet). */
    init: function (elId, opts) {
      opts = opts || {};
      this._opts = opts;
      var el = typeof elId === 'string' ? document.getElementById(elId) : elId;
      if (!el) { console.warn('TWMap.init: element not found', elId); return null; }
      this._el = el;
      el.classList.add('tw-map');
      if (!global.L) {
        el.textContent = 'MAP UNAVAILABLE — Leaflet not loaded';
        console.warn('TWMap.init: window.L missing');
        return null;
      }
      injectCss();
      if (typeof opts.onSelect === 'function') this._onSelect = opts.onSelect;
      if (opts.osm != null) this._layers.osm = !!opts.osm;
      if (opts.countries != null) this._layers.countries = !!opts.countries;

      var map = L.map(el, {
        worldCopyJump: true,
        center: opts.center || [20, 10],
        zoom: opts.zoom == null ? 2 : opts.zoom,
        minZoom: 1,
        maxZoom: 12,
        zoomSnap: 1,
        zoomDelta: 1,
        wheelPxPerZoomLevel: 90,
        attributionControl: false,
        zoomControl: true,
        preferCanvas: true,
        fadeAnimation: false,
        markerZoomAnimation: false,
        inertia: true
      });
      this.map = map;

      // panes: land (400 overlayPane) < tracks (440) < glyphs (450) < popups (700)
      map.createPane('tw-tracks').style.zIndex = 440;
      this._trackRenderer = L.canvas({ pane: 'tw-tracks', padding: 0.3 });
      this._trackLayer = L.layerGroup().addTo(map);

      this._osm = L.tileLayer(OSM_URL, { maxZoom: 19, crossOrigin: true, className: 'tw-osm' });
      if (this._layers.osm) this._osm.addTo(map);

      this._glyphs = new (glyphLayerClass())(this).addTo(map);

      map.on('click', this._onClick, this);
      map.on('zoomend', this._updateCountries, this);
      map.on('popupclose', function () { TWMap._popup = null; });

      this._loadLand();
      this._observe(el);
      return map;
    },

    /** Leaflet map instance (null before init). */
    getMap: function () { return this.map; },

    /** Register the selection callback (called with mmsi, or null when deselected). */
    onSelect: function (fn) { this._onSelect = typeof fn === 'function' ? fn : null; },

    /** Number of vessels currently loaded (for the count badge). */
    count: function () { return this._vessels.length; },

    /** Show the whole world. */
    fitWorld: function () {
      if (!this.map) return;
      this.map.setView([15, 10], 1, { animate: false });
    },

    // ------------------------------------------------------------ data
    /** Replace the vessel set. Each item: {mmsi,name,lat,lon,sog_kn,cog_deg,state,vessel_class,cargo_bbl,laden_fraction,confidence}. */
    setVessels: function (list) {
      list = Array.isArray(list) ? list : [];
      var n = list.length;
      var lat = new Float64Array(n), lon = new Float64Array(n), st = new Uint8Array(n), dir = new Uint8Array(n), mv = new Uint8Array(n);
      var by = {};
      var out = new Array(n), k = 0;
      for (var i = 0; i < n; i++) {
        var v = list[i];
        if (!v || !isFinite(v.lat) || !isFinite(v.lon)) continue;
        out[k] = v;
        lat[k] = +v.lat; lon[k] = +v.lon;
        var s = STATE_CODE[v.state]; st[k] = s == null ? 3 : s;
        var cog = +v.cog_deg; if (!isFinite(cog)) cog = +v.heading_deg || 0;
        dir[k] = Math.round((((cog % 360) + 360) % 360) / 360 * DIRS) % DIRS;
        mv[k] = (+v.sog_kn || 0) >= 0.5 ? 1 : 0;
        by[v.mmsi] = k;
        k++;
      }
      out.length = k;
      this._vessels = out; this._byMmsi = by;
      this._vLat = lat.subarray(0, k); this._vLon = lon.subarray(0, k);
      this._vState = st.subarray(0, k); this._vDir = dir.subarray(0, k); this._vMoving = mv.subarray(0, k);
      this._vx = new Float64Array(k); this._vy = new Float64Array(k);
      this._vSx = new Float32Array(k); this._vSy = new Float32Array(k);
      this._projZoom = null;
      if (this._selected != null && by[this._selected] == null && this._popup && this.map) this.map.closePopup();
      this.redraw();
    },

    /** Replace the aircraft set. Each item: {icao24,callsign,lat,lon,heading_deg,velocity_ms,alt_m,on_ground}. */
    setAircraft: function (list) {
      list = Array.isArray(list) ? list : [];
      var n = list.length, out = new Array(n), k = 0;
      var dir = new Uint8Array(n), lat = new Float64Array(n), lon = new Float64Array(n);
      for (var i = 0; i < n; i++) {
        var a = list[i];
        if (!a || !isFinite(a.lat) || !isFinite(a.lon)) continue;
        out[k] = a; lat[k] = +a.lat; lon[k] = +a.lon;
        var hd = +a.heading_deg || 0;
        dir[k] = Math.round((((hd % 360) + 360) % 360) / 360 * DIRS) % DIRS;
        k++;
      }
      out.length = k;
      this._aircraft = out; this._aDir = dir.subarray(0, k);
      this._aLat = lat.subarray(0, k); this._aLon = lon.subarray(0, k);
      this._ax = new Float64Array(k); this._ay = new Float64Array(k);
      this._aSx = new Float32Array(k); this._aSy = new Float32Array(k);
      this._projZoom = null;
      this.redraw();
    },

    /** Store a track for `mmsi`; drawn when the vessel is focused/selected or when opts.show is true (tracker screen). */
    setTrack: function (mmsi, points, opts) {
      opts = opts || {};
      var latlngs = [];
      (points || []).forEach(function (p) {
        if (Array.isArray(p)) { if (isFinite(p[0]) && isFinite(p[1])) latlngs.push([+p[0], +p[1]]); }
        else if (p && isFinite(p.lat) && isFinite(p.lon)) latlngs.push([+p.lat, +p.lon]);
      });
      var old = this._tracks[mmsi];
      if (old && old.line) this._trackLayer.removeLayer(old.line);
      var t = { mmsi: mmsi, latlngs: latlngs, color: opts.color || COLORS.navy, show: !!opts.show, line: null };
      this._tracks[mmsi] = t;
      if (t.show || this._selected == mmsi) this._showTrack(mmsi);
      return t;
    },

    clearTrack: function (mmsi) {
      var t = this._tracks[mmsi];
      if (!t) return;
      if (t.line) this._trackLayer.removeLayer(t.line);
      delete this._tracks[mmsi];
    },

    clearTracks: function () {
      for (var k in this._tracks) this.clearTrack(k);
    },

    _showTrack: function (mmsi) {
      var t = this._tracks[mmsi];
      if (!t || !this.map || !this._layers.track) return;
      if (t.line) this._trackLayer.removeLayer(t.line);
      if (t.latlngs.length < 2) { t.line = null; return; }
      t.line = L.polyline(t.latlngs, {
        renderer: this._trackRenderer, color: t.color, weight: 1, opacity: 1, smoothFactor: 0, interactive: false, lineJoin: 'miter'
      });
      // timestamp ticks: small squares every ~10 points
      var ticks = [];
      var step = Math.max(1, Math.floor(t.latlngs.length / 12));
      for (var i = 0; i < t.latlngs.length; i += step) {
        ticks.push(L.rectangle(L.latLng(t.latlngs[i]).toBounds(1), { renderer: this._trackRenderer, color: t.color, weight: 1, fill: true, fillOpacity: 1, interactive: false }));
      }
      var group = L.featureGroup([t.line].concat(ticks));
      t.line = group;
      this._trackLayer.addLayer(group);
    },

    _hideTrack: function (mmsi) {
      var t = this._tracks[mmsi];
      if (t && t.line) { this._trackLayer.removeLayer(t.line); t.line = null; }
    },

    /** Pan/zoom to a vessel, select it and show its track. */
    focus: function (mmsi) {
      var i = this._byMmsi[mmsi];
      if (i == null || !this.map) return false;
      var z = Math.max(this.map.getZoom(), 6);
      this.map.setView([this._vLat[i], this._vLon[i]], z, { animate: false });
      this.select(mmsi);
      return true;
    },

    /** Drop cached tracks nobody is looking at (not `show`n, not selected), oldest first, keeping at most `keep`. */
    _pruneTracks: function (keep) {
      var self = this, keys = Object.keys(this._tracks).filter(function (k) {
        var t = self._tracks[k]; return t && !t.show && String(k) !== String(self._selected);
      });
      while (keys.length > keep) { this.clearTrack(keys.shift()); }
    },

    /** Select a vessel (highlight + popup) without moving the map; pass null to clear. */
    select: function (mmsi) {
      if (this._selected != null && this._selected != mmsi) this._hideTrack(this._selected);
      this._selected = mmsi == null ? null : mmsi;
      // Each selection fetched a track; only the handful most recently looked at stays in memory
      // (a long session clicking through the fleet used to accumulate every track ever loaded).
      this._pruneTracks(MAX_CACHED_TRACKS);
      if (mmsi == null) { if (this.map) this.map.closePopup(); this.redraw(); return; }
      var i = this._byMmsi[mmsi];
      if (i == null) return;
      this._showTrack(mmsi);
      this._openPopup(this._vessels[i], [this._vLat[i], this._vLon[i]]);
      this.redraw();
      if (this._onSelect) this._onSelect(mmsi, this._vessels[i]);
    },

    /** Toggle a layer: 'laden','ballast','partial','unknown','aircraft','osm','track','countries'. */
    setLayer: function (name, on) {
      on = !!on;
      if (!(name in this._layers)) return;
      this._layers[name] = on;
      if (!this.map) return;
      if (name === 'osm') {
        if (on) { if (!this.map.hasLayer(this._osm)) this._osm.addTo(this.map); }
        else if (this.map.hasLayer(this._osm)) this.map.removeLayer(this._osm);
        if (this._land) this._land.setStyle({ fillOpacity: on ? 0 : 1 });
      } else if (name === 'track') {
        for (var k in this._tracks) { if (on) { if (this._tracks[k].show || this._selected == k) this._showTrack(k); } else this._hideTrack(k); }
      } else if (name === 'countries') {
        this._updateCountries();
      }
      this.redraw();
    },

    getLayer: function (name) { return !!this._layers[name]; },

    /** Force a glyph repaint. */
    redraw: function () { if (this._glyphs && this._glyphs._map) this._glyphs._onMove(); },

    /** Tear the map down (used by tests / screen switches that rebuild the DOM). */
    destroy: function () {
      if (this._ro) { this._ro.disconnect(); this._ro = null; }
      if (this.map) { this.map.remove(); this.map = null; }
      this._glyphs = this._land = this._countries = this._osm = this._popup = null;
      this._tracks = {};
      this._selected = null;
    },

    // ------------------------------------------------------------ internals
    _observe: function (el) {
      var self = this;
      if (global.ResizeObserver) {
        this._ro = new ResizeObserver(function () { if (self.map) { self.map.invalidateSize({ animate: false }); self.redraw(); } });
        this._ro.observe(el);
      } else {
        global.addEventListener('resize', function () { if (self.map) self.map.invalidateSize(); });
      }
    },

    _loadLand: function () {
      var self = this, map = this.map;
      if (!global.fetch) return;
      var renderer = L.canvas({ padding: 0.5 });
      fetch(LAND_URL).then(function (r) { if (!r.ok) throw new Error('land ' + r.status); return r.json(); }).then(function (topo) {
        if (!global.topojson || !self.map) return;
        var fc = topojson.feature(topo, topo.objects.land);
        self._land = L.geoJSON(wrapCopies(fc), {
          renderer: renderer, interactive: false, smoothFactor: 0,
          style: { color: COLORS.ink, weight: 1, opacity: 1, fillColor: COLORS.land, fillOpacity: self._layers.osm ? 0 : 1, lineJoin: 'miter' }
        }).addTo(self.map);
        self._land.bringToBack();
      }).catch(function (e) { console.warn('TWMap: land layer unavailable:', e && e.message ? e.message : e); });

      fetch(COUNTRIES_URL).then(function (r) { if (!r.ok) throw new Error('countries ' + r.status); return r.json(); }).then(function (topo) {
        if (!global.topojson || !self.map) return;
        var mesh = topojson.mesh(topo, topo.objects.countries, function (a, b) { return a !== b; });
        self._countries = L.geoJSON(wrapCopies({ type: 'Feature', geometry: mesh, properties: {} }), {
          renderer: renderer, interactive: false, smoothFactor: 0,
          style: { color: COLORS.ink, weight: 1, opacity: 1, dashArray: '1 2', fill: false }
        });
        self._updateCountries();
      }).catch(function (e) { console.warn('TWMap: countries layer unavailable:', e && e.message ? e.message : e); });
    },

    _updateCountries: function () {
      if (!this._countries || !this.map) return;
      var want = this._layers.countries && this.map.getZoom() >= COUNTRY_MIN_ZOOM;
      var has = this.map.hasLayer(this._countries);
      if (want && !has) this._countries.addTo(this.map);
      else if (!want && has) this.map.removeLayer(this._countries);
    },

    /** Project all lat/lon into world pixel coordinates at `zoom` (cached until zoom changes or data changes). */
    _project: function (zoom) {
      if (this._projZoom === zoom || !this.map) return;
      var map = this.map, i, n;
      if (this._vLat) for (i = 0, n = this._vLat.length; i < n; i++) {
        var p = map.project([this._vLat[i], this._vLon[i]], zoom); this._vx[i] = p.x; this._vy[i] = p.y;
      }
      if (this._aLat) for (i = 0, n = this._aLat.length; i < n; i++) {
        var q = map.project([this._aLat[i], this._aLon[i]], zoom); this._ax[i] = q.x; this._ay[i] = q.y;
      }
      this._projZoom = zoom;
    },

    _paint: function (ctx, map, atlas, w, h) {
      var zoom = map.getZoom();
      this._project(zoom);
      var origin = map.getPixelBounds().min;
      var ox = origin.x, oy = origin.y;
      var W = map.options.crs.scale(zoom);     // world width in px at this zoom
      var layers = this._layers;
      var i, n, x, y, k, sx, sy;

      // vessels
      var vx = this._vx, vy = this._vy, st = this._vState, dir = this._vDir, mv = this._vMoving, sxs = this._vSx, sys = this._vSy;
      var show = [layers.laden, layers.ballast, layers.partial, layers.unknown];
      var selIdx = this._selected != null ? this._byMmsi[this._selected] : null;
      if (vx) for (i = 0, n = vx.length; i < n; i++) {
        sxs[i] = NaN; sys[i] = NaN;
        if (!show[st[i]]) continue;
        y = vy[i] - oy;
        if (y < -HALF || y > h + HALF) continue;
        x = vx[i] - ox;
        for (k = -1; k <= 1; k++) {
          sx = x + k * W;
          if (sx < -HALF || sx > w + HALF) continue;
          var color = COLORS[STATES[st[i]]];
          var spr = mv[i] ? atlas.get('tri', color, dir[i]) : atlas.get('sq', color, 0);
          sx = Math.round(sx); sy = Math.round(y);
          ctx.drawImage(spr, sx - HALF, sy - HALF, SPRITE, SPRITE);
          sxs[i] = sx; sys[i] = sy;
        }
      }
      // aircraft
      var ax = this._ax, ay = this._ay, ad = this._aDir, asx = this._aSx, asy = this._aSy;
      if (ax && layers.aircraft) for (i = 0, n = ax.length; i < n; i++) {
        asx[i] = NaN; asy[i] = NaN;
        y = ay[i] - oy;
        if (y < -HALF || y > h + HALF) continue;
        x = ax[i] - ox;
        for (k = -1; k <= 1; k++) {
          sx = x + k * W;
          if (sx < -HALF || sx > w + HALF) continue;
          sx = Math.round(sx); sy = Math.round(y);
          ctx.drawImage(atlas.get('plane', COLORS.aircraft, ad[i]), sx - HALF, sy - HALF, SPRITE, SPRITE);
          asx[i] = sx; asy[i] = sy;
        }
      } else if (asx) { for (i = 0, n = asx.length; i < n; i++) { asx[i] = NaN; } }

      // selection box (white outer, black inner, square)
      if (selIdx != null && sxs && !isNaN(sxs[selIdx])) {
        sx = sxs[selIdx]; sy = sys[selIdx];
        ctx.lineWidth = 1;
        ctx.strokeStyle = COLORS.white; ctx.strokeRect(sx - 8.5, sy - 8.5, 17, 17);
        ctx.strokeStyle = COLORS.ink; ctx.strokeRect(sx - 7.5, sy - 7.5, 15, 15);
      }
    },

    _onClick: function (e) {
      var p = e.containerPoint, best = -1, bestD = 64, i, n, dx, dy, d;
      var sxs = this._vSx, sys = this._vSy;
      if (sxs) for (i = 0, n = sxs.length; i < n; i++) {
        if (isNaN(sxs[i])) continue;
        dx = sxs[i] - p.x; dy = sys[i] - p.y; d = dx * dx + dy * dy;
        if (d < bestD) { bestD = d; best = i; }
      }
      if (best >= 0) { this.select(this._vessels[best].mmsi); return; }
      var asx = this._aSx, asy = this._aSy, bestA = -1; bestD = 64;
      if (asx) for (i = 0, n = asx.length; i < n; i++) {
        if (isNaN(asx[i])) continue;
        dx = asx[i] - p.x; dy = asy[i] - p.y; d = dx * dx + dy * dy;
        if (d < bestD) { bestD = d; bestA = i; }
      }
      if (bestA >= 0) { this._openAircraftPopup(this._aircraft[bestA], [this._aLat[bestA], this._aLon[bestA]]); return; }
      if (this._selected != null) {
        this._hideTrack(this._selected);
        this._selected = null;
        this.redraw();
        if (this._onSelect) this._onSelect(null, null);
      }
    },

    _popupFor: function (title, sub, rows) {
      var html = '<div class="tw-popup-title">' + esc(title) + (sub ? '<small>' + esc(sub) + '</small>' : '') + '</div>' +
        '<div class="tw-popup-body"><table class="tw-popup-table">';
      rows.forEach(function (r) { html += '<tr><td>' + esc(r[0]) + '</td><td>' + (r[2] ? r[1] : esc(r[1])) + '</td></tr>'; });
      return html + '</table></div>';
    },

    _openPopup: function (v, latlng) {
      if (!this.map) return;
      var state = v.state || 'unknown';
      var stateHtml = '<span class="tw-popup-state" style="background:' + (COLORS[state] || COLORS.unknown) + '"></span>' + esc(state.toUpperCase());
      var html = this._popupFor(v.name || ('MMSI ' + v.mmsi), String(v.mmsi), [
        ['Class', v.vessel_class || 'UNKNOWN'],
        ['State', stateHtml, true],
        ['Laden', v.laden_fraction == null ? '—' : Math.round(v.laden_fraction * 100) + ' %'],
        ['Cargo', v.cargo_bbl == null ? '—' : num(v.cargo_bbl / 1e6, 2) + ' Mbbl'],
        ['Speed', num(v.sog_kn, 1) + ' kn'],
        ['Course', v.cog_deg == null ? '—' : Math.round(v.cog_deg) + '°'],
        ['Confidence', v.confidence == null ? '—' : Math.round(v.confidence * 100) + ' %']
      ]);
      this._popup = L.popup({ className: 'tw-popup', closeButton: true, autoPan: true, autoPanPadding: [12, 12], keepInView: true, maxWidth: 300, offset: [0, -6] })
        .setLatLng(latlng).setContent(html).openOn(this.map);
    },

    _openAircraftPopup: function (a, latlng) {
      var html = this._popupFor(a.callsign || a.icao24, a.icao24, [
        ['Altitude', a.alt_m == null ? '—' : Math.round(a.alt_m) + ' m'],
        ['Speed', a.velocity_ms == null ? '—' : num(a.velocity_ms * 1.94384, 0) + ' kn'],
        ['Heading', a.heading_deg == null ? '—' : Math.round(a.heading_deg) + '°'],
        ['On ground', a.on_ground ? 'yes' : 'no']
      ]);
      this._popup = L.popup({ className: 'tw-popup', closeButton: true, autoPan: true, autoPanPadding: [12, 12], keepInView: true, maxWidth: 300, offset: [0, -6] })
        .setLatLng(latlng).setContent(html).openOn(this.map);
    }
  };

  /** Return a FeatureCollection with the geometry repeated at lon−360, lon, lon+360 so the world wraps. */
  function wrapCopies(geo) {
    var feats = geo.type === 'FeatureCollection' ? geo.features : [geo];
    var out = [];
    feats = feats.map(function (f) { return { type: 'Feature', properties: f.properties || {}, geometry: unwrapGeom(f.geometry) }; });
    [-360, 0, 360].forEach(function (dx) {
      feats.forEach(function (f) {
        out.push({ type: 'Feature', properties: f.properties, geometry: dx === 0 ? f.geometry : shiftGeom(f.geometry, dx) });
      });
    });
    return { type: 'FeatureCollection', features: out };
  }

  function shiftGeom(g, dx) {
    function sh(c) { return typeof c[0] === 'number' ? [c[0] + dx, c[1]] : c.map(sh); }
    return { type: g.type, coordinates: sh(g.coordinates) };
  }

  /** Unwrap longitudes along each ring/line so a jump of >180° (antimeridian crossing, e.g. Fiji, Chukotka)
   *  continues past ±180 instead of drawing an edge across the whole world. The ±360 copies fill in the rest. */
  function unwrapGeom(g) {
    function ring(r) {
      if (!r.length || typeof r[0][0] !== 'number') return r.map(ring);
      var out = new Array(r.length), off = 0, prev = r[0][0];
      out[0] = r[0];
      for (var i = 1; i < r.length; i++) {
        var lon = r[i][0];
        if (lon - prev > 180) off -= 360; else if (lon - prev < -180) off += 360;
        prev = lon;
        out[i] = off ? [lon + off, r[i][1]] : r[i];
      }
      return out;
    }
    return { type: g.type, coordinates: ring(g.coordinates) };
  }

  global.TWMap = TWMap;
})(typeof window !== 'undefined' ? window : this);
