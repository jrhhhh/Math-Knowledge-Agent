/* HiDPI Canvas 2D Celestial Starfield, Volumetric Milky Way & Spiral Galaxy Engine.
   Renders behind the interactive SVG layer with sub-pixel viewBox sync,
   multi-layer parallax starfield, natural blackbody star colors, subtle twinkle,
   and additive-blended logarithmic spiral nebulae. Zero work when hidden. */
(() => {
  const root = document.getElementById('graphCanvas');
  if (!root) return;

  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
  const STAR_PALETTE_DARK = [
    [206, 232, 255], // O/B blue-white
    [255, 255, 255], // A pure white
    [255, 240, 210], // F/G warm champagne
    [164, 218, 255], // ice cyan
    [224, 206, 255], // soft lavender starlight
    [255, 218, 178], // K warm gold
  ];
  const STAR_PALETTE_LIGHT = [
    [28, 102, 224],
    [72, 134, 238],
    [118, 86, 214],
    [18, 148, 178],
    [214, 132, 32],
  ];

  // Deterministic PRNG for reproducible cosmic aesthetics
  function mulberry32(seed) {
    let a = seed >>> 0;
    return () => {
      a |= 0; a = (a + 0x6D2B79F5) | 0;
      let t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  function hexToRgb(hex) {
    const clean = String(hex || '#38BDF8').replace('#', '');
    const n = parseInt(clean.length === 3 ? clean.split('').map((c) => c + c).join('') : clean, 16);
    if (Number.isNaN(n)) return [56, 189, 248];
    return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
  }

  // Generate 780 background stars across 3 parallax layers + 42 Milky Way dust clouds
  const rand = mulberry32(20261221);
  const bgStars = Array.from({ length: 780 }, (_, i) => {
    const layer = i < 480 ? 0 : i < 700 ? 1 : 2; // 0: deep dust, 1: mid, 2: foreground bright
    // Cluster ~45% of deep stars softly along a diagonal Milky Way ribbon
    let nx = rand();
    let ny = rand();
    if (rand() < 0.46) {
      const along = rand();
      const spread = (rand() + rand() + rand() - 1.5) * 0.24;
      nx = Math.max(0, Math.min(1, along + spread * 0.55));
      ny = Math.max(0, Math.min(1, (1 - along) * 0.72 + 0.14 + spread));
    }
    return {
      nx,
      ny,
      layer,
      size: layer === 0 ? 0.45 + rand() * 0.6 : layer === 1 ? 0.75 + rand() * 0.85 : 1.15 + rand() * 0.9,
      baseAlpha: layer === 0 ? 0.22 + rand() * 0.34 : layer === 1 ? 0.42 + rand() * 0.4 : 0.68 + rand() * 0.28,
      colorIdx: Math.floor(rand() * STAR_PALETTE_DARK.length),
      phase: rand() * Math.PI * 2,
      speed: 0.5 + rand() * 1.4,
      twinkle: layer >= 1 && rand() < 0.38,
      flare: layer === 2 && rand() < 0.28,
    };
  });

  const milkyClouds = Array.from({ length: 26 }, (_, i) => {
    const t = i / 25;
    const jitterX = (rand() - 0.5) * 0.16;
    const jitterY = (rand() - 0.5) * 0.18;
    const hues = [
      [34, 96, 214],   // sapphire
      [68, 56, 178],   // deep indigo-violet
      [18, 132, 198],  // cosmic cyan
      [94, 62, 190],   // nebula amethyst
    ];
    return {
      nx: t * 1.08 - 0.04 + jitterX,
      ny: (1 - t) * 0.72 + 0.14 + jitterY,
      r: 0.11 + rand() * 0.16,
      alpha: 0.045 + rand() * 0.055,
      rgb: hues[i % hues.length],
    };
  });

  let canvas = null;
  let ctx = null;
  let width = 0;
  let height = 0;
  let dpr = 1;
  let scene = { mode: 'empty', clusters: [], stars: [], focusCluster: null, focusStar: null, focusNeighbors: null };
  let rafId = 0;
  let lastTick = 0;
  let dirty = true;

  // Precomputed spiral particle clouds per cluster index
  let spiralCache = [];

  function ensureCanvas() {
    if (canvas && root.contains(canvas)) return canvas;
    canvas = root.querySelector(':scope > canvas.cosmos-sky-canvas');
    if (!canvas) {
      canvas = document.createElement('canvas');
      canvas.className = 'cosmos-sky-canvas';
      canvas.setAttribute('aria-hidden', 'true');
      root.prepend(canvas);
    }
    ctx = canvas.getContext('2d', { alpha: false });
    resizeCanvas();
    return canvas;
  }

  function resizeCanvas() {
    if (!canvas) return;
    const w = Math.max(1, root.clientWidth);
    const h = Math.max(1, root.clientHeight);
    const nextDpr = Math.min(window.devicePixelRatio || 1, 2);
    if (w === width && h === height && nextDpr === dpr) return;
    width = w;
    height = h;
    dpr = nextDpr;
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    canvas.style.width = `${w}px`;
    canvas.style.height = `${h}px`;
    dirty = true;
  }

  function buildSpiralParticles(clusters) {
    spiralCache = clusters.map((cluster, idx) => {
      const prng = mulberry32(9001 + idx * 7919 + cluster.count * 13);
      const arms = cluster.count >= 120 ? 3 : 2;
      const starCount = Math.min(420, Math.max(130, Math.round(115 + Math.sqrt(cluster.count) * 10)));
      const tilt = ((idx % 2 === 0 ? -1 : 1) * (16 + (idx * 13) % 22)) * (Math.PI / 180);
      const squash = 0.56 + (idx % 3) * 0.08; // 3D galactic disc inclination
      const cosT = Math.cos(tilt);
      const sinT = Math.sin(tilt);
      const particles = [];

      // Core dense bulge + logarithmic spiral arms + faint outer halo stars
      for (let i = 0; i < starCount; i++) {
        const isBulge = i < starCount * 0.24;
        let lx, ly, sz, alpha, brightCore;
        if (isBulge) {
          const r = Math.pow(prng(), 1.6) * 0.34;
          const a = prng() * Math.PI * 2;
          lx = Math.cos(a) * r;
          ly = Math.sin(a) * r;
          sz = 0.7 + prng() * 1.45;
          alpha = 0.38 + prng() * 0.55;
          brightCore = prng() < 0.55;
        } else {
          const arm = i % arms;
          const t = Math.pow(prng(), 0.78); // 0..1 radial progress
          const armBase = (arm / arms) * Math.PI * 2;
          const wind = t * (arms === 3 ? 2.65 : 3.05);
          const scatter = (prng() + prng() - 1) * (0.15 + t * 0.36);
          const angle = armBase + wind + scatter;
          const radius = 0.14 + t * 1.06 + (prng() - 0.5) * 0.12;
          lx = Math.cos(angle) * radius;
          ly = Math.sin(angle) * radius;
          sz = (1 - t * 0.45) * (0.65 + prng() * 1.45);
          alpha = (1 - t * 0.58) * (0.28 + prng() * 0.62);
          brightCore = prng() < 0.22;
        }
        // Apply 3D disc inclination & tilt rotation
        const sy = ly * squash;
        const rx = lx * cosT - sy * sinT;
        const ry = lx * sinT + sy * cosT;
        particles.push({ rx, ry, sz, alpha, brightCore, phase: prng() * Math.PI * 2 });
      }

      // Soft nebula wisps along spiral arms
      const wisps = [];
      for (let w = 0; w < 14; w++) {
        const arm = w % arms;
        const t = 0.18 + (w / 14) * 0.72;
        const angle = (arm / arms) * Math.PI * 2 + t * 2.55;
        const lx = Math.cos(angle) * (0.2 + t * 0.78);
        const ly = Math.sin(angle) * (0.2 + t * 0.78) * squash;
        wisps.push({
          rx: lx * cosT - ly * sinT,
          ry: lx * sinT + ly * cosT,
          r: 0.28 + (1 - t) * 0.24,
          alpha: 0.12 + (1 - t) * 0.12,
        });
      }

      return { particles, wisps, tilt, squash, rgb: hexToRgb(cluster.color) };
    });
  }

  function getSvgTransform() {
    const svg = root.querySelector('svg');
    if (!svg) return { vx: 0, vy: 0, vw: width || 1200, vh: height || 680, scale: 1, ox: 0, oy: 0, baseW: 1200, baseH: 680 };
    const vb = svg.viewBox.baseVal;
    const vw = vb?.width || 1200;
    const vh = vb?.height || 680;
    const vx = vb?.x || 0;
    const vy = vb?.y || 0;
    const scale = Math.min(width / vw, height / vh);
    const ox = (width - vw * scale) / 2;
    const oy = (height - vh * scale) / 2;
    const baseW = Number(svg.dataset.baseW) || vw;
    const baseH = Number(svg.dataset.baseH) || vh;
    return { vx, vy, vw, vh, scale, ox, oy, baseW, baseH };
  }

  function drawStarFlare(c, x, y, len, alpha, rgb) {
    c.save();
    c.translate(x, y);
    const [r, g, b] = rgb;
    // Horizontal & vertical optical diffraction spikes
    const gradH = c.createLinearGradient(-len, 0, len, 0);
    gradH.addColorStop(0, `rgba(${r},${g},${b},0)`);
    gradH.addColorStop(0.42, `rgba(${r},${g},${b},${(alpha * 0.45).toFixed(3)})`);
    gradH.addColorStop(0.5, `rgba(255,255,255,${alpha.toFixed(3)})`);
    gradH.addColorStop(0.58, `rgba(${r},${g},${b},${(alpha * 0.45).toFixed(3)})`);
    gradH.addColorStop(1, `rgba(${r},${g},${b},0)`);
    c.fillStyle = gradH;
    c.fillRect(-len, -0.7, len * 2, 1.4);

    const gradV = c.createLinearGradient(0, -len, 0, len);
    gradV.addColorStop(0, `rgba(${r},${g},${b},0)`);
    gradV.addColorStop(0.42, `rgba(${r},${g},${b},${(alpha * 0.45).toFixed(3)})`);
    gradV.addColorStop(0.5, `rgba(255,255,255,${alpha.toFixed(3)})`);
    gradV.addColorStop(0.58, `rgba(${r},${g},${b},${(alpha * 0.45).toFixed(3)})`);
    gradV.addColorStop(1, `rgba(${r},${g},${b},0)`);
    c.fillStyle = gradV;
    c.fillRect(-0.7, -len, 1.4, len * 2);
    c.restore();
  }

  function renderFrame(now) {
    if (!canvas || !ctx || !width || !height) return;
    const isLight = root.dataset.atlasTone === 'light';
    const tf = getSvgTransform();
    const toScreenX = (x) => tf.ox + (x - tf.vx) * tf.scale;
    const toScreenY = (y) => tf.oy + (y - tf.vy) * tf.scale;
    const panNormX = (tf.vx + tf.vw / 2 - tf.baseW / 2) / Math.max(1, tf.baseW);
    const panNormY = (tf.vy + tf.vh / 2 - tf.baseH / 2) / Math.max(1, tf.baseH);
    const tSec = now * 0.001;

    ctx.save();
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    // 1. Deep astronomical night sky OR luminous glacier star-chart sky
    if (isLight) {
      const bg = ctx.createRadialGradient(width * 0.5, height * 0.42, 0, width * 0.5, height * 0.5, Math.max(width, height) * 0.78);
      bg.addColorStop(0, '#FBFDFF');
      bg.addColorStop(0.52, '#EDF5FE');
      bg.addColorStop(1, '#DCEBFC');
      ctx.fillStyle = bg;
      ctx.fillRect(0, 0, width, height);

      // Soft celestial cerulean mist band
      for (const cl of milkyClouds) {
        const cx = (cl.nx - panNormX * 0.16) * width;
        const cy = (cl.ny - panNormY * 0.16) * height;
        const rad = cl.r * Math.max(width, height);
        const g = ctx.createRadialGradient(cx, cy, 0, cx, cy, rad);
        g.addColorStop(0, `rgba(${cl.rgb[0]},${cl.rgb[1]},${cl.rgb[2]},${(cl.alpha * 0.72).toFixed(3)})`);
        g.addColorStop(1, `rgba(${cl.rgb[0]},${cl.rgb[1]},${cl.rgb[2]},0)`);
        ctx.fillStyle = g;
        ctx.fillRect(cx - rad, cy - rad, rad * 2, rad * 2);
      }
    } else {
      const bg = ctx.createRadialGradient(width * 0.5, height * 0.45, 0, width * 0.5, height * 0.5, Math.max(width, height) * 0.82);
      bg.addColorStop(0, '#0B1733');
      bg.addColorStop(0.48, '#060D20');
      bg.addColorStop(1, '#02050E');
      ctx.fillStyle = bg;
      ctx.fillRect(0, 0, width, height);

      // Volumetric Milky Way nebula clouds with additive glow
      ctx.globalCompositeOperation = 'lighter';
      for (const cl of milkyClouds) {
        const cx = (cl.nx - panNormX * 0.15) * width;
        const cy = (cl.ny - panNormY * 0.15) * height;
        const rad = cl.r * Math.max(width, height);
        const g = ctx.createRadialGradient(cx, cy, 0, cx, cy, rad);
        g.addColorStop(0, `rgba(${cl.rgb[0]},${cl.rgb[1]},${cl.rgb[2]},${cl.alpha.toFixed(3)})`);
        g.addColorStop(0.55, `rgba(${cl.rgb[0]},${cl.rgb[1]},${cl.rgb[2]},${(cl.alpha * 0.35).toFixed(3)})`);
        g.addColorStop(1, `rgba(${cl.rgb[0]},${cl.rgb[1]},${cl.rgb[2]},0)`);
        ctx.fillStyle = g;
        ctx.fillRect(cx - rad, cy - rad, rad * 2, rad * 2);
      }
    }

    // 2. Multi-layer parallax twinkling starfield (pinpoint astronomical stars)
    ctx.globalCompositeOperation = isLight ? 'source-over' : 'lighter';
    const parallaxSpeeds = [0.09, 0.22, 0.38];
    const bgDim = scene.mode === 'leaf' ? 0.62 : 0.92;
    for (const s of bgStars) {
      const pf = parallaxSpeeds[s.layer];
      let sx = ((s.nx - panNormX * pf) % 1 + 1) % 1 * width;
      let sy = ((s.ny - panNormY * pf) % 1 + 1) % 1 * height;
      const tw = s.twinkle && !reducedMotion.matches ? 0.74 + 0.26 * Math.sin(tSec * s.speed + s.phase) : 1;
      const alpha = s.baseAlpha * tw * bgDim * (isLight ? 0.5 : 1);
      const rgb = isLight
        ? STAR_PALETTE_LIGHT[s.colorIdx % STAR_PALETTE_LIGHT.length]
        : STAR_PALETTE_DARK[s.colorIdx];

      if (!isLight && s.layer === 2) {
        const hr = s.size * 3.1;
        const hg = ctx.createRadialGradient(sx, sy, 0, sx, sy, hr);
        hg.addColorStop(0, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},${(alpha * 0.36).toFixed(3)})`);
        hg.addColorStop(1, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},0)`);
        ctx.fillStyle = hg;
        ctx.beginPath();
        ctx.arc(sx, sy, hr, 0, Math.PI * 2);
        ctx.fill();
      }

      ctx.fillStyle = `rgba(${rgb[0]},${rgb[1]},${rgb[2]},${alpha.toFixed(3)})`;
      ctx.beginPath();
      ctx.arc(sx, sy, s.size, 0, Math.PI * 2);
      ctx.fill();

      if (s.flare && !isLight) {
        drawStarFlare(ctx, sx, sy, s.size * 4.4 * tw, alpha * 0.62, rgb);
      }
    }

    // 3. Macro Mode: Luminous Tilted Logarithmic Spiral Galaxies & Nebulae
    if (scene.mode === 'macro' && scene.clusters.length) {
      const hasFocus = scene.focusCluster !== null && scene.focusCluster !== undefined;
      ctx.globalCompositeOperation = isLight ? 'source-over' : 'lighter';

      scene.clusters.forEach((cluster, idx) => {
        const sp = spiralCache[idx];
        if (!sp) return;
        const cx = toScreenX(cluster.x);
        const cy = toScreenY(cluster.y);
        const R = cluster.r * tf.scale;
        if (cx + R * 2.2 < 0 || cx - R * 2.2 > width || cy + R * 2.2 < 0 || cy - R * 2.2 > height) return;

        const isActive = hasFocus && scene.focusCluster === idx;
        const isLinked = hasFocus && scene.focusNeighbors?.has(idx);
        const dim = hasFocus ? (isActive ? 1.18 : isLinked ? 0.78 : 0.22) : 1;
        const [r, g, b] = sp.rgb;

        // Wide ambient galactic nebula cloud
        const outerR = R * (isActive ? 1.85 : 1.62);
        const aura = ctx.createRadialGradient(cx, cy, 0, cx, cy, outerR);
        if (isLight) {
          aura.addColorStop(0, `rgba(${r},${g},${b},${(0.28 * Math.min(1.2, dim)).toFixed(3)})`);
          aura.addColorStop(0.45, `rgba(${r},${g},${b},${(0.11 * Math.min(1.2, dim)).toFixed(3)})`);
          aura.addColorStop(1, `rgba(${r},${g},${b},0)`);
        } else {
          aura.addColorStop(0, `rgba(245,250,255,${(0.42 * Math.min(1.25, dim)).toFixed(3)})`);
          aura.addColorStop(0.18, `rgba(${r},${g},${b},${(0.44 * Math.min(1.25, dim)).toFixed(3)})`);
          aura.addColorStop(0.55, `rgba(${r},${g},${b},${(0.14 * Math.min(1.25, dim)).toFixed(3)})`);
          aura.addColorStop(1, `rgba(${r},${g},${b},0)`);
        }
        ctx.fillStyle = aura;
        ctx.beginPath();
        ctx.arc(cx, cy, outerR, 0, Math.PI * 2);
        ctx.fill();

        // Spiral arm soft glowing gas wisps
        for (const w of sp.wisps) {
          const wx = cx + w.rx * R;
          const wy = cy + w.ry * R;
          const wr = w.r * R;
          const wg = ctx.createRadialGradient(wx, wy, 0, wx, wy, wr);
          wg.addColorStop(0, `rgba(${r},${g},${b},${(w.alpha * dim * (isLight ? 0.62 : 1)).toFixed(3)})`);
          wg.addColorStop(1, `rgba(${r},${g},${b},0)`);
          ctx.fillStyle = wg;
          ctx.beginPath();
          ctx.arc(wx, wy, wr, 0, Math.PI * 2);
          ctx.fill();
        }

        // Hundreds of individual spiral arm micro-stars
        for (const p of sp.particles) {
          const px = cx + p.rx * R;
          const py = cy + p.ry * R;
          const shimmer = !reducedMotion.matches ? 0.85 + 0.15 * Math.sin(tSec * 1.1 + p.phase) : 1;
          const pa = Math.min(1, p.alpha * dim * shimmer * (isLight ? 0.82 : 1));
          const ps = Math.max(0.55, p.sz * Math.min(1.5, tf.scale * 0.95));
          ctx.fillStyle = p.brightCore && !isLight
            ? `rgba(245,250,255,${pa.toFixed(3)})`
            : `rgba(${r},${g},${b},${pa.toFixed(3)})`;
          ctx.beginPath();
          ctx.arc(px, py, ps, 0, Math.PI * 2);
          ctx.fill();
        }

        // Hot radiant galactic core flare
        const coreR = R * 0.24;
        const coreG = ctx.createRadialGradient(cx, cy, 0, cx, cy, coreR);
        coreG.addColorStop(0, isLight ? `rgba(${r},${g},${b},${(0.85 * dim).toFixed(3)})` : `rgba(255,255,255,${(0.95 * Math.min(1, dim)).toFixed(3)})`);
        coreG.addColorStop(0.45, `rgba(${r},${g},${b},${(0.52 * Math.min(1, dim)).toFixed(3)})`);
        coreG.addColorStop(1, `rgba(${r},${g},${b},0)`);
        ctx.fillStyle = coreG;
        ctx.beginPath();
        ctx.arc(cx, cy, coreR, 0, Math.PI * 2);
        ctx.fill();

        if (!isLight) {
          drawStarFlare(ctx, cx, cy, R * (isActive ? 0.62 : 0.42), 0.72 * Math.min(1.2, dim), [r, g, b]);
        }
      });
    }

    // 4. Leaf Mode: Soft Optical Starlight Bloom Behind Foreground SVG Constellation Stars
    if (scene.mode === 'leaf' && scene.stars.length) {
      const hasFocus = Boolean(scene.focusStar);
      ctx.globalCompositeOperation = isLight ? 'source-over' : 'lighter';

      for (const st of scene.stars) {
        const sx = toScreenX(st.x);
        const sy = toScreenY(st.y);
        const sr = Math.max(12, st.r * tf.scale * 3.8);
        if (sx + sr < 0 || sx - sr > width || sy + sr < 0 || sy - sr > height) continue;

        const isMain = hasFocus && scene.focusStar === st.id;
        const isNb = hasFocus && scene.focusNeighbors?.has(st.id);
        const dim = hasFocus ? (isMain ? 1.45 : isNb ? 1.05 : 0.14) : 1;
        const [r, g, b] = st.rgb;
        const glowR = sr * (isMain ? 1.45 : 1);

        const sg = ctx.createRadialGradient(sx, sy, 0, sx, sy, glowR);
        if (isLight) {
          sg.addColorStop(0, `rgba(${r},${g},${b},${(0.28 * Math.min(1.2, dim)).toFixed(3)})`);
          sg.addColorStop(0.5, `rgba(${r},${g},${b},${(0.08 * Math.min(1.2, dim)).toFixed(3)})`);
          sg.addColorStop(1, `rgba(${r},${g},${b},0)`);
        } else {
          sg.addColorStop(0, `rgba(255,255,255,${(0.32 * Math.min(1.2, dim)).toFixed(3)})`);
          sg.addColorStop(0.26, `rgba(${r},${g},${b},${(0.34 * Math.min(1.2, dim)).toFixed(3)})`);
          sg.addColorStop(1, `rgba(${r},${g},${b},0)`);
        }
        ctx.fillStyle = sg;
        ctx.beginPath();
        ctx.arc(sx, sy, glowR, 0, Math.PI * 2);
        ctx.fill();

        if (!isLight && (st.isHub || isMain)) {
          drawStarFlare(ctx, sx, sy, glowR * (isMain ? 0.92 : 0.65), 0.78 * Math.min(1.2, dim), [r, g, b]);
        }
      }
    }

    ctx.restore();
    dirty = false;
  }

  function isGraphVisible() {
    return !document.hidden && root.isConnected && root.clientWidth > 0 && root.clientHeight > 0;
  }

  function loop(now) {
    rafId = 0;
    if (!isGraphVisible()) return;
    if (dirty || (!reducedMotion.matches && now - lastTick >= 55)) {
      lastTick = now;
      resizeCanvas();
      renderFrame(now);
    }
    if (!reducedMotion.matches) {
      rafId = requestAnimationFrame(loop);
    }
  }

  function kick() {
    ensureCanvas();
    dirty = true;
    if (!isGraphVisible()) return;
    if (reducedMotion.matches) {
      resizeCanvas();
      renderFrame(performance.now());
      return;
    }
    if (!rafId) rafId = requestAnimationFrame(loop);
  }

  function stop() {
    if (rafId) {
      cancelAnimationFrame(rafId);
      rafId = 0;
    }
  }

  new ResizeObserver(() => { resizeCanvas(); kick(); }).observe(root);
  document.addEventListener('visibilitychange', () => { if (document.hidden) stop(); else kick(); });
  document.addEventListener('workspacechange', (e) => { if (e.detail?.view === 'graph') kick(); else stop(); });
  document.addEventListener('atlastonechange', kick);

  window.MathCosmosFX = {
    attach() {
      ensureCanvas();
      kick();
    },
    setMacro(clusters = []) {
      scene = { mode: 'macro', clusters, stars: [], focusCluster: null, focusStar: null, focusNeighbors: null };
      buildSpiralParticles(clusters);
      kick();
    },
    setLeaf(stars = []) {
      scene = {
        mode: 'leaf',
        clusters: [],
        stars: stars.map((s) => ({ ...s, rgb: hexToRgb(s.color) })),
        focusCluster: null,
        focusStar: null,
        focusNeighbors: null,
      };
      kick();
    },
    setMacroFocus(clusterIndex, linkedSet) {
      scene.focusCluster = clusterIndex;
      scene.focusNeighbors = linkedSet || null;
      dirty = true;
      if (isGraphVisible()) renderFrame(performance.now());
    },
    setLeafFocus(starId, neighborSet) {
      scene.focusStar = starId;
      scene.focusNeighbors = neighborSet || null;
      dirty = true;
      if (isGraphVisible()) renderFrame(performance.now());
    },
    syncView() {
      dirty = true;
      if (isGraphVisible()) renderFrame(performance.now());
    },
    clear() {
      scene = { mode: 'empty', clusters: [], stars: [], focusCluster: null, focusStar: null, focusNeighbors: null };
      spiralCache = [];
      kick();
    },
  };
})();
