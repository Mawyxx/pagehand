() => {
  document.querySelectorAll('[data-pagehand-id]').forEach((el) => el.removeAttribute('data-pagehand-id'));

  const cssEscape = (value) => {
    if (window.CSS && CSS.escape) return CSS.escape(value);
    return String(value).replace(/[^a-zA-Z0-9_-]/g, (ch) => '\\' + ch);
  };

  const cssPath = (el) => {
    if (el.id) return '#' + cssEscape(el.id);
    const testid = el.getAttribute('data-testid') || el.getAttribute('data-test');
    if (testid) return '[data-testid="' + testid.replace(/"/g, '\\"') + '"]';
    if (el.getAttribute('name')) {
      return el.tagName.toLowerCase() + '[name="' + el.getAttribute('name').replace(/"/g, '\\"') + '"]';
    }
    const parts = [];
    let node = el;
    while (node && node.nodeType === 1) {
      let part = node.tagName.toLowerCase();
      const parent = node.parentElement;
      if (parent) {
        const siblings = Array.from(parent.children).filter((child) => child.tagName === node.tagName);
        if (siblings.length > 1) part += ':nth-of-type(' + (siblings.indexOf(node) + 1) + ')';
      }
      parts.unshift(part);
      if (node.id) {
        parts[0] = '#' + cssEscape(node.id);
        break;
      }
      node = parent;
    }
    return parts.join(' > ');
  };

  const formIndex = new Map(Array.from(document.forms).map((form, index) => [form, index + 1]));
  const formKey = (el) => {
    const form = el.form || (el.getAttribute('form') ? document.getElementById(el.getAttribute('form')) : null);
    if (!form) return null;
    return form.id || form.getAttribute('name') || ('form_' + (formIndex.get(form) || 1));
  };

  const labelText = (el) => {
    const labels = el.labels ? Array.from(el.labels).map((label) => (label.innerText || '').trim()).filter(Boolean) : [];
    if (labels.length) return labels.join(' ');
    const aria = el.getAttribute('aria-label');
    if (aria) return aria.trim();
    const labelledby = el.getAttribute('aria-labelledby');
    if (labelledby) {
      return labelledby
        .split(/\s+/)
        .map((id) => {
          const node = document.getElementById(id);
          return node ? (node.innerText || '').trim() : '';
        })
        .filter(Boolean)
        .join(' ');
    }
    return '';
  };

  const option = (item) => ({
    value: item.value,
    label: (item.text || '').trim(),
    disabled: !!item.disabled,
    selected: !!item.selected,
  });

  const forms = Array.from(document.forms).map((form, index) => ({
    key: form.id || form.getAttribute('name') || ('form_' + (index + 1)),
    id: form.id || null,
    name: form.getAttribute('name') || null,
    action: form.getAttribute('action') || null,
    method: form.getAttribute('method') || null,
    enctype: form.getAttribute('enctype') || null,
    novalidate: !!form.noValidate,
  }));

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
  ].join(',');

  const elements = Array.from(document.querySelectorAll(interactive)).map((el, index) => {
    const rect = el.getBoundingClientRect();
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute('type') || '').toLowerCase();
    const isPassword = type === 'password';
    const rawValue = tag === 'select' || tag === 'input' || tag === 'textarea' ? el.value : null;
    const value = isPassword ? (rawValue ? '***' : '') : rawValue;
    const checked = type === 'checkbox' || type === 'radio' ? !!el.checked : null;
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
      placeholder: el.getAttribute('placeholder') || null,
      href: el.getAttribute('href') || null,
      text: (el.innerText || el.value || '').trim().slice(0, 500),
      value: value,
      masked: isPassword,
      checked: checked,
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
      path: cssPath(el),
      occurrence: index,
    };
  });

  const textSelectors = 'h1,h2,h3,h4,h5,h6,p,li,blockquote,pre,code,label,caption,td,th,small';
  const text_blocks = Array.from(document.querySelectorAll(textSelectors))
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
  };
}
