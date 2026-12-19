const propsRules = {
  "text": {
    "type": "string",
    "default": "重点",
    "maxLength": 16,
    "pattern": "^[^\\r\\n]+$"
  },
  "duration": {
    "type": "number",
    "default": 3600,
    "minimum": 2000,
    "maximum": 20000
  },
  "width": {
    "type": "number",
    "minimum": 2,
    "maximum": 4096,
    "default": 444
  },
  "height": {
    "type": "number",
    "minimum": 2,
    "maximum": 4096,
    "default": 320
  }
};

async function readConfig(root) {
  const selector = '[data-text][data-duration-ms]';
  const assembled = root.querySelector(selector);
  if (assembled) return assembled;

  const response = await fetch('./props.html', { mode: 'cors' });
  if (!response.ok) throw new Error(`Cannot load props.html: HTTP ${response.status}`);
  const page = new DOMParser().parseFromString(await response.text(), 'text/html');
  const config = page.querySelector('template')?.content.querySelector(selector);
  if (!config) throw new Error('Cannot find parameters in props.html');
  return config;
}

window.__MG_READY__ = (async () => {
  const root = document.querySelector('[data-composition-id="key-point"]');
  const config = await readConfig(root);
  const width = Number(config.dataset.width);
  const height = Number(config.dataset.height);
  const duration = Number(config.dataset.durationMs);
  for (const [name, size] of [['width', width], ['height', height]]) {
    if (!Number.isInteger(size) || size < 2 || size > 4096 || size % 2 !== 0) {
      throw new Error(`props.html: data-${name} must be an even integer from 2 to 4096`);
    }
  }
  if (!Number.isInteger(duration)) {
    throw new Error('props.html: data-duration-ms must be an integer');
  }
  window.MG_PROPS = { text: config.dataset.text, duration };
  root.dataset.width = String(width);
  root.dataset.height = String(height);
  document.documentElement.style.setProperty('--mg-canvas-width', width + 'px');
  document.documentElement.style.setProperty('--mg-canvas-height', height + 'px');

  const artworkSource = document.createElement('template');
  artworkSource.innerHTML = `
<svg id="sticker-clip" class="clip" data-start="0" data-track-index="0" viewBox="0 0 1080 540" preserveAspectRatio="xMidYMid meet" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="重点">
<defs>
<text id="letterforms" class="word" x="0" y="0">重点</text>
</defs>
<g id="artwork">
<g id="attention-marks" stroke-linejoin="round" stroke-linecap="round">
<path class="attention-mark accent-stroke" d="M181 176 Q171 159 159 151 L151 164 Q159 174 178 180 Z" fill="#282823" stroke="#ffda35" stroke-width="7"/>
<path class="attention-mark accent-stroke" d="M206 161 Q206 143 198 131 L185 136 Q187 151 202 164 Z" fill="#282823" stroke="#ffda35" stroke-width="7"/>
<path class="attention-mark accent-stroke" d="M163 203 Q148 192 133 196 L134 208 Q149 211 163 207 Z" fill="#282823" stroke="#ffda35" stroke-width="7"/>
</g>
<g id="underline">
<path d="M287 367 L849 367 L825 395 L453 387 Z" fill="#191b18" transform="translate(1 3)"/>
<path class="accent-fill" d="M287 363 L849 363 L825 390 L453 383 Z" fill="#ffda35"/>
<path d="M294 364 L844 364 L838 369 L420 371 Z" fill="#fff09b" opacity="0.85"/>
<path d="M453 383 L825 390 L829 385 L474 380 Z" fill="#d69b18" opacity="0.52"/>
</g>
<g id="lettering" transform="translate(207 323)">
<g id="text-fit">
<use href="#letterforms" class="edge" fill="#171915" stroke="#171915" stroke-width="42" transform="translate(2 6)"/>
<use href="#letterforms" class="edge" fill="#b48c17" stroke="#b48c17" stroke-width="39" transform="translate(0 2)"/>
<use href="#letterforms" class="edge accent-fill accent-stroke" fill="#ffda35" stroke="#ffda35" stroke-width="35"/>
<use href="#letterforms" class="edge" fill="#fff0a4" stroke="#fff0a4" stroke-width="21" transform="translate(-1 -1)"/>
<use href="#letterforms" class="edge" fill="#292c25" stroke="#292c25" stroke-width="14"/>
<use href="#letterforms" class="edge" fill="#fffef3" stroke="#fffef3" stroke-width="1.8"/>
</g>
</g>
</g>
</svg>
`;
  const sticker = artworkSource.content.firstElementChild;
  root.append(sticker);
  const artwork = sticker.querySelector('#artwork');

  const designWidth = 1080;
  const designHeight = 540;
  const padding = 16;
  let underlineOrigin;

  function measureMotionBounds(timeline, glyphInk, duration) {
    const leaves = [...artwork.querySelectorAll("path, use")].map(element => {
      const box = element.localName === "use" ? glyphInk : element.getBBox();
      const style = getComputedStyle(element);
      const stroke = style.stroke === "none" ? 0 : parseFloat(style.strokeWidth) / 2;
      const horizontal = [box.x - stroke, box.x + box.width + stroke];
      const vertical = [box.y - stroke, box.y + box.height + stroke];
      const corners = horizontal.flatMap(x => vertical.map(y => new DOMPoint(x, y)));
      return { element, corners };
    });
    const inverseViewport = sticker.getScreenCTM().inverse();
    let left = Infinity, top = Infinity, right = -Infinity, bottom = -Infinity;

    function measureAt(time) {
      timeline.seek(time, true);
      for (const { element, corners } of leaves) {
        let opacity = 1;
        for (let node = element; node !== sticker; node = node.parentElement) {
          opacity *= Number(getComputedStyle(node).opacity);
        }
        if (opacity <= 1 / 255) continue;
        const toDesign = inverseViewport.multiply(element.getScreenCTM());
        for (const corner of corners) {
          const { x, y } = corner.matrixTransform(toDesign);
          left = Math.min(left, x);
          top = Math.min(top, y);
          right = Math.max(right, x);
          bottom = Math.max(bottom, y);
        }
      }
    }

    // The middle portion holds still. Measure the entrance, hold and exit at 120 Hz.
    for (let sample = 0; sample <= 90; sample++) measureAt(sample / 120);
    for (let sample = 0; sample <= 53; sample++) {
      measureAt(Math.min(duration, duration - 0.44 + sample / 120));
    }
    timeline.seek(0, true);
    return { left, top, right, bottom };
  }

  function fitArtworkToCanvas(timeline, durationSeconds) {
    const { left, top, right, bottom } = measureMotionBounds(timeline, window.__layout.raw, durationSeconds);
    const cropLeft = Math.floor(left) - padding;
    const cropTop = Math.floor(top) - padding;
    const cropWidth = Math.ceil(right) + padding - cropLeft;
    const cropHeight = Math.ceil(bottom) + padding - cropTop;
    root.dataset.duration = sticker.dataset.duration = String(durationSeconds);
    sticker.setAttribute("viewBox", `${cropLeft} ${cropTop} ${cropWidth} ${cropHeight}`);
  }

  return window.MG.initialize({
    propsRules,
    fonts: [{ selector: "#letterforms", text: "text" }],
    apply(props) {
      if (!Number.isInteger(props.duration)) {
        throw new Error("duration must be integer milliseconds");
      }
      sticker.setAttribute("viewBox", `0 0 ${designWidth} ${designHeight}`);
      const glyph = document.getElementById("letterforms");
      glyph.textContent = props.text;
      sticker.setAttribute("aria-label", props.text);
      window.__layout = fitText({
        glyph: "#letterforms", fit: "#text-fit", position: "#lettering",
        skew: 0, maxWidth: ({ count }) => Math.min(840, 664 + Math.max(0, count - 4) * 58),
        width: designWidth, height: designHeight, duration: props.duration / 1000,
        decorate({ scale, w, h, left, top }) {
          const ornamentScale = Math.max(0.7, scale);
          document.getElementById("attention-marks").setAttribute("transform",
            `translate(${left - 76 * ornamentScale} ${top - 57 * ornamentScale}) scale(${ornamentScale}) translate(-133 -131)`);
          const lineLeft = left + w * 0.12;
          const lineRight = left + w + 19 * scale;
          const lineTop = top + h + 21 * scale;
          const lineWidth = lineRight - lineLeft;
          const s = scale;
          const underlinePaths = [
            `M${lineLeft} ${lineTop + 4 * s} L${lineRight} ${lineTop + 4 * s} L${lineRight - 24 * s} ${lineTop + 32 * s} L${lineLeft + lineWidth * .29} ${lineTop + 24 * s} Z`,
            `M${lineLeft} ${lineTop} L${lineRight} ${lineTop} L${lineRight - 24 * s} ${lineTop + 27 * s} L${lineLeft + lineWidth * .29} ${lineTop + 20 * s} Z`,
            `M${lineLeft + 7 * s} ${lineTop + s} L${lineRight - 5 * s} ${lineTop + s} L${lineRight - 11 * s} ${lineTop + 6 * s} L${lineLeft + lineWidth * .24} ${lineTop + 8 * s} Z`,
            `M${lineLeft + lineWidth * .29} ${lineTop + 20 * s} L${lineRight - 24 * s} ${lineTop + 27 * s} L${lineRight - 20 * s} ${lineTop + 22 * s} L${lineLeft + lineWidth * .33} ${lineTop + 17 * s} Z`
          ];
          document.querySelectorAll("#underline > path").forEach((el, i) => el.setAttribute("d", underlinePaths[i]));
          underlineOrigin = `${lineLeft} ${lineTop}`;
        }
      });
    }
  }, function (props) {
    gsap.set("#artwork", { svgOrigin: "540 280", smoothOrigin: false });
    gsap.set("#underline", { svgOrigin: underlineOrigin, smoothOrigin: false });
    const tl = gsap.timeline({ paused: true });
    tl.fromTo("#artwork", { opacity: 0, scale: 0.65, rotation: -5, y: 30 },
      { opacity: 1, scale: 1.055, rotation: 1, y: -4, duration: 0.26, ease: "power3.out" }, 0.12);
    tl.to("#artwork", { scale: 1, rotation: 0, y: 0, duration: 0.2, ease: "power2.out" }, 0.38);
    tl.fromTo("#underline", { scaleX: 0.02, opacity: 0 },
      { scaleX: 1, opacity: 1, duration: 0.3, ease: "power3.out" }, 0.3);
    tl.fromTo(".attention-mark", { scale: 0.1, opacity: 0, rotation: -12 },
      { scale: 1, opacity: 1, rotation: 0, duration: 0.24, stagger: 0.055, ease: "back.out(1.6)" }, 0.32);
    const durationSeconds = props.duration / 1000;
    tl.to("#artwork", { scale: 0.97, y: -9, opacity: 0, duration: 0.26, ease: "power2.in" }, Math.max(0.5, durationSeconds - 0.44));
    tl.to({}, { duration: durationSeconds }, 0);
    fitArtworkToCanvas(tl, durationSeconds);
    window.__timelines["key-point"] = tl;
    return { timeline: tl };
  });
})();

if (new URLSearchParams(location.search).get('preview') === '1') {
  window.__MG_READY__.then(() => window.MG.getTimeline().repeat(-1).play(0));
}
