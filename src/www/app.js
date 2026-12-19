/* PC Remote — client. Talks a compact pipe-delimited protocol over WebSocket. */
(() => {
'use strict';

const $  = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];

// ─── Pairing ─────────────────────────────────────────────────────────

const KEY = 'pcremote.token';
const DEVICE_KEY = 'pcremote.device';
let token = localStorage.getItem(KEY) || '';
// Long-lived credential for a device the PC has been told to remember. It
// survives app restarts, which is the whole point -- so it is the one thing
// worth clearing on an explicit sign-out.
let deviceToken = localStorage.getItem(DEVICE_KEY) || '';

const lock = $('#lock');
const boxes = $('#boxes');
const codeInput = $('#codeinput');
const lockMsg = $('#lockmsg');

function isLocked() { return document.body.classList.contains('locked'); }

function showLock(message) {
  if (document.body.classList.contains('gamefull')) setGameOpen(false);
  token = '';
  localStorage.removeItem(KEY);
  document.body.classList.add('locked');
  lockMsg.textContent = message || '';
  lockMsg.style.color = 'var(--danger)';
  codeInput.value = '';
  paintBoxes();
  // Still trusted? Offer one tap back in instead of the keypad.
  $('#reconnect').hidden = !deviceToken;
  $('#remember').hidden = !!deviceToken;
  // iOS only raises the keyboard from inside a user gesture, so don't fight
  // it on load — the boxes are tappable and that gesture does the focusing.
  setTimeout(() => { try { codeInput.focus(); } catch (e) {} }, 250);
}

function showApp() {
  document.body.classList.remove('locked');
  lockMsg.textContent = '';
  codeInput.blur();
  connect();
}

function paintBoxes() {
  const value = codeInput.value;
  [...boxes.children].forEach((box, i) => {
    box.textContent = value[i] ? '•' : '';
    box.classList.toggle('filled', !!value[i]);
    box.classList.toggle('next', i === value.length);
  });
}

boxes.addEventListener('click', () => codeInput.focus());

codeInput.addEventListener('input', () => {
  codeInput.value = codeInput.value.replace(/\D/g, '').slice(0, 6);
  boxes.classList.remove('wrong');
  lockMsg.textContent = '';
  paintBoxes();
  if (codeInput.value.length === 6) submitCode();
});

let pairing = false;

async function submitCode() {
  if (pairing) return;
  pairing = true;
  lockMsg.textContent = 'Checking…';
  lockMsg.style.color = 'var(--dim)';

  try {
    const res = await fetch('/pair', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        code: codeInput.value,
        remember: $('#rememberbox').checked,
      }),
    });
    const data = await res.json();

    if (data.ok && data.token) {
      token = data.token;
      localStorage.setItem(KEY, token);
      if (data.device) {
        deviceToken = data.device;
        localStorage.setItem(DEVICE_KEY, deviceToken);
      }
      lockMsg.style.color = 'var(--ok)';
      lockMsg.textContent = 'Paired';
      setTimeout(showApp, 220);
    } else {
      boxes.classList.add('wrong');
      lockMsg.style.color = 'var(--danger)';
      lockMsg.textContent = data.wait
        ? `Locked for ${data.wait}s after too many tries`
        : (data.error || 'That code is not right.');
      codeInput.value = '';
      paintBoxes();
    }
  } catch (e) {
    lockMsg.style.color = 'var(--danger)';
    lockMsg.textContent = 'Could not reach the PC.';
  } finally {
    pairing = false;
  }
}

/** Ask the server whether our stored token is still good. */
async function checkSession() {
  if (!token) return false;
  try {
    const res = await fetch('/session?t=' + encodeURIComponent(token));
    return res.ok;
  } catch (e) {
    return false;
  }
}

/**
 * Trade the stored device token for a fresh session.
 *
 * This is what makes a remembered phone skip the keypad: the PC restarting
 * kills the session and changes the code, but the device token outlives both.
 */
async function useTrustedDevice() {
  if (!deviceToken) return false;
  try {
    const res = await fetch('/trust', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ device: deviceToken }),
    });
    const data = await res.json();
    if (data.ok && data.token) {
      token = data.token;
      localStorage.setItem(KEY, token);
      return true;
    }
    // The PC forgot us, or trust was switched off: fall back to the code.
    if (res.status !== 429) {
      deviceToken = '';
      localStorage.removeItem(DEVICE_KEY);
    }
  } catch (e) { /* PC unreachable; the lock screen says so */ }
  return false;
}

async function boot() {
  paintBoxes();
  if (await checkSession()) { showApp(); return; }
  if (await useTrustedDevice()) { showApp(); return; }
  showLock('');
}

$('#reconnect').addEventListener('click', async () => {
  const btn = $('#reconnect');
  btn.textContent = 'Reconnecting…';
  if (await useTrustedDevice()) {
    showApp();
  } else {
    lockMsg.textContent = 'This phone is no longer trusted. Enter the code.';
    $('#reconnect').hidden = true;
    $('#remember').hidden = false;
  }
  btn.textContent = 'Reconnect';
});

/**
 * Hang up. Tapping disconnect on the phone is a full sign-out, so the trust
 * goes too -- otherwise the app would let itself straight back in and the
 * button would look broken.
 */
async function disconnect(message) {
  // Closing the socket fires onclose, which would otherwise see the revoked
  // token and blame the PC for a disconnect the user asked for.
  hangingUp = true;
  const dead = token;
  const deadDevice = deviceToken;
  try { send('bye'); } catch (e) {}
  try { if (ws) ws.close(); } catch (e) {}
  if (screenOn) stopScreen();

  deviceToken = '';
  localStorage.removeItem(DEVICE_KEY);

  if (dead || deadDevice) {
    try {
      await fetch('/unpair?t=' + encodeURIComponent(dead || ''), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ device: deadDevice }),
      });
    } catch (e) {}
  }
  showLock(message || '');
}

$('#hangup').addEventListener('click', () => {
  if (!confirm('Disconnect and make this iPhone enter the code next time?')) return;
  disconnect('');
});
$('#disconnect').addEventListener('click', () => {
  if (!confirm('Disconnect and make this iPhone enter the code next time?')) return;
  disconnect('');
});

// ─── Connection ──────────────────────────────────────────────────────

let ws = null;
let connected = false;
let retry = 0;
let reconnectTimer = null;
let hangingUp = false;      // true while the user is deliberately leaving

const dot   = $('#dot');
const title = $('#title');
const pingEl = $('#ping');

function connect() {
  clearTimeout(reconnectTimer);
  hangingUp = false;
  if (isLocked() || !token) return;
  if (ws && (ws.readyState === 0 || ws.readyState === 1)) return;

  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  ws = new WebSocket(
    `${proto}://${location.host}/ws?t=${encodeURIComponent(token)}`);
  ws.binaryType = 'arraybuffer';

  ws.onopen = () => {
    connected = true;
    retry = 0;
    dot.classList.add('on');
    title.textContent = 'connected';
    resumeScreen();
    // Back from a dropped connection mid-game: plug the Xbox pad back in.
    if (gameXbox() && document.body.classList.contains('gamefull')) send('xp|on');
  };

  ws.onclose = async () => {
    connected = false;
    dot.classList.remove('on');
    pingEl.textContent = '';
    if (isLocked() || hangingUp) return;

    // A dropped socket is usually just the phone sleeping. But it is also
    // what a hang-up from the PC looks like, so confirm the session still
    // exists before trying to reconnect.
    if (!(await checkSession())) {
      showLock('The PC ended this session.');
      return;
    }
    title.textContent = 'reconnecting…';
    retry = Math.min(retry + 1, 8);
    reconnectTimer = setTimeout(connect, Math.min(250 * retry, 2000));
  };

  ws.onerror = () => { try { ws.close(); } catch (e) {} };

  ws.onmessage = (ev) => {
    if (typeof ev.data !== 'string') { onFrame(ev.data); return; }
    const bar = ev.data.indexOf('|');
    const cmd = bar < 0 ? ev.data : ev.data.slice(0, bar);
    const rest = bar < 0 ? '' : ev.data.slice(bar + 1);

    if (cmd === 'p') {
      const sent = parseFloat(rest);
      if (sent) pingEl.textContent = Math.round(performance.now() - sent) + ' ms';
    } else if (cmd === 'st') {
      onStatus(JSON.parse(rest));
    } else if (cmd === 'clip') {
      $('#sendbox').value = rest;
      toast(rest ? 'Clipboard pulled from PC' : 'PC clipboard is empty');
    } else if (cmd === 'cur') {
      const [x, y] = rest.split('|').map(parseFloat);
      if (screenOn) serverCursor(x, y);
    } else if (cmd === 'wins') {
      renderWindows(JSON.parse(rest));
    } else if (cmd === 'xp') {
      onXboxReply(rest);
    }
  };
}

function send(msg) {
  if (ws && ws.readyState === 1) { ws.send(msg); return true; }
  return false;
}

setInterval(() => { if (connected) send('p|' + performance.now()); }, 3000);

// ─── Status ──────────────────────────────────────────────────────────

let havePil = true;

function onStatus(st) {
  if (st.win) title.textContent = st.win;
  if (st.vol !== null && st.vol !== undefined && !volDragging) {
    volSlider.value = st.vol;
    volLabel.textContent = st.muted ? 'muted' : st.vol + '%';
    $('#mutebtn').classList.toggle('primary', !!st.muted);
  }

  if (st.cpu !== undefined && st.cpu !== null) $('#stcpu').textContent = st.cpu + '%';
  if (st.ram !== undefined) {
    $('#stram').textContent = st.ram + '%';
    $('#stram').title = `${st.ram_used} of ${st.ram_total} GB`;
  }
  if (st.uptime !== undefined) $('#stup').textContent = formatUptime(st.uptime);
  if (st.battery !== undefined) {
    $('#stbatwrap').hidden = false;
    $('#stbat').textContent = st.battery + '%' + (st.charging ? ' ⚡' : '');
  }
  if (st.awake !== undefined) setAwakeLabel(st.awake);
  if (st.pil !== undefined && st.pil !== havePil) {
    havePil = st.pil;
    $('#svnote').textContent = havePil ? '' :
      'Pillow is not installed, so mirroring runs at 640px / 2 fps. ' +
      'Run  pip install pillow  on the PC and restart the server for ' +
      'smooth full-quality mirroring.';
  }
}

// ─── Toast ───────────────────────────────────────────────────────────

const toastEl = $('#toast');
let toastTimer = null;
function toast(msg) {
  toastEl.textContent = msg;
  toastEl.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toastEl.classList.remove('show'), 1600);
}

// ─── Haptics ─────────────────────────────────────────────────────────
//
// Safari on iPhone has no vibration API. Since iOS 18, flipping a native
// <input switch> plays the system "tick", so a hidden one stands in for it.

let hapticsOn = localStorage.getItem('haptics') !== '0';
const hapticLabel = $('#hapticlabel');

function haptic(strong) {
  if (!hapticsOn) return;
  if (navigator.vibrate) { navigator.vibrate(strong ? 22 : 10); return; }
  const focused = document.activeElement;
  try {
    hapticLabel.click();
    if (strong) setTimeout(() => hapticLabel.click(), 90);
  } catch (e) {}
  // Never let the hidden switch steal focus from the typing box.
  if (focused && focused !== document.activeElement && focused.focus) focused.focus();
}

function paintHaptics() {
  const btn = $('#hapticbtn');
  btn.textContent = '📳 Vibration feedback: ' + (hapticsOn ? 'on' : 'off');
  btn.classList.toggle('primary', hapticsOn);
}
$('#hapticbtn').addEventListener('click', () => {
  hapticsOn = !hapticsOn;
  localStorage.setItem('haptics', hapticsOn ? '1' : '0');
  paintHaptics();
  haptic();
});
paintHaptics();

// Every button gives a tick.
document.addEventListener('click', (e) => {
  if (!e.isTrusted) return;
  const btn = e.target.closest && e.target.closest('button');
  if (btn && btn.id !== 'hapticbtn') haptic();
});

// ─── Tabs ────────────────────────────────────────────────────────────

$$('.tab').forEach(tab => {
  tab.addEventListener('click', () => {
    const name = tab.dataset.tab;
    $$('.tab').forEach(t => t.classList.toggle('active', t === tab));
    $$('.panel').forEach(p => p.classList.toggle('active', p.dataset.panel === name));
    // Screen sharing starts and stops only when you say so; leaving the tab
    // just drops full screen and lets go of a held Drag.
    if (name !== 'screen') {
      setFullscreen(false);
      if (svDrag) setSvDrag(false);
    }
    if (name !== 'keys' && name !== 'pad' && name !== 'screen') blurCapture();
    if (name !== 'pad' && dragLock) setDragLock(false);
    if (name === 'apps') startWindowPolling(); else stopWindowPolling();
  });
});

// ─── Trackpad ────────────────────────────────────────────────────────

const pad = $('#pad');
const edgeEl = $('#edge');

// Finger travel (px) that equals one mouse-wheel click at scroll speed 1.
const PX_PER_NOTCH = 34;
const EDGE_WIDTH = 50;           // right-hand strip that scrolls with one finger

let baseSpeed = (+localStorage.getItem('speed') || 16) / 10;
$('#speed').value = baseSpeed * 10;
$('#speed').addEventListener('input', e => {
  baseSpeed = e.target.value / 10;
  localStorage.setItem('speed', e.target.value);
});

let scrollSpeed = (+localStorage.getItem('scrollspeed') || 10) / 10;
$('#scrollspeed').value = scrollSpeed * 10;
$('#scrollspeed').addEventListener('input', e => {
  scrollSpeed = e.target.value / 10;
  localStorage.setItem('scrollspeed', e.target.value);
});

// Classic = whole wheel clicks only, which every Windows app honours. Smooth
// = fractional steps, which browsers render beautifully but plenty of older
// apps silently drop (that was the "scrolling barely works" bug).
let smoothScroll = localStorage.getItem('smoothscroll') === '1';
let edgeOn = localStorage.getItem('edgescroll') !== '0';

let accX = 0, accY = 0, accSY = 0, accSX = 0, rafPending = false;

function paintPadSettings() {
  $('#smoothbtn').textContent = 'Scroll: ' + (smoothScroll ? 'Smooth' : 'Classic');
  $('#edgebtn').textContent = 'Edge strip: ' + (edgeOn ? 'on' : 'off');
  pad.classList.toggle('noedge', !edgeOn);
}
$('#smoothbtn').addEventListener('click', () => {
  smoothScroll = !smoothScroll;
  localStorage.setItem('smoothscroll', smoothScroll ? '1' : '0');
  accSY = accSX = 0;
  paintPadSettings();
});
$('#edgebtn').addEventListener('click', () => {
  edgeOn = !edgeOn;
  localStorage.setItem('edgescroll', edgeOn ? '1' : '0');
  paintPadSettings();
});
paintPadSettings();

function queueMove(dx, dy) { accX += dx; accY += dy; schedule(); }
function queueScroll(dy, dx) { accSY += dy; accSX += dx; schedule(); }

function schedule() {
  if (rafPending) return;
  rafPending = true;
  requestAnimationFrame(flush);
}

/** Turn accumulated finger travel into whole (or fine) wheel notches. */
function takeNotches(acc) {
  const per = PX_PER_NOTCH / scrollSpeed;
  const step = smoothScroll ? 0.1 : 1;
  const out = Math.trunc(acc / per / step) * step;
  return [Math.round(out * 100) / 100, acc - out * per];
}

function flush() {
  rafPending = false;
  // Keep the sub-pixel remainder so slow drags still track smoothly.
  const ix = Math.trunc(accX), iy = Math.trunc(accY);
  if (ix || iy) { send(`m|${ix}|${iy}`); accX -= ix; accY -= iy; }

  // The remainder carries over, so slow scrolling still adds up to a click
  // instead of being thrown away.
  const [ny, ry] = takeNotches(accSY);
  const [nx, rx] = takeNotches(accSX);
  if (ny || nx) {
    send(`sc|${ny}|${nx}`);
    accSY = ry; accSX = rx;
  }
}

// Momentum: a flick keeps scrolling and slows down, like iOS itself.
let momentum = null;

function startMomentum(vy, vx) {
  if (Math.hypot(vx, vy) < 0.25) return;      // px per ms
  const clamp = v => Math.max(-6, Math.min(6, v));
  momentum = { vy: clamp(vy), vx: clamp(vx) };
  let last = performance.now();
  const step = (now) => {
    if (!momentum) return;
    const dt = Math.min(Math.max(now - last, 0), 40);
    last = now;
    const decay = Math.pow(0.9955, dt);      // ~0.93 per 16 ms frame
    momentum.vy *= decay; momentum.vx *= decay;
    queueScroll(momentum.vy * dt, momentum.vx * dt);
    if (Math.hypot(momentum.vx, momentum.vy) < 0.04) { momentum = null; return; }
    requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

function stopMomentum() { momentum = null; }

let gesture = null;
let lastTapEnd = 0;
let dragging = false;          // double-tap-and-hold drag in progress
let dragLock = false;          // the ✋ Hold toggle

function mid(touches) {
  let x = 0, y = 0;
  for (const t of touches) { x += t.clientX; y += t.clientY; }
  return { x: x / touches.length, y: y / touches.length };
}

function spread(touches) {
  if (touches.length < 2) return 0;
  return Math.hypot(touches[0].clientX - touches[1].clientX,
                    touches[0].clientY - touches[1].clientY);
}

pad.addEventListener('touchstart', (e) => {
  e.preventDefault();
  stopMomentum();
  pad.classList.add('active', 'used');
  const now = performance.now();
  const p = mid(e.touches);

  if (!gesture) {
    const r = pad.getBoundingClientRect();
    const onEdge = edgeOn && e.touches.length === 1 &&
                   e.touches[0].clientX > r.right - EDGE_WIDTH;
    gesture = {
      mode: onEdge ? 'edge' : 'move',
      startX: p.x, startY: p.y, lastX: p.x, lastY: p.y,
      lastT: now, startT: now, maxTouches: e.touches.length, moved: 0,
      vx: 0, vy: 0, lastMoveT: now,
    };
    if (onEdge) {
      edgeEl.classList.add('on');
      accSY = accSX = 0;
    } else if (e.touches.length === 1 && now - lastTapEnd < 320 && !dragLock) {
      // Second tap of a double-tap: hold the button down for a drag.
      dragging = true;
      send('md|left');
      haptic();
    }
  } else {
    gesture.maxTouches = Math.max(gesture.maxTouches, e.touches.length);
  }

  // Finger count changed: re-anchor so the centroid jump isn't read as motion.
  gesture.lastX = p.x; gesture.lastY = p.y; gesture.lastT = now;

  if (gesture.mode !== 'edge') {
    if (e.touches.length >= 3) {
      gesture.mode = 'swipe';
      gesture.swipeX = p.x; gesture.swipeY = p.y;
    } else if (e.touches.length === 2 && gesture.mode === 'move') {
      gesture.mode = 'two';               // scroll or pinch, decided on movement
      gesture.twoX = p.x; gesture.twoY = p.y;
      gesture.spread0 = gesture.spreadLast = spread(e.touches);
      accSY = accSX = 0;
    }
  }
}, { passive: false });

pad.addEventListener('touchmove', (e) => {
  e.preventDefault();
  if (!gesture) return;
  const now = performance.now();
  const p = mid(e.touches);
  const dx = p.x - gesture.lastX, dy = p.y - gesture.lastY;
  const dt = Math.max(now - gesture.lastT, 1);

  gesture.lastX = p.x; gesture.lastY = p.y; gesture.lastT = now;
  gesture.moved += Math.abs(dx) + Math.abs(dy);

  const trackVelocity = (useX) => {
    // Smoothed so one jittery frame at lift-off doesn't decide the fling.
    gesture.vx = useX ? gesture.vx * 0.6 + (dx / dt) * 0.4 : 0;
    gesture.vy = gesture.vy * 0.6 + (dy / dt) * 0.4;
    gesture.lastMoveT = now;
  };

  switch (gesture.mode) {
    case 'edge':
      queueScroll(dy, 0);
      trackVelocity(false);
      break;

    case 'two': case 'scroll': case 'pinch': {
      if (e.touches.length < 2) break;     // one finger lifted early: ignore
      const s = spread(e.touches);
      if (gesture.mode === 'two') {
        const pinchBy = Math.abs(s - gesture.spread0);
        const panBy = Math.hypot(p.x - gesture.twoX, p.y - gesture.twoY);
        if (pinchBy > 42 && pinchBy > panBy * 1.6) {
          gesture.mode = 'pinch';
          gesture.spreadLast = s;
        } else if (panBy > 6) {
          gesture.mode = 'scroll';
          // Include the travel that happened while we were deciding.
          queueScroll(p.y - gesture.twoY, p.x - gesture.twoX);
        }
        break;
      }
      if (gesture.mode === 'scroll') {
        queueScroll(dy, dx);
        trackVelocity(true);
      } else {
        const steps = Math.trunc((s - gesture.spreadLast) / 38);
        if (steps) {
          send('zm|' + steps);
          haptic();
          gesture.spreadLast += steps * 38;
        }
      }
      break;
    }

    case 'swipe':
      break;                               // judged on release

    default:
      // Only ever move the pointer for a genuine one-finger gesture, so a
      // scroll that ends one finger at a time can't fling the cursor.
      if (e.touches.length === 1 && gesture.maxTouches === 1) {
        // Pointer acceleration: a slow drag stays 1:1 for precision, a fast
        // flick multiplies up so one swipe crosses a 4K screen.
        const v = Math.hypot(dx, dy) / dt;
        const gain = baseSpeed * (0.65 + Math.min(v * 1.15, 2.6));
        queueMove(dx * gain, dy * gain);
      }
  }
}, { passive: false });

function swipeAction(dx, dy, fingers) {
  haptic(true);
  const horizontal = Math.abs(dx) > Math.abs(dy);
  if (fingers >= 4 && horizontal) {
    send('vd|' + (dx < 0 ? 'next' : 'prev'));
    toast(dx < 0 ? 'Next desktop' : 'Previous desktop');
  } else if (horizontal) {
    send('hk|' + (dx < 0 ? 'alt,tab' : 'alt,shift,tab'));
    toast('Switch app');
  } else if (dy < 0) {
    send('hk|win,tab'); toast('Task view');
  } else {
    send('hk|win,d'); toast('Show desktop');
  }
}

function endGesture(e) {
  if (!gesture) { pad.classList.remove('active'); return; }
  if (e.touches.length > 0) {
    // Re-anchor on the fingers still down so nothing jumps.
    const p = mid(e.touches);
    gesture.lastX = p.x; gesture.lastY = p.y; gesture.lastT = performance.now();
    return;
  }
  pad.classList.remove('active');
  edgeEl.classList.remove('on');

  const now = performance.now();
  const held = now - gesture.startT;
  const g = gesture;
  gesture = null;

  if (dragging) {
    send('mu|left');
    dragging = false;
    return;
  }

  if (g.mode === 'swipe') {
    const dx = g.lastX - g.swipeX, dy = g.lastY - g.swipeY;
    if (Math.hypot(dx, dy) > 45) { swipeAction(dx, dy, g.maxTouches); return; }
  }

  if ((g.mode === 'scroll' || g.mode === 'edge') && now - g.lastMoveT < 60) {
    startMomentum(g.vy, g.vx);
    if (g.moved >= 14) return;
  }

  if (g.mode !== 'edge' && g.mode !== 'pinch' && g.moved < 14 && held < 320) {
    const button = g.maxTouches >= 3 ? 'middle'
                 : g.maxTouches === 2 ? 'right' : 'left';
    send(`mc|${button}|1`);
    haptic(button !== 'left');
    ripple(g.startX, g.startY);
    lastTapEnd = button === 'left' ? now : 0;
  }
}

pad.addEventListener('touchend', endGesture, { passive: false });
pad.addEventListener('touchcancel', endGesture, { passive: false });

function ripple(clientX, clientY) {
  const r = pad.getBoundingClientRect();
  const el = document.createElement('div');
  el.className = 'ripple';
  el.style.left = (clientX - r.left) + 'px';
  el.style.top = (clientY - r.top) + 'px';
  pad.appendChild(el);
  setTimeout(() => el.remove(), 430);
}

// ✋ Hold: keeps the left button pressed so one-finger moves drag things.
// Easier than double-tap-and-hold for long drags or selecting text.
function setDragLock(on) {
  dragLock = on;
  send(on ? 'md|left' : 'mu|left');
  $('#draglock').classList.toggle('lit', on);
  $('#draglock').textContent = on ? '✋ Release' : '✋ Hold';
}
$('#draglock').addEventListener('click', () => {
  setDragLock(!dragLock);
  toast(dragLock ? 'Left button held — move to drag' : 'Released');
});

$('#padkb').addEventListener('click', () => {
  if (document.activeElement === cap) blurCapture(); else focusCapture();
});

// ─── Modifiers ───────────────────────────────────────────────────────

const mods = new Set();

$$('[data-mod]').forEach(btn => {
  btn.addEventListener('click', () => {
    const m = btn.dataset.mod;
    if (mods.has(m)) mods.delete(m); else mods.add(m);
    btn.classList.toggle('on', mods.has(m));
  });
});

function clearMods() {
  mods.clear();
  $$('[data-mod]').forEach(b => b.classList.remove('on'));
}

/**
 * Send a key, folding in any modifiers the user has toggled on.
 *
 * A key can also be its own modifier — the ⊞ Start button sends "win" while
 * the Win toggle may be lit — so drop the duplicate rather than pressing it
 * twice.
 */
function pressKey(name) {
  const extra = [...mods].filter(m => m !== name);
  if (extra.length) send('hk|' + [...extra, name].join(','));
  else send('kt|' + name);
}

// ─── Buttons ─────────────────────────────────────────────────────────

document.addEventListener('click', (e) => {
  const btn = e.target.closest('button');
  if (!btn) return;

  if (btn.dataset.confirm && !confirm(btn.dataset.confirm)) return;

  if (btn.dataset.click) send(`mc|${btn.dataset.click}|1`);
  else if (btn.dataset.key) pressKey(btn.dataset.key);
  else if (btn.dataset.hk) { send('hk|' + btn.dataset.hk); clearMods(); }
  else if (btn.dataset.sys) { send('sys|' + btn.dataset.sys); toast(btn.textContent.trim()); }
  else if (btn.dataset.run) { send('run|' + btn.dataset.run); toast('Launching…'); }
  else if (btn.hasAttribute('data-mute')) send('mute');
});

// Press and hold repeats these, like a real keyboard.
const REPEATABLE = new Set(['up', 'down', 'left', 'right', 'backspace',
  'delete', 'pageup', 'pagedown', 'volumeup', 'volumedown', 'tab']);
let repeatTimer = null, repeatFired = false, repeatAt = null;

function stopRepeat() { clearTimeout(repeatTimer); clearInterval(repeatTimer); repeatTimer = null; }

document.addEventListener('touchmove', (e) => {
  // A thumb wobbles while holding; only a real slide cancels the repeat.
  if (!repeatTimer || !repeatAt) return;
  const t = e.touches[0];
  if (Math.hypot(t.clientX - repeatAt.x, t.clientY - repeatAt.y) > 14) stopRepeat();
}, { passive: true });

document.addEventListener('touchstart', (e) => {
  const btn = e.target.closest && e.target.closest('button[data-key]');
  if (!btn || !REPEATABLE.has(btn.dataset.key)) return;
  stopRepeat();
  repeatFired = false;
  repeatAt = { x: e.touches[0].clientX, y: e.touches[0].clientY };
  repeatTimer = setTimeout(() => {
    repeatFired = true;
    pressKey(btn.dataset.key);
    repeatTimer = setInterval(() => pressKey(btn.dataset.key), 65);
  }, 380);
}, { passive: true });
['touchend', 'touchcancel'].forEach(ev =>
  document.addEventListener(ev, stopRepeat, { passive: true }));
// After a held repeat, swallow the click that follows so it isn't one extra.
document.addEventListener('click', (e) => {
  if (repeatFired && e.target.closest && e.target.closest('button[data-key]')) {
    repeatFired = false;
    e.stopImmediatePropagation();
    e.preventDefault();
  }
}, true);

// F-key row is generated rather than hand-written.
const fk = $('#fkeys');
for (let i = 1; i <= 12; i++) {
  const b = document.createElement('button');
  b.className = 'btn';
  b.dataset.key = 'f' + i;
  b.textContent = 'F' + i;
  fk.appendChild(b);
}

// ─── Keyboard capture ────────────────────────────────────────────────
//
// iOS gives no reliable keydown for the software keyboard, so we park an
// invisible textarea behind a pad of zero-width spaces and diff its value.
// Deleting a pad character means the user hit backspace.

const cap = $('#capture');
const PAD = '​'.repeat(24);
let prev = PAD;
let composing = false;   // an IME composition is in progress (see below)

function focusCapture() {
  composing = false;
  cap.value = PAD;
  prev = PAD;
  cap.focus();
  cap.setSelectionRange(PAD.length, PAD.length);
}

function blurCapture() { cap.blur(); }

$('#kbtoggle').addEventListener('click', () => {
  if (document.activeElement === cap) { blurCapture(); }
  else { focusCapture(); }
});

cap.addEventListener('focus', () => {
  $('#kbtoggle').textContent = 'Hide keyboard';
  $('#padkb').textContent = '⌨ Hide';
  $('#padkb').classList.add('lit');
});
cap.addEventListener('blur', () => {
  $('#kbtoggle').textContent = 'Open keyboard';
  $('#padkb').textContent = '⌨ Type';
  $('#padkb').classList.remove('lit');
  setTimeout(fixViewport, 60);
});

// Android keyboards (Gboard, Samsung) type every word as an IME
// "composition": each letter's input event says isComposing, and the
// composition only ends at a space or punctuation. So on Android we diff
// while composing too, to type live, but leave the textarea alone until the
// composition ends: changing its value mid-word makes the keyboard lose track.
// Elsewhere composing means a CJK keyboard, so wait for the finished text.
const LIVE_COMPOSE = /Android/i.test(navigator.userAgent);

function syncCapture() {
  const cur = cap.value;

  let i = 0;
  while (i < prev.length && i < cur.length && prev[i] === cur[i]) i++;
  const deleted = prev.length - i;
  const added = cur.slice(i);

  if (deleted > 0) send('bs|' + deleted);
  if (added) typeString(added);

  if (composing) { prev = cur; return; }

  // Re-arm the pad so backspace always has something to consume.
  cap.value = PAD;
  prev = PAD;
  cap.setSelectionRange(PAD.length, PAD.length);
}

cap.addEventListener('compositionstart', () => { composing = true; });
cap.addEventListener('compositionend', () => {
  composing = false;
  // Some browsers fire the last input after compositionend, some before;
  // syncing is a no-op when nothing changed, so do it once things settle.
  setTimeout(syncCapture, 0);
});

cap.addEventListener('input', (e) => {
  if ((e.isComposing || composing) && !LIVE_COMPOSE) return;
  syncCapture();
});

function typeString(s) {
  let buffer = '';
  const flushBuffer = () => {
    if (buffer) { send('tx|' + buffer); buffer = ''; }
  };
  for (const ch of s) {
    if (ch === '​') continue;
    if (ch === '\n' || ch === '\r') { flushBuffer(); send('kt|enter'); }
    else if (mods.size) { flushBuffer(); send('hk|' + [...mods, ch].join(',')); }
    else buffer += ch;
  }
  flushBuffer();
}

// A paired Bluetooth keyboard does deliver real keydown events — use them.
const HW_KEYS = {
  ArrowUp: 'up', ArrowDown: 'down', ArrowLeft: 'left', ArrowRight: 'right',
  Escape: 'esc', Tab: 'tab', Home: 'home', End: 'end',
  PageUp: 'pageup', PageDown: 'pagedown', Delete: 'delete',
};
document.addEventListener('keydown', (e) => {
  const mapped = HW_KEYS[e.key];
  if (mapped) { e.preventDefault(); pressKey(mapped); }
});

// ─── Open windows ────────────────────────────────────────────────────
//
// With one monitor the phone is the only way to see what's running without
// disturbing the screen, so the list refreshes while this tab is visible.

const winList = $('#winlist');
let winTimer = null;

function startWindowPolling() {
  send('wins');
  clearInterval(winTimer);
  winTimer = setInterval(() => { if (connected) send('wins'); }, 2500);
}

function stopWindowPolling() {
  clearInterval(winTimer);
  winTimer = null;
}

function renderWindows(list) {
  if (!list.length) {
    winList.innerHTML = '<p class="note">No open windows found.</p>';
    return;
  }

  winList.innerHTML = '';
  for (const w of list) {
    const row = document.createElement('div');
    row.className = 'winrow' + (w.active ? ' active' : '');

    const pick = document.createElement('button');
    pick.className = 'pick';
    const name = document.createElement('b');
    name.textContent = w.title;
    const meta = document.createElement('span');
    meta.textContent = [w.app, w.min ? 'minimised' : '', w.active ? 'in front' : '']
      .filter(Boolean).join(' · ');
    pick.append(name, meta);
    pick.addEventListener('click', () => {
      send('winfocus|' + w.id);
      toast('Switched to ' + w.title.slice(0, 30));
      setTimeout(() => send('wins'), 400);
    });

    const kill = document.createElement('button');
    kill.className = 'kill';
    kill.textContent = '✕';
    kill.title = 'Close';
    kill.addEventListener('click', () => {
      if (!confirm('Close "' + w.title.slice(0, 50) + '"?')) return;
      send('winclose|' + w.id);
      setTimeout(() => send('wins'), 600);
    });

    row.append(pick, kill);
    winList.appendChild(row);
  }
}

document.addEventListener('click', (e) => {
  const btn = e.target.closest('button');
  if (!btn) return;
  if (btn.dataset.snap) {
    send('snap|' + btn.dataset.snap);
    setTimeout(() => { if (winTimer) send('wins'); }, 500);
  } else if (btn.dataset.vd) {
    send('vd|' + btn.dataset.vd);
    setTimeout(() => { if (winTimer) send('wins'); }, 700);
  }
});

// ─── Keep awake & stats ──────────────────────────────────────────────

let awakeOn = false;

function setAwakeLabel(on) {
  awakeOn = on;
  const btn = $('#awake');
  btn.textContent = '☕ Keep PC awake: ' + (on ? 'ON' : 'off');
  btn.classList.toggle('primary', on);
}

$('#awake').addEventListener('click', () => {
  setAwakeLabel(!awakeOn);
  send('awake|' + (awakeOn ? 1 : 0));
});

function formatUptime(seconds) {
  const d = Math.floor(seconds / 86400);
  const h = Math.floor((seconds % 86400) / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  if (d) return `${d}d ${h}h`;
  if (h) return `${h}h ${m}m`;
  return `${m}m`;
}

// ─── Custom shortcuts ────────────────────────────────────────────────

const MACRO_KEY = 'pcremote.macros';

function loadMacros() {
  try { return JSON.parse(localStorage.getItem(MACRO_KEY)) || []; }
  catch (e) { return []; }
}

function saveMacros(list) {
  localStorage.setItem(MACRO_KEY, JSON.stringify(list));
  renderMacros();
}

function renderMacros() {
  const list = loadMacros();
  const box = $('#macros');
  box.innerHTML = '';
  $('#macroempty').hidden = list.length > 0;

  list.forEach((macro, i) => {
    const btn = document.createElement('button');
    btn.className = 'btn';
    btn.textContent = macro.label;
    btn.addEventListener('click', () => {
      send(macro.kind === 'hk' ? 'hk|' + macro.value : 'tx|' + macro.value);
      toast(macro.label);
    });
    // Press and hold to remove, so there's no permanent delete UI in the way.
    let timer = null;
    btn.addEventListener('touchstart', () => {
      timer = setTimeout(() => {
        if (confirm('Delete shortcut "' + macro.label + '"?')) {
          const next = loadMacros();
          next.splice(i, 1);
          saveMacros(next);
        }
      }, 600);
    }, { passive: true });
    ['touchend', 'touchmove', 'touchcancel'].forEach(ev =>
      btn.addEventListener(ev, () => clearTimeout(timer), { passive: true }));
    box.appendChild(btn);
  });
}

$('#macroadd').addEventListener('click', () => {
  const label = (prompt('Button name?') || '').trim();
  if (!label) return;
  const isCombo = confirm(
    'What should this button do?\n\n' +
    'OK — press a key combo\n' +
    'Cancel — type some text');
  const value = (prompt(isCombo
    ? 'Keys, comma separated.\nExample:  ctrl,shift,n'
    : 'Text to type') || '').trim();
  if (!value) return;
  const list = loadMacros();
  list.push({ label, kind: isCombo ? 'hk' : 'tx', value });
  saveMacros(list);
  toast('Shortcut saved');
});

renderMacros();

// ─── Send text & clipboard ───────────────────────────────────────────

$('#sendtext').addEventListener('click', () => {
  const box = $('#sendbox');
  const text = box.value;
  if (!text) return;
  // Split on newlines so each break becomes a real Enter keypress.
  text.split(/\r?\n/).forEach((line, idx) => {
    if (idx) send('kt|enter');
    if (line) send('tx|' + line);
  });
  toast('Typed ' + text.length + ' characters');
});

$('#clippush').addEventListener('click', () => {
  send('clipset|' + $('#sendbox').value);
  toast('Copied to PC clipboard');
});

$('#clippull').addEventListener('click', () => send('clipget'));

// ─── Volume ──────────────────────────────────────────────────────────

const volSlider = $('#volume');
const volLabel  = $('#vollabel');
let volDragging = false;

volSlider.addEventListener('touchstart', () => { volDragging = true; });
volSlider.addEventListener('input', () => {
  volLabel.textContent = volSlider.value + '%';
  send('vol|' + volSlider.value);
});
['touchend', 'touchcancel', 'change'].forEach(ev =>
  volSlider.addEventListener(ev, () => { setTimeout(() => volDragging = false, 400); }));

// ─── Screen mirror ───────────────────────────────────────────────────
//
// Everything is painted into one canvas the size of the view: the latest
// whole-desktop frame, a sharper crop of whatever is zoomed into, and the
// PC's pointer on top. Zoom and pan are just numbers here, so the maths for
// "which pixel of the PC is under my finger" is the same maths that draws.

const wrap = $('#screenwrap');
const canvas = $('#screen');
const ctx = canvas.getContext('2d', { alpha: false });
const loupeEl = $('#loupe');
const lctx = loupeEl.getContext('2d');
const svToggle = $('#svtoggle');
const svBadge = $('#svbadge');

const clamp = (v, lo, hi) => Math.min(Math.max(v, lo), hi);
const clamp01 = v => clamp(v, 0, 1);

let screenOn = false;
let frameBusy = false;

let fullImg = null;              // whole desktop (ImageBitmap)
let detail = null;               // { img, x0, y0, x1, y1 } sharp zoomed crop
let deskAspect = 16 / 9;
const cursor = { x: 0.5, y: 0.5, known: false };
let localCursorUntil = 0;        // briefly trust our own pointer prediction

// zoom 1 == whole desktop fitted to the view; pan == image top-left, CSS px.
let zoom = 1, panX = 0, panY = 0;
let viewW = 0, viewH = 0;
const MAX_ZOOM = 8;

const MODES = {
  touch: {
    icon: '👆', label: 'Touch',
    help: '<b>Touch mode</b> — tap to click right there · tap twice to ' +
      'double-click · touch and hold still to right-click · slide your finger ' +
      'to aim with the magnifier, lift to click. Two fingers: pinch to zoom, ' +
      'drag to move around (or scroll the PC when not zoomed).',
  },
  pointer: {
    icon: '🖱', label: 'Pointer',
    help: '<b>Pointer mode</b> — the most precise. Drag anywhere to move the ' +
      'pointer like a trackpad, tap to click where the pointer is, two-finger ' +
      'tap to right-click, double-tap and hold to drag. Two fingers: pinch to ' +
      'zoom, drag to scroll. The view follows the pointer when zoomed.',
  },
  view: {
    icon: '👁', label: 'View',
    help: '<b>View only</b> — nothing you do reaches the PC. Pinch to zoom, ' +
      'drag to look around.',
  },
};
const MODE_ORDER = ['touch', 'pointer', 'view'];
let svMode = MODES[localStorage.getItem('svmode')] ? localStorage.getItem('svmode') : 'touch';
let rightNext = false;           // next touch-mode tap is a right click
let svDrag = false;              // Drag toggle

// ── Geometry ──

function imgRect() {
  const fw = Math.min(viewW, viewH * deskAspect) || 1;
  return { x: panX, y: panY, w: fw * zoom, h: (fw / deskAspect) * zoom };
}

function clampPan() {
  const r = imgRect();
  panX = r.w <= viewW ? (viewW - r.w) / 2 : clamp(panX, viewW - r.w, 0);
  panY = r.h <= viewH ? (viewH - r.h) / 2 : clamp(panY, viewH - r.h, 0);
}

function localPoint(clientX, clientY) {
  const b = wrap.getBoundingClientRect();
  return { x: clientX - b.left, y: clientY - b.top };
}

function normAt(x, y) {          // view px -> desktop 0..1
  const r = imgRect();
  return { x: clamp01((x - r.x) / r.w), y: clamp01((y - r.y) / r.h) };
}

function viewAt(nx, ny) {        // desktop 0..1 -> view px
  const r = imgRect();
  return { x: r.x + nx * r.w, y: r.y + ny * r.h };
}

function centreOn(nx, ny) {
  const r = imgRect();
  panX = viewW / 2 - nx * r.w;
  panY = viewH / 2 - ny * r.h;
  clampPan();
}

function setZoom(next, fx = viewW / 2, fy = viewH / 2) {
  next = clamp(next, 1, MAX_ZOOM);
  const k = next / zoom;
  panX = fx - (fx - panX) * k;
  panY = fy - (fy - panY) * k;
  zoom = next;
  clampPan();
  viewChanged();
  badge(zoom <= 1.01 ? 'Fit' : (Math.round(zoom * 10) / 10) + '×');
}

function resizeView() {
  const b = wrap.getBoundingClientRect();
  if (!b.width || !b.height) return;
  const centre = viewW ? normAt(viewW / 2, viewH / 2) : null;
  viewW = b.width; viewH = b.height;
  const dpr = Math.min(window.devicePixelRatio || 1, 3);
  canvas.width = Math.round(viewW * dpr);
  canvas.height = Math.round(viewH * dpr);
  if (centre && zoom > 1) centreOn(centre.x, centre.y); else clampPan();
  requestRender();
  if (screenOn) { pushQuality(); pushRegionSoon(); }
}
new ResizeObserver(resizeView).observe(wrap);

// ── Drawing ──

let renderPending = false;
function requestRender() {
  if (renderPending) return;
  renderPending = true;
  requestAnimationFrame(render);
}

function drawPicture(c, r) {
  c.imageSmoothingEnabled = true;
  c.imageSmoothingQuality = 'high';
  if (fullImg) c.drawImage(fullImg, r.x, r.y, r.w, r.h);
  if (detail && zoom > 1.05) {
    c.drawImage(detail.img,
      r.x + detail.x0 * r.w, r.y + detail.y0 * r.h,
      (detail.x1 - detail.x0) * r.w, (detail.y1 - detail.y0) * r.h);
  }
}

function drawCursor(c, x, y) {
  c.save();
  c.translate(x, y);
  c.beginPath();
  c.moveTo(0, 0); c.lineTo(0, 17); c.lineTo(4.4, 13); c.lineTo(7.4, 19.6);
  c.lineTo(10, 18.4); c.lineTo(7.1, 12); c.lineTo(12.6, 12); c.closePath();
  c.fillStyle = '#fff'; c.strokeStyle = '#000'; c.lineWidth = 1.3;
  c.fill(); c.stroke();
  c.restore();
}

function render() {
  renderPending = false;
  const dpr = canvas.width / (viewW || 1);
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.fillStyle = '#000';
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  drawPicture(ctx, imgRect());
  if (fullImg && cursor.known && svMode !== 'view') {
    const p = viewAt(cursor.x, cursor.y);
    drawCursor(ctx, p.x, p.y);
  }
  if (aim) renderLoupe();
}

// ── Magnifier ──

let aim = null;                  // { x, y } finger in view px while aiming
const LOUPE = 132, LOUPE_ZOOM = 3;

function renderLoupe() {
  const dpr = Math.min(window.devicePixelRatio || 1, 3);
  const px = Math.round(LOUPE * dpr);
  if (loupeEl.width !== px) { loupeEl.width = px; loupeEl.height = px; }
  // Sit above the finger; flip below near the top edge.
  let lx = aim.x - LOUPE / 2, ly = aim.y - LOUPE - 46;
  if (ly < 4) ly = aim.y + 46;
  lx = clamp(lx, 4, viewW - LOUPE - 4);
  loupeEl.style.transform = `translate(${lx}px, ${ly}px)`;

  const r = imgRect();
  const k = LOUPE_ZOOM;
  lctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  lctx.fillStyle = '#000';
  lctx.fillRect(0, 0, LOUPE, LOUPE);
  // The point under the finger lands in the loupe's centre.
  drawPicture(lctx, {
    x: LOUPE / 2 - (aim.x - r.x) * k, y: LOUPE / 2 - (aim.y - r.y) * k,
    w: r.w * k, h: r.h * k,
  });
  lctx.strokeStyle = 'rgba(255, 59, 48, .95)';
  lctx.lineWidth = 1.5;
  lctx.beginPath();
  lctx.moveTo(LOUPE / 2, LOUPE / 2 - 12); lctx.lineTo(LOUPE / 2, LOUPE / 2 - 3);
  lctx.moveTo(LOUPE / 2, LOUPE / 2 + 3);  lctx.lineTo(LOUPE / 2, LOUPE / 2 + 12);
  lctx.moveTo(LOUPE / 2 - 12, LOUPE / 2); lctx.lineTo(LOUPE / 2 - 3, LOUPE / 2);
  lctx.moveTo(LOUPE / 2 + 3, LOUPE / 2);  lctx.lineTo(LOUPE / 2 + 12, LOUPE / 2);
  lctx.stroke();
  loupeEl.classList.add('on');
}

function hideLoupe() { aim = null; loupeEl.classList.remove('on'); }

// ── Streaming ──

let lastRegion = '';
let regionTimer = null;

function visibleRegion() {
  if (zoom <= 1.05) return [0, 0, 1, 1];
  const a = normAt(0, 0), b = normAt(viewW, viewH);
  // A little margin so small pans stay sharp before the next frame lands.
  const mx = (b.x - a.x) * 0.08, my = (b.y - a.y) * 0.08;
  return [a.x - mx, a.y - my, b.x + mx, b.y + my].map(clamp01);
}

function pushRegion() {
  clearTimeout(regionTimer);
  const reg = visibleRegion().map(v => v.toFixed(4)).join('|');
  if (reg === lastRegion) return;
  lastRegion = reg;
  send('svr|' + reg);
}
function pushRegionSoon() { clearTimeout(regionTimer); regionTimer = setTimeout(pushRegion, 90); }

function viewChanged() { requestRender(); if (screenOn) pushRegionSoon(); }

function pushQuality() {
  const dpr = Math.min(window.devicePixelRatio || 2, 3);
  const w = Math.round(Math.max(viewW, viewH, 320) * dpr * 1.1);
  send(`svq|${w}|${$('#svq').value}|${$('#svf').value}`);
}
$('#svq').addEventListener('change', pushQuality);
$('#svf').addEventListener('change', pushQuality);

function resumeScreen() {
  if (!screenOn) return;
  lastRegion = '';
  pushQuality();
  pushRegion();
  send('sv|1');
}

function paintToggle() {
  svToggle.querySelector('i').textContent = screenOn ? '⏹' : '▶';
  svToggle.querySelector('span').textContent = screenOn ? 'Stop' : 'Start';
  svToggle.classList.toggle('lit', !screenOn);
  const off = $('#screenoff');
  off.querySelector('b').textContent = screenOn ? 'Connecting to your screen…'
                                                : 'Screen sharing is off';
  off.querySelector('span').textContent = screenOn ? ''
    : 'Nothing is sent from your PC until you start it.';
  $('#svstart').hidden = screenOn;
  off.classList.toggle('dim', !screenOn && !!fullImg);
  if (!screenOn) off.classList.remove('hide');
  else if (fullImg) off.classList.add('hide');
}

function startScreen() {
  screenOn = true;
  paintToggle();
  resizeView();
  resumeScreen();
}

function stopScreen() {
  screenOn = false;
  paintToggle();
  send('sv|0');
  if (svDrag) setSvDrag(false);
  hideLoupe();
}

svToggle.addEventListener('click', () => screenOn ? stopScreen() : startScreen());
$('#svstart').addEventListener('click', startScreen);

let statFrames = 0, statBytes = 0;
setInterval(() => {
  if (!screenOn) { statFrames = statBytes = 0; return; }
  $('#svstats').textContent = statFrames
    ? `${statFrames} fps · ${Math.round(statBytes / statFrames / 1024)} KB per frame`
    : 'Waiting for frames…';
  statFrames = statBytes = 0;
}, 1000);

function onFrame(buf) {
  const v = new DataView(buf);
  let w, h, type, off, reg = [0, 0, 1, 1], cur = null;
  if (buf.byteLength > 18 && v.getUint8(0) === 2) {
    w = v.getUint16(1); h = v.getUint16(3); type = v.getUint8(5);
    reg = [v.getUint16(6), v.getUint16(8), v.getUint16(10), v.getUint16(12)]
      .map(n => n / 65535);
    cur = { x: v.getUint16(14) / 65535, y: v.getUint16(16) / 65535 };
    off = 18;
  } else {                       // older server
    w = v.getUint16(0); h = v.getUint16(2); type = v.getUint8(4); off = 5;
  }
  statFrames++; statBytes += buf.byteLength;

  // Still decoding the last one: drop this frame but hand the credit back,
  // so the PC never waits on us and the picture stays current.
  if (frameBusy) { send('fa'); return; }
  frameBusy = true;

  const blob = new Blob([new Uint8Array(buf, off)],
                        { type: type === 1 ? 'image/jpeg' : 'image/bmp' });
  createImageBitmap(blob).then(img => {
    const whole = reg[0] === 0 && reg[1] === 0 && reg[2] === 1 && reg[3] === 1;
    if (whole) {
      if (fullImg && fullImg.close) fullImg.close();
      fullImg = img;
      const a = w / h;
      if (Math.abs(a - deskAspect) > 0.01) { deskAspect = a; clampPan(); }
    } else {
      if (detail && detail.img.close) detail.img.close();
      detail = { img, x0: reg[0], y0: reg[1], x1: reg[2], y1: reg[3] };
    }
    if (cur) serverCursor(cur.x, cur.y);
    if (screenOn) $('#screenoff').classList.add('hide');
    requestRender();
  }).catch(() => {}).finally(() => {
    frameBusy = false;
    send('fa');
  });
}

function serverCursor(x, y) {
  if (performance.now() < localCursorUntil) return;
  cursor.x = x; cursor.y = y; cursor.known = true;
  requestRender();
}

// ── Sending pointer input ──

let absPending = null, absRaf = 0;

function sendAbs(n) {
  absPending = n;
  if (absRaf) return;
  absRaf = requestAnimationFrame(() => {
    absRaf = 0;
    if (absPending) send(`a|${absPending.x.toFixed(5)}|${absPending.y.toFixed(5)}`);
    absPending = null;
  });
}

function sendAbsNow(n) {
  absPending = null;
  send(`a|${n.x.toFixed(5)}|${n.y.toFixed(5)}`);
}

function moveLocalCursor(n) {
  cursor.x = n.x; cursor.y = n.y; cursor.known = true;
  localCursorUntil = performance.now() + 350;
  requestRender();
}

function rippleAt(x, y) {
  const el = document.createElement('div');
  el.className = 'ripple';
  el.style.left = x + 'px';
  el.style.top = y + 'px';
  wrap.appendChild(el);
  setTimeout(() => el.remove(), 430);
}

// Pointer mode: keep the pointer inside the view while zoomed.
function followCursor() {
  if (zoom <= 1.01) return;
  const p = viewAt(cursor.x, cursor.y);
  const m = Math.min(viewW, viewH) * 0.16;
  let dx = 0, dy = 0;
  if (p.x < m) dx = m - p.x; else if (p.x > viewW - m) dx = viewW - m - p.x;
  if (p.y < m) dy = m - p.y; else if (p.y > viewH - m) dy = viewH - m - p.y;
  if (dx || dy) { panX += dx; panY += dy; clampPan(); viewChanged(); }
}

// ── Touch handling ──

let st = null;                   // current gesture
let lastTap = { t: 0, x: -999, y: -999, n: null };
let longPress = null;

function beginTwo(touches) {
  const c = localPoint(mid(touches).x, mid(touches).y);
  st.c0 = c; st.cl = c;
  st.s0 = spread(touches);
  st.z0 = zoom;
  st.q = { x: (c.x - imgRect().x) / imgRect().w, y: (c.y - imgRect().y) / imgRect().h };
  clearTimeout(longPress);
  hideLoupe();
  // A press held in Drag mode shouldn't linger under a pinch.
  if (st.pressed) { send('mu|left'); st.pressed = false; }
}

wrap.addEventListener('touchstart', (e) => {
  if (e.target.closest('#svstart')) return;  // let the Start button be a button
  e.preventDefault();
  if (!screenOn || !fullImg) return;     // never click on a stale picture
  stopMomentum();
  const now = performance.now();
  const p = mid(e.touches);

  if (!st) {
    const lp = localPoint(p.x, p.y);
    st = { startT: now, maxN: e.touches.length, lx: p.x, ly: p.y, lt: now,
           moved: 0, two: null, vx: 0, vy: 0, lastMoveT: now, start: lp };
    if (e.touches.length === 1) {
      if (svMode === 'touch') {
        const dbl = now - lastTap.t < 400 &&
                    Math.hypot(lp.x - lastTap.x, lp.y - lastTap.y) < 30;
        // A second quick tap reuses the first point exactly, so Windows
        // sees a proper double-click rather than two clicks a pixel apart.
        st.target = dbl ? lastTap.n : normAt(lp.x, lp.y);
        st.dbl = dbl;
        sendAbsNow(st.target);
        moveLocalCursor(st.target);
        if (svDrag) { send('md|left'); st.pressed = true; haptic(); }
        else {
          longPress = setTimeout(() => {
            if (!st || st.moved > 10 || st.maxN > 1) return;
            st.fired = true;
            sendAbsNow(st.target);
            send('mc|right|1');
            haptic(true);
            rippleAt(lp.x, lp.y);
            toast('Right click');
          }, 520);
        }
      } else if (svMode === 'pointer') {
        if (now - lastTap.t < 320 && !svDrag) {
          // Double-tap and hold: drag with the left button down.
          send('md|left');
          st.pressed = true;
          haptic();
        }
      }
    }
  } else {
    st.maxN = Math.max(st.maxN, e.touches.length);
  }

  st.lx = p.x; st.ly = p.y; st.lt = now;
  if (e.touches.length >= 2) beginTwo(e.touches);
}, { passive: false });

wrap.addEventListener('touchmove', (e) => {
  e.preventDefault();
  if (!st) return;
  const now = performance.now();
  const p = mid(e.touches);
  const dx = p.x - st.lx, dy = p.y - st.ly;
  const dt = Math.max(now - st.lt, 1);
  st.lx = p.x; st.ly = p.y; st.lt = now;
  st.moved += Math.abs(dx) + Math.abs(dy);

  if (e.touches.length >= 2 && st.c0) {
    const c = localPoint(p.x, p.y);
    const s = spread(e.touches);
    if (!st.two) {
      const pinchBy = Math.abs(s - st.s0);
      const panBy = Math.hypot(c.x - st.c0.x, c.y - st.c0.y);
      if (svMode === 'pointer') {
        if (pinchBy > 30 && pinchBy > panBy * 1.3) st.two = 'zoom';
        else if (panBy > 8) st.two = 'scroll';
      } else if (svMode === 'view' || zoom > 1.01 || pinchBy > 24) {
        st.two = 'zoom';
      } else if (panBy > 8) {
        st.two = 'scroll';
      }
      if (st.two === 'zoom') { st.s0 = s; st.z0 = zoom; }
    }
    if (st.two === 'zoom') {
      // Pinch and pan together: the desktop point that started under the
      // fingers stays under them.
      const next = clamp(st.z0 * s / (st.s0 || 1), 1, MAX_ZOOM);
      zoom = next;
      const r = imgRect();
      panX = c.x - st.q.x * r.w;
      panY = c.y - st.q.y * r.h;
      clampPan();
      viewChanged();
    } else if (st.two === 'scroll') {
      queueScroll(c.y - st.cl.y, c.x - st.cl.x);
      st.vx = st.vx * 0.6 + ((c.x - st.cl.x) / dt) * 0.4;
      st.vy = st.vy * 0.6 + ((c.y - st.cl.y) / dt) * 0.4;
      st.lastMoveT = now;
    }
    st.cl = c;
    return;
  }

  if (e.touches.length !== 1 || st.maxN !== 1) return;
  const lp = localPoint(e.touches[0].clientX, e.touches[0].clientY);

  if (svMode === 'touch') {
    if (st.moved > 10) clearTimeout(longPress);
    if (st.moved > 10 || st.pressed) {
      st.aiming = true;
      st.target = normAt(lp.x, lp.y);
      sendAbs(st.target);
      moveLocalCursor(st.target);
      if (!st.pressed) aim = lp;        // magnifier while aiming
      requestRender();
    }
  } else if (svMode === 'pointer') {
    // Move relative to what you see: at 3× zoom the pointer moves a third as
    // far across the desktop, which is exactly what makes it precise.
    const r = imgRect();
    const v = Math.hypot(dx, dy) / dt;
    const gain = baseSpeed * 0.75 * (0.7 + Math.min(v * 0.9, 2));
    const n = { x: clamp01(cursor.x + dx * gain / r.w),
                y: clamp01(cursor.y + dy * gain / r.h) };
    moveLocalCursor(n);
    sendAbs(n);
    followCursor();
  } else {
    panX += dx; panY += dy;
    clampPan();
    viewChanged();
  }
}, { passive: false });

function endScreenGesture(e) {
  if (!st) return;
  if (e.touches.length > 0) {
    const p = mid(e.touches);
    st.lx = p.x; st.ly = p.y; st.lt = performance.now();
    if (e.touches.length >= 2) beginTwo(e.touches);
    else st.c0 = null;
    return;
  }

  clearTimeout(longPress);
  const now = performance.now();
  const g = st;
  st = null;
  hideLoupe();
  requestRender();

  const tap = g.moved < 10 && now - g.startT < 350;

  if (g.pressed) { send('mu|left'); return; }

  if (g.two === 'scroll' && now - g.lastMoveT < 60) { startMomentum(g.vy, g.vx); return; }
  if (g.two === 'zoom') {
    badge(zoom <= 1.01 ? 'Fit' : (Math.round(zoom * 10) / 10) + '×');
    return;
  }

  if (svMode === 'touch' && !g.fired) {
    if (g.maxN === 1 && (tap || g.aiming)) {
      const button = rightNext ? 'right' : 'left';
      sendAbsNow(g.target);
      send(`mc|${button}|1`);
      haptic(button === 'right');
      const pt = viewAt(g.target.x, g.target.y);
      rippleAt(pt.x, pt.y);
      if (rightNext) setRightNext(false);
      if (button === 'left' && tap && !g.dbl) {
        lastTap = { t: now, x: g.start.x, y: g.start.y, n: g.target };
      } else {
        lastTap.t = 0;
      }
    } else if (g.maxN === 2 && tap) {
      if (g.target) sendAbsNow(g.target);
      send('mc|right|1');
      haptic(true);
    }
  } else if (svMode === 'pointer' && tap) {
    const button = g.maxN >= 3 ? 'middle'
                 : (g.maxN === 2 || rightNext) ? 'right' : 'left';
    send(`mc|${button}|1`);
    haptic(button !== 'left');
    const pt = viewAt(cursor.x, cursor.y);
    rippleAt(pt.x, pt.y);
    if (rightNext) setRightNext(false);
    lastTap = { t: button === 'left' ? now : 0, x: 0, y: 0, n: null };
  }
}

wrap.addEventListener('touchend', endScreenGesture, { passive: false });
wrap.addEventListener('touchcancel', endScreenGesture, { passive: false });

// ── Toolbar ──

let badgeTimer = null;
function badge(text) {
  svBadge.textContent = text;
  svBadge.classList.add('show');
  clearTimeout(badgeTimer);
  badgeTimer = setTimeout(() => svBadge.classList.remove('show'), 1100);
}

function paintMode() {
  const m = MODES[svMode];
  $('#svmode i').textContent = m.icon;
  $('#svmode span').textContent = m.label;
  $('#svhelp').innerHTML = m.help;
  $('#svright').disabled = svMode === 'view';
  $('#svdrag').disabled = svMode === 'view';
  requestRender();
}

$('#svmode').addEventListener('click', () => {
  if (svDrag) setSvDrag(false);        // release before the mode changes
  svMode = MODE_ORDER[(MODE_ORDER.indexOf(svMode) + 1) % MODE_ORDER.length];
  localStorage.setItem('svmode', svMode);
  setRightNext(false);
  paintMode();
  badge(MODES[svMode].label + ' mode');
});

function setRightNext(on) {
  rightNext = on;
  $('#svright').classList.toggle('lit', on);
}
$('#svright').addEventListener('click', () => {
  setRightNext(!rightNext);
  if (rightNext) badge('Next tap = right click');
});

// Touch mode: each press drags. Pointer mode: hold the button down.
function setSvDrag(on) {
  if (svMode === 'pointer' && on !== svDrag) send(on ? 'md|left' : 'mu|left');
  svDrag = on;
  $('#svdrag').classList.toggle('lit', on);
}
$('#svdrag').addEventListener('click', () => {
  setSvDrag(!svDrag);
  badge(svDrag ? (svMode === 'touch' ? 'Touch and slide to drag' : 'Button held — move to drag')
               : 'Drag off');
});

$('#svkb').addEventListener('click', () => {
  if (document.activeElement === cap) blurCapture(); else focusCapture();
});

function zoomFocus() {
  if (svMode === 'pointer' && cursor.known) {
    const p = viewAt(cursor.x, cursor.y);
    return [clamp(p.x, 0, viewW), clamp(p.y, 0, viewH)];
  }
  return [viewW / 2, viewH / 2];
}
$('#svin').addEventListener('click', () => setZoom(zoom * 1.6, ...zoomFocus()));
$('#svout').addEventListener('click', () => setZoom(zoom < 1.7 ? 1 : zoom / 1.6, ...zoomFocus()));

function setToolbarTucked(on) {
  document.body.classList.toggle('svbarmin', on);
  $('#svmin i').textContent = on ? '⌃' : '⌄';
  $('#svmin span').textContent = on ? 'Tools' : 'Hide';
}
$('#svmin').addEventListener('click', () => {
  setToolbarTucked(!document.body.classList.contains('svbarmin'));
});

function setFullscreen(on) {
  if (!on) setToolbarTucked(false);
  document.body.classList.toggle('svfull', on);
  $('#svfull').classList.toggle('lit', on);
  $('#svfull span').textContent = on ? 'Exit' : 'Full';
}
$('#svfull').addEventListener('click', () => {
  setFullscreen(!document.body.classList.contains('svfull'));
});

paintMode();
paintToggle();

// ─── Game controller ─────────────────────────────────────────────────
//
// A full-screen landscape controller. Every control holds its key down for
// exactly as long as a finger is on it; the PC lets go of anything still
// held if the phone leaves the controller or disconnects.

const GAME_KEY = 'gamemap';
const GAME_DEFAULTS = {
  stick: 'wasd',
  a: 'space', b: 'ctrl', x: 'r', y: 'e',
  lb: 'q', rb: 'f', lt: 'rmb', rt: 'lmb', l3: 'shift',
  select: 'tab', start: 'esc',
  dup: '1', dright: '2', ddown: '3', dleft: '4',
};
const GAME_NAMES = {
  a: 'Button A', b: 'Button B', x: 'Button X', y: 'Button Y',
  lb: 'Left bumper (LB)', rb: 'Right bumper (RB)',
  lt: 'Left trigger (LT)', rt: 'Right trigger (RT)', l3: 'L3',
  select: 'Select', start: 'Start',
  dup: 'D-pad up', dright: 'D-pad right', ddown: 'D-pad down', dleft: 'D-pad left',
  stick: 'Left stick', r3: 'R3',
};
const STICK_KEYS = {
  wasd: { up: 'w', left: 'a', down: 's', right: 'd' },
  arrows: { up: 'up', left: 'left', down: 'down', right: 'right' },
};
const KEY_LABELS = {
  lmb: 'L-Click', rmb: 'R-Click', mmb: 'M-Click', mb4: 'Mouse 4', mb5: 'Mouse 5',
  wheelup: 'Wheel ↑', wheeldown: 'Wheel ↓',
  space: 'Space', shift: 'Shift', ctrl: 'Ctrl', alt: 'Alt', tab: 'Tab',
  esc: 'Esc', enter: 'Enter', backspace: '⌫', capslock: 'Caps',
  up: '↑', down: '↓', left: '←', right: '→', '': '—',
};
const KEY_GROUPS = [
  ['Mouse', ['lmb', 'rmb', 'mmb', 'wheelup', 'wheeldown', 'mb4', 'mb5']],
  ['Common', ['space', 'shift', 'ctrl', 'alt', 'tab', 'esc', 'enter', 'backspace', 'capslock']],
  ['Letters', 'abcdefghijklmnopqrstuvwxyz'.split('')],
  ['Numbers', '1234567890'.split('')],
  ['Arrows', ['up', 'down', 'left', 'right']],
  ['Function', Array.from({ length: 12 }, (_, i) => 'f' + (i + 1))],
  ['Other', ['']],
];

function keyLabel(k) {
  if (k in KEY_LABELS) return KEY_LABELS[k];
  return /^f\d+$/.test(k) ? k.toUpperCase() : k.toUpperCase();
}

let gameMap = loadGameMap();
function loadGameMap() {
  try {
    return Object.assign({}, GAME_DEFAULTS, JSON.parse(localStorage.getItem(GAME_KEY)) || {});
  } catch (e) { return Object.assign({}, GAME_DEFAULTS); }
}
function saveGameMap() { localStorage.setItem(GAME_KEY, JSON.stringify(gameMap)); }

let gameSens = (+localStorage.getItem('gamesens') || 16) / 10;
let gameInvert = localStorage.getItem('gameinvert') === '1';
let gameEditing = false;
let gameMode = localStorage.getItem('gamemode') === 'xbox' ? 'xbox' : 'keys';
function gameXbox() { return gameMode === 'xbox'; }

const gameEl = $('#game');
const gameDown = new Set();          // keys this phone has pressed

function gamePress(key, down) {
  if (!key) return;
  if (down) {
    if (gameDown.has(key)) return;
    gameDown.add(key);
  } else {
    if (!gameDown.has(key)) return;
    gameDown.delete(key);
  }
  send('gk|' + key + '|' + (down ? 1 : 0));
}

function gameReleaseAll() {
  gameDown.clear();
  if (gameXbox()) xbReset(); else send('gku');
  $$('#game .gb.down').forEach(b => b.classList.remove('down'));
  resetStick();
  resetRStick();
  for (const id in btnPointers) delete btnPointers[id];
  lookId = null;
}

// Labels: the pad name plus the key it is set to.
function paintGame() {
  $$('#game .gb[data-g]').forEach(b => {
    const g = b.dataset.g;
    if (!b.dataset.name) b.dataset.name = b.textContent.trim();
    b.innerHTML = '';
    b.append(b.dataset.name);
    const small = document.createElement('small');
    small.textContent = keyLabel(gameMap[g] || '');
    b.append(small);
  });
  $('#gamesens').value = Math.round(gameSens * 10);
  $('#gameinvert').textContent = 'Invert look: ' + (gameInvert ? 'on' : 'off');
  $('#gameinvert').classList.toggle('primary', gameInvert);
  gameEl.classList.toggle('xbox', gameXbox());
  document.body.classList.toggle('gxbox', gameXbox());
  $$('[data-gmode]').forEach(b => b.classList.toggle('on', b.dataset.gmode === gameMode));
  $('#gamemodenote').innerHTML = gameXbox()
    ? 'Your PC sees a real <b>Xbox controller</b>, with analog sticks. ' +
      'Use it for games with controller support. Needs the free ViGEmBus ' +
      'driver on the PC.'
    : 'Sends <b>keys and mouse</b>, for any PC game. Every button can be ' +
      'set to the key you want.';
  $('#gamestickmode').textContent = 'Stick: ' + (gameMap.stick === 'arrows' ? 'Arrow keys' : 'WASD');
}

function setGameOpen(on) {
  const wasOpen = document.body.classList.contains('gamefull');
  if (on && !wasOpen && gameXbox()) { send('xp|on'); toast('Connecting Xbox controller…'); }
  if (!on) {
    gameReleaseAll();
    if (wasOpen && gameXbox()) send('xp|off');
    setGameEditing(false);
    closePicker();
  }
  document.body.classList.toggle('gamefull', on);
  if (on) { blurCapture(); paintGame(); }
}

function setGameEditing(on) {
  gameEditing = on;
  gameEl.classList.toggle('editing', on);
  if (on) gameReleaseAll();
}

// ── Buttons ──

const btnPointers = {};              // pointerId -> button element

gameEl.addEventListener('pointerdown', (e) => {
  const b = e.target.closest('.gb[data-g]');
  if (!b) return;
  e.preventDefault();
  if (gameEditing) { openPicker(b.dataset.g); return; }
  btnPointers[e.pointerId] = b;
  b.classList.add('down');
  if (gameXbox()) xbButton(b.dataset.g, true);
  else gamePress(gameMap[b.dataset.g], true);
  haptic();
});

function gameButtonUp(e) {
  const b = btnPointers[e.pointerId];
  if (!b) return;
  delete btnPointers[e.pointerId];
  // Another finger may still be on the same button.
  if (Object.values(btnPointers).includes(b)) return;
  b.classList.remove('down');
  if (gameXbox()) xbButton(b.dataset.g, false);
  else gamePress(gameMap[b.dataset.g], false);
}
['pointerup', 'pointercancel'].forEach(t => window.addEventListener(t, gameButtonUp));

$('#gexit').addEventListener('pointerdown', (e) => { e.preventDefault(); setGameOpen(false); });
$('#gedittoggle').addEventListener('pointerdown', (e) => {
  e.preventDefault();
  if (gameXbox()) return;
  setGameEditing(!gameEditing);
  haptic();
});

// ── Stick ──

const stickZone = $('#gstickzone');
const stickEl = $('#gstick');
const knobEl = $('#gknob');
const STICK_R = 56;
let stickId = null;
let stickOrigin = null;
let stickHeld = new Set();
let stickHome = null;

stickZone.addEventListener('pointerdown', (e) => {
  e.preventDefault();
  if (gameEditing && !gameXbox()) { openPicker('stick'); return; }
  if (stickId !== null) return;
  stickId = e.pointerId;
  if (!stickHome) stickHome = { left: stickEl.style.left, top: stickEl.style.top };
  const zr = stickZone.getBoundingClientRect();
  stickEl.style.left = (e.clientX - zr.left) + 'px';
  stickEl.style.top = (e.clientY - zr.top) + 'px';
  stickOrigin = { x: e.clientX, y: e.clientY };
  stickEl.classList.add('on');
  haptic();
});

window.addEventListener('pointermove', (e) => {
  if (e.pointerId === stickId) moveStick(e.clientX - stickOrigin.x, e.clientY - stickOrigin.y);
  else if (e.pointerId === lookId) moveLook(e);
  else if (e.pointerId === rstickId) moveRStick(e.clientX - rstickOrigin.x, e.clientY - rstickOrigin.y);
});

function moveStick(dx, dy) {
  const dist = Math.hypot(dx, dy);
  const k = dist > STICK_R ? STICK_R / dist : 1;
  knobEl.style.transform = `translate(${dx * k}px, ${dy * k}px)`;
  if (gameXbox()) { xbStick('l', dx * k, dy * k); return; }
  const want = new Set();
  if (dist > 14) {
    // 8 directions: a component past sin(22.5°) counts as pressed.
    const nx = dx / dist, ny = dy / dist;
    const keys = STICK_KEYS[gameMap.stick] || STICK_KEYS.wasd;
    if (nx > 0.38) want.add(keys.right);
    if (nx < -0.38) want.add(keys.left);
    if (ny > 0.38) want.add(keys.down);
    if (ny < -0.38) want.add(keys.up);
  }
  for (const key of stickHeld) if (!want.has(key)) gamePress(key, false);
  for (const key of want) if (!stickHeld.has(key)) { gamePress(key, true); haptic(); }
  stickHeld = want;
}

function resetStick() {
  for (const key of stickHeld) gamePress(key, false);
  stickHeld = new Set();
  stickId = null;
  if (gameXbox()) xbStick('l', 0, 0);
  knobEl.style.transform = '';
  stickEl.classList.remove('on');
  if (stickHome) { stickEl.style.left = stickHome.left; stickEl.style.top = stickHome.top; }
}

['pointerup', 'pointercancel'].forEach(t => window.addEventListener(t, (e) => {
  if (e.pointerId === stickId) resetStick();
  if (e.pointerId === lookId) lookId = null;
  if (e.pointerId === rstickId) resetRStick();
}));

// ── Xbox mode ──
//
// The PC plugs in a virtual Xbox 360 controller; the phone sends its whole
// state (buttons, triggers, both sticks) whenever anything changes.

const XB_BITS = {
  dup: 0x0001, ddown: 0x0002, dleft: 0x0004, dright: 0x0008,
  start: 0x0010, select: 0x0020, l3: 0x0040, r3: 0x0080,
  lb: 0x0100, rb: 0x0200, guide: 0x0400,
  a: 0x1000, b: 0x2000, x: 0x4000, y: 0x8000,
};
const xb = { buttons: 0, lt: 0, rt: 0, lx: 0, ly: 0, rx: 0, ry: 0 };
let xbQueued = false;

function xbSend() {
  if (xbQueued) return;
  xbQueued = true;
  requestAnimationFrame(() => {
    xbQueued = false;
    send(['xs', xb.buttons, xb.lt, xb.rt, xb.lx, xb.ly, xb.rx, xb.ry].join('|'));
  });
}

function xbButton(g, down) {
  if (g === 'lt' || g === 'rt') xb[g] = down ? 255 : 0;
  else if (XB_BITS[g]) xb.buttons = down ? (xb.buttons | XB_BITS[g]) : (xb.buttons & ~XB_BITS[g]);
  else return;
  xbSend();
}

// Finger offset (px, up to STICK_R) -> stick axis; screen Y points down,
// an Xbox stick's Y points up.
function xbStick(side, dx, dy) {
  const ax = Math.round(Math.max(-1, Math.min(1, dx / STICK_R)) * 32767);
  const ay = Math.round(Math.max(-1, Math.min(1, -dy / STICK_R)) * 32767);
  xb[side + 'x'] = ax;
  xb[side + 'y'] = ay;
  xbSend();
}

function xbReset() {
  Object.assign(xb, { buttons: 0, lt: 0, rt: 0, lx: 0, ly: 0, rx: 0, ry: 0 });
  send('xs|0|0|0|0|0|0|0');
}

function onXboxReply(rest) {
  if (rest === 'ok') { toast('Xbox controller connected'); xbSend(); return; }
  if (!document.body.classList.contains('gamefull')) return;
  setGameOpen(false);
  $('#gamemodenote').innerHTML = rest === 'err|driver'
    ? '<b>The PC needs the free ViGEmBus driver</b> for Xbox mode. On the ' +
      'PC, run the PC Remote setup again and leave the driver ticked, or ' +
      'install it from <b>github.com/nefarius/ViGEmBus/releases</b>, then try again.'
    : '<b>The PC could not add an Xbox controller.</b> Try again, or ' +
      'restart PC Remote on the PC.';
  toast('Xbox controller not available');
}

const rstickEl = $('#grstick');
const rknobEl = rstickEl.querySelector('.gknob');
let rstickId = null;
let rstickOrigin = null;

function startRStick(e) {
  if (rstickId !== null) return;
  rstickId = e.pointerId;
  const zr = lookEl.getBoundingClientRect();
  rstickEl.style.left = (e.clientX - zr.left) + 'px';
  rstickEl.style.top = (e.clientY - zr.top) + 'px';
  rstickOrigin = { x: e.clientX, y: e.clientY };
  rstickEl.classList.add('on');
  haptic();
}

function moveRStick(dx, dy) {
  const dist = Math.hypot(dx, dy);
  const k = dist > STICK_R ? STICK_R / dist : 1;
  rknobEl.style.transform = `translate(${dx * k}px, ${dy * k}px)`;
  xbStick('r', dx * k, dy * k);
}

function resetRStick() {
  if (rstickId !== null && gameXbox()) xbStick('r', 0, 0);
  rstickId = null;
  rknobEl.style.transform = '';
  rstickEl.classList.remove('on');
  rstickEl.style.left = '';
  rstickEl.style.top = '';
}

// ── Look ──

const lookEl = $('#glook');
let lookId = null;
let lookLast = null;
let lookAcc = { x: 0, y: 0 };
let lookQueued = false;

lookEl.addEventListener('pointerdown', (e) => {
  e.preventDefault();
  if (gameXbox()) { startRStick(e); return; }
  if (gameEditing || lookId !== null) return;
  lookId = e.pointerId;
  lookLast = { x: e.clientX, y: e.clientY };
});

function moveLook(e) {
  lookAcc.x += (e.clientX - lookLast.x) * gameSens;
  lookAcc.y += (e.clientY - lookLast.y) * gameSens * (gameInvert ? -1 : 1);
  lookLast = { x: e.clientX, y: e.clientY };
  if (!lookQueued) { lookQueued = true; requestAnimationFrame(flushLook); }
}

function flushLook() {
  lookQueued = false;
  const dx = Math.trunc(lookAcc.x), dy = Math.trunc(lookAcc.y);
  if (!dx && !dy) return;
  lookAcc.x -= dx; lookAcc.y -= dy;
  send('gl|' + dx + '|' + dy);
}

// ── Picking keys ──

let pickerFor = null;

function openPicker(g) {
  pickerFor = g;
  $('#gptitle').textContent = GAME_NAMES[g] || g;
  const box = $('#gpkeys');
  box.innerHTML = '';
  const groups = g === 'stick'
    ? [['Moves with', [['wasd', 'W A S D'], ['arrows', 'Arrow keys']]]]
    : KEY_GROUPS.map(([title, keys]) => [title, keys.map(k => [k, keyLabel(k)])]);
  for (const [title, keys] of groups) {
    const h = document.createElement('h4');
    h.textContent = title;
    const chips = document.createElement('div');
    chips.className = 'chips';
    for (const [k, label] of keys) {
      const c = document.createElement('button');
      c.className = 'chip' + ((gameMap[g] || '') === k ? ' on' : '');
      c.textContent = k === '' ? 'Nothing' : label;
      c.addEventListener('click', () => {
        gameMap[g] = k;
        saveGameMap();
        paintGame();
        closePicker();
      });
      chips.append(c);
    }
    box.append(h, chips);
  }
  $('#gpicker').hidden = false;
}
function closePicker() { $('#gpicker').hidden = true; pickerFor = null; }
$('#gpclose').addEventListener('click', closePicker);
$('#gpicker').addEventListener('click', (e) => { if (e.target.id === 'gpicker') closePicker(); });

// ── Game tab ──

$('#gamestart').addEventListener('click', () => setGameOpen(true));
$$('[data-gmode]').forEach(b => b.addEventListener('click', () => {
  gameMode = b.dataset.gmode;
  localStorage.setItem('gamemode', gameMode);
  paintGame();
}));
$('#gameedit').addEventListener('click', () => { setGameOpen(true); setGameEditing(true); });
$('#gamereset').addEventListener('click', () => {
  if (!confirm('Put every button back to its default key?')) return;
  gameMap = Object.assign({}, GAME_DEFAULTS);
  saveGameMap();
  paintGame();
  toast('Buttons reset');
});
$('#gamesens').addEventListener('input', (e) => {
  gameSens = e.target.value / 10;
  localStorage.setItem('gamesens', e.target.value);
});
$('#gameinvert').addEventListener('click', () => {
  gameInvert = !gameInvert;
  localStorage.setItem('gameinvert', gameInvert ? '1' : '0');
  paintGame();
});
$('#gamestickmode').addEventListener('click', () => {
  gameMap.stick = gameMap.stick === 'arrows' ? 'wasd' : 'arrows';
  saveGameMap();
  paintGame();
});
paintGame();

// ─── Lifecycle ───────────────────────────────────────────────────────

document.addEventListener('visibilitychange', async () => {
  if (document.hidden) {
    if (screenOn) send('sv|0');
    if (document.body.classList.contains('gamefull')) gameReleaseAll();
    if (dragLock) setDragLock(false);
    if (svDrag) setSvDrag(false);
    stopMomentum();
    return;
  }
  if (phoneAwake) requestWakeLock();
  if (isLocked()) return;
  // Coming back from the background: the PC may have hung up while we slept.
  if (!(await checkSession())) {
    showLock('The PC ended this session.');
    return;
  }
  connect();
  resumeScreen();
});

// ─── Page zoom ───────────────────────────────────────────────────────
//
// iOS ignores user-scalable=no, so the page can still end up zoomed (focus
// on a small text field, or a stray pinch). The old code then blocked every
// pinch, including the one you'd use to zoom back out, so it got stuck.
// Now: pinches are blocked only while the page is at normal size, a zoomed
// page can always be pinched back, and a Reset zoom button appears.

const vv = window.visualViewport;
const viewportMeta = $('#viewport');
const VIEWPORT = viewportMeta.content;
const pageZoomed = () => !!vv && vv.scale > 1.02;

function fixViewport() {
  // Re-applying the viewport tag makes Safari snap back to 1×.
  viewportMeta.content = VIEWPORT.replace('maximum-scale=1', 'maximum-scale=1.0001');
  requestAnimationFrame(() => { viewportMeta.content = VIEWPORT; });
  window.scrollTo(0, 0);
}

$('#unzoom').addEventListener('click', fixViewport);

['gesturestart', 'gesturechange'].forEach(ev =>
  document.addEventListener(ev, (e) => { if (!pageZoomed()) e.preventDefault(); }));

document.addEventListener('touchmove', (e) => {
  if (e.target.closest('#pad, #screenwrap')) return;   // they handle their own
  if (e.touches.length > 1) {
    if (!pageZoomed()) e.preventDefault();             // let a zoomed page unzoom
    return;
  }
  if (e.target.closest('.panel, #lock')) return;       // normal panel scrolling
  e.preventDefault();
}, { passive: false });

// Track the on-screen keyboard and zoom state together.
let kbHeight = 0;
function onViewport() {
  if (!vv) return;
  const zoomed = pageZoomed();
  $('#unzoom').hidden = !zoomed;
  // Measure against the layout height, which the keyboard never changes.
  // innerHeight can shrink along with it, and vv.offsetTop is only how far iOS
  // has panned the page: for a box low on the screen that pan is as big as the
  // keyboard, so subtracting it made the keyboard look closed.
  const full = document.documentElement.clientHeight;
  const kb = zoomed ? 0 : Math.max(0, Math.round(full - vv.height));
  document.documentElement.style.setProperty('--kb', kb + 'px');
  document.body.classList.toggle('kbopen', kb > 80);
  // iOS likes to pan the whole page up when the keyboard opens; undo that.
  if (!zoomed && (window.scrollY || vv.offsetTop)) window.scrollTo(0, 0);
  if (kb !== kbHeight) {
    const wasOpen = kbHeight > 80;
    kbHeight = kb;
    if (kb > 80) revealField();
    else if (wasOpen) healSoon();
  }
}

// Undoing the pan leaves the field being typed in wherever it was, so scroll
// its panel instead: the whole card if it fits (buttons included), else just
// the field.
function revealField() {
  const el = document.activeElement;
  const panel = el && el.matches('input, textarea') && el.closest('.panel');
  if (!panel) return;
  const view = panel.getBoundingClientRect();
  const gap = 12;
  let box = (el.closest('details') || el).getBoundingClientRect();
  if (box.height > view.height - gap * 2) box = el.getBoundingClientRect();
  if (box.bottom > view.bottom - gap) panel.scrollTop += box.bottom - view.bottom + gap;
  else if (box.top < view.top + gap) panel.scrollTop += box.top - view.top - gap;
}

// Once the keyboard has been up, iOS can leave a Home Screen app thinking the
// screen is shorter than it is, by the height of the status bar. The tab bar
// then floats above a black strip until the app is force-quit. Nothing in the
// page's own layout is wrong, so the cure is to make iOS measure it again.
function missingHeight() {
  if (!navigator.standalone || pageZoomed()) return 0;   // Safari has real toolbars
  // iOS reports screen.width/height for portrait whichever way it is held.
  const w = window.innerWidth;
  const full = w === screen.width ? screen.height : w === screen.height ? screen.width : 0;
  return Math.max(0, full - document.documentElement.clientHeight);
}

const typing = () => {
  const el = document.activeElement;
  return !!el && el.matches('textarea, input:not([type=range]):not([type=checkbox])');
};

function healViewport(attempt) {
  if (typing() || kbHeight > 80 || missingHeight() <= 4) return;
  if (attempt === 0) {
    // Dropping the full-height page and putting it back forces a fresh
    // measurement. It happens between paints, but hiding loses scroll spots.
    const spots = [...document.body.querySelectorAll('*')]
      .filter(el => el.scrollTop).map(el => [el, el.scrollTop]);
    document.body.style.display = 'none';
    void document.body.offsetHeight;
    document.body.style.display = '';
    spots.forEach(([el, top]) => { el.scrollTop = top; });
  } else {
    // Still short: have iOS redo the safe areas as well.
    viewportMeta.content = VIEWPORT.replace('viewport-fit=cover', 'viewport-fit=auto');
    // A timer, not a frame callback: those pause if the app is hidden right now.
    setTimeout(() => { viewportMeta.content = VIEWPORT; }, 50);
  }
  onViewport();
}

// Wait for the keyboard to finish sliding away, then try each cure once.
let healTimers = [];
function healSoon() {
  healTimers.forEach(clearTimeout);
  healTimers = [150, 600].map((ms, i) => setTimeout(healViewport, ms, i));
}
document.addEventListener('focusout', healSoon);
window.addEventListener('pageshow', healSoon);
window.addEventListener('orientationchange', () => setTimeout(healSoon, 400));
document.addEventListener('visibilitychange', () => { if (!document.hidden) healSoon(); });

if (vv) {
  vv.addEventListener('resize', onViewport);
  vv.addEventListener('scroll', onViewport);
  window.addEventListener('resize', onViewport);
}
window.addEventListener('orientationchange', () => setTimeout(fixViewport, 300));

// ─── Keep the phone awake ────────────────────────────────────────────

let phoneAwake = localStorage.getItem('phoneawake') === '1';
let wakeLock = null;

async function requestWakeLock() {
  if (!('wakeLock' in navigator)) return false;
  try {
    if (wakeLock) return true;
    wakeLock = await navigator.wakeLock.request('screen');
    wakeLock.addEventListener('release', () => { wakeLock = null; });
    return true;
  } catch (e) { return false; }
}

function paintPhoneAwake() {
  const btn = $('#phoneawake');
  btn.textContent = '📱 Keep this phone awake: ' + (phoneAwake ? 'ON' : 'off');
  btn.classList.toggle('primary', phoneAwake);
}

$('#phoneawake').addEventListener('click', async () => {
  phoneAwake = !phoneAwake;
  localStorage.setItem('phoneawake', phoneAwake ? '1' : '0');
  paintPhoneAwake();
  if (phoneAwake) {
    if (!(await requestWakeLock())) toast('This iPhone can’t keep the screen on from Safari');
  } else if (wakeLock) {
    try { await wakeLock.release(); } catch (e) {}
    wakeLock = null;
  }
});
paintPhoneAwake();
// iOS only grants a wake lock from inside a user gesture.
document.addEventListener('touchend', () => {
  if (phoneAwake && !wakeLock) requestWakeLock();
}, { passive: true });

boot();

})();
