() => {
  const cssEscape = (value) => {
    if (window.CSS && CSS.escape) return CSS.escape(value);
    return String(value).replace(/[^a-zA-Z0-9_-]/g, (ch) => '\\' + ch);
  };

  const partFor = (el) => {
    const tag = el.tagName.toLowerCase();
    if (el.id) return '#' + cssEscape(el.id);
    const testid = el.getAttribute('data-testid') || el.getAttribute('data-test');
    if (testid) return '[data-testid="' + testid.replace(/"/g, '\\"') + '"]';
    const name = el.getAttribute('name');
    if (name) return tag + '[name="' + name.replace(/"/g, '\\"') + '"]';
    const parent = el.parentNode;
    if (parent && parent.children) {
      const siblings = Array.from(parent.children).filter((child) => child.tagName === el.tagName);
      if (siblings.length > 1) return tag + ':nth-of-type(' + (siblings.indexOf(el) + 1) + ')';
    }
    return tag;
  };

  const shadowPathOf = (el) => {
    const parts = [];
    let root = el.getRootNode();
    while (root && root.host) {
      parts.unshift(partFor(root.host));
      root = root.host.getRootNode();
    }
    return parts.join('/');
  };

  const selectorOf = (el) => {
    const parts = [];
    let node = el;
    while (node && node.nodeType === 1) {
      parts.unshift(partFor(node));
      const root = node.getRootNode();
      if (root && root.host) {
        parts.unshift('>>');
        node = root.host;
      } else {
        node = node.parentElement;
      }
    }
    return parts.join(' ');
  };

  const walk = (root, selector, out, counter) => {
    root.querySelectorAll(selector).forEach((el) => out.push(el));
    root.querySelectorAll('*').forEach((el) => {
      if (!el.shadowRoot) return;
      counter.open += 1;
      walk(el.shadowRoot, selector, out, counter);
    });
  };

  const deepQuery = (selector) => {
    const out = [];
    const counter = { open: 0 };
    walk(document, selector, out, counter);
    return { nodes: out, shadowOpen: counter.open };
  };

  const deepQueryAll = (selectors) => deepQuery(selectors.join(','));

  const interactive = [
    'a[href]',
    'button',
    'input',
    'select',
    'textarea',
    'summary',
    '[role="button"]',
    '[role="link"]',
    '[role="textbox"]',
    '[contenteditable="true"]',
  ];
  const textSelectors = ['h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'p', 'li',
    'blockquote', 'pre', 'code', 'label', 'caption', 'td', 'th', 'small'];

  const cleanup = deepQuery('[data-pagehand-id]');
  cleanup.nodes.forEach((el) => el.removeAttribute('data-pagehand-id'));

  const labelText = (el) => {
    const labels = el.labels
      ? Array.from(el.labels).map((label) => (label.innerText || '').trim()).filter(Boolean)
      : [];
    if (labels.length) return labels.join(' ');
    const aria = el.getAttribute('aria-label');
    if (aria) return aria.trim();
    const labelledby = el.getAttribute('aria-labelledby');
    if (!labelledby) return '';
    const root = el.getRootNode();
    return labelledby
      .split(/\s+/)
      .map((id) => {
        const node = root.getElementById ? root.getElementById(id) : document.getElementById(id);
        return node ? (node.innerText || '').trim() : '';
      })
      .filter(Boolean)
      .join(' ');
  };

  const formFor = (el) => {
    if (el.form) return el.form;
    const id = el.getAttribute('form');
    if (!id) return null;
    const root = el.getRootNode();
    const scoped = root.getElementById ? root.getElementById(id) : null;
    return scoped || document.getElementById(id) || null;
  };

  const formNodes = deepQuery('form').nodes;
  const formIndex = new Map(formNodes.map((form, index) => [form, index + 1]));
  const formKey = (el) => {
    const form = formFor(el);
    if (!form) return null;
    return form.id || form.getAttribute('name') || 'form_' + (formIndex.get(form) || 1);
  };

  const option = (item) => ({
    value: item.value,
    label: (item.text || '').trim(),
    disabled: !!item.disabled,
    selected: !!item.selected,
  });

  const forms = formNodes.map((form, index) => ({
    key: form.id || form.getAttribute('name') || 'form_' + (index + 1),
    id: form.id || null,
    name: form.getAttribute('name') || null,
    action: form.getAttribute('action') || null,
    method: form.getAttribute('method') || null,
    enctype: form.getAttribute('enctype') || null,
    novalidate: !!form.noValidate,
  }));

  // P0: a value typed into a masked/secret-bound field must never reach the
  // page model. Detection is attribute-only (no value access) and deliberately
  // covers token/otp/api-key fields, not just type=password.
  const sensitiveMarker = /(pass(word|wd)?|secret|token|otp|one[-_]?time|api[-_]?key|card[-_]?number|cvv|cvc|ssn)/i;
  const sensitiveAuto = /(password|one-time-code|cc-(number|csc|exp))/i;
  const isSensitiveField = (el, type) => {
    if (type === 'password') return true;
    const autocomplete = el.getAttribute('autocomplete') || '';
    if (sensitiveAuto.test(autocomplete)) return true;
    const marker = [
      el.getAttribute('name') || '',
      el.id || '',
      el.getAttribute('placeholder') || '',
      el.getAttribute('aria-label') || '',
      el.getAttribute('data-testid') || '',
      el.getAttribute('data-test') || '',
    ].join(' ');
    return sensitiveMarker.test(marker);
  };

  const found = deepQueryAll(interactive);
  const elements = found.nodes.map((el) => {
    const rect = el.getBoundingClientRect();
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute('type') || '').toLowerCase();
    const sensitive = isSensitiveField(el, type);
    const rawValue = tag === 'select' || tag === 'input' || tag === 'textarea' ? el.value : null;
    const checked = type === 'checkbox' || type === 'radio' ? !!el.checked : null;
    const visibleText = (el.innerText || '').trim().slice(0, 500);
    return {
      tag,
      role: el.getAttribute('role') || null,
      id: el.id || null,
      testid: el.getAttribute('data-testid') || el.getAttribute('data-test') || null,
      name: el.getAttribute('name') || null,
      type: type || null,
      aria_label: el.getAttribute('aria-label') || null,
      aria_labelledby: el.getAttribute('aria-labelledby') || null,
      aria_controls: el.getAttribute('aria-controls') || null,
      label: labelText(el),
      title: el.getAttribute('title') || null,
      alt: el.getAttribute('alt') || null,
      class_name: el.getAttribute('class') || null,
      placeholder: el.getAttribute('placeholder') || null,
      href: el.getAttribute('href') || null,
      text: sensitive ? (rawValue ? '***' : '') : visibleText,
      value: sensitive ? (rawValue ? '***' : '') : rawValue,
      masked: sensitive,
      checked,
      selected: tag === 'option' ? !!el.selected : null,
      disabled: !!el.disabled,
      readonly: !!el.readOnly,
      required: !!el.required,
      visible: rect.width > 0 && rect.height > 0,
      in_viewport: rect.bottom > 0 && rect.top < window.innerHeight,
      form_key: formKey(el),
      accept: el.getAttribute('accept') || null,
      multiple: !!el.multiple,
      pattern: el.getAttribute('pattern') || null,
      min: el.getAttribute('min') || null,
      max: el.getAttribute('max') || null,
      step: el.getAttribute('step') || null,
      minlength: el.getAttribute('minlength') || null,
      maxlength: el.getAttribute('maxlength') || null,
      autocomplete: el.getAttribute('autocomplete') || null,
      options: tag === 'select' ? Array.from(el.options).map(option) : [],
      path: selectorOf(el),
      shadow_path: shadowPathOf(el),
    };
  });

  const textFound = deepQueryAll(textSelectors);
  const text_blocks = textFound.nodes
    .map((el, order) => {
      const tag = el.tagName.toLowerCase();
      const text = (el.innerText || '').trim().replace(/\s+/g, ' ');
      if (!text) return null;
      return {
        tag,
        text,
        order,
        level: /^h[1-6]$/.test(tag) ? parseInt(tag[1], 10) : null,
        rowspan: el.rowSpan || null,
        colspan: el.colSpan || null,
        shadow_path: shadowPathOf(el),
      };
    })
    .filter(Boolean);

  return {
    title: document.title,
    url: location.href,
    ready_state: document.readyState,
    body: !!document.body,
    text_blocks,
    elements,
    forms,
    shadow_open: found.shadowOpen,
    shadow_closed: 0,
  };
}
