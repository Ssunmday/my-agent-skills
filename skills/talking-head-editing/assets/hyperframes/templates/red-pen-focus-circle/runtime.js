// Template-local runtime; defaults are decoded from props.html before initialize.
(() => {
  let schema, setup, buildTimeline, compositionId, context, timeline;
  let props, queue = Promise.resolve(), disposed = false, initialized = false;
  let revision = 0;
  const plainObject = value => value !== null && typeof value === 'object' && !Array.isArray(value);
  const copy = value => JSON.parse(JSON.stringify(value));

  // Keep these pure schema helpers aligned with hyperframes-props-schema.ts.
  // They are emitted as plain JavaScript so standalone ZIPs need no package runtime.
  const object = plainObject;
  function resolvePropsRule(root, rule) {
      let result = rule;
      const seen = new Set();
      while (result.$ref) {
          const ref = result.$ref;
          if (!ref.startsWith('#/'))
              throw Error(`参数引用 ${ref} 须指向当前 schema 内的定义。`);
          if (seen.has(ref))
              throw Error(`参数声明存在循环引用：${ref}`);
          seen.add(ref);
          let target = root;
          for (const part of ref
              .slice(2)
              .split('/')
              .map((key) => key.replace(/~1/g, '/').replace(/~0/g, '~'))) {
              if (!object(target) || !Object.hasOwn(target, part))
                  throw Error(`参数引用不存在：${ref}`);
              target = target[part];
          }
          if (!object(target))
              throw Error(`参数引用不是有效声明：${ref}`);
          const { $ref: _ref, ...siblings } = result;
          result = { ...target, ...siblings };
      }
      return result;
  }
  function equalPropValues(a, b) {
      if (a === b || Object.is(a, b))
          return true;
      if (Array.isArray(a) && Array.isArray(b))
          return a.length === b.length && a.every((value, index) => equalPropValues(value, b[index]));
      if (object(a) && object(b)) {
          const keys = Object.keys(a);
          return (keys.length === Object.keys(b).length &&
              keys.every((key) => Object.hasOwn(b, key) && equalPropValues(a[key], b[key])));
      }
      return false;
  }
  function isDecimalMultiple(value, multiple) {
      // Validate decimal JSON numbers exactly. A relative floating-point tolerance
      // becomes too permissive for long durations and large numeric parameters.
      const decimal = (number) => {
          const [mantissa, exponent = '0'] = String(number).toLowerCase().split('e');
          return {
              digits: BigInt(mantissa.replace('.', '')),
              scale: (mantissa.split('.')[1]?.length || 0) - Number(exponent)
          };
      };
      const a = decimal(value), b = decimal(multiple);
      const scale = Math.max(a.scale, b.scale);
      return ((a.digits * 10n ** BigInt(scale - a.scale)) % (b.digits * 10n ** BigInt(scale - b.scale)) === 0n);
  }
  function validateProps(schema, values, rule = schema) {
      const isType = (type, value) => {
          switch (type) {
              case 'null':
                  return value === null;
              case 'integer':
                  return typeof value === 'number' && Number.isFinite(value) && Number.isInteger(value);
              case 'number':
                  return typeof value === 'number' && Number.isFinite(value);
              case 'string':
                  return typeof value === 'string';
              case 'boolean':
                  return typeof value === 'boolean';
              case 'array':
                  return Array.isArray(value);
              case 'object':
                  return object(value);
              default:
                  return false;
          }
      };
      function check(raw, value, path, depth = 0) {
          if (depth > 64)
              return [`${path} 的嵌套层数过多。`];
          const rule = resolvePropsRule(schema, raw);
          const types = rule.type === undefined ? [] : Array.isArray(rule.type) ? rule.type : [rule.type];
          if (types.length && !types.some((type) => isType(type, value)))
              return [`${path} 须符合 ${types.join(' / ')} 类型。`];
          if (Object.hasOwn(rule, 'const') && !equalPropValues(value, rule.const))
              return [`${path} 须为固定值 ${JSON.stringify(rule.const)}。`];
          if (rule.enum && !rule.enum.some((item) => equalPropValues(item, value)))
              return [`${path} 不在允许的选项中。`];
          const errors = [];
          for (const child of rule.allOf || [])
              errors.push(...check(child, value, path, depth + 1));
          for (const key of ['anyOf', 'oneOf']) {
              const branches = rule[key];
              if (branches) {
                  const matches = branches.filter((child) => !check(child, value, path, depth + 1).length).length;
                  if (!matches || (key === 'oneOf' && matches !== 1))
                      errors.push(`${path} 不满足 ${key} 声明。`);
              }
          }
          if (typeof value === 'number') {
              if (typeof rule.minimum === 'number' && value < rule.minimum)
                  errors.push(`${path} 不能小于 ${rule.minimum}。`);
              if (typeof rule.maximum === 'number' && value > rule.maximum)
                  errors.push(`${path} 不能大于 ${rule.maximum}。`);
              const min = rule.exclusiveMinimum === true ? rule.minimum : rule.exclusiveMinimum;
              const max = rule.exclusiveMaximum === true ? rule.maximum : rule.exclusiveMaximum;
              if (typeof min === 'number' && value <= min)
                  errors.push(`${path} 须大于 ${min}。`);
              if (typeof max === 'number' && value >= max)
                  errors.push(`${path} 须小于 ${max}。`);
              if (typeof rule.multipleOf === 'number') {
                  if (!(rule.multipleOf > 0) || !isDecimalMultiple(value, rule.multipleOf))
                      errors.push(`${path} 须为 ${rule.multipleOf} 的倍数。`);
              }
          }
          if (typeof value === 'string') {
              const length = [...value].length;
              if (typeof rule.minLength === 'number' && length < rule.minLength)
                  errors.push(`${path} 至少需要 ${rule.minLength} 个字符。`);
              if (typeof rule.maxLength === 'number' && length > rule.maxLength)
                  errors.push(`${path} 最多允许 ${rule.maxLength} 个字符。`);
              if (typeof rule.pattern === 'string') {
                  try {
                      if (!new RegExp(rule.pattern).test(value))
                          errors.push(`${path} 不符合模板要求的文本格式。`);
                  }
                  catch {
                      errors.push(`${path} 的正则声明无效。`);
                  }
              }
          }
          if (Array.isArray(value)) {
              if (typeof rule.minItems === 'number' && value.length < rule.minItems)
                  errors.push(`${path} 至少需要 ${rule.minItems} 项。`);
              if (typeof rule.maxItems === 'number' && value.length > rule.maxItems)
                  errors.push(`${path} 最多允许 ${rule.maxItems} 项。`);
              if (rule.uniqueItems &&
                  value.some((item, index) => value.slice(0, index).some((other) => equalPropValues(item, other))))
                  errors.push(`${path} 不能包含重复项。`);
              if (rule.items)
                  value.forEach((item, index) => errors.push(...check(rule.items, item, `${path}[${index}]`, depth + 1)));
          }
          else if (object(value)) {
              for (const key of rule.required || [])
                  if (!Object.hasOwn(value, key))
                      errors.push(`${path}.${key} 缺失。`);
              for (const [key, item] of Object.entries(value)) {
                  const child = Object.hasOwn(rule.properties || {}, key)
                      ? rule.properties[key]
                      : rule.additionalProperties;
                  if (child === false)
                      errors.push(`${path}.${key} 未在模板中声明。`);
                  else if (object(child))
                      errors.push(...check(child, item, `${path}.${key}`, depth + 1));
              }
          }
          return errors;
      }
      try {
          return check(rule, values, '参数');
      }
      catch (error) {
          return [error instanceof Error ? error.message : String(error)];
      }
  }

  function stringAttribute(documentSchema, raw) {
    const { type } = resolvePropsRule(documentSchema, raw);
    return type === 'string' || (Array.isArray(type) && type.length === 1 && type[0] === 'string');
  }

  function readAttributes(element, documentSchema) {
    return Object.fromEntries(Object.entries(documentSchema.properties).map(([id, raw]) => {
      const attribute = id === 'duration' ? 'data-duration-ms' : 'data-' + id.replace(/[A-Z]/g, letter => '-' + letter.toLowerCase());
      if (!element.hasAttribute(attribute)) throw new Error('Missing parameter ' + attribute);
      const text = element.getAttribute(attribute);
      let value = text;
      if (!stringAttribute(documentSchema, raw)) {
        let parsed;
        try {
          parsed = JSON.parse(text);
          if (!validateProps(documentSchema, parsed, raw).length) value = parsed;
        } catch { /* Keep plain union text if the complete rule accepts it. */ }
      }
      const errors = validateProps(documentSchema, value, raw);
      if (errors.length) throw new Error(attribute + ': ' + errors.join('; '));
      return [id, value];
    }));
  }

  function validate(overrides) {
    if (!plainObject(overrides)) throw new Error('Props must be an object');
    const unknown = Object.keys(overrides).find(key => !Object.hasOwn(schema.properties, key));
    if (unknown) throw new Error('Unknown prop: ' + unknown);
    const next = Object.fromEntries(Object.entries(schema.properties).map(([key, raw]) => {
      const rule = resolvePropsRule(schema, raw);
      return [key, Object.hasOwn(overrides, key) ? overrides[key] : rule.default];
    }));
    const errors = validateProps(schema, next);
    if (errors.length) throw new Error(errors.join('; '));
    return copy(next);
  }

  async function prepare(next) {
    if (setup.fonts) {
      for (const font of setup.fonts) {
        const element = document.querySelector(font.selector);
        if (!element) continue;
        const css = getComputedStyle(element);
        const family = typeof font.family === "function" ? font.family(next)
          : font.family ? `"${font.family}"` : css.fontFamily;
        const size = typeof font.size === "function" ? font.size(next)
          : font.size ? (typeof font.size === "number" ? `${font.size}px` : font.size) : css.fontSize;
        const sample = typeof font.text === 'function' ? font.text(next) : (next[font.text] || 'Aa中');
        try { await document.fonts.load(`${css.fontWeight} ${size} ${family}`, sample); } catch { /* handled by the readiness check below */ }
      }
    }
    await document.fonts.ready;
    if (setup.prepare) await setup.prepare(next);
  }

  async function rebuild(next, at, paused) {
    context?.revert();
    timeline = null;
    delete window.__timelines?.[compositionId];
    if (setup.apply) await setup.apply(next);
    // Capture all GSAP mutations synchronously so revert restores animation state on updates.
    context = gsap.context(() => {});
    context.add(() => {
      gsap.config({ force3D: false });
      const result = buildTimeline(next);
      if (!result?.timeline || typeof result.then === 'function') throw new Error('Timeline factory must return { timeline } synchronously');
      timeline = result.timeline;
    });
    timeline.pause().seek(Math.min(at, timeline.duration()));
    if (!paused) timeline.play();
  }

  async function change(patch, options) {
    await window.__MG_READY__;
    if (disposed) throw new Error('Template has been disposed');
    if (!plainObject(patch) || !plainObject(options)) throw new Error('Props and options must be objects');
    for (const key of Object.keys(options)) if (!['replace', 'at'].includes(key)) throw new Error(`Unknown update option: ${key}`);
    if (options.replace !== undefined && typeof options.replace !== 'boolean') throw new Error('replace must be boolean');
    if (options.at !== undefined && (!Number.isFinite(options.at) || options.at < 0)) throw new Error('Invalid seek time');
    const next = validate(options.replace ? patch : { ...props, ...patch });
    // A failed preparation leaves the old composition and timeline intact.
    await prepare(next);
    if (disposed) throw new Error('Template has been disposed');
    const previous = props, at = options.at ?? timeline.time(), paused = timeline.paused();
    try { await rebuild(next, at, paused); }
    catch (error) {
      await rebuild(previous, at, paused);
      throw error;
    }
    props = next;
    revision++;
    window.__MG_RESOLVED_PROPS__ = Object.freeze(copy(props));
    return { props: copy(props), time: timeline.time(), revision };
  }

  window.MG = {
    readProps(element, documentSchema) { return readAttributes(element, documentSchema); },
    async initialize(nextSetup, factory) {
      if (initialized) throw new Error('Template is already initialized');
      initialized = true;
      try {
        const response = await fetch('./props.schema.json');
        if (!response.ok) throw new Error(`Cannot load props schema: ${response.status}`);
        schema = await response.json(); setup = nextSetup || {}; buildTimeline = factory;
        compositionId = document.querySelector('[data-composition-id]').dataset.compositionId;
        window.__timelines = window.__timelines || {};
        props = validate(window.MG_PROPS ?? {});
        await prepare(props);
        if (disposed) throw new Error('Template has been disposed');
        await rebuild(props, 0, true);
        window.__MG_RESOLVED_PROPS__ = Object.freeze(copy(props));
        return { props: copy(props), revision };
      } catch (error) { window.__MG_ERROR__ = String(error.message || error); throw error; }
    },
    updateProps(patch, options = {}) {
      if (!plainObject(patch) || !plainObject(options)) return Promise.reject(new Error('Props and options must be objects'));
      const values = structuredClone(patch), settings = structuredClone(options);
      const operation = queue.then(() => change(values, settings));
      queue = operation.catch(() => {});
      return operation;
    },
    resetProps(options = {}) { return this.updateProps({}, { ...options, replace: true }); },
    getProps() { if (!props) throw new Error('Template is not ready'); return copy(props); },
    getTimeline() { if (!timeline || disposed) throw new Error('Template is not ready'); return timeline; },
    dispose() { disposed = true; context?.revert(); timeline = null; delete window.__timelines?.[compositionId]; }
  };
})();
