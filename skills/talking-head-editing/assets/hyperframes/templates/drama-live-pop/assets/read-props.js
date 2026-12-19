async function readNameplateProps(root) {
  const selector = '[data-name][data-duration-ms][data-width][data-height]';
  let config = root.querySelector(selector);
  if (!config) {
    const response = await fetch('./props.html', { mode: 'cors' });
    if (!response.ok) throw new Error(`Cannot load props.html: HTTP ${response.status}`);
    const parsed = new DOMParser().parseFromString(await response.text(), 'text/html');
    config = parsed.querySelector('template')?.content.querySelector(selector);
  }
  if (!config) throw new Error('Cannot find composition parameters in props.html');

  return {
    width: Number(config.dataset.width),
    height: Number(config.dataset.height),
    duration: Number(config.dataset.durationMs),
    name: config.dataset.name,
    role: config.dataset.role ?? '',
  };
}
