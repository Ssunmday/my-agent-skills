// Shared classic-script entry for the cloud renderer. Sources: transitions/src/{core,bindings}.js
(()=>{
const clamp = (value, min = 0, max = 1) => Math.max(min, Math.min(max, value));
const smooth = value => { const p = clamp(value); return p * p * (3 - 2 * p); };

function resolveProps(schema, patch = {}, previous = {}) {
  for (const value of [patch, previous]) {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('Props must be an object');
    for (const key of Object.keys(value)) if (!Object.hasOwn(schema.properties, key)) throw new Error(`Unknown prop: ${key}`);
  }
  const values = { ...previous, ...patch }, result = {};
  for (const [key, rule] of Object.entries(schema.properties)) {
    const value = Object.hasOwn(values, key) ? values[key] : rule.default;
    if (rule.type === 'integer' ? !Number.isInteger(value) : typeof value !== rule.type) throw new Error(`Invalid type: ${key}`);
    if (typeof value === 'number' && (!Number.isFinite(value) || value < (rule.minimum ?? -Infinity) || value > (rule.maximum ?? Infinity))) throw new Error(`Out of range: ${key}`);
    if (typeof value === 'string' && (value.length < (rule.minLength ?? 0) || value.length > (rule.maxLength ?? Infinity))) throw new Error(`Invalid length: ${key}`);
    if (rule.enum && !rule.enum.includes(value)) throw new Error(`Unsupported value: ${key}`);
    if (rule.pattern && !new RegExp(rule.pattern).test(value)) throw new Error(`Invalid value: ${key}`);
    result[key] = value;
  }
  if (result.fadeIn !== undefined && result.fadeIn + result.fadeOut > result.duration) throw new Error('Fade durations must fit within total duration');
  return result;
}

function sourceTime(start, time, duration) {
  if (![start, time, duration].every(Number.isFinite) || start < 0 || duration <= 0) throw new Error('Invalid source timing');
  return start + clamp(time, 0, duration);
}

// Every frame is derived from local time, so direct/reverse seeks never retain an old effect.
function frameState(kind, props, time) {
  const p = clamp(time / props.duration), eased = smooth(p);
  const state = { aOpacity: 1, bOpacity: 0, aX: 0, aY: 0, bX: 0, bY: 0, aScale: 1, bScale: 1, blur: 0, overlayOpacity: 0, mask: 'none' };
  switch (kind) {
    case 'cross-dissolve': state.bOpacity = eased; break;
    case 'dip-to-black': {
      const end = .5 - props.hold / 2, start = .5 + props.hold / 2;
      state.aOpacity = 1 - smooth(p / end); state.bOpacity = smooth((p - start) / (1 - start)); break;
    }
    case 'flash-white': state.bOpacity = p >= .5 ? 1 : 0; state.overlayOpacity = Math.pow(1 - Math.abs(p * 2 - 1), 3); break;
    case 'push-slide': {
      const [x, y] = { left: [-1, 0], right: [1, 0], up: [0, -1], down: [0, 1] }[props.direction];
      state.aX = x * props.width * eased; state.aY = y * props.height * eased;
      state.bX = -x * props.width * (1 - eased) || 0; state.bY = -y * props.height * (1 - eased) || 0; state.bOpacity = 1; break;
    }
    case 'soft-wipe': {
      state.bOpacity = p === 0 ? 0 : 1;
      if (p > 0 && p < 1) {
        const edge = eased * (100 + 2 * props.feather) - props.feather;
        const direction = { up: 'top', down: 'bottom' }[props.direction] ?? props.direction;
        state.mask = `linear-gradient(to ${direction},#000 ${edge - props.feather}%,transparent ${edge + props.feather}%)`;
      }
      break;
    }
    case 'zoom-blur': {
      state.bOpacity = eased;
      state.blur = p === 0 || p === 1 ? 0 : Math.sin(Math.PI * p) * props.maxBlur;
      const padding = 4 * state.blur / Math.min(props.width, props.height);
      state.aScale = 1 + props.zoom * eased + padding;
      state.bScale = 1 + props.zoom * (1 - eased) + padding; break;
    }
    case 'fade-in-out': {
      const incoming = props.fadeIn === 0 ? 1 : smooth(time / props.fadeIn);
      const outgoing = props.fadeOut === 0 ? 1 : smooth((props.duration - time) / props.fadeOut);
      state.aOpacity = Math.min(incoming, outgoing);
      // The root declares 30 fps; clear the final captured frame, not only t=duration.
      if (props.fadeOut > 0 && time >= props.duration - 1 / 30 - 1e-7) state.aOpacity = 0;
      break;
    }
    default: throw new Error(`Unknown transition: ${kind}`);
  }
  return state;
}

// Transition media and visual bindings for the shared MG lifecycle.
let manifest, props, timeline, media = [], prepared, rollbackState;
const root = document.getElementById('root'), a = document.getElementById('a'), b = document.getElementById('b'), flash = document.getElementById('flash');
// GSAP invokes property setters even when a renderer suppresses callbacks.
let localTime = 0;
const clock = { get time() { return localTime; }, set time(value) { localTime = value; if (props) render(value); } };
async function readJSON(file) {
  const response = await fetch(new URL(file, document.baseURI), { mode: 'cors' });
  if (!response.ok) throw new Error(`Cannot read template metadata (${response.status})`);
  return response.json();
}
function waitFor(element, event, timeout = 15000) {
  return new Promise((resolve, reject) => {
    const clear = () => { clearTimeout(timer); element.removeEventListener(event, done); element.removeEventListener('error', fail); };
    const done = () => { clear(); resolve(); }, fail = () => { clear(); reject(new Error('Media failed to load; check source access and CORS')); };
    const timer = setTimeout(() => { clear(); reject(new Error('Media loading timed out')); }, timeout);
    element.addEventListener(event, done, { once: true }); element.addEventListener('error', fail, { once: true });
  });
}
function definitions(next) {
  return manifest.kind === 'fade-in-out'
    ? [{ src: next.source, type: next.sourceType, start: next.sourceStart }]
    : [{ src: next.outgoingSource, type: next.outgoingType, start: next.outgoingStart }, { src: next.incomingSource, type: next.incomingType, start: next.incomingStart }];
}
async function prepare(next) {
  const prepared = [];
  try {
    for (const [index, definition] of definitions(next).entries()) {
      const url = new URL(definition.src, document.baseURI);
      if (!['http:', 'https:'].includes(url.protocol)) throw new Error('Media requires a relative path or HTTP/HTTPS URL');
      const element = document.createElement(definition.type === 'video' ? 'video' : 'img');
      // Set CORS before src on initial loads and every parameter update.
      element.crossOrigin = 'anonymous'; element.className = 'clip'; element.id = index ? 'b-media' : 'a-media';
      element.style.objectFit = next.fit;
      Object.assign(element.dataset, { start: '0', duration: String(next.duration), mediaStart: String(definition.start), trackIndex: String(manifest.kind === 'fade-in-out' ? 0 : index + 1) });
      if (definition.type === 'video') { element.muted = true; element.playsInline = true; element.preload = 'auto'; }
      const loaded = waitFor(element, definition.type === 'video' ? 'loadeddata' : 'load');
      prepared.push({ element, ...definition }); element.src = url.href; await loaded;
      if (definition.type === 'video' && (!Number.isFinite(element.duration) || definition.start + next.duration > element.duration + .001)) throw new Error('Video source has insufficient handles for this duration and source-in');
    }
    return prepared;
  } catch (error) { release(prepared); throw error; }
}
function release(items) {
  for (const { element, type } of items) if (type === 'video') { element.pause(); element.removeAttribute('src'); element.load(); }
}
function render(time) {
  const state = frameState(manifest.kind, props, time);
  for (const [element, key] of [[a, 'a'], [b, 'b']]) {
    if (!element) continue;
    element.style.opacity = String(state[key + 'Opacity']);
    element.style.transform = `translate3d(${state[key + 'X']}px,${state[key + 'Y']}px,0) scale(${state[key + 'Scale']})`;
    element.style.filter = state.blur ? `blur(${state.blur}px)` : 'none';
    element.style.maskImage = key === 'b' ? state.mask : 'none';
  }
  flash.style.opacity = String(state.overlayOpacity);
  for (const { element, start, type } of media) {
    if (type !== 'video') continue;
    const target = sourceTime(start, time, props.duration), playing = timeline && !timeline.paused();
    if (Math.abs(element.currentTime - target) > (playing ? .12 : .001)) element.currentTime = target;
    if (playing && element.paused) element.play().catch(() => {});
    else if (!playing) element.pause();
  }
}
async function settleVideo(items = media) {
  await Promise.all(items.filter(({ type, element }) => type === 'video' && element.seeking).map(({ element }) => waitFor(element, 'seeked')));
}

async function stage(next, at) {
  const candidates = await prepare(next), time = Math.min(at, next.duration);
  try {
    for (const item of candidates) if (item.type === 'video') item.element.currentTime = sourceTime(item.start, time, next.duration);
    await settleVideo(candidates);
    for (const item of candidates) if (item.type === 'video' && Math.abs(item.element.currentTime - sourceTime(item.start, time, next.duration)) > 1 / 30) throw new Error('Video source cannot seek to the selected time');
    prepared = { props: next, media: candidates };
  } catch (error) { release(candidates); throw error; }
}
function apply(next) {
  if (prepared?.props === next) {
    rollbackState = { props, media };
    media = prepared.media; prepared = null;
  }
  props = next;
  a.replaceChildren(media[0].element); if (b) b.replaceChildren(media[1].element);
  Object.assign(root.dataset, { duration: String(props.duration), width: String(props.width), height: String(props.height) });
  if (document.getElementById('backplate')) document.getElementById('backplate').dataset.duration = String(props.duration);
  for (const element of [root, document.body, document.documentElement]) { element.style.width = `${props.width}px`; element.style.height = `${props.height}px`; }
  root.style.background = manifest.kind === 'fade-in-out' ? 'transparent' : '#000';
}
function buildTimeline() {
  clock.time = 0;
  timeline = gsap.timeline({ paused: true, onUpdate: () => render(clock.time), onPause: () => render(clock.time), onComplete: () => { for (const item of media) if (item.type === 'video') item.element.pause(); } });
  timeline.to(clock, { time: props.duration, duration: props.duration, ease: 'none' });
  window.__timelines = window.__timelines || {}; window.__timelines[manifest.id] = timeline;
  render(0);
  return { timeline };
}
window.__MG_READY__ = (async () => {
  manifest = await readJSON('./manifest.json');
  const schema = await structuredClone(window.__HF_RENDER_PARAMETERS__);
  return MG.initialize({
    validate(next) { resolveProps(schema, next); },
    prepare: stage, apply, settle: async () => { render(clock.time); await settleVideo(); },
    committed() { if (rollbackState) release(rollbackState.media); rollbackState = null; },
    rollback() { if (rollbackState) { release(media); media = rollbackState.media; props = rollbackState.props; rollbackState = null; } },
    dispose() { release(media); if (prepared) release(prepared.media); if (rollbackState) release(rollbackState.media); }
  }, buildTimeline);
})();
window.__MG_READY__.catch(error => { root.dataset.error = error.message; });

})();
