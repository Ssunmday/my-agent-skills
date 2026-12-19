// Shared nameplate bindings; lifecycle and validation belong to MG runtime.
(() => {
  MG.initializeNameplate = (bindings, factory) => {
  const stack = family => `"${family}", "Noto Sans SC Variable", sans-serif`;
  async function loadFonts(next) {
    const name = document.querySelector('#lt-name'), secondary = document.querySelector(bindings.secondary);
    await Promise.all([
      document.fonts.load(`${getComputedStyle(name).fontWeight} ${next.fontSize}px ${stack(next.fontFamily)}`, next.nameText || 'Aa中'),
      document.fonts.load(`${getComputedStyle(secondary).fontWeight} ${next.titleFontSize}px ${stack(next.titleFontFamily)}`, next.titleText || 'Aa中')
    ]);
    await document.fonts.ready;
  }

  function apply(next) {
    const name = document.querySelector('#lt-name'), secondary = document.querySelector(bindings.secondary), wrap = document.querySelector('#lt');
    document.querySelectorAll('[data-duration]').forEach(el => { el.dataset.duration = String(next.duration); });
    name.textContent = next.nameText;
    secondary.textContent = next.titleText;
    Object.assign(name.style, { color: next.textColor, fontFamily: stack(next.fontFamily), fontSize: `${next.fontSize}px` });
    Object.assign(secondary.style, { color: next.titleColor, fontFamily: stack(next.titleFontFamily), fontSize: `${next.titleFontSize}px` });
    Object.assign(wrap.style, { zoom: String(next.scale), left: `${next.xPosition / next.scale}px`, bottom: `${next.bottomOffset / next.scale}px`, maxWidth: `${next.maxWidth}px` });
    document.querySelectorAll(bindings.accent).forEach(el => { el.style.backgroundColor = next.accentColor; });
    if (bindings.background) document.querySelector(bindings.background).style.backgroundColor = next.bgColor;
  }

    return MG.initialize({ prepare: loadFonts, apply }, factory);
  };
})();
