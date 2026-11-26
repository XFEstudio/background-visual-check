// Bounded read-only checks. Input contains selectors/expected data, never JS code.
export function validateRequirements(config) {
  if (!config || !Array.isArray(config.requirements)) throw new Error('--checks must contain a requirements array');
  const types = new Set(['text_equals', 'not_clipped', 'fully_visible', 'not_occluded', 'min_line_height', 'no_horizontal_overflow']);
  const ids = new Set();
  for (const requirement of config.requirements) {
    if (typeof requirement.id !== 'string' || !requirement.id || ids.has(requirement.id)) throw new Error('Check requirement ids must be unique nonempty strings');
    ids.add(requirement.id);
    const rule = requirement.web_assertion;
    if (!rule) continue;
    if (!types.has(rule.type)) throw new Error(`Unsupported web assertion type: ${rule.type}`);
    if (rule.type !== 'no_horizontal_overflow' && (typeof rule.selector !== 'string' || !rule.selector)) throw new Error(`Missing selector for ${requirement.id}`);
    if (rule.type === 'text_equals' && typeof rule.expected !== 'string') throw new Error('text_equals needs an expected string');
    if (rule.type === 'min_line_height' && !(Number.isFinite(rule.min_ratio) && rule.min_ratio > 0)) throw new Error('min_line_height needs a positive min_ratio');
  }
}

export function evaluateRequirements(config) {
  const rect = r => ({ x: r.x, y: r.y, width: r.width, height: r.height, right: r.right, bottom: r.bottom });
  const results = [];
  const epsilon = 1;
  function visibleBounds(element, rule) {
    let left = 0, top = 0, right = innerWidth, bottom = innerHeight;
    const clips = [];
    const constrain = (parent, x, y) => {
      const r = parent.getBoundingClientRect();
      const box = { left: r.left + parent.clientLeft, top: r.top + parent.clientTop };
      box.right = box.left + parent.clientWidth; box.bottom = box.top + parent.clientHeight;
      if (x) { left = Math.max(left, box.left); right = Math.min(right, box.right); }
      if (y) { top = Math.max(top, box.top); bottom = Math.min(bottom, box.bottom); }
      clips.push({ id: parent.id, tag: parent.tagName, box, x, y });
    };
    for (let p = element.parentElement; p && p !== document.documentElement; p = p.parentElement) {
      const s = getComputedStyle(p);
      if (s.overflowX !== 'visible' || s.overflowY !== 'visible') constrain(p, s.overflowX !== 'visible', s.overflowY !== 'visible');
    }
    if (rule.container) {
      const parent = document.querySelector(rule.container);
      if (!parent) throw new Error(`Container not found: ${rule.container}`);
      constrain(parent, true, true);
    }
    const r = element.getBoundingClientRect(), s = getComputedStyle(element);
    const displayed = r.width > 0 && r.height > 0 && s.display !== 'none' && s.visibility === 'visible' && Number(s.opacity) > 0;
    return { pass: displayed && r.left >= left - epsilon && r.right <= right + epsilon && r.top >= top - epsilon && r.bottom <= bottom + epsilon,
      rect: rect(r), clipping_bounds: { left, top, right, bottom }, clips, displayed };
  }
  for (const requirement of config.requirements) {
    const rule = requirement.web_assertion;
    if (!rule) continue;
    try {
      if (rule.type === 'no_horizontal_overflow') {
        const actual = { viewport_width: innerWidth, document_width: document.documentElement.scrollWidth, body_width: document.body?.scrollWidth || 0 };
        results.push({ id: requirement.id, type: rule.type, status: Math.max(actual.document_width, actual.body_width) <= actual.viewport_width + epsilon ? 'pass' : 'fail', actual });
        continue;
      }
      const elements = [...document.querySelectorAll(rule.selector)];
      if (!elements.length || (!rule.all && elements.length !== 1)) {
        results.push({ id: requirement.id, type: rule.type, status: 'uncertain', reason: `Expected ${rule.all ? 'one or more' : 'exactly one'} element, found ${elements.length}` });
        continue;
      }
      const observations = elements.map(element => {
        const r = element.getBoundingClientRect(), s = getComputedStyle(element);
        if (rule.type === 'text_equals') {
          const actual = (element.innerText ?? element.textContent ?? '').trim();
          return { pass: actual === rule.expected, actual, expected: rule.expected };
        }
        if (rule.type === 'not_clipped') {
          const bounds = visibleBounds(element, rule);
          const overflow = element.scrollWidth > element.clientWidth + epsilon || element.scrollHeight > element.clientHeight + epsilon;
          return { pass: bounds.pass && !overflow, actual: { ...bounds, scroll_width: element.scrollWidth, client_width: element.clientWidth,
            scroll_height: element.scrollHeight, client_height: element.clientHeight, overflow } };
        }
        if (rule.type === 'fully_visible') {
          const bounds = visibleBounds(element, rule);
          return { pass: bounds.pass, actual: bounds };
        }
        if (rule.type === 'min_line_height') {
          const font = parseFloat(s.fontSize), line = parseFloat(s.lineHeight);
          if (!Number.isFinite(line)) return { pass: null, actual: { font_size: font, line_height: s.lineHeight }, reason: 'Cannot infer a numeric line height' };
          return { pass: line / font >= rule.min_ratio, actual: { font_size: font, line_height: line, ratio: line / font, required_min_ratio: rule.min_ratio } };
        }
        if (rule.type === 'not_occluded') {
          const bounds = visibleBounds(element, rule);
          const points = [];
          for (const fx of [0.2, 0.5, 0.8]) for (const fy of [0.2, 0.5, 0.8]) {
            const x = r.left + r.width * fx, y = r.top + r.height * fy;
            const hit = document.elementFromPoint(x, y);
            points.push({ x, y, exposed: !!hit && (hit === element || element.contains(hit)),
              top_element: hit ? { id: hit.id, tag: hit.tagName, class: hit.className } : null });
          }
          return { pass: bounds.pass && points.every(p => p.exposed), actual: { bounds, points },
            limit: 'Nine hit-test samples; pointer-events:none overlays and unsampled pixels still require screenshot inspection.' };
        }
        throw new Error(`Unsupported rule ${rule.type}`);
      });
      const status = observations.some(o => o.pass === false) ? 'fail' : observations.some(o => o.pass === null) ? 'uncertain' : 'pass';
      results.push({ id: requirement.id, type: rule.type, selector: rule.selector, status, observations });
    } catch (error) {
      results.push({ id: requirement.id, type: rule.type, status: 'uncertain', reason: error.message });
    }
  }
  return { url: location.href, viewport: { width: innerWidth, height: innerHeight, dpr: devicePixelRatio, scrollX, scrollY }, results,
    notice: 'Read-only DOM/geometry checks; passing them does not replace image inspection or prove overall aesthetics.' };
}
