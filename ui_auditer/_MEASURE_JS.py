def _MEASURE_JS():
    return r"""() => {

            // 1. COLORS
            const colors = new Set();
            document.querySelectorAll('body *').forEach(el => {
                const s = getComputedStyle(el);
                const bg = s.backgroundColor;
                if (bg && bg !== 'rgba(0, 0, 0, 0)') colors.add(bg);
                const color = s.color;
                if (color) colors.add(color);
                const border = s.borderColor;
                if (border && border !== 'rgba(0, 0, 0, 0)') colors.add(border);
            });

            // 1b. CONTRAST PAIRS — text colour vs effective background.
            // The ratio is computed in Python (contrast.py) so it is testable.
            const parseColor = (c) => {
                const m = (c || '').match(/rgba?\(([^)]+)\)/);
                if (!m) return null;
                const p = m[1].split(/[,\s\/]+/).filter(Boolean).map(parseFloat);
                if (p.length < 3 || p.some(isNaN)) return null;
                return [p[0], p[1], p[2], p.length > 3 ? p[3] : 1];
            };
            const over = (fg, bg) => {
                const a = fg[3];
                if (a >= 0.999) return fg;
                return [
                    fg[0] * a + bg[0] * (1 - a),
                    fg[1] * a + bg[1] * (1 - a),
                    fg[2] * a + bg[2] * (1 - a),
                    1,
                ];
            };
            const toCss = (c) => 'rgba(' + Math.round(c[0]) + ', ' + Math.round(c[1]) + ', '
                + Math.round(c[2]) + ', ' + c[3] + ')';
            const effectiveBg = (el) => {
                let acc = null;
                let cur = el;
                while (cur) {
                    const c = parseColor(getComputedStyle(cur).backgroundColor);
                    if (c && c[3] > 0) {
                        acc = acc ? over(acc, c) : c;
                        if (acc[3] >= 0.999) return toCss(acc);
                    }
                    cur = cur.parentElement;
                }
                return acc ? toCss(over(acc, [255, 255, 255, 1])) : 'rgba(255, 255, 255, 1)';
            };
            const contrastPairs = [];
            const contrastByKey = new Map();
            // Short, readable path to the element, so a finding can name it.
            const cssPath = (el) => {
                const parts = [];
                let cur = el;
                let depth = 0;
                while (cur && cur.nodeType === 1 && depth < 3) {
                    let part = cur.tagName.toLowerCase();
                    if (cur.id) { parts.unshift(part + '#' + cur.id); break; }
                    const raw = typeof cur.className === 'string' ? cur.className.trim() : '';
                    const cls = raw ? raw.split(/\s+/).filter(Boolean).slice(0, 2) : [];
                    if (cls.length) part += '.' + cls.join('.');
                    const parent = cur.parentElement;
                    if (parent) {
                        const same = Array.from(parent.children)
                            .filter(c => c.tagName === cur.tagName);
                        if (same.length > 1) {
                            part += ':nth-of-type(' + (same.indexOf(cur) + 1) + ')';
                        }
                    }
                    parts.unshift(part);
                    cur = parent;
                    depth++;
                }
                return parts.join(' > ') || el.tagName.toLowerCase();
            };
            const textWalker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
            let textNode;
            while ((textNode = textWalker.nextNode()) && contrastByKey.size < 500) {
                const value = (textNode.nodeValue || '').trim();
                if (value.length < 3) continue;
                const el = textNode.parentElement;
                if (!el) continue;
                const tag = el.tagName;
                if (tag === 'SCRIPT' || tag === 'STYLE' || tag === 'NOSCRIPT'
                    || tag === 'TEMPLATE') continue;
                const style = getComputedStyle(el);
                if (style.display === 'none' || style.visibility === 'hidden'
                    || parseFloat(style.opacity) === 0) continue;
                const fg = style.color;
                const bg = effectiveBg(el);
                const sizePx = parseFloat(style.fontSize) || 16;
                const bold = (parseInt(style.fontWeight, 10) || 400) >= 700;
                const key = fg + '|' + bg + '|' + sizePx + '|' + bold;
                const existing = contrastByKey.get(key);
                if (existing) {
                    if (existing[4].length < 3) existing[4].push(cssPath(el));
                    continue;
                }
                const sample = [fg, bg, sizePx, bold, [cssPath(el)]];
                contrastByKey.set(key, sample);
                contrastPairs.push(sample);
            }

            // 2. FONTS
            const fonts = new Set();
            document.querySelectorAll('body *').forEach(el => {
                const family = getComputedStyle(el).fontFamily;
                if (family) {
                    const first = family.split(',')[0].replace(/['"]/g, '').trim();
                    if (first) fonts.add(first);
                }
            });

            // 3. FONT SIZES — weighted by visible character count
            const fontSizeWeights = {};
            document.querySelectorAll('body *').forEach(el => {
                let own = '';
                for (const child of el.childNodes) {
                    if (child.nodeType === 3) own += child.nodeValue;
                }
                const text = own.trim();
                if (text.length < 2 || el.offsetParent === null) return;
                const style = getComputedStyle(el);
                if (style.visibility === 'hidden' || parseFloat(style.opacity) === 0) return;
                const size = style.fontSize;
                fontSizeWeights[size] = (fontSizeWeights[size] || 0) + text.length;
            });
            const fontSizes = Object.keys(fontSizeWeights);

            // 4. DARK MODE — root first, body second, color-scheme as fallback
            const alphaOf = (c) => {
                const m = (c || '').match(/rgba?\(([^)]+)\)/);
                if (!m) return 0;
                const p = m[1].split(/[,\s\/]+/).filter(Boolean).map(parseFloat);
                return p.length > 3 ? p[3] : 1;
            };
            const htmlBg = getComputedStyle(document.documentElement).backgroundColor;
            const bodyBg = getComputedStyle(document.body).backgroundColor;
            const pageBg = alphaOf(htmlBg) > 0 ? htmlBg
                : (alphaOf(bodyBg) > 0 ? bodyBg : 'rgb(255, 255, 255)');
            const rgb = pageBg.match(/\d+/g) || [];
            const brightness = rgb.length >= 3
                ? (0.2126 * parseInt(rgb[0]) + 0.7152 * parseInt(rgb[1])
                   + 0.0722 * parseInt(rgb[2])) / 255
                : 1;
            const schemeHint = getComputedStyle(document.documentElement).colorScheme || '';
            const isDark = brightness < 0.35
                || (alphaOf(htmlBg) === 0 && alphaOf(bodyBg) === 0
                    && /\bdark\b/.test(schemeHint));

            // 5. ANIMATIONS
            // A CSS transition is a hover/focus style, not motion the user
            // sees, so it no longer counts. Only running animations and
            // declared keyframe animations are treated as motion.
            let runningAnimations = 0;
            if (document.getAnimations) {
                document.getAnimations().forEach(a => {
                    if (a.playState !== 'running') return;
                    let duration = 0;
                    try {
                        const timing = a.effect && a.effect.getComputedTiming();
                        duration = timing && typeof timing.duration === 'number'
                            ? timing.duration : 0;
                    } catch (e) { duration = 0; }
                    if (duration > 100) runningAnimations++;
                });
            }
            let keyframeAnimations = 0;
            document.querySelectorAll('body *').forEach(el => {
                const s = getComputedStyle(el);
                if (s.animationName && s.animationName !== 'none'
                    && parseFloat(s.animationDuration) > 0) {
                    keyframeAnimations++;
                }
            });
            const hasAnimations = runningAnimations > 0 || keyframeAnimations > 0;

            // 6. DOM STRUCTURE
            const allElements = document.querySelectorAll('*');
            let maxDepth = 0;
            allElements.forEach(el => {
                let depth = 0;
                let parent = el.parentElement;
                while (parent) { depth++; parent = parent.parentElement; }
                if (depth > maxDepth) maxDepth = depth;
            });

            // 7. INTERACTIVE ELEMENTS
            const buttons = document.querySelectorAll(
                'button, [role="button"], input[type="submit"], input[type="button"]'
            ).length;
            const links = document.querySelectorAll('a[href]').length;
            const inputs = document.querySelectorAll(
                'input:not([type="submit"]):not([type="button"]):not([type="hidden"]), textarea, select'
            ).length;

            // 8. TEXT DENSITY
            // Measured from text-node line boxes, so nested elements cannot be
            // counted twice, clipped to the viewport and capped at 1.0.
            const bodyRect = document.body.getBoundingClientRect();
            const pageArea = Math.max(1, bodyRect.width * bodyRect.height);
            let textArea = 0;
            const densityWalker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
            let densityNode;
            while ((densityNode = densityWalker.nextNode())) {
                const value = (densityNode.nodeValue || '').trim();
                if (value.length < 2) continue;
                const el = densityNode.parentElement;
                if (!el) continue;
                const tag = el.tagName;
                if (tag === 'SCRIPT' || tag === 'STYLE' || tag === 'NOSCRIPT'
                    || tag === 'TEMPLATE') continue;
                const style = getComputedStyle(el);
                if (style.display === 'none' || style.visibility === 'hidden'
                    || parseFloat(style.opacity) === 0) continue;
                const range = document.createRange();
                range.selectNodeContents(densityNode);
                const rects = range.getClientRects();
                for (let i = 0; i < rects.length; i++) {
                    const r = rects[i];
                    if (r.width <= 0 || r.height <= 0) continue;
                    if (r.bottom < 0 || r.top > window.innerHeight) continue;
                    textArea += r.width * r.height;
                }
            }
            const textDensity = Math.min(1, textArea / pageArea);

            // 9. LONGEST TEXT BLOCK — proxy for a wall of text
            let longestTextBlock = 0;
            const blockWalker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
            let blockNode;
            while ((blockNode = blockWalker.nextNode())) {
                const tag = blockNode.parentElement ? blockNode.parentElement.tagName : '';
                if (tag === 'SCRIPT' || tag === 'STYLE' || tag === 'NOSCRIPT'
                    || tag === 'TEMPLATE') continue;
                const value = (blockNode.nodeValue || '').trim();
                if (value.length > longestTextBlock) longestTextBlock = value.length;
            }

            // 10. SCROLL DEPTH — proxy for an endlessly scrolling feed
            const viewportHeight = window.innerHeight || 1;
            const scrollDepthRatio = document.documentElement.scrollHeight / viewportHeight;

            // 11. BLOCKING OVERLAY — fixed/sticky layer covering half the viewport
            let blockingOverlay = false;
            const viewportArea = (window.innerWidth || 1) * viewportHeight;
            document.querySelectorAll('body *').forEach(el => {
                if (blockingOverlay) return;
                const s = getComputedStyle(el);
                if (s.position !== 'fixed' && s.position !== 'sticky') return;
                if (s.display === 'none' || s.visibility === 'hidden'
                    || parseFloat(s.opacity) === 0) return;
                const z = parseInt(s.zIndex, 10);
                if (!isNaN(z) && z < 100) return;
                const r = el.getBoundingClientRect();
                if (r.width * r.height >= 0.5 * viewportArea) blockingOverlay = true;
            });

            // 12. AUTOPLAY MEDIA
            const autoplay = new Set();
            document.querySelectorAll('video[autoplay], audio[autoplay]')
                .forEach(el => autoplay.add(el));
            document.querySelectorAll('video').forEach(v => {
                if (!v.paused && !v.ended) autoplay.add(v);
            });

            // 13. HIDDEN NAVIGATION — nav exists but is collapsed at desktop width
            let hiddenNavigation = false;
            document.querySelectorAll('nav, [role="navigation"]').forEach(el => {
                const s = getComputedStyle(el);
                if (s.display === 'none' || s.visibility === 'hidden'
                    || el.getBoundingClientRect().width === 0) hiddenNavigation = true;
            });

            // 14. SAME-ORIGIN LINKS — the crawl seed list
            const seenLinks = new Set();
            document.querySelectorAll('a[href]').forEach(a => {
                try {
                    const u = new URL(a.getAttribute('href'), location.href);
                    if (u.origin !== location.origin) return;
                    u.hash = '';
                    if (u.href === location.href) return;
                    seenLinks.add(u.href);
                } catch (e) { /* relative or malformed href */ }
            });


            // 15. ACCESSIBILITY STRUCTURE — tap-target size and landmarks.
            // Only rectangles and counts are measured here; the verdicts
            // (24x24, the inline exception, landmark structure) live in
            // a11y.py so they can be unit-tested without a browser.
            const tapTargets = [];
            const seenTargets = new Set();
            document.querySelectorAll(
                'a[href], button, input:not([type="hidden"]), select, textarea,'
                + ' [role="button"], [role="link"], [role="tab"],'
                + ' [role="checkbox"], [role="radio"], [onclick]'
            ).forEach(el => {
                if (seenTargets.has(el)) return;
                seenTargets.add(el);
                const s = getComputedStyle(el);
                if (s.display === 'none' || s.visibility === 'hidden'
                    || parseFloat(s.opacity) === 0) return;
                const r = el.getBoundingClientRect();
                if (r.width <= 0 || r.height <= 0) return;
                // 2.5.8's inline exception: a link laid out inline is sized
                // by its line box. A block or inline-block link is a real
                // target and is checked; inline links are measured, exempted.
                const inline = el.tagName === 'A' && s.display === 'inline';
                tapTargets.push({
                    selector: cssPath(el),
                    width: Math.round(r.width * 100) / 100,
                    height: Math.round(r.height * 100) / 100,
                    inline: inline,
                    x: Math.round(r.left * 100) / 100,
                    y: Math.round(r.top * 100) / 100,
                });
            });

            // Raw landmark counts: semantic tags and matching ARIA roles, with
            // an element counted once when it matches both. <header> inside an
            // article is not a banner landmark, so these are counts to report
            // rather than a verdict; a11y.py only asserts on main and nav.
            const landmarkKeys = {
                main: ['main', 'main'],
                nav: ['nav', 'navigation'],
                header: ['header', 'banner'],
                footer: ['footer', 'contentinfo'],
                aside: ['aside', 'complementary'],
                form: ['form', 'form'],
                section: ['section', 'region'],
                search: ['search', 'search'],
            };
            const landmarks = {};
            Object.keys(landmarkKeys).forEach(key => {
                const found = new Set();
                document.querySelectorAll(landmarkKeys[key][0]).forEach(el => found.add(el));
                document.querySelectorAll('[role="' + landmarkKeys[key][1] + '"]')
                    .forEach(el => found.add(el));
                landmarks[key] = found.size;
            });

            // Content outside a landmark: axe's `region` rule. Landmarks are
            // matched the way ARIA defines them, so an unlabelled <section> or
            // <form> is not a landmark. Only content-bearing elements count —
            // an element with its own text, or replaced content — and the
            // verdict is left to a11y.py.
            const LANDMARK_SELECTOR = [
                'main', 'nav', 'aside', 'header', 'footer', 'search',
                '[role="main"]', '[role="navigation"]', '[role="banner"]',
                '[role="contentinfo"]', '[role="complementary"]',
                '[role="search"]',
                'section[aria-label]', 'section[aria-labelledby]',
                'form[aria-label]', 'form[aria-labelledby]',
                '[role="region"][aria-label]', '[role="region"][aria-labelledby]',
                '[role="form"][aria-label]', '[role="form"][aria-labelledby]',
            ].join(',');
            const CONTENT_TAGS = new Set([
                'IMG', 'SVG', 'VIDEO', 'AUDIO', 'CANVAS', 'IFRAME', 'PICTURE',
                'OBJECT', 'EMBED', 'INPUT', 'SELECT', 'TEXTAREA', 'BUTTON',
            ]);
            const outsideLandmarks = [];
            document.body.querySelectorAll('*').forEach(el => {
                // closest() also matches the element itself, so a landmark is
                // never reported as being outside itself.
                if (el.closest(LANDMARK_SELECTOR)) return;
                const s = getComputedStyle(el);
                if (s.display === 'none' || s.visibility === 'hidden'
                    || parseFloat(s.opacity) === 0) return;
                const r = el.getBoundingClientRect();
                if (r.width <= 0 || r.height <= 0) return;
                const hasText = Array.from(el.childNodes).some(
                    n => n.nodeType === 3 && n.textContent.trim()
                );
                if (!hasText && !CONTENT_TAGS.has(el.tagName)) return;
                outsideLandmarks.push({
                    selector: cssPath(el),
                    tag: el.tagName.toLowerCase(),
                    text: hasText ? el.textContent.trim().slice(0, 80) : '',
                });
            });
            return {
                colors:         [...colors],
                contrast_pairs: contrastPairs,
                fonts:          [...fonts],
                font_sizes:     [...fontSizes],
                font_size_weights: fontSizeWeights,
                is_dark_mode:   isDark,
                has_animations: hasAnimations,
                running_animations: runningAnimations,
                keyframe_animations: keyframeAnimations,
                total_elements: allElements.length,
                max_dom_depth:  maxDepth,
                buttons_count:  buttons,
                links_count:    links,
                inputs_count:   inputs,
                text_density:   textDensity,
                longest_text_block: longestTextBlock,
                scroll_depth_ratio: scrollDepthRatio,
                blocking_overlay: blockingOverlay,
                autoplay_media: autoplay.size,
                hidden_navigation: hiddenNavigation,
                same_origin_links: [...seenLinks].slice(0, 100),
                tap_targets:   tapTargets.slice(0, 200),
                landmarks:     landmarks,
                outside_landmarks: outsideLandmarks.slice(0, 50),
            };
        }"""