const clamp = (value, min = 0, max = 1) => Math.max(min, Math.min(max, value));
const smooth = value => { const p = clamp(value); return p * p * (3 - 2 * p); };

export function resolveProps(schema, patch = {}, previous = {}) {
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

export function sourceTime(start, time, duration) {
  if (![start, time, duration].every(Number.isFinite) || start < 0 || duration <= 0) throw new Error('Invalid source timing');
  return start + clamp(time, 0, duration);
}

// Every frame is derived from local time, so direct/reverse seeks never retain an old effect.
export function frameState(kind, props, time) {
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
