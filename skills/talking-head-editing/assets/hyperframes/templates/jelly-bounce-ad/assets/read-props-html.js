(() => {
  const host = document.querySelector('[data-composition-id]');
  let config = host.querySelector('[data-hf-config]');
  if (!config) {
    // Direct browser opening uses same-origin project files. Native rendering
    // already inlines the configuration before its compile stage.
    const request = new XMLHttpRequest();
    request.open('GET', new URL('./props.html', document.baseURI), false);
    request.send();
    if (request.status !== 200) throw new Error('Cannot load props.html: HTTP ' + request.status);
    const parsed = new DOMParser().parseFromString(request.responseText, 'text/html');
    config = parsed.querySelector('template')?.content.querySelector('[data-hf-config]');
  }
  if (!config) throw new Error('Cannot find props.html configuration');
  const fields = {"topText": ["data-top-text", "string"], "mainText": ["data-main-text", "string"], "badgeText": ["data-badge-text", "string"], "tagline": ["data-tagline", "string"], "textColor": ["data-text-color", "string"], "accentColor": ["data-accent-color", "string"], "outlineColor": ["data-outline-color", "string"], "bounceStrength": ["data-bounce-strength", "number"], "positionY": ["data-position-y", "number"], "scale": ["data-scale", "number"], "duration": ["data-duration-ms", "integer"], "width": ["data-width", "integer"], "height": ["data-height", "integer"]};
  const props = {};
  for (const [key, [attribute, type]] of Object.entries(fields)) {
    const value = config.getAttribute(attribute);
    if (value === null) continue;
    if (type === 'integer' || type === 'number') {
      const numeric = Number(value);
      if (!value.trim() || !Number.isFinite(numeric) || (type === 'integer' && !Number.isInteger(numeric))) {
        throw new Error('Invalid number in ' + attribute);
      }
      props[key] = numeric;
    } else if (type === 'boolean') {
      if (!['true', 'false'].includes(value)) throw new Error('Invalid boolean in ' + attribute);
      props[key] = value === 'true';
    } else props[key] = value;
  }
  host.append(document.getElementById('hf-original-artwork').content.cloneNode(true));
  window.MG_PROPS = props;
})();
