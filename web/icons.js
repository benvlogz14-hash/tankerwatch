/* TankerWatch — pixel-art SVG icons (Win95 style).
 *
 * Every icon is drawn on a 16×16 integer grid as 16 strings of 16 characters.
 * Each character maps to one flat palette colour ('.' = transparent). Horizontal
 * runs of the same colour are merged into one <rect>, and the whole icon is
 * rendered with shape-rendering="crispEdges" so pixels stay hard at any size.
 *
 * Public API (global):
 *   TWIcons.svg(name, size)  -> SVG markup string (size defaults to 16)
 *   TWIcons.names()          -> list of available icon names
 *   TWIcons.has(name)        -> boolean
 *
 * Palette letters:
 *   k black  w white  g grey  d dark-grey  l light-grey  n navy  b navy-2
 *   t teal   a amber  r red   G green      p phosphor    m magenta
 */
(function (global) {
  'use strict';

  var PALETTE = {
    k: '#000000', w: '#FFFFFF', g: '#C0C0C0', d: '#808080', l: '#DFDFDF',
    n: '#000080', b: '#1084D0', t: '#008080', a: '#FFB000', r: '#C00000',
    G: '#008000', p: '#33FF33', m: '#800080'
  };

  /* ---- icon grids ------------------------------------------------------ */
  var GRIDS = {
    /* Oil tanker, side view: red hull, white superstructure, black deck. */
    ship: [
      '................',
      '..........ww....',
      '..........ww....',
      '.........wwww...',
      '.........wdww...',
      '.........wwww...',
      '.kk..kk..wwww...',
      '.kk..kk..wwww...',
      'kkkkkkkkkkkkkkk.',
      'rrrrrrrrrrrrrrr.',
      'rrrrrrrrrrrrrrr.',
      '.rrrrrrrrrrrrr..',
      '..rrrrrrrrrrr...',
      '...kkkkkkkkk....',
      '................',
      '................'
    ],
    /* Aircraft, plan view. */
    plane: [
      '.......kk.......',
      '.......mm.......',
      '.......mm.......',
      '......mmmm......',
      '......mmmm......',
      '..mmmmmmmmmmmm..',
      'mmmmmmmmmmmmmmmm',
      'mmmmmmmmmmmmmmmm',
      '..mmmmmmmmmmmm..',
      '......mmmm......',
      '......mmmm......',
      '......mmmm......',
      '....mmmmmmmm....',
      '....mmmmmmmm....',
      '.......mm.......',
      '................'
    ],
    /* Oil barrel: amber with black hoops and a dark shaded side. */
    barrel: [
      '................',
      '....kkkkkkkk....',
      '...kaaaaaaddk...',
      '...kaaaaaaddk...',
      '...kkkkkkkkkk...',
      '...kaaaaaaddk...',
      '...kaaaaaaddk...',
      '...kaaaaaaddk...',
      '...kaaaaaaddk...',
      '...kkkkkkkkkk...',
      '...kaaaaaaddk...',
      '...kaaaaaaddk...',
      '...kaaaaaaddk...',
      '...kkkkkkkkkk...',
      '................',
      '................'
    ],
    /* Globe: teal sea, green land, black outline. */
    globe: [
      '.....kkkkkk.....',
      '...kkttttttkk...',
      '..kttGGttttttk..',
      '.kttGGGGtttttGk.',
      '.ktGGGGGttttGGk.',
      'kttGGGGttttttGGk',
      'kttGGGtttttttGtk',
      'ktttGttttttttttk',
      'kttttttGGGtttttk',
      'kttttttGGGGttttk',
      '.ktttttGGGGtttk.',
      '.kttttttGGttttk.',
      '..kttttttttttk..',
      '...kkttttttkk...',
      '.....kkkkkk.....',
      '................'
    ],
    /* Bar chart with axes. */
    chart: [
      '................',
      'k...............',
      'k...............',
      'k.........nn....',
      'k.........nn....',
      'k.....nn..nn....',
      'k.....nn..nn....',
      'k.rr..nn..nn....',
      'k.rr..nn..nn....',
      'k.rr..nn..nn....',
      'k.rr..nn..nn.rr.',
      'k.rr..nn..nn.rr.',
      'k.rr..nn..nn.rr.',
      'kkkkkkkkkkkkkkkk',
      '................',
      '................'
    ],
    /* Radio dish with waves. */
    signal: [
      '................',
      '..k.........k...',
      '.k.k.......k.k..',
      'k.k.k.....k.k.k.',
      'k.k.k.aaa.k.k.k.',
      '.k.k.aaaaa.k.k..',
      '..k..aaaaa..k...',
      '.....aaaaa......',
      '.....kaaak......',
      '......kak.......',
      '.......k........',
      '.......k........',
      '.......k........',
      '.....kkkkk......',
      '................',
      '................'
    ],
    /* CRT terminal: grey bezel, black screen, phosphor prompt. */
    terminal: [
      'gggggggggggggggg',
      'gkkkkkkkkkkkkkkg',
      'gkpp.kkkkkkkkkkg',
      'gk.pp.kkkkkkkkkg',
      'gk..pp.kkkkkkkkg',
      'gk.pp..kkkkkkkkg',
      'gkpp...ppppkkkkg',
      'gkkkkkkkkkkkkkkg',
      'gkkkkkkkkkkkkkkg',
      'gggggggggggggggg',
      'dddddddddddddddd',
      '......gggg......',
      '......gggg......',
      '...dddddddddd...',
      '...dddddddddd...',
      '................'
    ],
    /* Eight-tooth gear. */
    gear: [
      '......kkkk......',
      '......kddk......',
      '..kkk.kddk.kkk..',
      '..kddkkddkkddk..',
      '..kddddddddddk..',
      '...kdddkkdddk...',
      'kkkdddk..kdddkkk',
      'kdddddk..kdddddk',
      'kdddddk..kdddddk',
      'kkkdddk..kdddkkk',
      '...kdddkkdddk...',
      '..kddddddddddk..',
      '..kddkkddkkddk..',
      '..kkk.kddk.kkk..',
      '......kddk......',
      '......kkkk......'
    ],
    /* Door key, amber. */
    key: [
      '................',
      '....kkkkk.......',
      '...kaaaaak......',
      '..kaakkkaak.....',
      '..kakk.kkak.....',
      '..kakk.kkak.....',
      '..kaakkkaak.....',
      '...kaaaaakk.....',
      '....kkkkkaak....',
      '.........kaak...',
      '..........kaak..',
      '..........kakak.',
      '...........kaaak',
      '...........kakk.',
      '............kk..',
      '................'
    ],
    /* Mains plug with cable. */
    plug: [
      '....k....k......',
      '....k....k......',
      '....k....k......',
      '..kkkkkkkkkk....',
      '..kggggggggk....',
      '..kggggggggk....',
      '..kggggggggk....',
      '...kggggggk.....',
      '....kggggk......',
      '.....kkkk.......',
      '......kk........',
      '......kk........',
      '......kk........',
      '......kkk.......',
      '.......kkk......',
      '................'
    ],
    /* Play triangle. */
    play: [
      '................',
      '....k...........',
      '....kk..........',
      '....kGk.........',
      '....kGGk........',
      '....kGGGk.......',
      '....kGGGGk......',
      '....kGGGGGk.....',
      '....kGGGGGk.....',
      '....kGGGGk......',
      '....kGGGk.......',
      '....kGGk........',
      '....kGk.........',
      '....kk..........',
      '....k...........',
      '................'
    ],
    /* Stop square. */
    stop: [
      '................',
      '................',
      '..kkkkkkkkkkkk..',
      '..krrrrrrrrrrk..',
      '..krrrrrrrrrrk..',
      '..krrrrrrrrrrk..',
      '..krrrrrrrrrrk..',
      '..krrrrrrrrrrk..',
      '..krrrrrrrrrrk..',
      '..krrrrrrrrrrk..',
      '..krrrrrrrrrrk..',
      '..krrrrrrrrrrk..',
      '..krrrrrrrrrrk..',
      '..kkkkkkkkkkkk..',
      '................',
      '................'
    ],
    /* 3.5" floppy disk. */
    floppy: [
      'kkkkkkkkkkkkkkk.',
      'knnkggggggggknnk',
      'knnkggggggggknnk',
      'knnkgggggkkgknnk',
      'knnkgggggkkgknnk',
      'knnkggggggggknnk',
      'knnnkkkkkkkknnnk',
      'knnnnnnnnnnnnnnk',
      'knnnnnnnnnnnnnnk',
      'knnkkkkkkkkkknnk',
      'knnkwwwwwwwwknnk',
      'knnkwkkkkkkwknnk',
      'knnkwwwwwwwwknnk',
      'knnkwkkkkkkwknnk',
      'knnkwwwwwwwwknnk',
      'kkkkkkkkkkkkkkkk'
    ],
    /* Manila folder. */
    folder: [
      '................',
      '................',
      '.kkkkkk.........',
      'kaaaaaakkkkkkkk.',
      'kaaaaaaaaaaaaak.',
      'kaaaaaaaaaaaaak.',
      'kkkkkkkkkkkkkkkk',
      'kaaaaaaaaaaaaaak',
      'kaaaaaaaaaaaaaak',
      'kaaaaaaaaaaaaaak',
      'kaaaaaaaaaaaaaak',
      'kaaaaaaaaaaaaaak',
      'kaaaaaaaaaaaaaak',
      'kkkkkkkkkkkkkkkk',
      '................',
      '................'
    ],
    /* Warning triangle. */
    warning: [
      '.......kk.......',
      '.......kk.......',
      '......kaak......',
      '......kaak......',
      '.....kaaaak.....',
      '.....kakkak.....',
      '....kaakkaak....',
      '....kaakkaak....',
      '...kaaakkaaak...',
      '...kaaaaaaaak...',
      '..kaaaakkaaaak..',
      '..kaaaaaaaaaak..',
      '.kaaaaaaaaaaaak.',
      '.kkkkkkkkkkkkkk.',
      '................',
      '................'
    ],
    /* Extra: dashboard tile grid. */
    grid: [
      '................',
      '.kkkkkk.kkkkkk..',
      '.knnnnk.kttttk..',
      '.knnnnk.kttttk..',
      '.knnnnk.kttttk..',
      '.knnnnk.kttttk..',
      '.kkkkkk.kkkkkk..',
      '................',
      '.kkkkkk.kkkkkk..',
      '.kaaaak.krrrrk..',
      '.kaaaak.krrrrk..',
      '.kaaaak.krrrrk..',
      '.kaaaak.krrrrk..',
      '.kkkkkk.kkkkkk..',
      '................',
      '................'
    ],
    /* Extra: list / table. */
    list: [
      '................',
      'kkkkkkkkkkkkkkkk',
      'kggggggggggggggk',
      'kkkkkkkkkkkkkkkk',
      'kwwwwkwwwwwwwwwk',
      'kkkkkkkkkkkkkkkk',
      'kwwwwkwwwwwwwwwk',
      'kkkkkkkkkkkkkkkk',
      'kwwwwkwwwwwwwwwk',
      'kkkkkkkkkkkkkkkk',
      'kwwwwkwwwwwwwwwk',
      'kkkkkkkkkkkkkkkk',
      'kwwwwkwwwwwwwwwk',
      'kkkkkkkkkkkkkkkk',
      '................',
      '................'
    ],
    /* Extra: dollar coin. */
    dollar: [
      '.....kkkkkk.....',
      '...kkaaaaaakk...',
      '..kaaaaakaaaak..',
      '.kaaaakkkkkaaak.',
      '.kaaakakakkaaak.',
      'kaaaakakaaaaaaak',
      'kaaaakkkkkaaaaak',
      'kaaaaakakkkaaaak',
      'kaaaaaakakakaaak',
      'kaaaaaakakakaaak',
      '.kaaakkkkkkaaak.',
      '.kaaaaakaaaaaak.',
      '..kaaaaakaaaak..',
      '...kkaaaaaakk...',
      '.....kkkkkk.....',
      '................'
    ],
    /* Extra: refresh arrows. */
    refresh: [
      '................',
      '....kkkkkk......',
      '...kkkkkkkk.....',
      '..kkk....kkk.k..',
      '..kk......kkkk..',
      '.kk.......kkkk..',
      '.kk......kkkkk..',
      '................',
      '..kkkkk......kk.',
      '..kkkk.......kk.',
      '..kkkk......kk..',
      '..kkk....kkk....',
      '.....kkkkkkkk...',
      '......kkkkkk....',
      '................',
      '................'
    ],
    /* Extra: info balloon. */
    info: [
      '.....kkkkkk.....',
      '...kkwwwwwwkk...',
      '..kwwwwwwwwwwk..',
      '.kwwwwwnnwwwwwk.',
      '.kwwwwwnnwwwwwk.',
      'kwwwwwwwwwwwwwwk',
      'kwwwwwnnnwwwwwwk',
      'kwwwwwwnnwwwwwwk',
      'kwwwwwwnnwwwwwwk',
      'kwwwwwwnnwwwwwwk',
      '.kwwwwnnnnwwwwk.',
      '.kwwwwwwwwwwwwk.',
      '..kwwwwwwwwwwk..',
      '...kkwwwwwwkk...',
      '.....kkkkkk.....',
      '................'
    ],
    /* Extra: question balloon. */
    question: [
      '.....kkkkkk.....',
      '...kkwwwwwwkk...',
      '..kwwwnnnnwwwk..',
      '.kwwwnnwwnnwwwk.',
      '.kwwwnnwwnnwwwk.',
      'kwwwwwwwwnnwwwwk',
      'kwwwwwwwnnwwwwwk',
      'kwwwwwwnnwwwwwwk',
      'kwwwwwwnnwwwwwwk',
      'kwwwwwwwwwwwwwwk',
      '.kwwwwwnnwwwwwk.',
      '.kwwwwwnnwwwwwk.',
      '..kwwwwwwwwwwk..',
      '...kkwwwwwwkk...',
      '.....kkkkkk.....',
      '................'
    ]
  };

  /* ---- renderer -------------------------------------------------------- */
  var cache = {};

  function escapeAttr(s) {
    return String(s).replace(/[&<>"]/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
    });
  }

  /** Convert a 16-row grid into merged <rect> elements. */
  function rects(grid) {
    var out = [];
    for (var y = 0; y < grid.length; y++) {
      var row = grid[y];
      var x = 0;
      while (x < row.length) {
        var ch = row[x];
        if (ch === '.' || !PALETTE[ch]) { x++; continue; }
        var start = x;
        while (x < row.length && row[x] === ch) x++;
        out.push('<rect x="' + start + '" y="' + y + '" width="' + (x - start) +
                 '" height="1" fill="' + PALETTE[ch] + '"/>');
      }
    }
    return out.join('');
  }

  /**
   * Return SVG markup for `name` at `size` pixels (16 or 24 recommended).
   * Unknown names fall back to the warning icon so callers never get empty markup.
   */
  function svg(name, size) {
    size = Number(size) || 16;
    var key = name + '@' + size;
    if (cache[key]) return cache[key];
    var grid = GRIDS[name] || GRIDS.warning;
    var markup = '<svg xmlns="http://www.w3.org/2000/svg" class="tw-icon tw-icon-' + escapeAttr(name) +
      '" width="' + size + '" height="' + size + '" viewBox="0 0 16 16" shape-rendering="crispEdges" ' +
      'role="img" aria-hidden="true" focusable="false">' + rects(grid) + '</svg>';
    cache[key] = markup;
    return markup;
  }

  function names() { return Object.keys(GRIDS); }
  function has(name) { return Object.prototype.hasOwnProperty.call(GRIDS, name); }

  var TWIcons = { svg: svg, names: names, has: has, GRIDS: GRIDS, PALETTE: PALETTE };
  global.TWIcons = TWIcons;
  if (typeof module !== 'undefined' && module.exports) module.exports = TWIcons;
})(typeof window !== 'undefined' ? window : globalThis);
