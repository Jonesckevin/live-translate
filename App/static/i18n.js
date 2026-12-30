/* Live Translate - interface language (i18n) engine.
 *
 * Translations are keyed by the English source string, so static markup,
 * JS-generated UI and toast messages can all be translated without changing
 * every call site. The locale tables live in i18n-data.js
 * (window.LTI18N_LOCALES). The selected language is stored per browser in
 * localStorage and shared by every Live Translate edition.
 */
(function () {
    'use strict';

    var STORAGE_KEY = 'lt_ui_language';

    var LANGUAGES = [
        { code: 'en', nativeName: 'English', dir: 'ltr' },
        { code: 'es', nativeName: 'Español', dir: 'ltr' },
        { code: 'fr', nativeName: 'Français', dir: 'ltr' },
        { code: 'de', nativeName: 'Deutsch', dir: 'ltr' },
        { code: 'pt', nativeName: 'Português', dir: 'ltr' },
        { code: 'it', nativeName: 'Italiano', dir: 'ltr' },
        { code: 'ru', nativeName: 'Русский', dir: 'ltr' },
        { code: 'uk', nativeName: 'Українська', dir: 'ltr' },
        { code: 'zh', nativeName: '简体中文', dir: 'ltr' },
        { code: 'ja', nativeName: '日本語', dir: 'ltr' },
        { code: 'ko', nativeName: '한국어', dir: 'ltr' },
        { code: 'ar', nativeName: 'العربية', dir: 'rtl' },
        { code: 'hi', nativeName: 'हिन्दी', dir: 'ltr' }
    ];

    var LANG_BY_CODE = {};
    LANGUAGES.forEach(function (lang) { LANG_BY_CODE[lang.code] = lang; });

    var LOCALES = window.LTI18N_LOCALES || {};
    var currentLanguage = 'en';
    var observer = null;
    var translating = false;

    var ATTRS = ['placeholder', 'title', 'aria-label', 'alt'];

    // User-generated content and language-name selectors must never be
    // rewritten. The rest of the DOM is fair game.
    var SKIP_TAGS = { SCRIPT: 1, STYLE: 1, NOSCRIPT: 1, TEXTAREA: 1, CODE: 1, PRE: 1 };
    var SKIP_SELECTOR = [
        '[data-no-i18n]',
        '[contenteditable="true"]',
        '.msg-text',
        '.msg-phonetic',
        '.msg-editor',
        '.session-msg .source',
        '.session-msg .translation',
        '.session-item-title',
        '.session-item-meta',
        '.glossary-item-name',
        '.glossary-item-meta',
        '.speaker-chip',
        '.speaker-chip-input',
        '.ui-language-picker',
        'select.conv-lang-select',
        'select#keyboardLayout',
        'select#glossarySourceLang',
        'select#glossaryTargetLang'
    ].join(',');

    var LANGUAGE_ICON_SVG =
        '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" ' +
        'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">' +
        '<path d="M4 5h9"/><path d="M8.5 3v2"/>' +
        '<path d="M6 5c0 3.2 1.8 5.8 4.5 7.5"/><path d="M11 5c-.4 2.8-2 5.4-4.5 7"/>' +
        '<path d="M14 20l3.5-9 3.5 9"/><path d="M15.3 17h4.4"/></svg>';

    var CHEVRON_SVG =
        '<svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" ' +
        'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">' +
        '<path d="M6 9l6 6 6-6"/></svg>';

    var CHECK_SVG =
        '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" ' +
        'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">' +
        '<path d="M4 12.5l5 5L20 6.5"/></svg>';

    function iconMarkup(name, size, fallback) {
        if (window.Icons && typeof window.Icons.svg === 'function') {
            var markup = window.Icons.svg(name, { size: size });
            if (markup) return markup;
        }
        return fallback;
    }

    function languageIconMarkup() {
        return iconMarkup('language', 16, LANGUAGE_ICON_SVG);
    }

    function chevronMarkup() {
        return iconMarkup('chevronDown', 12, CHEVRON_SVG);
    }

    function checkMarkup() {
        return iconMarkup('check', 14, CHECK_SVG);
    }

    var PICKER_STYLES = [
        '.ui-language-picker{position:relative;display:inline-flex;font-family:inherit;',
        'font-size:.82rem;line-height:1.2;}',
        '.ui-language-trigger{display:inline-flex;align-items:center;gap:8px;min-height:36px;padding:0 10px;',
        'background:var(--bg-tertiary,#1e2430);border:1px solid var(--border-color,#2a3140);',
        'border-radius:var(--radius-md,8px);color:var(--text-primary,#e7eaf0);font:inherit;',
        'font-size:.82rem;line-height:1.2;cursor:pointer;white-space:nowrap;',
        'transition:border-color 150ms ease,background-color 150ms ease;}',
        '.ui-language-trigger:hover{border-color:var(--border-hover,#3b4558);background:var(--bg-hover,#242a38);}',
        '.ui-language-trigger:focus-visible,.ui-language-picker.open .ui-language-trigger{',
        'outline:0;border-color:var(--accent-primary,#8b5cf6);',
        'box-shadow:0 0 0 2px var(--accent-soft,rgba(139,92,246,.18));}',
        '.ui-language-icon{display:inline-flex;align-items:center;justify-content:center;flex:0 0 auto;',
        'color:var(--text-secondary,#9aa4b5);}',
        '.ui-language-icon svg{display:block;width:16px;height:16px;}',
        '.ui-language-value{flex:1 1 auto;min-width:0;max-width:8.5rem;overflow:hidden;text-overflow:ellipsis;',
        'white-space:nowrap;text-align:left;}',
        '.ui-language-caret{display:inline-flex;align-items:center;justify-content:center;flex:0 0 auto;',
        'color:var(--text-secondary,#9aa4b5);transition:transform 150ms ease;}',
        '.ui-language-picker.open .ui-language-caret{transform:rotate(180deg);}',
        '.ui-language-picker.open{position:relative;z-index:2100;}',
        '.ui-language-menu{position:absolute;top:calc(100% + 6px);right:0;left:auto;',
        'display:none;min-width:100%;width:max-content;max-width:min(18rem,85vw);max-height:320px;',
        'overflow-y:auto;margin:0;padding:6px;list-style:none;box-sizing:border-box;',
        'background:var(--bg-tertiary,#1e2430);border:1px solid var(--border-color,#2a3140);',
        'border-radius:var(--radius-md,8px);box-shadow:0 10px 28px rgba(0,0,0,.45);}',
        '.ui-language-picker.open .ui-language-menu{display:block;}',
        '.ui-language-menu:focus,.ui-language-option:focus{outline:none;}',
        '.ui-language-option{display:flex;align-items:center;justify-content:space-between;gap:14px;',
        'padding:8px 12px;border-radius:6px;color:var(--text-primary,#e7eaf0);font-size:.85rem;',
        'line-height:1.35;white-space:nowrap;cursor:pointer;transition:background-color 120ms ease;}',
        '.ui-language-option:hover,.ui-language-option.is-active{background:var(--bg-hover,#2a3140);}',
        '.ui-language-option[aria-selected="true"]{color:var(--accent-secondary,#a78bfa);font-weight:600;}',
        '.ui-language-check{display:inline-flex;align-items:center;justify-content:center;flex:0 0 auto;',
        'color:var(--accent-secondary,#a78bfa);opacity:0;}',
        '.ui-language-option[aria-selected="true"] .ui-language-check{opacity:1;}',
        '.setting-row .ui-language-picker{margin-left:auto;}',
        '.docs-topbar,.admin-topbar{gap:12px;}',
        '.docs-topbar .ui-language-picker,.admin-topbar .ui-language-picker{margin-left:auto;}',
        'html[dir="rtl"] .ui-language-menu{right:auto;left:0;}',
        '.ui-language-picker-list{display:block;width:100%;}',
        '.ui-language-list{display:flex;flex-wrap:wrap;gap:6px;width:100%;}',
        '.ui-language-chip{display:inline-flex;align-items:center;justify-content:center;gap:6px;min-height:32px;',
        'padding:5px 11px;background:var(--bg-tertiary,#1e2430);border:1px solid var(--border-color,#2a3140);',
        'border-radius:var(--radius-md,8px);color:var(--text-primary,#e7eaf0);font:inherit;font-size:.82rem;',
        'line-height:1.25;cursor:pointer;white-space:nowrap;',
        'transition:border-color 140ms ease,background-color 140ms ease,color 140ms ease;}',
        '.ui-language-chip:hover{border-color:var(--border-hover,#3b4558);background:var(--bg-hover,#242a38);}',
        '.ui-language-chip:focus-visible{outline:2px solid var(--accent-primary,#8b5cf6);outline-offset:2px;}',
        '.ui-language-chip[aria-pressed="true"]{background:var(--accent-soft,rgba(139,92,246,.14));',
        'border-color:var(--accent-primary,#8b5cf6);color:var(--accent-secondary,#a78bfa);font-weight:600;}',
        '@media (max-width:560px){.header-right{gap:8px;}',
        '.header-right .ui-language-trigger{padding:0 6px;gap:4px;}',
        '.header-right .ui-language-value{max-width:3.5rem;}}'
    ].join('');

    function collapse(value) {
        return String(value == null ? '' : value).replace(/\s+/g, ' ').trim();
    }

    function lookup(text) {
        if (currentLanguage === 'en') return null;
        var table = LOCALES[currentLanguage];
        if (!table) return null;
        var key = collapse(text);
        if (!key) return null;
        var value = table[key];
        return typeof value === 'string' && value.trim() ? value : null;
    }

    function t(text, vars) {
        var key = collapse(text);
        var out = lookup(key);
        if (out == null) out = key;
        if (vars && typeof vars === 'object') {
            out = out.replace(/\{(\w+)\}/g, function (match, name) {
                return Object.prototype.hasOwnProperty.call(vars, name) ? String(vars[name]) : match;
            });
        }
        return out;
    }

    function shouldSkip(el) {
        if (!el || el.nodeType !== 1) return false;
        if (SKIP_TAGS[el.tagName]) return true;
        if (el.isContentEditable) return true;
        return !!(el.closest && el.closest(SKIP_SELECTOR));
    }

    function translateTextNode(node) {
        if (!node || node.nodeType !== 3) return;
        var raw = node.nodeValue;
        if (!raw || !raw.trim()) return;

        var source = node.__ltI18nSource;
        var applied = node.__ltI18nApplied;
        var originalRaw = node.__ltI18nRaw;
        var english;

        if (applied !== undefined && raw === applied && source !== undefined) {
            english = source;
            if (originalRaw === undefined) originalRaw = raw;
        } else {
            english = collapse(raw);
            originalRaw = raw;
            node.__ltI18nSource = english;
            node.__ltI18nRaw = originalRaw;
        }

        if (!english || !/[A-Za-z]/.test(english)) {
            node.__ltI18nApplied = raw;
            return;
        }

        var translated = lookup(english);
        var out;
        if (translated != null) {
            var lead = originalRaw.slice(0, originalRaw.length - originalRaw.trimStart().length);
            var trail = originalRaw.slice(originalRaw.trimEnd().length);
            out = lead + translated + trail;
        } else {
            out = originalRaw;
        }
        if (out !== raw) node.nodeValue = out;
        node.__ltI18nApplied = out;
    }

    function translateAttributes(el) {
        if (!el || el.nodeType !== 1) return;
        var state = el.__ltI18nAttrs || (el.__ltI18nAttrs = {});
        for (var i = 0; i < ATTRS.length; i++) {
            var attr = ATTRS[i];
            if (!el.hasAttribute(attr)) continue;
            var raw = el.getAttribute(attr);
            if (!raw) continue;
            var rec = state[attr];
            var source;
            var originalRaw;
            if (rec && raw === rec.applied) {
                source = rec.source;
                originalRaw = rec.raw;
            } else {
                source = collapse(raw);
                originalRaw = raw;
            }
            var translated = lookup(source);
            var out = translated != null ? translated : originalRaw;
            if (out !== raw) el.setAttribute(attr, out);
            state[attr] = { source: source, raw: originalRaw, applied: out };
        }
    }

    function translateExplicitKeys(el) {
        if (!el || el.nodeType !== 1) return;
        var key = el.getAttribute('data-i18n');
        if (key && !el.children.length) {
            var value = t(key);
            if (el.textContent !== value) el.textContent = value;
        }
        var pairs = [
            ['data-i18n-placeholder', 'placeholder'],
            ['data-i18n-title', 'title'],
            ['data-i18n-aria-label', 'aria-label'],
            ['data-i18n-alt', 'alt']
        ];
        for (var i = 0; i < pairs.length; i++) {
            var attrKey = el.getAttribute(pairs[i][0]);
            if (!attrKey) continue;
            var attrValue = t(attrKey);
            if (el.getAttribute(pairs[i][1]) !== attrValue) el.setAttribute(pairs[i][1], attrValue);
        }
    }

    function translateNode(root) {
        if (!root) return;
        if (root.nodeType === 3) {
            var parent = root.parentElement;
            if (!parent || !shouldSkip(parent)) translateTextNode(root);
            return;
        }
        if (root.nodeType !== 1) return;
        translateAttributes(root);
        if (shouldSkip(root)) return;
        translateExplicitKeys(root);
        for (var child = root.firstChild; child; child = child.nextSibling) {
            if (child.nodeType === 3) translateTextNode(child);
            else if (child.nodeType === 1) translateNode(child);
        }
    }

    function translateAll() {
        if (observer) observer.disconnect();
        try {
            translateNode(document.documentElement);
        } finally {
            if (observer && document.body) {
                observer.observe(document.body, {
                    childList: true,
                    subtree: true,
                    characterData: true,
                    attributes: true,
                    attributeFilter: ATTRS
                });
            }
        }
    }

    function onMutations(mutations) {
        if (translating) return;
        translating = true;
        try {
            for (var i = 0; i < mutations.length; i++) {
                var m = mutations[i];
                if (m.type === 'childList') {
                    for (var j = 0; j < m.addedNodes.length; j++) {
                        var node = m.addedNodes[j];
                        if (node.nodeType === 3) {
                            var parent = node.parentElement;
                            if (!parent || !shouldSkip(parent)) translateTextNode(node);
                        } else if (node.nodeType === 1) {
                            translateNode(node);
                        }
                    }
                } else if (m.type === 'characterData') {
                    var el = m.target.parentElement;
                    if (!el || !shouldSkip(el)) translateTextNode(m.target);
                } else if (m.type === 'attributes') {
                    if (m.target && m.target.nodeType === 1 && !shouldSkip(m.target)) {
                        translateAttributes(m.target);
                    }
                }
            }
        } finally {
            translating = false;
            if (observer) observer.takeRecords();
        }
    }

    function startObserver() {
        if (observer || !document.body || typeof MutationObserver === 'undefined') return;
        observer = new MutationObserver(onMutations);
        observer.observe(document.body, {
            childList: true,
            subtree: true,
            characterData: true,
            attributes: true,
            attributeFilter: ATTRS
        });
    }

    function injectStyles() {
        if (document.getElementById('lt-i18n-styles')) return;
        var style = document.createElement('style');
        style.id = 'lt-i18n-styles';
        style.textContent = PICKER_STYLES;
        (document.head || document.documentElement).appendChild(style);
    }

    var pickerSeq = 0;

    function buildMenu(wrap, menu) {
        if (menu.children.length === LANGUAGES.length) return;
        menu.textContent = '';
        LANGUAGES.forEach(function (lang) {
            var item = document.createElement('li');
            item.className = 'ui-language-option';
            item.setAttribute('role', 'option');
            item.setAttribute('tabindex', '-1');
            item.setAttribute('data-lang', lang.code);
            item.id = menu.id + '-' + lang.code;
            item.setAttribute('aria-selected', lang.code === currentLanguage ? 'true' : 'false');
            var label = document.createElement('span');
            label.className = 'ui-language-option-label';
            label.textContent = lang.nativeName;
            label.lang = lang.code;
            label.dir = lang.dir;
            var check = document.createElement('span');
            check.className = 'ui-language-check';
            check.setAttribute('aria-hidden', 'true');
            check.innerHTML = checkMarkup();
            item.appendChild(label);
            item.appendChild(check);
            menu.appendChild(item);
        });
    }

    function getOptionItems(wrap) {
        var menu = wrap.querySelector('.ui-language-menu');
        if (!menu) return [];
        return Array.prototype.slice.call(menu.querySelectorAll('.ui-language-option'));
    }

    function setActiveOption(wrap, index) {
        var items = getOptionItems(wrap);
        if (!items.length) return;
        var next = ((index % items.length) + items.length) % items.length;
        wrap.__ltActiveIndex = next;
        items.forEach(function (item, i) {
            item.classList.toggle('is-active', i === next);
        });
        var trigger = wrap.querySelector('.ui-language-trigger');
        if (trigger) trigger.setAttribute('aria-activedescendant', items[next].id);
        if (items[next].scrollIntoView) items[next].scrollIntoView({ block: 'nearest' });
    }

    function closePicker(wrap, focusTrigger) {
        if (!wrap) return;
        wrap.classList.remove('open');
        var trigger = wrap.querySelector('.ui-language-trigger');
        if (trigger) {
            trigger.setAttribute('aria-expanded', 'false');
            trigger.removeAttribute('aria-activedescendant');
        }
        var active = wrap.querySelectorAll('.ui-language-option.is-active');
        for (var i = 0; i < active.length; i++) active[i].classList.remove('is-active');
        if (focusTrigger && trigger) trigger.focus();
    }

    function closeAllPickers(except) {
        var open = document.querySelectorAll('.ui-language-picker.open');
        for (var i = 0; i < open.length; i++) {
            if (open[i] !== except) closePicker(open[i], false);
        }
    }

    function openPicker(wrap) {
        closeAllPickers(wrap);
        var trigger = wrap.querySelector('.ui-language-trigger');
        if (!trigger) return;
        wrap.classList.add('open');
        trigger.setAttribute('aria-expanded', 'true');
        var index = 0;
        for (var i = 0; i < LANGUAGES.length; i++) {
            if (LANGUAGES[i].code === currentLanguage) { index = i; break; }
        }
        setActiveOption(wrap, index);
    }

    function chooseOption(wrap, code) {
        closePicker(wrap, true);
        if (code !== currentLanguage) {
            setLanguage(code);
        } else {
            updatePickerLabels();
        }
    }

    function selectActiveOption(wrap) {
        var items = getOptionItems(wrap);
        var index = wrap.__ltActiveIndex;
        if (typeof index !== 'number' || !items[index]) return;
        chooseOption(wrap, items[index].getAttribute('data-lang'));
    }

    function wirePicker(wrap, trigger, menu) {
        trigger.addEventListener('click', function (event) {
            event.preventDefault();
            if (wrap.classList.contains('open')) closePicker(wrap, false);
            else openPicker(wrap);
        });

        trigger.addEventListener('keydown', function (event) {
            var key = event.key;
            var isOpen = wrap.classList.contains('open');
            if (key === 'ArrowDown' || key === 'ArrowUp' || key === 'Enter' || key === ' ') {
                event.preventDefault();
                if (!isOpen) {
                    openPicker(wrap);
                    if (key === 'ArrowDown' || key === 'ArrowUp') {
                        setActiveOption(wrap, (wrap.__ltActiveIndex || 0) + (key === 'ArrowDown' ? 1 : -1));
                    }
                } else if (key === 'ArrowDown') {
                    setActiveOption(wrap, (wrap.__ltActiveIndex || 0) + 1);
                } else if (key === 'ArrowUp') {
                    setActiveOption(wrap, (wrap.__ltActiveIndex || 0) - 1);
                } else {
                    selectActiveOption(wrap);
                }
                return;
            }
            if (!isOpen) return;
            if (key === 'Home') {
                event.preventDefault();
                setActiveOption(wrap, 0);
            } else if (key === 'End') {
                event.preventDefault();
                setActiveOption(wrap, LANGUAGES.length - 1);
            } else if (key === 'Escape') {
                event.preventDefault();
                event.stopPropagation();
                closePicker(wrap, true);
            } else if (key === 'Tab') {
                closePicker(wrap, false);
            }
        });

        menu.addEventListener('mousedown', function (event) {
            var item = event.target.closest ? event.target.closest('.ui-language-option') : null;
            if (item) event.preventDefault();
        });

        menu.addEventListener('click', function (event) {
            var item = event.target.closest ? event.target.closest('.ui-language-option') : null;
            if (!item) return;
            chooseOption(wrap, item.getAttribute('data-lang'));
        });

        wrap.addEventListener('keydown', function (event) {
            if (event.key === 'Escape' && wrap.classList.contains('open')) {
                event.preventDefault();
                event.stopPropagation();
                closePicker(wrap, true);
            }
        });

        menu.addEventListener('mousemove', function (event) {
            var item = event.target.closest ? event.target.closest('.ui-language-option') : null;
            if (!item) return;
            var items = getOptionItems(wrap);
            var index = items.indexOf(item);
            if (index >= 0 && index !== wrap.__ltActiveIndex) setActiveOption(wrap, index);
        });

        wrap.addEventListener('focusout', function () {
            window.setTimeout(function () {
                if (!wrap.contains(document.activeElement)) closePicker(wrap, false);
            }, 0);
        });
    }

    function createPicker() {
        var wrap = document.createElement('div');
        wrap.className = 'ui-language-picker';
        wrap.setAttribute('data-ui-language-picker', '');
        return ensurePicker(wrap);
    }

    function findAutoHost() {
        if (document.querySelector('.app-header .header-right')) {
            return document.querySelector('.app-header .header-right');
        }
        if (document.querySelector('.docs-topbar')) return document.querySelector('.docs-topbar');
        if (document.querySelector('.admin-topbar')) return document.querySelector('.admin-topbar');
        if (document.querySelector('.topbar-actions')) return document.querySelector('.topbar-actions');
        var header = document.querySelector('body > header');
        return header || null;
    }

    function isListPicker(host) {
        if (!host) return false;
        return host.getAttribute('data-ui-language-picker') === 'list' ||
            host.classList.contains('ui-language-picker-list');
    }

    function buildList(host, listEl) {
        if (listEl.children.length === LANGUAGES.length) return;
        listEl.textContent = '';
        LANGUAGES.forEach(function (lang) {
            var btn = document.createElement('button');
            btn.type = 'button';
            btn.className = 'ui-language-chip';
            btn.setAttribute('data-lang', lang.code);
            btn.setAttribute('lang', lang.code);
            btn.setAttribute('dir', lang.dir || 'ltr');
            btn.setAttribute('aria-pressed', lang.code === currentLanguage ? 'true' : 'false');
            btn.textContent = lang.nativeName;
            listEl.appendChild(btn);
        });
        if (!listEl.__ltWired) {
            listEl.__ltWired = true;
            listEl.addEventListener('click', function (event) {
                var btn = event.target && event.target.closest ? event.target.closest('.ui-language-chip') : null;
                if (!btn) return;
                setLanguage(btn.getAttribute('data-lang'));
            });
        }
    }

    function ensurePicker(host) {
        if (!host) return null;
        if (!host.classList.contains('ui-language-picker')) host.classList.add('ui-language-picker');
        if (!host.hasAttribute('data-ui-language-picker')) host.setAttribute('data-ui-language-picker', '');
        if (isListPicker(host)) {
            host.classList.add('ui-language-picker-list');
            var listEl = host.querySelector('.ui-language-list');
            if (!listEl) {
                host.textContent = '';
                listEl = document.createElement('div');
                listEl.className = 'ui-language-list';
                listEl.setAttribute('role', 'group');
                listEl.setAttribute('dir', 'ltr');
                host.appendChild(listEl);
            }
            buildList(host, listEl);
            return host;
        }
        var trigger = host.querySelector('.ui-language-trigger');
        var menu = host.querySelector('.ui-language-menu');
        if (!trigger || !menu) {
            host.textContent = '';
            trigger = document.createElement('button');
            trigger.type = 'button';
            trigger.className = 'ui-language-trigger';
            trigger.setAttribute('data-ui-language-select', '');
            trigger.setAttribute('aria-haspopup', 'listbox');
            trigger.setAttribute('aria-expanded', 'false');
            trigger.setAttribute('dir', 'ltr');
            var icon = document.createElement('span');
            icon.className = 'ui-language-icon';
            icon.setAttribute('aria-hidden', 'true');
            icon.innerHTML = languageIconMarkup();
            var value = document.createElement('span');
            value.className = 'ui-language-value';
            var caret = document.createElement('span');
            caret.className = 'ui-language-caret';
            caret.setAttribute('aria-hidden', 'true');
            caret.innerHTML = chevronMarkup();
            trigger.appendChild(icon);
            trigger.appendChild(value);
            trigger.appendChild(caret);
            menu = document.createElement('ul');
            menu.className = 'ui-language-menu';
            menu.setAttribute('role', 'listbox');
            menu.setAttribute('tabindex', '-1');
            menu.setAttribute('dir', 'ltr');
            pickerSeq += 1;
            menu.id = 'lt-language-menu-' + pickerSeq;
            trigger.setAttribute('aria-controls', menu.id);
            buildMenu(host, menu);
            host.appendChild(trigger);
            host.appendChild(menu);
            wirePicker(host, trigger, menu);
        } else {
            buildMenu(host, menu);
        }
        return host;
    }

    function updatePickerLabels() {
        var label = t('Language');
        var pickers = document.querySelectorAll('.ui-language-picker');
        var lang = LANG_BY_CODE[currentLanguage] || LANG_BY_CODE.en;
        for (var i = 0; i < pickers.length; i++) {
            var wrap = pickers[i];
            if (isListPicker(wrap)) {
                if (!wrap.querySelector('.ui-language-list')) ensurePicker(wrap);
                var listEl = wrap.querySelector('.ui-language-list');
                if (!listEl) continue;
                wrap.removeAttribute('title');
                listEl.setAttribute('aria-label', label);
                var chips = listEl.querySelectorAll('.ui-language-chip');
                for (var c = 0; c < chips.length; c++) {
                    chips[c].setAttribute('aria-pressed', chips[c].getAttribute('data-lang') === currentLanguage ? 'true' : 'false');
                }
                continue;
            }
            if (!wrap.querySelector('.ui-language-trigger')) ensurePicker(wrap);
            var trigger = wrap.querySelector('.ui-language-trigger');
            var menu = wrap.querySelector('.ui-language-menu');
            var value = wrap.querySelector('.ui-language-value');
            if (!trigger || !menu || !value) continue;
            wrap.removeAttribute('title');
            trigger.removeAttribute('title');
            trigger.setAttribute('aria-label', label + ': ' + lang.nativeName);
            menu.setAttribute('aria-label', label);
            value.textContent = lang.nativeName;
            value.lang = lang.code;
            value.dir = lang.dir;
            trigger.setAttribute('aria-expanded', wrap.classList.contains('open') ? 'true' : 'false');
            var items = getOptionItems(wrap);
            for (var j = 0; j < items.length; j++) {
                items[j].setAttribute('aria-selected', items[j].getAttribute('data-lang') === currentLanguage ? 'true' : 'false');
            }
        }
    }

    function mountPickers() {
        var hosts = Array.prototype.slice.call(document.querySelectorAll('[data-ui-language-picker]'));
        if (!hosts.length) {
            var host = findAutoHost();
            if (host) {
                var picker = createPicker();
                if (host.classList.contains('header-right')) {
                    var hamburger = host.querySelector('.hamburger-btn');
                    host.insertBefore(picker, hamburger || host.firstChild);
                } else if (host.classList.contains('docs-topbar')) {
                    var backLink = host.querySelector('a.btn-secondary');
                    host.insertBefore(picker, backLink || null);
                } else if (host.classList.contains('admin-topbar')) {
                    var right = host.querySelector('.admin-topbar-right');
                    host.insertBefore(picker, right || null);
                } else {
                    host.appendChild(picker);
                }
                hosts = [picker];
            }
        }
        hosts.forEach(ensurePicker);
        updatePickerLabels();
    }

    function applyDocumentLanguage() {
        var lang = LANG_BY_CODE[currentLanguage] || LANG_BY_CODE.en;
        var root = document.documentElement;
        if (root) {
            root.setAttribute('lang', currentLanguage);
            root.setAttribute('dir', lang.dir || 'ltr');
        }
    }

    function readStoredLanguage() {
        try {
            var stored = localStorage.getItem(STORAGE_KEY);
            if (stored && LANG_BY_CODE[stored]) return stored;
        } catch (e) { /* private mode */ }
        return 'en';
    }

    function setLanguage(code, options) {
        var next = LANG_BY_CODE[code] ? code : 'en';
        var opts = options || {};
        currentLanguage = next;
        if (opts.persist !== false) {
            try { localStorage.setItem(STORAGE_KEY, next); } catch (e) { /* private mode */ }
        }
        applyDocumentLanguage();
        translateAll();
        updatePickerLabels();
        try {
            document.dispatchEvent(new CustomEvent('lt:languagechange', { detail: { language: next } }));
        } catch (e) { /* older browsers */ }
    }

    function getLanguage() {
        return currentLanguage;
    }

    function init() {
        currentLanguage = readStoredLanguage();
        injectStyles();
        applyDocumentLanguage();
        mountPickers();
        translateAll();
        startObserver();
        updatePickerLabels();

        // Capture phase: an outside handler that stops propagation on the way up
        // (e.g. a document-level "close menus" listener) must not be able to
        // swallow clicks meant for the open menu's options.
        document.addEventListener('pointerdown', function (event) {
            var inside = event.target && event.target.closest ? event.target.closest('.ui-language-picker') : null;
            closeAllPickers(inside);
        }, true);
        window.addEventListener('resize', function () { closeAllPickers(); });

        window.addEventListener('storage', function (event) {
            if (event.key !== STORAGE_KEY) return;
            if (event.newValue && LANG_BY_CODE[event.newValue] && event.newValue !== currentLanguage) {
                setLanguage(event.newValue, { persist: false });
            }
        });
    }

    window.LTI18n = {
        languages: LANGUAGES,
        getLanguage: getLanguage,
        setLanguage: setLanguage,
        t: t,
        translate: t,
        apply: translateAll,
        mountPickers: mountPickers,
        locale: function () { return LOCALES[currentLanguage] || {}; }
    };

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();
