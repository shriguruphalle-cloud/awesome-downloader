/* The home page's playable backgrounds: Quartz, Comet and Raincatcher.
   Each is a wallpaper first. Behind the home page it plays itself, slowly and
   dimmed where the text sits, and follows the pointer. An arrow key hands it
   to the person: the page fades away, the game has the whole of it, and Esc
   brings the page back.

   Light on purpose: one 2D canvas, blocks drawn once and copied from then on,
   at most 30 frames a second behind the page and only when something moved,
   nothing at all while the window or the tab isn't the one in use. home.js
   loads this file only when a game is wanted. */
window.AWDGames = (() => {
  'use strict';

  const FLOOR = 78;                 // the snow at the foot, under the corner buttons and the key hints
  const EDGE = 12;                  // between the page's edge and the field's outline
  const MELT = .20;                 // seconds a block of a full line takes to go
  const SWEEP = .22;                // and for the break to run the length of the line
  const TINTS = [[70, 172, 255], [148, 128, 255], [52, 220, 168], [255, 186, 74], [255, 104, 138]];
  const [ICE, LILAC, MINT, HONEY, ROSE] = TINTS;
  const SNOW = [226, 238, 255];
  const TAU = Math.PI * 2;
  const rgba = (c, a) => `rgba(${c[0]},${c[1]},${c[2]},${a})`;
  const pick = (list) => list[Math.floor(Math.random() * list.length)];
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

  let host = null;                  // what home.js lends us: canStart, best, onScore, onPlay
  let cv = null, x = null, W = 0, H = 0, dpr = 1;
  let name = null, game = null;
  let playing = false, paused = false, over = false;
  let active = true, moving = true; // the window is in use; animation is allowed
  let raf = 0, timer = 0, lastT = 0, dirty = true, hush = 1;
  let score = 0, pointer = null;    // {x, y, t}
  let bits = [];                    // the sparkle when something melts or is caught
  const held = {};

  // ------------------------------------------------------------ frosted glass
  const sprites = new Map();
  let grain = null;
  function noise() {
    if (grain) return grain;
    grain = document.createElement('canvas'); grain.width = grain.height = 96;
    const g = grain.getContext('2d'), d = g.createImageData(96, 96);
    for (let i = 0; i < d.data.length; i += 4) {
      d.data[i] = d.data[i + 1] = d.data[i + 2] = Math.random() < .6 ? 255 : 0; d.data[i + 3] = Math.random() * 20;
    }
    g.putImageData(d, 0, 0);
    return grain;
  }
  const PAD = 16;                   // room round a sprite for its shadow and glow
  function sprite(key, w, h, paint, scale) {
    const k = scale || dpr, id = `${key}|${w}|${h}|${k}`;
    let s = sprites.get(id);
    if (s) return s;
    s = document.createElement('canvas');
    s.width = Math.ceil((w + 2 * PAD) * k); s.height = Math.ceil((h + 2 * PAD) * k);
    s.lw = w + 2 * PAD; s.lh = h + 2 * PAD;
    const g = s.getContext('2d');
    g.scale(k, k); g.translate(PAD, PAD);
    paint(g);
    if (sprites.size > 160) sprites.clear();
    sprites.set(id, s);
    return s;
  }
  // A pane of frosted glass: milky, tinted, grained, lit from the upper left.
  function pane(g, w, h, r, c, lit) {
    const shape = () => { g.beginPath(); g.roundRect(0, 0, w, h, r); };
    g.save();                       // its shadow, only outside it
    g.beginPath(); g.rect(-PAD, -PAD, w + 2 * PAD, h + 2 * PAD); g.roundRect(0, 0, w, h, r); g.clip('evenodd');
    g.shadowColor = lit ? rgba(c, .75) : 'rgba(2,6,18,.55)';
    g.shadowBlur = (lit ? 13 : 9) * (g.getTransform().a || 1); g.shadowOffsetY = lit ? 0 : 3 * (g.getTransform().a || 1);
    g.fillStyle = '#000'; shape(); g.fill();
    g.restore();
    g.save(); shape(); g.clip();
    let f = g.createLinearGradient(0, 0, w, h);
    f.addColorStop(0, rgba(c, lit ? .78 : .60)); f.addColorStop(1, rgba(c, lit ? .56 : .38));
    g.fillStyle = f; g.fillRect(0, 0, w, h);
    g.fillStyle = `rgba(255,255,255,${lit ? .17 : .09})`; g.fillRect(0, 0, w, h);
    const m = Math.max(w, h);
    f = g.createRadialGradient(w * .22, h * .12, 0, w * .22, h * .12, m * .85);
    f.addColorStop(0, 'rgba(255,255,255,.40)'); f.addColorStop(.45, 'rgba(255,255,255,.10)'); f.addColorStop(1, 'rgba(255,255,255,0)');
    g.fillStyle = f; g.fillRect(0, 0, w, h);
    f = g.createRadialGradient(w * .85, h * .95, 0, w * .85, h * .95, m * .7);
    f.addColorStop(0, rgba(c, .55)); f.addColorStop(1, rgba(c, 0));
    g.fillStyle = f; g.fillRect(0, 0, w, h);
    g.save();                       // light gathered in the edge, as thick glass has
    g.shadowColor = `rgba(255,255,255,${lit ? .85 : .6})`; g.shadowBlur = Math.min(w, h) * .2 * (g.getTransform().a || 1);
    g.strokeStyle = 'rgba(255,255,255,.35)'; g.lineWidth = 1.5; shape(); g.stroke();
    g.restore();
    g.fillStyle = g.createPattern(noise(), 'repeat'); g.fillRect(0, 0, w, h);
    g.restore();
    // Its outline: a dark line to part it from what's behind, then the lit edge.
    g.strokeStyle = 'rgba(5,10,28,.55)'; g.lineWidth = 1.4;
    g.beginPath(); g.roundRect(-.5, -.5, w + 1, h + 1, r + .5); g.stroke();
    f = g.createLinearGradient(0, 0, w, h);
    f.addColorStop(0, 'rgba(255,255,255,.98)'); f.addColorStop(.45, rgba(c.map(v => Math.round(v + (255 - v) * .55)), .85));
    f.addColorStop(1, 'rgba(255,255,255,.72)');
    g.strokeStyle = f; g.lineWidth = 1.7;
    g.beginPath(); g.roundRect(.95, .95, w - 1.9, h - 1.9, Math.max(1, r - .95)); g.stroke();
  }
  const block = (c, s, lit, k) => sprite(`b${c}${lit ? 1 : 0}`, s, s, g => pane(g, s, s, s * .24, c, lit), k);
  const bead = (c, s, lit, k) => sprite(`o${c}${lit ? 1 : 0}`, s, s, g => pane(g, s, s, s / 2, c, lit), k);
  const orb = (c, s, k) => sprite(`s${c}`, s, s, g => {
    const f = g.createRadialGradient(s / 2, s / 2, 0, s / 2, s / 2, s / 2 + PAD - 2);
    f.addColorStop(0, 'rgba(255,255,255,.98)'); f.addColorStop(.16, rgba(c, .95)); f.addColorStop(.42, rgba(c, .32)); f.addColorStop(1, rgba(c, 0));
    g.fillStyle = f; g.beginPath(); g.arc(s / 2, s / 2, s / 2 + PAD - 2, 0, TAU); g.fill();
  }, k);
  // (px, py): where the glass itself starts, its shadow outside that.
  function put(s, px, py, k = 1, alpha = 1, on = x, tall = 1) {
    if (alpha <= .01) return;
    on.globalAlpha = alpha;
    const w = s.lw - 2 * PAD, h = s.lh - 2 * PAD;
    on.drawImage(s, px + w / 2 - s.lw * k / 2, py + h / 2 - s.lh * k * tall / 2, s.lw * k, s.lh * k * tall);
    on.globalAlpha = 1;
  }

  function sparkle(px, py, c, n, speed = 150) {
    for (let i = 0; i < n && bits.length < 140; i++) {
      const a = Math.random() * TAU, v = speed * (.3 + Math.random() * .7);
      bits.push({ x: px, y: py, vx: Math.cos(a) * v, vy: Math.sin(a) * v - 40, life: 1, c, s: 3 + Math.random() * 4 });
    }
  }
  function stepBits(dt) {
    if (!bits.length) return;
    dirty = true;
    for (const b of bits) { b.x += b.vx * dt; b.y += b.vy * dt; b.vy += 260 * dt; b.life -= dt * 1.7; }
    bits = bits.filter(b => b.life > 0);
  }
  // A puff of snow where something lands in it.
  function powder(px, py, n) {
    for (let i = 0; i < n && bits.length < 140; i++) {
      const a = -Math.PI * (.12 + Math.random() * .76), v = 60 + Math.random() * 150;
      bits.push({ x: px + (Math.random() - .5) * 26, y: py, vx: Math.cos(a) * v, vy: Math.sin(a) * v, life: .7 + Math.random() * .3, c: SNOW, s: 3 + Math.random() * 5 });
    }
  }
  // What was won, rising off the place it was won.
  let words = [];
  function say(px, py, text, c) { if (playing) words.push({ x: px, y: py, text, c: c || [255, 255, 255], t: 0 }); }
  let shake = 0;                    // the field dips when something heavy lands
  function jolt(n) { if (playing) shake = Math.max(shake, n); }
  function stepExtras(dt) {
    if (words.length) { dirty = true; for (const w of words) w.t += dt * 1.25; words = words.filter(w => w.t < 1); }
    if (shake > 0) { dirty = true; shake = shake < .15 ? 0 : shake * Math.exp(-dt * 13); }
    if (flakes.length && (playing || moving)) {
      dirty = true;
      for (const f of flakes) {
        f.y += f.v * dt; f.x += Math.sin(lastT / 1400 + f.p) * f.z * 9 * dt;
        if (f.y > H - FLOOR + 6) { f.y = -6; f.x = Math.random() * W; }
      }
    }
  }
  function drawWords() {
    for (const w of words) {
      const up = 1 - Math.pow(1 - w.t, 3), pop = w.t < .16 ? .6 + w.t / .16 * .5 : 1.1 - Math.min(.1, (w.t - .16) * .6);
      x.save(); x.translate(w.x, w.y - up * 54); x.scale(pop, pop);
      x.globalAlpha = w.t > .55 ? 1 - (w.t - .55) / .45 : 1;
      x.font = "italic 400 30px 'Instrument Serif', Georgia, serif"; x.textAlign = 'center';
      x.lineWidth = 5; x.lineJoin = 'round'; x.strokeStyle = 'rgba(6,12,32,.7)'; x.strokeText(w.text, 0, 0);
      x.fillStyle = rgba(w.c, 1); x.fillText(w.text, 0, 0); x.restore();
    }
  }
  // Light snowfall, near and far.
  let flakes = [];
  function snowfall() {
    flakes = Array.from({ length: Math.round(clamp(W * H / 26000, 18, 54)) }, () => {
      const z = Math.random();
      return { x: Math.random() * W, y: Math.random() * (H - FLOOR), z, v: 16 + z * 34, p: Math.random() * TAU };
    });
  }
  function drawFlakes() {
    for (const [lo, hi, r, a] of [[0, .4, 1, .28], [.4, .75, 1.5, .42], [.75, 1.01, 2.2, .62]]) {
      x.fillStyle = `rgba(232,242,255,${a})`; x.beginPath();
      for (const f of flakes) if (f.z >= lo && f.z < hi) { x.moveTo(f.x + r, f.y); x.arc(f.x, f.y, r, 0, TAU); }
      x.fill();
    }
  }
  // The ground: deep snow, bright on its crest and blue in its shade. Painted once.
  let ground = null;
  const crest = (px) => 5 * Math.sin(px / 97 + 1) + 3.4 * Math.sin(px / 41 + 2.2) + 1.8 * Math.sin(px / 17);
  function snow() {
    const h = FLOOR + 24;
    if (ground && ground.w === W && ground.k === dpr) return ground;
    ground = document.createElement('canvas'); ground.w = W; ground.k = dpr; ground.h = h;
    ground.width = Math.ceil(W * dpr); ground.height = Math.ceil(h * dpr);
    const g = ground.getContext('2d'); g.scale(dpr, dpr);
    const bank = (lift, scale, stops, seed) => {
      g.beginPath(); g.moveTo(0, h);
      for (let px = 0; px <= W + 4; px += 4) g.lineTo(px, lift - crest(px * scale + seed));
      g.lineTo(W + 4, h); g.closePath();
      const f = g.createLinearGradient(0, lift - 10, 0, h);
      for (const [t, c] of stops) f.addColorStop(t, c);
      g.fillStyle = f; g.fill();
    };
    bank(16, .8, [[0, 'rgb(196,214,246)'], [.5, 'rgb(132,158,210)'], [1, 'rgb(84,108,166)']], 400);
    g.save(); g.shadowColor = 'rgba(40,64,120,.55)'; g.shadowBlur = 14 * dpr; g.shadowOffsetY = -3 * dpr;
    bank(25, 1, [[0, 'rgb(250,253,255)'], [.16, 'rgb(226,237,255)'], [.5, 'rgb(164,188,232)'], [1, 'rgb(98,124,182)']], 0);
    g.restore();
    g.save(); g.shadowColor = 'rgba(52,78,140,.35)'; g.shadowBlur = 16 * dpr; g.shadowOffsetY = -2 * dpr;
    bank(58, .62, [[0, 'rgb(214,228,252)'], [.4, 'rgb(152,176,224)'], [1, 'rgb(92,117,176)']], 1300);
    g.restore();
    for (let i = 0; i < W / 5; i++) {        // the glitter in it
      const px = Math.random() * W, py = 28 - crest(px) + Math.random() * (h - 34);
      g.fillStyle = `rgba(255,255,255,${.25 + Math.random() * .7})`;
      g.beginPath(); g.arc(px, py, .4 + Math.random() * .8, 0, TAU); g.fill();
    }
    return ground;
  }
  // The field's own outline, there only while it's played.
  function outline(k) {
    const fx = EDGE, fy = EDGE, fw = W - 2 * EDGE, fh = H - FLOOR - EDGE;
    x.save(); x.globalAlpha = k;
    x.beginPath(); x.roundRect(fx - 4, fy - 4, fw + 8, fh + 30, 16);
    x.strokeStyle = 'rgba(6,12,32,.6)'; x.lineWidth = 5; x.stroke();
    const f = x.createLinearGradient(0, fy, 0, fy + fh);
    f.addColorStop(0, 'rgba(226,238,255,.78)'); f.addColorStop(1, 'rgba(150,186,255,.5)');
    x.strokeStyle = f; x.lineWidth = 2; x.stroke();
    x.restore();
  }
  function drawBits() {
    for (const b of bits) { const s = orb(b.c, 8); put(s, b.x - 4, b.y - 4, b.s / 12 * b.life + .1, b.life); }
  }

  function addScore(n) {
    if (!playing) return;
    score += n;
    hud();
  }
  // Where the pointer is, while it's being used behind the page.
  const pointed = () => (!playing && pointer && performance.now() - pointer.t < 2600 ? pointer : null);

  // ----------------------------------------------------------------- Quartz
  // Corners, bars, pairs and chips fall. A line filled from edge to edge
  // breaks and the rows above come down by as much. Down makes a piece fall
  // faster for as long as it's held; Enter puts it straight on the floor.
  const SHAPES = [[[0, 0], [1, 0], [0, 1]], [[0, 0], [1, 0], [2, 0]], [[0, 0], [1, 0]], [[0, 0]]];
  const turned = (cells) => {
    const t = cells.map(([a, b]) => [-b, a]);
    const mx = Math.min(...t.map(c => c[0])), my = Math.min(...t.map(c => c[1]));
    return t.map(([a, b]) => [a - mx, b - my]);
  };
  function Quartz() {
    let cols, rows, s, ox, oy, grid, p, fall, rest, nudges, melt = null, upNext = null, count = 0, landed = 0, plan = null, planT = 0, fade = 0, slide = 0, wantTurn = false;
    let streaks = [];
    const at = (i, j) => (j < 0 ? null : grid[j][i]);
    const free = (cells, px, py) => cells.every(([a, b]) => {
      const i = px + a, j = py + b;
      return i >= 0 && i < cols && j < rows && !at(i, j);
    });
    const blank = () => Array.from({ length: rows }, () => Array(cols).fill(null));
    // A block in the heap: its colour, how far it still has to travel to its square, and the squash of its landing.
    const brick = (c, off = 0, hit = 0) => ({ c, off, v: 0, hit });
    const ghost = (cells = p.cells, px = p.x, from = p.y) => { let y = from; while (free(cells, px, y + 1)) y++; return y; };
    const seat = () => { p.vis = p.cells.map(([a, b]) => [p.x + a, p.y + b]); };

    function layout() {
      const old = grid, oc = cols, or = rows;
      const want = clamp((H - FLOOR - EDGE) / 13, 36, 60), wide = W - 2 * EDGE;
      cols = Math.max(8, Math.round(wide / want)); s = wide / cols; ox = EDGE;
      rows = Math.max(8, Math.floor((H - FLOOR - EDGE) / s)); oy = H - FLOOR - rows * s;
      grid = blank(); streaks = [];
      if (old) {                    // the same heap, standing on the same floor
        for (let j = 0; j < Math.min(or, rows); j++) for (let i = 0; i < Math.min(oc, cols); i++) grid[rows - 1 - j][i] = old[or - 1 - j][i];
        melt = null;
        if (p) { p.x = clamp(p.x, 0, cols - 3); p.y = Math.min(p.y, 2); if (free(p.cells, p.x, p.y)) seat(); else spawn(); }
        else if (!over && fade <= 0) check();      // a line was breaking: it starts again at this size
      }
    }
    // A heap to begin with has no line finished already.
    function openLines() { while (lines().length) { const i = Math.floor(Math.random() * (cols - 1)); for (const line of grid) line[i] = line[i + 1] = null; } }
    function heap(max) {
      let h = 2;
      for (let i = 0; i < cols; i++) {
        h = clamp(h + pick([-1, 0, 0, 1]), 0, max);
        for (let k = 0; k < h; k++) grid[rows - 1 - k][i] = brick(pick(TINTS));
      }
      openLines();
    }
    function deal() {
      const r = Math.random();
      let cells = SHAPES[r < .44 ? 0 : r < .80 ? 1 : r < .93 ? 2 : 3];
      for (let k = Math.floor(Math.random() * 4); k > 0; k--) cells = turned(cells);
      return { cells, c: pick(TINTS) };
    }
    function spawn() {
      const { cells, c } = upNext || deal();
      upNext = deal();
      const px = playing ? Math.floor(cols / 2) - 1 : Math.floor(Math.random() * (cols - 2));
      p = { cells, c, x: px, y: 0, born: 0 };
      p.vis = cells.map(([a, b]) => [px + a, b - .9]);
      fall = 0; rest = 0; nudges = 0; plan = null; planT = 0; dirty = true;
      if (!free(p.cells, p.x, p.y)) { p = null; if (playing) gameOver(); else fade = 1; return; }
      if (wantTurn) { wantTurn = false; turn(); }
    }
    const lines = () => grid.reduce((out, line, j) => (line.every(Boolean) ? [...out, j] : out), []);
    function check() {
      const full = lines();
      if (!full.length) { spawn(); return; }
      melt = { t: 0, rows: full, from: landed };
      const won = 100 * full.length * full.length;
      addScore(won);
      say(ox + clamp(landed + .5, 2, cols - 2) * s, oy + (full[0] - .3) * s, '+' + won);
      jolt(4 + 2 * full.length);
      dirty = true;
    }
    // How far gone a block of a breaking line is, 0 to 1: the break runs out both ways from where the piece landed.
    const gone = (i) => clamp((melt.t - Math.abs(i - melt.from) / cols * SWEEP) / MELT, 0, 1);
    // The broken lines go, and each row above comes down by as many as went from under it.
    function close(rowsGone) {
      const left = [];
      grid.forEach((line, j) => {
        if (rowsGone.includes(j)) return;
        const by = rowsGone.filter(k => k > j).length;
        if (by) for (const c of line) if (c) { c.off -= by; c.v = 0; }
        left.push(line);
      });
      grid = [...rowsGone.map(() => Array(cols).fill(null)), ...left];
    }
    // A run starts on two broken rows, pushed up out of the snow.
    function litter() {
      for (let j = rows - 1; j >= rows - 2; j--) for (let i = 0; i < cols; i++) if (Math.random() < .62 && (j === rows - 1 || grid[j + 1][i])) grid[j][i] = brick(pick(TINTS), 2.4);
      for (let i = 0; i < cols; i += 2) powder(ox + (i + .5) * s, H - FLOOR, 1);
    }
    function lock(hard) {
      let floor = false;
      count++; landed = p.x + p.cells.reduce((n, q) => n + q[0], 0) / p.cells.length;
      for (const [a, b] of p.cells) {
        const i = p.x + a, j = p.y + b;
        if (j < 0) continue;
        grid[j][i] = brick(p.c, 0, hard ? 1 : .55);
        for (let d = 1; d < 3; d++) { const u = at(i, Math.min(rows - 1, j + d)); if (u && j + d < rows) u.hit = Math.max(u.hit, (hard ? .6 : .3) / d); }   // what it landed on feels it
        if (j === rows - 1) { floor = true; powder(ox + (i + .5) * s, H - FLOOR, hard ? 9 : 5); }
      }
      if (hard && playing) jolt(floor ? 5 : 3.5);
      p = null; dirty = true;
      check();
    }
    function moved() { dirty = true; if (rest > 0 && nudges < 10) { rest = 0; nudges++; } }     // a last-moment slide still counts
    function move(d) { if (p && free(p.cells, p.x + d, p.y)) { p.x += d; moved(); return true; } return false; }
    function turn() {
      if (!p) { wantTurn = playing; return; }
      const t = turned(p.cells);
      for (const [k, u] of [[0, 0], [-1, 0], [1, 0], [0, -1], [-2, 0], [2, 0]]) if (free(t, p.x + k, p.y + u)) { p.cells = t; p.x += k; p.y += u; moved(); return; }
    }
    function drop() {
      if (!p) return;
      const y = ghost(), from = p.y;
      addScore(y - from);
      const by = new Map();
      for (const [a, b] of p.cells) by.set(a, Math.min(by.has(a) ? by.get(a) : 99, b));
      if (y - from > 1) for (const [a, b] of by) streaks.push({ x: p.x + a, a: from + b, b: y + b, c: p.c, t: 1 });
      p.y = y;
      for (const [a, b] of p.cells) sparkle(ox + (p.x + a + .5) * s, oy + (y + b + 1) * s, p.c, playing ? 3 : 2, 90);
      lock(true);
    }
    // Playing itself: the landing that leaves the fullest lines, low down.
    function think() {
      let best = -1e9, cells = p.cells;
      for (let r = 0; r < 4; r++) {
        for (let px = 0; px < cols; px++) {
          if (!free(cells, px, p.y)) continue;
          const y = ghost(cells, px);
          for (const [a, b] of cells) grid[y + b][px + a] = p;
          let v = y * 5 + Math.random() * 4;
          for (const j of new Set(cells.map(q => y + q[1]))) {
            const n = grid[j].filter(Boolean).length;
            v += n === cols ? 400 : 60 * (n / cols) * (n / cols);
          }
          for (const [a, b] of cells) { const u = y + b + 1; if (u < rows && !grid[u][px + a]) v -= 22; }
          for (const [a, b] of cells) grid[y + b][px + a] = null;
          if (v > best) { best = v; plan = { x: px, cells }; }
        }
        cells = turned(cells);
      }
    }
    function easeHeap(dt) {
      for (const line of grid) for (const c of line) {
        if (!c) continue;
        if (c.off < 0) {            // falling, with a small bounce at the end
          c.v += 95 * dt; c.off += c.v * dt; dirty = true;
          if (c.off >= 0) { if (c.v > 7) { c.off = -.001; c.v *= -.22; c.hit = Math.max(c.hit, .5); } else c.off = c.v = 0; }
        } else if (c.off > 0) { c.off = c.off < .01 ? 0 : c.off * Math.pow(.000002, dt); dirty = true; }
        if (c.hit > 0) { c.hit = Math.max(0, c.hit - dt * 5.5); dirty = true; }
      }
      if (streaks.length) { dirty = true; for (const t of streaks) t.t -= dt * 5; streaks = streaks.filter(t => t.t > 0); }
    }
    return {
      layout,
      start(fresh) {
        grid = blank(); melt = null; upNext = null; count = 0; landed = cols / 2; fade = 0; streaks = []; slide = 0; wantTurn = false;
        if (fresh) { litter(); openLines(); } else heap(4);
        spawn();
      },
      key(k, repeat) {
        if (repeat) return;         // held keys are timed here, not by Windows' slow repeat
        if (k === 'ArrowLeft' || k === 'ArrowRight') { move(k === 'ArrowLeft' ? -1 : 1); slide = 0; }
        else if (k === 'ArrowUp') turn();
        else if (k === 'ArrowDown') fall = 9;      // the first step at once, the rest while it's held
        else if (k === 'Enter') drop();
      },
      click(px) { if (p) { this.aim(px); drop(); } },
      aim(px) {
        const to = clamp(Math.floor((px - ox) / s), 0, cols - 1 - Math.max(...p.cells.map(c => c[0])));
        for (let k = 0; k < cols && p.x !== to; k++) if (!move(Math.sign(to - p.x))) break;
      },
      update(dt) {
        easeHeap(dt);
        if (fade > 0) {             // behind the page a full heap fades and a new one starts
          fade -= dt * 1.2; dirty = true;
          if (fade <= 0) this.start(false);
          return;
        }
        const way = playing ? (held.ArrowRight ? 1 : 0) - (held.ArrowLeft ? 1 : 0) : 0;
        if (way) slide += dt; else slide = 0;
        if (melt) {
          melt.t += dt; dirty = true;
          for (const j of melt.rows) for (let i = 0; i < cols; i++) {
            const c = grid[j][i];
            if (c && !c.burst && gone(i) > .45) { c.burst = true; sparkle(ox + (i + .5) * s, oy + (j + .5) * s, c.c, playing ? 4 : 2, 190); }
          }
          if (melt.t > MELT + SWEEP) {
            close(melt.rows); melt = null; check();
          }
          return;
        }
        if (!p) return;
        while (way && slide > .135) { slide -= .030; if (!move(way)) { slide = .135; break; } }
        if (!playing) {
          const at2 = pointed();
          if (at2) this.aim(at2.x);
          else {
            if (!plan) think();
            planT += dt;
            if (plan && planT > .11) {
              planT = 0;
              if (p.cells !== plan.cells && free(plan.cells, p.x, p.y)) { p.cells = plan.cells; dirty = true; }
              else if (p.x !== plan.x) move(Math.sign(plan.x - p.x));
            }
          }
        }
        const pace = playing ? Math.max(.11, .60 - count * .005) : .34;
        const fast = playing && held.ArrowDown && (p.born >= 1 || fall >= 9), every = fast ? Math.min(pace, .036) : pace;
        if (free(p.cells, p.x, p.y + 1)) {
          fall += dt; rest = 0;
          if (fall >= every) {
            fall = fall >= 9 ? 0 : Math.min(fall - every, every); p.y++; dirty = true;
            if (fast) addScore(1);
          }
        } else {
          rest += dt; fall = 0;
          if (rest > (fast ? .14 : playing ? .42 : .2)) { lock(false); if (!p) return; }
        }
        p.born = Math.min(1, p.born + dt * 6);
        const k = 1 - Math.exp(-dt * 34);         // each block glides to its square, through a turn too
        p.cells.forEach(([a, b], n) => {
          const v = p.vis[n], u = p.x + a - v[0], w = p.y + b - v[1];
          if (Math.abs(u) + Math.abs(w) > .003) { v[0] += u * k; v[1] += w * k; dirty = true; }
        });
      },
      draw() {
        const b = Math.floor(s) - 4, off = (s - b) / 2, a = fade > 0 ? fade : 1;
        x.strokeStyle = 'rgba(200,220,255,.045)'; x.lineWidth = 1; x.beginPath();
        for (let i = 1; i < cols; i++) { const px = Math.round(ox + i * s) + .5; x.moveTo(px, oy); x.lineTo(px, H - FLOOR); }
        for (let j = 1; j < rows; j++) { const py = Math.round(oy + j * s) + .5; x.moveTo(ox, py); x.lineTo(ox + cols * s, py); }
        x.stroke();
        for (const t of streaks) {
          const px = ox + t.x * s + off, y0 = oy + t.a * s, y1 = oy + t.b * s;
          const g = x.createLinearGradient(0, y0, 0, y1); g.addColorStop(0, rgba(t.c, 0)); g.addColorStop(1, rgba(t.c, .42 * t.t));
          x.fillStyle = g; x.fillRect(px + b * (1 - t.t) / 2, y0, b * t.t, y1 - y0);
        }
        const going = melt ? new Set(melt.rows) : null;
        for (let j = 0; j < rows; j++) for (let i = 0; i < cols; i++) {
          const c = grid[j][i];
          if (!c) continue;
          const px = ox + i * s + off, py = oy + (j + c.off) * s + off;
          if (going && going.has(j)) { const m = gone(i); put(block(c.c, b, true), px, py, 1 + .10 * Math.sin(m * Math.PI) - m * m * .5, (1 - m * m) * a); continue; }
          if (c.hit > 0) {          // squashed by a landing, then springing back
            const q = Math.sin(c.hit * Math.PI) * .13 * Math.min(1, c.hit * 2);
            put(block(c.c, b, c.hit > .45), px, py + b * q / 2, 1 + q * .5, a, x, 1 - q);
          } else put(block(c.c, b, false), px, py, 1, a);
        }
        if (melt) {
          const m = clamp(melt.t / (MELT + SWEEP), 0, 1), reach = m * cols * s, mid = ox + (melt.from + .5) * s;
          const x0 = Math.max(ox, mid - reach), x1 = Math.min(ox + cols * s, mid + reach);
          x.lineWidth = 2.5; x.strokeStyle = `rgba(255,255,255,${.95 * (1 - m)})`; x.fillStyle = `rgba(255,255,255,${.26 * (1 - m)})`;
          for (const j of melt.rows) { x.beginPath(); x.roundRect(x0, oy + j * s + 1, Math.max(2, x1 - x0), s - 2, s * .28); x.fill(); x.stroke(); }
        }
        if (!p) return;
        if (playing) {
          const y = ghost();
          x.setLineDash([5, 4]); x.strokeStyle = rgba(p.c, .85); x.fillStyle = rgba(p.c, .09); x.lineWidth = 1.6;
          for (const [u, v] of p.cells) { x.beginPath(); x.roundRect(ox + (p.x + u) * s + off + 1, oy + (y + v) * s + off + 1, b - 2, b - 2, b * .22); x.fill(); x.stroke(); }
          x.setLineDash([]);
        }
        if (playing && upNext) {    // what comes after it, under the score
          const q = Math.min(26, b * .6), wide = Math.max(...upNext.cells.map(k => k[0])) + 1;
          x.font = "400 10px 'IBM Plex Mono', monospace"; x.textAlign = 'right'; x.fillStyle = 'rgba(200,214,240,.8)'; x.fillText('NEXT', W - 34, 98);
          for (const [u, v] of upNext.cells) put(block(upNext.c, Math.round(q) - 3), W - 34 - (wide - u) * q, 108 + v * q);
        }
        const grown = .72 + .28 * (1 - Math.pow(1 - p.born, 3));
        for (const [u, v] of p.vis) put(block(p.c, b, true), ox + u * s + off, oy + v * s + off, grown, .4 + .6 * p.born);
      },
      info: () => ({ cols, rows, floor: p && ghost(), piece: p && { x: p.x, y: p.y, n: p.cells.length }, filled: grid.flat().filter(Boolean).length }),
      set: (map) => { grid = blank(); map.forEach((line, k) => [...line].forEach((ch, i) => { if (ch !== '.') grid[rows - map.length + k][i] = brick(ICE); })); melt = null; check(); },
    };
  }

  // A snake of frosted glass, from its path in pixels, head first. One smooth tapering shape with a lit edge, bands
  // along its back, and a head that looks where it's going (or at what it's after).
  function serpent(g, pts, w, o) {
    // Even steps along the path, its corners eased into curves, and a slow slither running down it.
    const gap = Math.max(2.5, w * .13), raw = [];
    let left = 0;
    for (let i = 0; i < pts.length - 1; i++) {
      const [ax, ay] = pts[i], d = Math.hypot(pts[i + 1][0] - ax, pts[i + 1][1] - ay);
      if (d < .01) continue;
      const ux = (pts[i + 1][0] - ax) / d, uy = (pts[i + 1][1] - ay) / d;
      let at = left;
      for (; at < d; at += gap) raw.push([ax + ux * at, ay + uy * at]);
      left = at - d;
    }
    raw.push(pts[pts.length - 1]);
    const n = raw.length;
    if (n < 3) return;
    let P = raw;
    for (let pass = 0; pass < 2; pass++) {
      const sx = [0], sy = [0];
      for (const q of P) { sx.push(sx[sx.length - 1] + q[0]); sy.push(sy[sy.length - 1] + q[1]); }
      P = P.map((q, i) => { const m = Math.min(4, i, n - 1 - i); return [(sx[i + m + 1] - sx[i - m]) / (2 * m + 1), (sy[i + m + 1] - sy[i - m]) / (2 * m + 1)]; });
    }
    if (o.time != null) P = P.map((q, i) => {
      const a = P[Math.max(0, i - 1)], z = P[Math.min(n - 1, i + 1)], h = Math.hypot(z[0] - a[0], z[1] - a[1]) || 1;
      const k = Math.sin(i * gap / w * 1.55 - o.time * 7) * w * .085 * Math.min(1, i * gap / (w * 2.2));
      return [q[0] - (z[1] - a[1]) / h * k, q[1] + (z[0] - a[0]) / h * k];
    });
    const run = [0];
    for (let i = 1; i < n; i++) run.push(run[i - 1] + Math.hypot(P[i][0] - P[i - 1][0], P[i][1] - P[i - 1][1]));
    const len = run[n - 1], L = [], R = [], rad = [];
    for (let i = 0; i < n; i++) {
      const a = P[Math.max(0, i - 1)], b = P[Math.min(n - 1, i + 1)], h = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1;
      const t = run[i] / len, tail = Math.min(1, (len - run[i]) / Math.min(len * .55, w * 7));
      let r = w * .5 * (.10 + .90 * Math.pow(tail, .7)) * (1 - .14 * Math.max(0, 1 - run[i] / (w * 1.6)));
      if (o.wave != null) r *= 1 + .38 * Math.max(0, 1 - Math.abs(t - o.wave) * len / (w * 1.3));     // what it ate, on its way down
      const nx = -(b[1] - a[1]) / h * r, ny = (b[0] - a[0]) / h * r;
      rad.push(r); L.push([P[i][0] + nx, P[i][1] + ny]); R.push([P[i][0] - nx, P[i][1] - ny]);
    }
    const shape = () => {
      g.beginPath(); g.moveTo(...L[0]);
      for (let i = 1; i < n; i++) g.lineTo(...L[i]);
      for (let i = n - 1; i >= 0; i--) g.lineTo(...R[i]);
      g.closePath();
    };
    g.lineJoin = g.lineCap = 'round';
    g.save(); g.translate(0, w * .16); shape(); g.fillStyle = 'rgba(2,6,20,.38)'; g.fill(); g.restore();
    shape(); g.strokeStyle = 'rgba(5,10,28,.75)'; g.lineWidth = 5; g.stroke();
    g.strokeStyle = 'rgba(232,243,255,.92)'; g.lineWidth = 2.6; g.stroke();
    // The body, its colour running from head to tail.
    const A = [96, 190, 255], B = [150, 140, 255], C = [92, 226, 206];
    const tint = (t) => { const [p, q, k] = t < .5 ? [A, B, t * 2] : [B, C, t * 2 - 1]; return [0, 1, 2].map(i => Math.round(p[i] + (q[i] - p[i]) * k)); };
    const slice = (i, j) => { g.beginPath(); g.moveTo(...L[i]); for (let k = i + 1; k <= j; k++) g.lineTo(...L[k]); for (let k = j; k >= i; k--) g.lineTo(...R[k]); g.closePath(); };
    for (let i = 0; i < n - 1; i += 3) { slice(i, Math.min(n - 1, i + 4)); g.fillStyle = rgba(tint(run[i] / len), 1); g.fill(); }
    g.save(); shape(); g.clip();
    // Diamonds down its back.
    for (let d = w * 1.35, i = 0; d < len - w * .7; d += w * .98) {
      while (i < n - 2 && run[i + 1] < d) i++;
      const a = P[Math.max(0, i - 2)], z = P[Math.min(n - 1, i + 3)], t = (d - run[i]) / ((run[i + 1] - run[i]) || 1);
      const long = w * .36, tall = rad[i] * .58;
      g.save(); g.translate(P[i][0] + (P[i + 1][0] - P[i][0]) * t, P[i][1] + (P[i + 1][1] - P[i][1]) * t); g.rotate(Math.atan2(z[1] - a[1], z[0] - a[0]));
      g.beginPath(); g.moveTo(-long, 0); g.quadraticCurveTo(-long * .2, -tall * .3, 0, -tall); g.quadraticCurveTo(long * .2, -tall * .3, long, 0);
      g.quadraticCurveTo(long * .2, tall * .3, 0, tall); g.quadraticCurveTo(-long * .2, tall * .3, -long, 0); g.closePath();
      g.fillStyle = 'rgba(28,44,132,.42)'; g.fill(); g.strokeStyle = 'rgba(236,246,255,.55)'; g.lineWidth = Math.max(1, w * .045); g.stroke();
      g.restore();
    }
    // Shade under, light over: the light is up and to the left.
    const along = (dx, dy, style, wide) => {
      g.strokeStyle = style; g.lineWidth = wide; g.beginPath();
      for (let i = 0; i < n; i++) g[i ? 'lineTo' : 'moveTo'](P[i][0] + dx * rad[i], P[i][1] + dy * rad[i]);
      g.stroke();
    };
    along(.55, .75, 'rgba(18,28,92,.30)', w * .34);
    along(-.38, -.50, 'rgba(255,255,255,.30)', w * .22);
    along(-.44, -.58, 'rgba(255,255,255,.62)', w * .07);
    g.restore();

    // ---- the head
    const u = w * .60;
    g.save(); g.translate(...P[0]); g.rotate(o.angle);
    const tongue = o.dead ? 0 : o.tongue || 0;
    if (tongue > 0) {
      g.strokeStyle = '#ff6d8f'; g.lineWidth = Math.max(1.6, w * .075); g.beginPath();
      const far = u * (1.25 + .95 * tongue);
      g.moveTo(u, 0); g.lineTo(far, 0); g.lineTo(far + u * .34, -u * .26); g.moveTo(far, 0); g.lineTo(far + u * .34, u * .26); g.stroke();
    }
    const skull = () => {
      g.beginPath(); g.moveTo(-u * .95, -u * .70);
      g.bezierCurveTo(-u * .35, -u * 1.28, u * .65, -u * 1.18, u * 1.22, -u * .46);
      g.quadraticCurveTo(u * 1.52, 0, u * 1.22, u * .46);
      g.bezierCurveTo(u * .65, u * 1.18, -u * .35, u * 1.28, -u * .95, u * .70);
      g.quadraticCurveTo(-u * 1.12, 0, -u * .95, -u * .70); g.closePath();
    };
    skull(); g.strokeStyle = 'rgba(5,10,28,.75)'; g.lineWidth = 5; g.stroke();
    g.strokeStyle = 'rgba(240,247,255,.96)'; g.lineWidth = 2.6; g.stroke();
    const f = g.createRadialGradient(-u * .1, -u * .35, 0, 0, 0, u * 1.6);
    f.addColorStop(0, 'rgb(186,228,255)'); f.addColorStop(.55, 'rgb(98,188,255)'); f.addColorStop(1, 'rgb(62,132,232)');
    g.fillStyle = f; g.fill();
    g.save(); skull(); g.clip();
    g.fillStyle = 'rgba(255,255,255,.24)'; g.beginPath(); g.ellipse(-u * .15, 0, u * .62, u * .26, 0, 0, TAU); g.fill();
    if (o.mouth > .02) {            // opening for what's in front of it
      g.fillStyle = '#3a1030'; g.beginPath(); g.moveTo(u * .30, 0); g.lineTo(u * 1.7, -u * .80 * o.mouth); g.lineTo(u * 1.7, u * .80 * o.mouth); g.closePath(); g.fill();
    }
    g.restore();
    g.fillStyle = 'rgba(14,30,84,.6)';
    for (const y of [-1, 1]) { g.beginPath(); g.arc(u * 1.16, y * u * .20, u * .06, 0, TAU); g.fill(); }
    for (const y of [-1, 1]) {
      g.save(); g.translate(u * .38, y * u * .62);
      if (o.dead) {
        g.strokeStyle = '#14204a'; g.lineWidth = u * .15; const e = u * .20;
        g.beginPath(); g.moveTo(-e, -e); g.lineTo(e, e); g.moveTo(e, -e); g.lineTo(-e, e); g.stroke();
      } else {
        g.scale(1, Math.max(.12, 1 - (o.blink || 0)));
        g.fillStyle = 'rgba(10,20,60,.45)'; g.beginPath(); g.arc(0, 0, u * .42, 0, TAU); g.fill();
        g.fillStyle = '#fff'; g.beginPath(); g.arc(0, 0, u * .36, 0, TAU); g.fill();
        const look = (o.look == null ? o.angle : o.look) - o.angle, px = Math.cos(look) * u * .14, py = Math.sin(look) * u * .14;
        g.fillStyle = '#101a3e'; g.beginPath(); g.arc(px, py, u * .20, 0, TAU); g.fill();
        g.fillStyle = '#fff'; g.beginPath(); g.arc(px - u * .06, py - u * .08, u * .07, 0, TAU); g.fill();
      }
      g.restore();
    }
    g.restore();
  }
  // What it eats: a frosted berry, and now and then a golden star.
  const berry = (s, k) => sprite('berry', s, s, g => {
    const f = g.createRadialGradient(s / 2, s / 2, s * .2, s / 2, s / 2, s / 2 + PAD - 3);
    f.addColorStop(0, 'rgba(255,104,138,.55)'); f.addColorStop(1, 'rgba(255,104,138,0)');
    g.fillStyle = f; g.fillRect(-PAD, -PAD, s + 2 * PAD, s + 2 * PAD);
    g.save(); g.translate(s * .06, s * .14); pane(g, s * .88, s * .86, s * .43, [255, 92, 128], true); g.restore();
    g.strokeStyle = '#d8f5e4'; g.lineWidth = s * .07; g.lineCap = 'round';
    g.beginPath(); g.moveTo(s * .5, s * .18); g.quadraticCurveTo(s * .5, s * .02, s * .60, -s * .06); g.stroke();
    g.fillStyle = '#63dba6'; g.strokeStyle = 'rgba(235,255,246,.9)'; g.lineWidth = 1.2;
    g.beginPath(); g.moveTo(s * .52, s * .10); g.quadraticCurveTo(s * .70, -s * .16, s * .96, -s * .02); g.quadraticCurveTo(s * .78, s * .20, s * .52, s * .10); g.closePath(); g.fill(); g.stroke();
  }, k);
  const star = (s, k) => sprite('star', s, s, g => {
    const f = g.createRadialGradient(s / 2, s / 2, s * .1, s / 2, s / 2, s / 2 + PAD - 2);
    f.addColorStop(0, 'rgba(255,206,92,.85)'); f.addColorStop(1, 'rgba(255,196,80,0)');
    g.fillStyle = f; g.fillRect(-PAD, -PAD, s + 2 * PAD, s + 2 * PAD);
    g.beginPath();
    for (let i = 0; i < 10; i++) { const a = -Math.PI / 2 + i * Math.PI / 5, r = s * (i % 2 ? .25 : .52); g.lineTo(s / 2 + Math.cos(a) * r, s / 2 + Math.sin(a) * r); }
    g.closePath(); g.lineJoin = 'round';
    const h = g.createLinearGradient(0, 0, s, s); h.addColorStop(0, '#fff6d8'); h.addColorStop(1, '#ffb52e');
    g.strokeStyle = 'rgba(80,44,0,.5)'; g.lineWidth = 4.5; g.stroke(); g.fillStyle = h; g.fill(); g.strokeStyle = '#fffdf2'; g.lineWidth = 1.8; g.stroke();
  }, k);

  // ------------------------------------------------------------ Frost Snake
  // It never stops; the arrows steer it. A berry makes it one longer, a star
  // three. The page's edges join up: only biting itself ends a run.
  function Comet() {
    let s, cols, rows, ox, oy, body, dir, turns, step, acc, sparks, gold, eaten, grow, fade, last, gulp = 0, face = 0, tick = 0, mouth = 0;
    const same = (a, b) => a[0] === b[0] && a[1] === b[1];
    const wrap = (c) => [(c[0] + cols) % cols, (c[1] + rows) % rows];
    const mid = (c) => [ox + (c[0] + .5) * s, oy + (c[1] + .5) * s];
    function layout() {
      s = clamp((H - FLOOR) / 25, 22, 38);
      cols = Math.max(10, Math.floor((W - 2 * EDGE) / s)); s = (W - 2 * EDGE) / cols;
      rows = Math.max(8, Math.floor((H - FLOOR - EDGE) / s)); ox = EDGE; oy = H - FLOOR - rows * s;
      if (body) {
        body = body.map(wrap); last = wrap(last); sparks = sparks.map(wrap); if (gold) gold.at = wrap(gold.at);
      }
    }
    function open() {
      for (let k = 0; k < 200; k++) {
        const c = [Math.floor(Math.random() * cols), Math.floor(Math.random() * rows)];
        if (!body.some(b => same(b, c)) && !sparks.some(b => same(b, c))) return c;
      }
      return [0, 0];
    }
    const hits = (c) => body.some((b, i) => i < body.length - 1 && same(b, c));
    const far = (a, b) => { const u = Math.abs(a[0] - b[0]), v = Math.abs(a[1] - b[1]); return Math.min(u, cols - u) + Math.min(v, rows - v); };
    function steer() {
      const at = pointed();
      const goal = at ? wrap([Math.floor((at.x - ox) / s), Math.min(rows - 1, Math.floor((at.y - oy) / s))])
        : sparks.concat(gold ? [gold.at] : []).sort((a, b) => far(body[0], a) - far(body[0], b))[0];
      let best = -1e9, to = dir;
      for (const d of [dir, [dir[1], dir[0]], [-dir[1], -dir[0]]]) {
        const c = wrap([body[0][0] + d[0], body[0][1] + d[1]]);
        let v = -far(c, goal) + (d === dir ? .5 : 0);
        if (hits(c)) v -= 1000;
        for (const e of [[1, 0], [-1, 0], [0, 1], [0, -1]]) if (hits(wrap([c[0] + e[0], c[1] + e[1]]))) v -= 1.6;
        if (v > best) { best = v; to = d; }
      }
      dir = to;
    }
    function advance() {
      if (playing) { while (turns.length) { const d = turns.shift(); if (d[0] !== -dir[0] || d[1] !== -dir[1]) { if (!same(d, dir)) { dir = d; break; } } } }
      else steer();
      const head = wrap([body[0][0] + dir[0], body[0][1] + dir[1]]);
      if (hits(head)) { if (playing) { jolt(9); body.forEach((c, i) => { if (i % 2 === 0) sparkle(...mid(c), i < 6 ? ICE : LILAC, 2, 150); }); gameOver(); } else fade = 1; return; }
      body.unshift(head);
      if (grow > 0) { grow--; last = body[body.length - 1]; } else last = body.pop();
      const i = sparks.findIndex(c => same(c, head));
      if (i >= 0) {
        sparkle(...mid(head), ROSE, 9); say(...mid(head), '+10', [255, 206, 218]); gulp = 1; addScore(10); eaten++; grow++;
        sparks.splice(i, 1); sparks.push(open());
        if (eaten % 5 === 0) gold = { at: open(), t: 9 };
      }
      if (gold && same(gold.at, head)) { sparkle(...mid(head), HONEY, 22, 240); say(...mid(head), '+50', [255, 222, 150]); jolt(4); gulp = 1; addScore(50); grow += 3; gold = null; }
      if (!playing && body.length > 34) body.length = 34;
    }
    return {
      layout,
      start(fresh) {
        dir = [1, 0]; face = mouth = 0; turns = []; acc = 0; grow = fresh ? 3 : 14; eaten = 0; gold = null; fade = 0; sparks = [];
        const j = Math.floor(rows * (fresh ? .5 : .78)), i = Math.floor(cols * (fresh ? .3 : .2));
        body = [0, 1, 2, 3, 4].map(k => [i - k, j]).map(wrap); last = wrap([i - 5, j]);
        for (let k = 0; k < (fresh ? 4 : 7); k++) sparks.push(open());
        step = .1; dirty = true;
      },
      key(k, repeat) {
        const d = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[k];
        if (!d || repeat || turns.length > 2) return;
        turns.push(d);
        if (turns.length === 1 && acc > step * .3 && !same(d, dir) && !(d[0] === -dir[0] && d[1] === -dir[1])) acc = step;      // it turns now, not at the next square
      },
      click(px, py) { if (gold === null) gold = { at: wrap([Math.floor((px - ox) / s), Math.min(rows - 1, Math.floor((py - oy) / s))]), t: 9 }; dirty = true; },
      update(dt) {
        dirty = true; gulp = Math.max(0, gulp - dt * 1.9); tick += dt;
        const want = Math.atan2(dir[1], dir[0]), d = Math.atan2(Math.sin(want - face), Math.cos(want - face));
        face += d * (1 - Math.exp(-dt * 24));
        const near = Math.min(...sparks.concat(gold ? [gold.at] : []).map(c => far(body[0], c)));
        mouth += ((near <= 2 ? 1 : 0) - mouth) * (1 - Math.exp(-dt * 14));
        if (fade > 0) { fade -= dt * 1.4; if (fade <= 0) this.start(false); return; }
        if (gold && playing && (gold.t -= dt) <= 0) gold = null;
        step = playing ? Math.max(.055, .105 - eaten * .0011) : .15;
        acc += dt;
        while (acc >= step && !over && fade <= 0) { acc -= step; advance(); }
      },
      draw() {
        x.fillStyle = 'rgba(190,214,255,.028)'; x.beginPath();
        for (let j = 0; j < rows; j++) for (let i = j % 2; i < cols; i += 2) x.rect(ox + i * s, oy + j * s, s, s);
        x.fill();
        const a = fade > 0 ? fade : 1, o = Math.round(s * .82);
        sparks.forEach((c, i) => { const [px, py] = mid(c); put(berry(o), px - o / 2, py - o / 2 + Math.sin(tick * 2.6 + i * 1.7) * 1.8, 1 + .05 * Math.sin(tick * 3 + i), a); });
        if (gold) { const [px, py] = mid(gold.at); put(star(o), px - o / 2, py - o / 2, 1.15 + .12 * Math.sin(tick * 5), gold.t < 2.5 ? .4 + .6 * Math.abs(Math.sin(tick * 8)) : 1); }
        // Its path as if the page had no edges, then drawn once for each side of an edge it is on.
        const f = over ? 1 : clamp(acc / step, 0, 1), step1 = (p, q, m) => { const d = p - q; return d > m / 2 ? d - m : d < -m / 2 ? d + m : d; };
        const cells = [...body, last], flat = [body[0]], shifts = new Set(['0,0']);
        for (let i = 1; i < cells.length; i++) flat.push([flat[i - 1][0] - step1(cells[i - 1][0], cells[i][0], cols), flat[i - 1][1] - step1(cells[i - 1][1], cells[i][1], rows)]);
        cells.forEach((c, i) => shifts.add((c[0] - flat[i][0]) + ',' + (c[1] - flat[i][1])));
        const n = flat.length, slide = (i) => [flat[i + 1][0] + (flat[i][0] - flat[i + 1][0]) * f, flat[i + 1][1] + (flat[i][1] - flat[i + 1][1]) * f];
        const path = [slide(0), ...flat.slice(1, n - 1), slide(n - 2)].map(mid);
        const prey = sparks.concat(gold ? [gold.at] : []).sort((p, q) => far(body[0], p) - far(body[0], q))[0];
        const look = prey && far(body[0], prey) < 12 ? Math.atan2(step1(prey[1], body[0][1], rows), step1(prey[0], body[0][0], cols)) : null;
        const beat = tick % 3.4, lick = tick % 2.1;
        x.save(); x.beginPath(); x.rect(ox - 3, oy - 3, cols * s + 6, rows * s + 24); x.clip(); x.globalAlpha = a;
        for (const k of shifts) {
          const [u, v] = k.split(',').map(Number);
          x.save(); x.translate(u * s, v * s);
          serpent(x, path, s * .78, { angle: face, time: over ? null : tick, look, mouth, dead: over, wave: gulp > 0 ? 1 - gulp : null,
                                      blink: beat < .16 ? Math.sin(beat / .16 * Math.PI) : 0, tongue: lick < .42 && mouth < .3 ? Math.sin(lick / .42 * Math.PI) : 0 });
          x.restore();
        }
        x.restore();
      },
      info: () => ({ cols, rows, head: body[0], dir, length: body.length }),
      set: (cells, d) => { body = cells; dir = d; last = cells[cells.length - 1]; grow = 0; turns = []; },
    };
  }

  // ------------------------------------------------------------- Raincatcher
  // Files rain down. The tray catches them; a run of catches is worth more
  // each time. The red ones are broken: let those go by. Three lives.
  function Raincatcher() {
    const TW = 178, TH = 24, IW = 46, IH = 54;
    let items, tx, tv, wait, age, lives, run, dash, dashDir, lastX;
    const top = () => H - FLOOR - TH - 14;
    let squash = 0, tilt = 0;
    const glyph = {
      down: g => { g.moveTo(23, 17); g.lineTo(23, 35); g.moveTo(15.5, 28); g.lineTo(23, 35.5); g.lineTo(30.5, 28); },
      note: g => { g.moveTo(20, 36); g.lineTo(20, 19); g.lineTo(31, 16.5); g.lineTo(31, 33); g.moveTo(20, 36); g.arc(17, 36, 3, 0, TAU); g.moveTo(31, 33); g.arc(28, 33, 3, 0, TAU); },
      play: g => { g.moveTo(18, 18); g.lineTo(31, 27); g.lineTo(18, 36); g.closePath(); },
      page: g => { g.moveTo(15, 21); g.lineTo(31, 21); g.moveTo(15, 28); g.lineTo(31, 28); g.moveTo(15, 35); g.lineTo(25, 35); },
      bad: g => { g.moveTo(16.5, 20.5); g.lineTo(29.5, 33.5); g.moveTo(29.5, 20.5); g.lineTo(16.5, 33.5); },
    };
    const KINDS = [['down', ICE], ['note', MINT], ['play', HONEY], ['page', LILAC]];
    const file = (kind, c, k) => sprite(`f${kind}`, IW, IH, g => {
      pane(g, IW, IH, 13, c, kind === 'bad');
      g.strokeStyle = 'rgba(255,255,255,.95)'; g.lineWidth = 2.6; g.lineCap = g.lineJoin = 'round';
      g.beginPath(); glyph[kind](g); g.stroke();
    }, k);
    const trail = (c) => sprite(`t${c}`, 18, 120, g => {
      const f = g.createLinearGradient(0, 0, 0, 120);
      f.addColorStop(0, rgba(c, 0)); f.addColorStop(1, rgba(c, .34));
      g.fillStyle = f; g.fillRect(0, 0, 18, 120);
    });
    const tray = (k) => sprite('tray', TW, TH, g => pane(g, TW, TH, TH / 2, ICE, true), k);
    const speed = () => clamp(W * .72, 480, 1150);
    function rain(y) {
      const vy = playing ? clamp(190 + age * 3.2, 190, 520) : 62 + Math.random() * 34;
      const bad = Math.random() < (playing ? clamp(.14 + age * .0016, .14, .3) : .16);
      const [kind, c] = bad ? ['bad', ROSE] : pick(KINDS);
      let px = 20 + Math.random() * (W - IW - 40);
      if (playing && !bad) {        // always within reach of the one before
        const reach = speed() * gap() * .8;
        px = clamp(px, Math.max(20, lastX - reach), Math.min(W - IW - 20, lastX + reach));
        lastX = px;
      }
      items.push({ x: px, y, vy, kind, c });
    }
    const gap = () => (playing ? clamp(1.15 - age * .009, .46, 1.15) : 1.7);
    return {
      layout() { if (tx != null) tx = clamp(tx, EDGE, W - EDGE - TW); },
      start(fresh) {
        items = []; tx = (W - TW) / 2; tv = 0; wait = .4; age = 0; lives = 3; run = 0; dash = 0; dashDir = 1; lastX = W / 2; dirty = true;
        if (!fresh) for (let k = 0; k < 9; k++) rain(Math.random() * (H - FLOOR - 160));
      },
      lives: () => lives,
      key(k, repeat) { if (k === 'ArrowDown' && !repeat && dash <= -.35) dash = .17; },
      click(px, py) { const [kind, c] = pick(KINDS); items.push({ x: px - IW / 2, y: py - IH / 2, vy: 90, kind, c }); },
      update(dt) {
        dirty = true; age += dt; dash -= dt;
        let want = 0;
        if (playing) {
          want = (held.ArrowRight ? 1 : 0) - (held.ArrowLeft ? 1 : 0);
          if (want) dashDir = want;
          if (dash > 0) want = dashDir * 2.6;
          tv += (want * speed() - tv) * (1 - Math.exp(-dt * (want ? 26 : 34)));      // quick off the mark, and stops dead
        } else {
          const at = pointed();
          const next = items.filter(i => i.kind !== 'bad' && i.y < top()).sort((a, b) => (top() - a.y) / a.vy - (top() - b.y) / b.vy)[0];
          const to = at ? at.x : next ? next.x + IW / 2 : W / 2;
          tv = clamp((to - tx - TW / 2) * (at ? 9 : 2.4), -speed(), speed());
        }
        tx = clamp(tx + tv * dt, EDGE, W - EDGE - TW);
        squash = Math.max(0, squash - dt * 5); tilt += (clamp(tv / speed(), -1.6, 1.6) * .05 - tilt) * (1 - Math.exp(-dt * 16));
        wait -= dt;
        if (wait <= 0) { wait = gap(); rain(-IH - 10); }
        for (const i of items) {
          const was = i.y + IH;
          i.y += i.vy * dt;
          if (i.gone) { i.gone += dt * 2.4; continue; }
          if (was <= top() + 10 && i.y + IH >= top() && i.x + IW > tx + 4 && i.x < tx + TW - 4) {
            i.dead = true;
            const mx = i.x + IW / 2;
            if (i.kind === 'bad') { sparkle(mx, top(), ROSE, 24, 260); jolt(9); squash = 1; run = 0; if (playing) lose(); }
            else { const won = 10 * (run >= 25 ? 6 : 1 + Math.floor(run / 5)); squash = 1; run++; addScore(won); sparkle(mx, top(), i.c, 10); say(mx, top() - 14, '+' + won, i.c.map(v => Math.round(v + (255 - v) * .5))); }
          } else if (i.y + IH > H - FLOOR + 6) {
            i.gone = .01; powder(i.x + IW / 2, H - FLOOR, playing ? 14 : 6); jolt(i.kind === 'bad' ? 0 : 4);
            if (i.kind !== 'bad') { run = 0; if (playing) lose(); }
          }
          if (over) break;
        }
        items = items.filter(i => !i.dead && !(i.gone > 1));
        function lose() { lives--; hud(); if (lives <= 0) gameOver(); }
      },
      draw() {
        for (const i of items) {
          const a = i.gone ? 1 - i.gone : 1;
          put(trail(i.c), i.x + IW / 2 - 9, i.y - 114, 1, a);
          put(file(i.kind, i.c), i.x, i.y, 1, a);
        }
        const q = Math.sin(squash * Math.PI) * .22;
        x.save(); x.translate(tx + TW / 2, top() + TH / 2 + q * 16); x.rotate(tilt);
        if (Math.abs(tv) > speed() * 1.3) for (const n of [1, 2, 3]) put(tray(), -TW / 2 - Math.sign(tv) * n * 24, -TH / 2, 1, .22 / n);
        put(tray(), -TW / 2, -TH / 2, 1 + q * .12, 1, x, 1 - q);
        x.restore();
      },
      info: () => ({ tray: tx, lives, items: items.map(i => ({ x: i.x, y: i.y, kind: i.kind })) }),
      set: (list) => { items = list.map(i => ({ vy: 200, c: i.kind === 'bad' ? ROSE : ICE, ...i })); wait = 99; },
      file, tray,
    };
  }

  const GAMES = {
    quartz: { title: 'Quartz', make: Quartz, keys: [['\u2190 \u2192', 'move'], ['\u2191', 'turn'], ['\u2193', 'faster'], ['Enter', 'drop']],
              how: 'Fill a line from edge to edge and it breaks' },
    comet: { title: 'Frost Snake', make: Comet, keys: [['\u2190 \u2191 \u2193 \u2192', 'steer']],
             how: 'Eat the berries, and never bite your own tail' },
    raincatcher: { title: 'Raincatcher', make: Raincatcher, keys: [['\u2190 \u2192', 'move'], ['\u2193', 'dash']],
                   how: 'Catch the files, let the red ones by' },
  };

  // ------------------------------------------------------- what's written over it
  const make = (tag, cls, text) => { const n = document.createElement(tag); n.className = cls || ''; if (text != null) n.textContent = text; return n; };
  let ui = null;
  function buildUi() {
    ui = { root: make('div', 'ghud') };
    ui.root.hidden = true;
    ui.title = make('h2', 'gh-title');
    ui.rule = make('p', 'gh-rule');
    const right = make('div', 'gh-right');
    ui.lives = make('span', 'gh-lives');
    const stat = (label) => { const n = make('div', 'gh-stat', label); const b = make('b'); n.appendChild(b); right.appendChild(n); return b; };
    right.appendChild(ui.lives);
    ui.score = stat('Score'); ui.best = stat('Best');
    ui.keys = make('div', 'gh-keys glass-pill');
    ui.card = make('div', 'gh-card panel'); ui.card.hidden = true;
    ui.head = make('h2'); ui.text = make('p');
    const row = make('div', 'dialog-row');
    ui.home = make('button', 'btn quiet', 'Back to home'); ui.again = make('button', 'btn primary');
    ui.home.type = ui.again.type = 'button'; ui.home.tabIndex = ui.again.tabIndex = -1;
    ui.home.addEventListener('click', leave);
    ui.again.addEventListener('click', () => { ui.again.blur(); if (over) begin(); else pause(false); });
    row.append(ui.home, ui.again);
    ui.card.append(ui.head, ui.text, row);
    ui.root.append(ui.title, ui.rule, right, ui.keys, ui.card);
    document.body.appendChild(ui.root);
  }
  function hud() {
    if (!ui || !playing) return;
    ui.score.textContent = score.toLocaleString();
    ui.best.textContent = Math.max(score, host.best(name)).toLocaleString();
    const n = game.lives ? game.lives() : 0;
    ui.lives.hidden = !game.lives;
    ui.lives.textContent = '';
    for (let i = 0; i < 3 && game.lives; i++) ui.lives.appendChild(make('i', i < n ? 'on' : ''));
  }
  function card(head, text, again) {
    ui.card.hidden = !head;
    if (!head) return;
    ui.head.textContent = head; ui.text.textContent = text; ui.again.textContent = again;
  }

  // ------------------------------------------------------------------ running
  function running() { return !!game && active && !document.hidden && (playing ? !paused && !over : moving) || (bits.length > 0 || words.length > 0 || shake > 0) && active; }
  function wake() {
    if (raf || timer || !game) return;
    lastT = performance.now();
    raf = requestAnimationFrame(tick);
  }
  function tick(now) {
    raf = 0;
    if (!game) return;
    const dt = clamp((now - lastT) / 1000, 0, .06);
    lastT = now;
    const goal = playing ? 0 : 1;
    if (hush !== goal) { hush = Math.abs(hush - goal) < .02 ? goal : hush + (goal - hush) * (1 - Math.pow(.002, dt)); dirty = true; }
    if (playing ? !paused && !over : moving) game.update(dt);
    stepBits(dt); stepExtras(dt);
    if (dirty) paint();
    if (!running() && hush === goal) return;
    if (playing || hush !== goal) raf = requestAnimationFrame(tick);
    else timer = setTimeout(() => { timer = 0; raf = requestAnimationFrame(tick); }, 24);      // 30 a second is plenty behind the page
  }
  function paint() {
    dirty = false;
    x.setTransform(dpr, 0, 0, dpr, 0, 0);
    x.clearRect(0, 0, W, H);
    const dip = Math.abs(shake) > .1 ? shake * Math.cos(lastT / 22) : 0;
    x.translate(0, dip);
    if (hush < 1) outline(1 - hush);
    game.draw();
    x.translate(0, -dip);
    drawFlakes();
    if (hush > 0) {                 // quieter behind the name, the search and the shortcuts
      const g = x.createRadialGradient(0, 0, .30, 0, 0, 1);
      g.addColorStop(0, `rgba(0,0,0,${.93 * hush})`); g.addColorStop(.45, `rgba(0,0,0,${.72 * hush})`); g.addColorStop(1, `rgba(0,0,0,${.12 * hush})`);
      x.save();
      x.globalCompositeOperation = 'destination-out';
      x.translate(W / 2, H * .43); x.scale(Math.max(470, W * .43), H * .50);
      x.fillStyle = g; x.fillRect(-9, -9, 18, 18);
      x.restore();
    }
    const s = snow();
    x.drawImage(s, 0, H - s.h + dip * .4, W, s.h);
    drawBits();
    drawWords();
  }
  function size() {
    W = innerWidth; H = innerHeight;
    dpr = Math.min(1.5, window.devicePixelRatio || 1);
    cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr);
    snowfall();
    dirty = true;
  }
  let sizing = 0;
  addEventListener('resize', () => {
    clearTimeout(sizing);
    sizing = setTimeout(() => {
      if (!game || (W === innerWidth && H === innerHeight)) return;
      size(); game.layout(); paint(); wake();
    }, 120);
  });

  function begin() {
    bits = []; words = []; shake = 0; score = 0; over = paused = false;
    for (const k of Object.keys(held)) delete held[k];
    game.start(true);
    ui.rule.textContent = GAMES[name].how + '.';
    ui.rule.style.animation = 'none'; void ui.rule.offsetWidth; ui.rule.style.animation = '';      // said again each run
    card(null); hud(); wake();
  }
  function play() {
    if (!game || playing) return;
    if (document.activeElement && document.activeElement !== document.body) document.activeElement.blur();
    playing = active = true; pointer = null;      // whoever plays has the window
    const g = GAMES[name];
    ui.title.textContent = g.title;
    ui.keys.textContent = '';
    for (const [k, t] of [...g.keys, ['Space', 'pause'], ['Esc', 'home']]) {
      const s = make('span'); s.appendChild(make('kbd', '', k)); s.append(t); ui.keys.appendChild(s);
    }
    ui.root.hidden = false;
    document.body.classList.add('playing');
    host.onPlay(true);
    begin();
  }
  function leave() {
    if (!playing) return;
    playing = paused = over = false;
    card(null); ui.root.hidden = true;
    document.body.classList.remove('playing');
    host.onPlay(false);
    game.start(false); dirty = true; wake();
  }
  function pause(on) {
    if (!playing || over || paused === on) return;
    paused = on;
    for (const k of Object.keys(held)) delete held[k];
    if (on) card('Paused', GAMES[name].how + '.', 'Carry on'); else { card(null); wake(); }
  }
  function gameOver() {
    if (over) return;
    over = true; dirty = true;
    const best = host.best(name), record = score > best;
    if (record) host.onScore(name, score);
    overAt = performance.now();
    card(record && best ? 'A new best' : 'Well played', `${score.toLocaleString()} points. ${GAMES[name].how}.`, 'Play again');
    hud();
  }
  let overAt = 0;

  addEventListener('keydown', (e) => {
    if (!game || e.ctrlKey || e.altKey || e.metaKey) return;
    const arrow = e.key.startsWith('Arrow');
    if (!playing) {
      if (!arrow || e.repeat || !host.canStart()) return;
      e.preventDefault();
      play();
      return;
    }
    if (!arrow && ![' ', 'Enter', 'Escape'].includes(e.key)) return;
    e.preventDefault(); e.stopImmediatePropagation();
    if (e.key === 'Escape') { leave(); return; }
    if (over) { if (!e.repeat && performance.now() - overAt > 700 && (e.key === 'Enter' || e.key === ' ')) begin(); return; }
    if (e.key === 'Enter' && !paused) { if (!e.repeat) game.key('Enter'); return; }
    if (e.key === ' ' || e.key === 'Enter') { if (!e.repeat && (paused || e.key === ' ')) pause(!paused); return; }
    if (paused) { pause(false); }
    held[e.key] = true;
    game.key(e.key, e.repeat);
  }, true);
  addEventListener('keyup', (e) => { delete held[e.key]; }, true);
  addEventListener('blur', () => pause(true));
  document.addEventListener('visibilitychange', () => { if (document.hidden) pause(true); else wake(); });
  addEventListener('pointermove', (e) => { if (game && !playing) pointer = { x: e.clientX, y: e.clientY, t: performance.now() }; }, { passive: true });
  // A click on the bare background is part of it too.
  addEventListener('mousedown', (e) => {
    if (!game || playing || e.button !== 0 || !moving || !host.canStart()) return;
    if (e.target === document.body || e.target.closest('#wall') || e.target.id === 'stage' || e.target.id === 'dock') game.click(e.clientX, Math.min(e.clientY, H - FLOOR - 1));
  });

  return {
    names: Object.keys(GAMES),
    titles: Object.fromEntries(Object.entries(GAMES).map(([k, g]) => [k, g.title])),
    // Puts a game behind the page (null: none).
    show(which, lend) {
      host = lend || host;
      if (which === name) return;
      if (playing) leave();
      name = which; game = null; bits = [];
      if (!which) { if (cv) { cv.remove(); cv = x = null; } sprites.clear(); return; }
      if (!cv) {
        cv = document.createElement('canvas'); cv.id = 'game'; cv.setAttribute('aria-hidden', 'true');
        document.getElementById('veil').after(cv);
        x = cv.getContext('2d');
        size();
      }
      if (!ui) buildUi();
      game = GAMES[which].make();
      game.layout(); game.start(false);
      hush = 1; paint(); wake();
    },
    play, leave,
    setActive(on) { active = on; if (!on) pause(true); else wake(); },
    setMoving(on) { moving = on; if (on) wake(); },
    // The small picture of each in Customize.
    thumb(which, w, h, scale) {
      const c = document.createElement('canvas'); c.width = w * scale; c.height = h * scale;
      const g = c.getContext('2d'); g.scale(scale, scale);
      const bg = g.createLinearGradient(0, 0, w, h); bg.addColorStop(0, '#141d3c'); bg.addColorStop(1, '#0a1026');
      g.fillStyle = bg; g.fillRect(0, 0, w, h);
      if (which === 'quartz') {
        const b = 13, map = ['..1.....', '..11....', '0.....33', '02..4133', '222044.1'];
        map.forEach((line, j) => [...line].forEach((ch, i) => { if (ch !== '.') put(block(TINTS[+ch], b - 2, j < 2, scale * 1.01), i * b + 2, h - (5 - j) * b + 1, 1, 1, g); }));
      } else if (which === 'comet') {
        const path = Array.from({ length: 15 }, (_, i) => [w * .74 - i * 5.2, h * .52 + Math.sin(i * .62 + .4) * 11]);
        serpent(g, path, 13, { angle: -.15 });
        put(berry(13, scale * 1.01), w * .84, h * .30, 1, 1, g);
      } else {
        const r = Raincatcher();
        put(r.file('note', MINT, scale * 1.01), 4, -4, .42, 1, g); put(r.file('play', HONEY, scale * 1.01), 48, 0, .42, 1, g); put(r.file('down', ICE, scale * 1.01), 26, 10, .42, 1, g);
        put(r.tray(scale * 1.01), w / 2 - 89, h - 27, .3, 1, g);
      }
      return c;
    },
    // For the app's own tests.
    probe: () => ({ name, playing, paused, over, score, running: !!(raf || timer), hush, size: [W, H], ...(game ? game.info() : {}) }),
    set: (...a) => { game.set(...a); wake(); },
  };
})();
