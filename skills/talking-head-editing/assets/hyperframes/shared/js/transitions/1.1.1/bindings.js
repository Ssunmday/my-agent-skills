// Transition media and visual bindings for the shared MG lifecycle.
import { frameState, resolveProps, sourceTime } from './core.js';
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
  const schema = await readJSON('./props.schema.json');
  return MG.initialize({
    validate(next) { resolveProps(schema, next); },
    prepare: stage, apply, settle: async () => { render(clock.time); await settleVideo(); },
    committed() { if (rollbackState) release(rollbackState.media); rollbackState = null; },
    rollback() { if (rollbackState) { release(media); media = rollbackState.media; props = rollbackState.props; rollbackState = null; } },
    dispose() { release(media); if (prepared) release(prepared.media); if (rollbackState) release(rollbackState.media); }
  }, buildTimeline);
})();
window.__MG_READY__.catch(error => { root.dataset.error = error.message; });
