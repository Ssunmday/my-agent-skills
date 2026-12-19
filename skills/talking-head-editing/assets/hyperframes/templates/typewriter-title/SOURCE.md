# Source and visual decisions

New title animation created from the current brief: “打字机效果”. No supplied media or references; no previous project is imported. The five-character sample is not a quote or brand claim.

Visual premise: the lettering is the sole focal point. Fixed, centered text bounds prevent the title from drifting as individual characters appear. The warm insertion bar follows each character. A short reading hold and soft exit make this a one-shot overlay rather than a seamless loop. The delivered stage has no opaque background and no audio.

## Dependencies

- GSAP 3.14.2, pinned npm dependency, vendored minified distribution. Source: https://www.npmjs.com/package/gsap . Original license is recorded in licenses/GSAP-LICENSE.txt and the library header is intact.
- Noto Serif CJK SC Bold, local font converted losslessly in outlines to WOFF2 from the SC face of the original font collection. Source project: https://github.com/notofonts/noto-cjk . Font licensing is included in licenses/Noto-CJK-LICENSE.txt. Entire SC face is included, not a five-character subset, so replacement Chinese titles remain supported.

All animation state is reconstructed by the paused native composition timeline. Runtime assets use local relative URLs only. No remote fonts, scripts, trackers or background assets are loaded by the renderable entry.
