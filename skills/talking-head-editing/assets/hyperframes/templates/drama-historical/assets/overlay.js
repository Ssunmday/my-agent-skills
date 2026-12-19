window.__MG_READY__ = (async () => {
  const root = document.querySelector('[data-composition-id]');
  window.MG_PROPS = await readNameplateProps(root);
  const graphics = document.querySelector('#graphics-template').content.firstElementChild.cloneNode(true);
  const plate = graphics.querySelector('#nameplate-template').content.firstElementChild.cloneNode(true);
  plate.hidden = false;
  plate.id = 'character';
  plate.removeAttribute('data-nameplate-prototype');
  plate.dataset.nameplateBound = 'true';
  graphics.querySelector('#nameplate-layer').append(plate);
  root.append(graphics);
  const name = plate.querySelector('.np-name');
  const role = plate.querySelector('.np-role');

  const prepare = async props => {
    const [[nameFamily, nameWeight], [roleFamily, roleWeight]] = [["Ma Shan Zheng", 400], ["Noto Serif SC", 500]];
    await document.fonts.load(`${nameWeight} 30px "${nameFamily}"`, props.name);
    if (props.role) await document.fonts.load(`${roleWeight} 30px "${roleFamily}"`, props.role);
  };

  const apply = ({ width, height, duration, name: nameText, role: roleText }) => {
    const seconds = duration / 1000;
    Object.assign(root.dataset, { width, height, duration: seconds });
    Object.assign(plate.dataset, { start: '0', duration: seconds });
    graphics.dataset.duration = String(seconds);
    for (const element of [document.documentElement, document.body, root]) {
      element.style.setProperty('width', width + 'px', 'important');
      element.style.setProperty('height', height + 'px', 'important');
    }
    graphics.style.transform = 'none';
    name.textContent = nameText.trim();
    role.textContent = roleText.trim();
    role.hidden = !role.textContent;
    plate.dataset.roleEnabled = String(!role.hidden);
  };

  function fit(timeline, { width, height }) {
    const origin = graphics.getBoundingClientRect();
    const parts = plate.querySelectorAll('.np-shell, .np-kicker, .np-name, .np-role, .np-dust i, .np-flecks i, .np-ribbon path');
    let left = Infinity, top = Infinity, right = -Infinity, bottom = -Infinity;

    function include(rect, outset) {
      if (!rect.width || !rect.height) return;
      left = Math.min(left, rect.left - origin.left - outset);
      right = Math.max(right, rect.right - origin.left + outset);
      top = Math.min(top, rect.top - origin.top - outset);
      bottom = Math.max(bottom, rect.bottom - origin.top + outset);
    }

    function sample(time) {
      timeline.seek(time, true);
      for (const element of parts) {
        if (!element.checkVisibility({ opacityProperty: true, visibilityProperty: true })) continue;
        const style = getComputedStyle(element);
        if (Number(style.opacity) <= 1 / 255) continue;
        if (element === name || element === role) {
          const text = document.createRange();
          text.selectNodeContents(element);
          for (const rect of text.getClientRects()) include(rect, 8);
        } else if (element.classList.contains('np-shell')) {
          if (style.backgroundColor !== 'rgba(0, 0, 0, 0)' || style.boxShadow !== 'none') {
            include(element.getBoundingClientRect(), 12);
          }
        } else {
          const stroke = Number.parseFloat(style.strokeWidth) || 0;
          include(element.getBoundingClientRect(), stroke / 2 + 3);
        }
      }
    }

    const duration = timeline.duration();
    const entrance = Math.min(duration, 1.2);
    const exit = Math.min(duration, .5);
    for (let i = 0; i <= 46; i++) sample(entrance * i / 46);
    sample(duration / 2);
    for (let i = 0; i <= 20; i++) sample(duration - exit + exit * i / 20);
    timeline.pause(0, true);

    if (!(right > left && bottom > top)) throw new Error('No visible nameplate content');
    const padding = 12;
    const artWidth = Math.ceil(right - left + 2 * padding);
    const artHeight = Math.ceil(bottom - top + 2 * padding);
    const scale = Math.min(width / artWidth, height / artHeight);
    const x = (width - artWidth * scale) / 2 + (padding - left) * scale;
    const y = (height - artHeight * scale) / 2 + (padding - top) * scale;
    graphics.style.width = artWidth + 'px';
    graphics.style.height = artHeight + 'px';
    graphics.style.transform = `translate(${x}px, ${y}px) scale(${scale})`;
  }

  return MG.initialize({
    prepare,
    apply,
    validate(props) {
      if (!props.name.trim()) throw new Error('data-name must contain a name');
    },
  }, props => {
    const timeline = buildNameplateTimeline(props.duration / 1000);
    fit(timeline, props);
    window.__timelines[root.dataset.compositionId] = timeline;
    return { timeline };
  });
})();
