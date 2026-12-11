// Qedra landing page: motion and small enhancements. The page reads fully without this file.
// Everything that animates checks `motion` (false under prefers-reduced-motion).
(() => {
  const root = document.documentElement;
  const motion = root.classList.contains('motion');
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => Array.from(el.querySelectorAll(s));
  const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
  const lerp = (a, b, t) => a + (b - a) * t;
  const fine = matchMedia('(hover: hover) and (pointer: fine)').matches;

  const year = $('#year');
  if (year) year.textContent = String(new Date().getFullYear());

  /* ---------- Split headings into masked words ---------- */
  $$('[data-split]').forEach((el) => {
    const words = el.textContent.trim().split(/\s+/);
    el.setAttribute('aria-label', el.textContent.trim());
    el.textContent = '';
    words.forEach((w, i) => {
      const outer = document.createElement('span');
      outer.className = 'w';
      outer.setAttribute('aria-hidden', 'true');
      const inner = document.createElement('span');
      inner.className = 'w__i';
      inner.style.setProperty('--i', i);
      inner.textContent = w;
      outer.appendChild(inner);
      el.appendChild(outer);
      if (i < words.length - 1) el.appendChild(document.createTextNode(' '));
    });
  });

  /* ---------- Statement: words light up as you read down the page ---------- */
  const statement = $('[data-scrub]');
  const scrubWords = [];
  if (statement && motion) {
    const wrap = (node) => {
      Array.from(node.childNodes).forEach((n) => {
        if (n.nodeType === 3) {
          const frag = document.createDocumentFragment();
          n.textContent.split(/(\s+)/).forEach((part) => {
            if (!part) return;
            if (/^\s+$/.test(part)) { frag.appendChild(document.createTextNode(part)); return; }
            const s = document.createElement('span');
            s.className = 'sw';
            s.textContent = part;
            scrubWords.push(s);
            frag.appendChild(s);
          });
          n.replaceWith(frag);
        } else if (n.nodeType === 1) wrap(n);
      });
    };
    wrap(statement);
  }

  /* ---------- Code blocks: type in line by line ---------- */
  $$('pre[data-type] code').forEach((code) => {
    const lines = code.innerHTML.split('\n');
    code.innerHTML = lines.map((l, i) => `<span class="ln" style="--i:${i}">${l || ' '}</span>`).join('');
    if (motion) code.lastElementChild.insertAdjacentHTML('beforeend', '<span class="caret"></span>');
  });

  /* ---------- Reveal on scroll ---------- */
  const revealTargets = $$('.reveal, [data-split], .cut-reveal, .facts .fact, .iso, .quad, .footer__word, .card');
  const onReveal = new Map();
  if ('IntersectionObserver' in window && motion) {
    const io = new IntersectionObserver((entries) => {
      entries.forEach((e) => {
        if (!e.isIntersecting) return;
        const el = (typeof markIn === 'function') ? markIn(e.target) : e.target;
        el.classList.add('is-in');
        const fn = onReveal.get(el);
        if (fn) fn();
        io.unobserve(e.target);
      });
    }, { rootMargin: '0px 0px -12% 0px', threshold: 0.05 });
    // Panels start fully clipped, which some browsers treat as invisible: watch their section instead.
    const proxy = new Map();
    revealTargets.forEach((el) => {
      if (el.closest('.hero')) return;
      const watch = el.classList.contains('cut-reveal') ? el.parentElement : el;
      if (watch !== el) proxy.set(watch, el);
      io.observe(watch);
    });
    const markIn = (t) => proxy.get(t) || t;
  } else {
    revealTargets.forEach((el) => el.classList.add('is-in'));
  }

  /* ---------- Intro ---------- */
  const start = () => requestAnimationFrame(() => {
    root.classList.add('is-loaded');
    $('.hero__title').classList.add('is-in');
  });
  if (document.fonts && document.fonts.ready) {
    Promise.race([document.fonts.ready, new Promise((r) => setTimeout(r, 900))]).then(start);
  } else start();

  /* ---------- Nav: menu, scrolled state, hide on scroll down, progress, current section ---------- */
  const nav = $('#nav');
  const toggle = $('.nav__toggle', nav);
  const menu = $('#menu');
  const menuLinks = $$('a', menu);
  const isOpen = () => menu.classList.contains('is-open');
  const setMenu = (open, { focus = true } = {}) => {
    if (open === isOpen()) return;
    menu.classList.toggle('is-open', open);
    menu.inert = !open;
    root.classList.toggle('menu-open', open);
    nav.classList.remove('is-hidden');
    toggle.setAttribute('aria-expanded', String(open));
    toggle.setAttribute('aria-label', open ? 'Close menu' : 'Open menu');
    if (open && focus) setTimeout(() => menuLinks[0].focus({ preventScroll: true }), motion ? 450 : 0);
    if (!open && focus) toggle.focus({ preventScroll: true });
  };
  toggle.addEventListener('click', () => setMenu(!isOpen()));
  // Close first, then scroll, so the page is unlocked before it moves.
  menu.addEventListener('click', (e) => {
    const a = e.target.closest('a[href^="#"]');
    if (!a) return;
    e.preventDefault();
    setMenu(false, { focus: false });
    const target = $(a.getAttribute('href'));
    requestAnimationFrame(() => {
      if (target) target.scrollIntoView({ behavior: motion ? 'smooth' : 'auto', block: 'start' });
      history.replaceState(null, '', a.getAttribute('href'));
    });
  });
  document.addEventListener('keydown', (e) => {
    if (!isOpen()) return;
    if (e.key === 'Escape') { setMenu(false); return; }
    if (e.key !== 'Tab') return;
    // Keep focus on the toggle and the menu while it is open
    const items = [toggle, ...menuLinks];
    const i = items.indexOf(document.activeElement);
    if (e.shiftKey && i <= 0) { e.preventDefault(); items[items.length - 1].focus(); }
    else if (!e.shiftKey && i === items.length - 1) { e.preventDefault(); items[0].focus(); }
  });
  matchMedia('(min-width: 901px)').addEventListener('change', (e) => { if (e.matches) setMenu(false, { focus: false }); });

  const progress = $('#progress');
  const navLinks = $$('.nav__links a');
  const sections = navLinks.map((a) => $(a.getAttribute('href'))).filter(Boolean);

  /* ---------- Hero: 3D mark (layers, drift, pointer tilt) and parallax ---------- */
  const hero = $('.hero');
  const body = $('#mark3d');
  if (body) {
    const DEPTH = 26;
    const frag = document.createDocumentFragment();
    for (let i = 0; i < DEPTH; i++) {
      const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
      svg.setAttribute('class', 'mark3d__layer');
      const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
      use.setAttribute('href', '#q');
      svg.appendChild(use);
      const shade = Math.round(10 + (1 - i / DEPTH) * 14);
      svg.style.transform = `translateZ(${13 - i}px)`;
      svg.style.fill = `rgb(${shade}, ${shade + 2}, ${shade + 5})`;
      frag.appendChild(svg);
    }
    body.insertBefore(frag, body.firstChild);
  }
  const depthEls = $$('[data-depth]', hero);
  const pointer = { x: 0, y: 0, tx: 0, ty: 0 };
  if (fine && motion) {
    hero.addEventListener('pointermove', (e) => {
      const r = hero.getBoundingClientRect();
      pointer.tx = (e.clientX - r.left) / r.width - 0.5;
      pointer.ty = (e.clientY - r.top) / r.height - 0.5;
    });
    hero.addEventListener('pointerleave', () => { pointer.tx = 0; pointer.ty = 0; });
  }

  /* ---------- Scroll state shared by the frame loop ---------- */
  let lastY = window.scrollY;
  let heroVisible = true;
  const onScroll = () => {
    const y = window.scrollY;
    nav.classList.toggle('is-scrolled', y > 40);
    if (motion) nav.classList.toggle('is-hidden', y > 600 && y > lastY + 2 && !isOpen());
    if (y < lastY - 2 || y < 600) nav.classList.remove('is-hidden');
    lastY = y;
    const max = document.documentElement.scrollHeight - innerHeight;
    progress.style.transform = `scaleX(${max > 0 ? clamp(y / max, 0, 1) : 0})`;
    // current section in the nav
    let current = null;
    sections.forEach((s, i) => { if (s.getBoundingClientRect().top < innerHeight * 0.4) current = navLinks[i]; });
    navLinks.forEach((a) => a.classList.toggle('is-current', a === current));
    const href = current ? current.getAttribute('href') : null;
    menuLinks.forEach((a) => a.classList.toggle('is-current', a.getAttribute('href') === href));
  };
  onScroll();
  addEventListener('scroll', onScroll, { passive: true });

  if (motion) {
    new IntersectionObserver(([e]) => { heroVisible = e.isIntersecting; }).observe(hero);

    const t0 = performance.now();
    const frame = (now) => {
      const t = (now - t0) / 1000;
      const y = window.scrollY;
      if (heroVisible) {
        pointer.x = lerp(pointer.x, pointer.tx, 0.06);
        pointer.y = lerp(pointer.y, pointer.ty, 0.06);
        const ry = Math.sin(t * 0.45) * 22 + pointer.x * 34;
        const rx = 10 + Math.sin(t * 0.32) * 5 - pointer.y * 22;
        const lift = Math.sin(t * 0.9) * 6 - y * 0.18;
        if (body) body.style.transform = `translateY(${lift.toFixed(2)}px) rotateX(${rx.toFixed(2)}deg) rotateY(${ry.toFixed(2)}deg)`;
        depthEls.forEach((el) => {
          const d = parseFloat(el.dataset.depth);
          el.style.transform = `translate3d(${(pointer.x * -40 * d).toFixed(2)}px, ${(y * d).toFixed(2)}px, 0)`;
        });
      }
      // statement scrub
      if (scrubWords.length) {
        const r = statement.getBoundingClientRect();
        const p = clamp((innerHeight * 0.85 - r.top) / (r.height + innerHeight * 0.35), 0, 1);
        const n = Math.round(p * scrubWords.length);
        scrubWords.forEach((w, i) => w.classList.toggle('lit', i < n));
      }
      requestAnimationFrame(frame);
    };
    requestAnimationFrame(frame);
  }

  /* ---------- Hero ticker: decisions typed out, then stamped ---------- */
  const ticker = $('.ticker');
  const tickerText = $('#ticker-text');
  const tickerV = $('#ticker-v');
  const DECISIONS = [
    ['agent:payouts-v3 · transfer_funds · 6,200,000 NGN', 'block', 'Blocked'],
    ['agent:payouts-v3 · transfer_funds · 450,000 NGN', 'ok', 'Allowed'],
    ['agent:treasury · sign_tx · 12.5 ETH → 0x7a…19', 'hold', 'Held'],
    ['agent:ap-bot · pay_invoice · 1,800,000 NGN', 'hold', 'Held'],
    ['agent:payouts-v3 · transfer_funds · new beneficiary', 'block', 'Blocked'],
  ];
  const setVerdict = (el, kind, label) => {
    el.className = el.className.replace(/\bv--\w+/g, '').trim() + ` v--${kind}`;
    el.textContent = label;
    el.classList.remove('is-stamp'); void el.offsetWidth; el.classList.add('is-stamp');
  };
  if (motion && ticker) {
    let k = 0;
    const type = () => {
      const [text, kind, label] = DECISIONS[k % DECISIONS.length];
      ticker.classList.add('is-typing');
      tickerText.textContent = '';
      let c = 0;
      const step = () => {
        c += 1 + Math.floor(Math.random() * 2);
        tickerText.textContent = text.slice(0, c);
        if (c < text.length) setTimeout(step, 22 + Math.random() * 30);
        else setTimeout(() => { ticker.classList.remove('is-typing'); setVerdict(tickerV, kind, label); }, 380);
      };
      step();
      k += 1;
      setTimeout(type, 4200);
    };
    setTimeout(type, 2600);
  }

  /* ---------- Facts: numbers resolve like a solver settling ---------- */
  $$('[data-count]').forEach((el) => {
    const target = parseInt(el.dataset.count, 10);
    const fact = el.closest('.fact');
    const run = () => {
      const digits = String(target).length;
      const dur = 1400;
      const t0 = performance.now();
      const tick = (now) => {
        const p = clamp((now - t0) / dur, 0, 1);
        if (p < 1) {
          const e = 1 - Math.pow(1 - p, 3);
          const settled = Math.floor(e * digits);
          let s = '';
          for (let i = 0; i < digits; i++) s += i < settled ? String(target)[i] : Math.floor(Math.random() * 10);
          el.textContent = s;
          requestAnimationFrame(tick);
        } else el.textContent = String(target);
      };
      requestAnimationFrame(tick);
    };
    if (motion) onReveal.set(fact, run);
  });

  /* ---------- The old way: cycle problems, send a packet through the gate ---------- */
  const problemsList = $('#problems');
  const problems = $$('.problem');
  const caption = $('#gate-caption');
  const gate = $('#gate');
  const CYCLE = 4200;
  let current = 0;
  let timer = null;
  const select = (i, fromUser) => {
    problems.forEach((p, j) => {
      p.classList.toggle('is-active', i === j);
      p.setAttribute('aria-pressed', String(i === j));
    });
    current = i;
    if (caption) {
      caption.classList.add('is-swap');
      setTimeout(() => { caption.textContent = problems[i].dataset.caption || ''; caption.classList.remove('is-swap'); }, 220);
    }
    if (motion && gate) { gate.classList.remove('is-run'); void gate.offsetWidth; gate.classList.add('is-run'); }
    if (fromUser) { clearInterval(timer); problemsList.classList.remove('is-auto'); }
  };
  problems.forEach((p, i) => p.addEventListener('click', () => select(i, true)));
  if (problems.length) {
    select(0);
    if (motion) {
      problemsList.style.setProperty('--cycle', `${CYCLE}ms`);
      const begin = () => {
        problemsList.classList.add('is-auto');
        select(0);
        timer = setInterval(() => {
          select((current + 1) % problems.length);
          // restart the progress bar
          const bar = $('.is-active .problem__bar', problemsList);
          if (bar) { bar.style.display = 'none'; void bar.offsetWidth; bar.style.display = ''; }
        }, CYCLE);
      };
      onReveal.set(gate, begin);
    }
  }

  /* ---------- Guard grid: tiles land in rings, then actions get checked one by one ---------- */
  const iso = $('#iso');
  const plane = $('#iso-plane');
  if (iso && plane) {
    const tiles = $$('.tile', plane);
    tiles.forEach((t, i) => {
      const r = Math.floor(i / 5), c = i % 5;
      t.style.setProperty('--ring', Math.max(Math.abs(r - 2), Math.abs(c - 2)) * 1.6 + (r + c) * 0.15);
    });
    const live = tiles.filter((t) => !t.classList.contains('tile--ghost') && !t.classList.contains('tile--core'));
    const core = $('.tile--core', plane);
    const legend = $$('.iso__legend li');
    const legendFor = [0, 1, 2, 4, 3, 5, 6]; // tile order → legend item
    if (motion) {
      onReveal.set(iso, () => {
        setTimeout(() => {
          tiles.forEach((t) => t.classList.add('is-settled'));
          let last = -1;
          setInterval(() => {
            if (!heroVisibleIso) return;
            let n; do { n = Math.floor(Math.random() * live.length); } while (n === last);
            last = n;
            const t = live[n];
            t.classList.add('is-ping');
            const li = legend[legendFor[n]];
            if (li) li.classList.add('is-ping');
            setTimeout(() => { core.classList.remove('is-hit'); void core.offsetWidth; core.classList.add('is-hit'); }, 380);
            setTimeout(() => { t.classList.remove('is-ping'); if (li) li.classList.remove('is-ping'); }, 1100);
          }, 1600);
        }, 1600);
      });
      let heroVisibleIso = false;
      new IntersectionObserver(([e]) => { heroVisibleIso = e.isIntersecting; }).observe(iso);
      if (fine) {
        iso.addEventListener('pointermove', (e) => {
          const r = iso.getBoundingClientRect();
          const x = (e.clientX - r.left) / r.width - 0.5;
          const y = (e.clientY - r.top) / r.height - 0.5;
          plane.style.setProperty('--tz', `${(x * 8).toFixed(2)}deg`);
          plane.style.setProperty('--tx', `${(56 - y * 8).toFixed(2)}deg`);
        });
        iso.addEventListener('pointerleave', () => { plane.style.setProperty('--tz', '0deg'); plane.style.setProperty('--tx', '56deg'); });
      }
    }
  }

  /* ---------- Guard decision log: a live stream ---------- */
  const log = $('#log');
  const STREAM = [
    ['450,000 NGN', 'ok', 'Allowed'], ['6,200,000 NGN', 'block', 'Blocked'], ['1,800,000 NGN', 'hold', 'Held'],
    ['92,000 NGN', 'ok', 'Allowed'], ['300,000 NGN', 'block', 'Blocked'], ['740,000 NGN', 'ok', 'Allowed'],
  ];
  let clock = 9 * 60 + 12;
  const stamp = () => { clock += 1 + Math.floor(Math.random() * 2); return `${String(Math.floor(clock / 60)).padStart(2, '0')}:${String(clock % 60).padStart(2, '0')}`; };
  const row = ([amt, kind, label], pending) => {
    const r = document.createElement('div');
    r.className = 'log';
    const t = document.createElement('span'); t.className = 'log__t'; t.textContent = stamp();
    const a = document.createElement('span'); a.textContent = amt;
    const v = document.createElement('span'); v.className = 'v';
    if (pending) { v.classList.add('v--scan'); v.textContent = 'Checking'; } else setVerdict(v, kind, label);
    if (!pending && kind === 'block') r.classList.add('is-hot');
    r.append(t, a, v);
    return { r, v };
  };
  if (log) {
    STREAM.slice(0, 3).forEach((d) => log.appendChild(row(d, false).r));
    if (motion) {
      let s = 3;
      let logVisible = false;
      new IntersectionObserver(([e]) => { logVisible = e.isIntersecting; }).observe(log);
      setInterval(() => {
        if (!logVisible) return;
        const d = STREAM[s % STREAM.length]; s += 1;
        const { r, v } = row(d, true);
        r.classList.add('is-new');
        log.insertBefore(r, log.firstChild);
        const last = log.lastElementChild;
        last.classList.add('is-out');
        setTimeout(() => last.remove(), 480);
        setTimeout(() => {
          v.classList.remove('v--scan');
          setVerdict(v, d[1], d[2]);
          if (d[1] === 'block') r.classList.add('is-hot');
        }, 900);
      }, 2600);
    }
  }

  /* ---------- Verify report: properties resolve one by one, on a loop ---------- */
  const verify = $('#verify');
  if (verify && motion) {
    const rows = $$('.pv', verify);
    const run = () => {
      rows.forEach((r) => {
        const v = $('.pv__v', r);
        r.classList.add('is-scanning'); r.classList.remove('is-hot');
        v.dataset.label = v.dataset.label || v.textContent;
        v.classList.add('is-pending'); v.textContent = 'Solving';
      });
      rows.forEach((r, i) => setTimeout(() => {
        const v = $('.pv__v', r);
        r.classList.remove('is-scanning');
        v.classList.remove('is-pending');
        v.textContent = v.dataset.label;
        v.classList.remove('is-stamp'); void v.offsetWidth; v.classList.add('is-stamp');
        if (v.dataset.v === 'block') r.classList.add('is-hot');
      }, 900 + i * 900));
    };
    let vVisible = false;
    new IntersectionObserver(([e]) => { vVisible = e.isIntersecting; }).observe(verify);
    onReveal.set(verify.closest('.quad__cell'), () => { run(); setInterval(() => { if (vVisible) run(); }, 9000); });
  }

  /* ---------- Policy cards: spotlight and expand ---------- */
  $$('.card').forEach((card) => {
    if (fine && motion) {
      card.addEventListener('pointermove', (e) => {
        const r = card.getBoundingClientRect();
        card.style.setProperty('--mx', `${e.clientX - r.left}px`);
        card.style.setProperty('--my', `${e.clientY - r.top}px`);
      });
    }
    const btn = $('.card__btn', card);
    btn.addEventListener('click', () => {
      const open = !card.classList.contains('is-open');
      card.classList.toggle('is-open', open);
      btn.setAttribute('aria-expanded', String(open));
      $('span', btn).textContent = open ? 'Hide policy' : 'View policy';
    });
  });

  /* ---------- Magnetic buttons ---------- */
  if (fine && motion) {
    $$('.magnetic').forEach((b) => {
      b.addEventListener('pointermove', (e) => {
        const r = b.getBoundingClientRect();
        const x = (e.clientX - r.left - r.width / 2) / r.width;
        const y = (e.clientY - r.top - r.height / 2) / r.height;
        b.style.translate = `${(x * 10).toFixed(1)}px ${(y * 8).toFixed(1)}px`;
      });
      b.addEventListener('pointerleave', () => { b.style.translate = '0 0'; });
    });
  }

  /* ---------- FAQ: smooth open and close ---------- */
  $$('.faq__list details').forEach((d) => {
    const sum = $('summary', d);
    const ans = $('.faq__a', d);
    sum.addEventListener('click', (e) => {
      if (!motion || !ans.animate) return;
      e.preventDefault();
      if (d.open) {
        const h = ans.scrollHeight;
        d.classList.add('is-closing');
        const a = ans.animate([{ height: `${h}px`, opacity: 1 }, { height: '0px', opacity: 0 }], { duration: 420, easing: 'cubic-bezier(.2,.7,.2,1)' });
        a.onfinish = () => { d.open = false; d.classList.remove('is-closing'); };
      } else {
        d.open = true;
        const h = ans.scrollHeight;
        ans.animate([{ height: '0px', opacity: 0 }, { height: `${h}px`, opacity: 1 }], { duration: 520, easing: 'cubic-bezier(.16,1,.3,1)' });
      }
    });
  });

  /* ---------- CTA: light runs through the cut while the section is on screen ---------- */
  const cta = $('.cta');
  if (cta && motion) new IntersectionObserver(([e]) => cta.classList.toggle('is-live', e.isIntersecting)).observe(cta);

  /* ---------- Design-partner form ----------
     Set data-endpoint on the form to POST JSON to a form service,
     or data-email to open the visitor's mail app. */
  const form = $('#partner-form');
  const status = $('#form-status');
  const submit = $('.form__submit', form);
  // Without JS the form stays disabled; with JS we validate it ourselves.
  form.noValidate = true;
  submit.disabled = false;
  const say = (kind, label, text) => {
    status.textContent = '';
    const v = document.createElement('span');
    setVerdict(v, kind, label);
    v.classList.add('v');
    const t = document.createElement('span');
    t.textContent = text;
    status.append(v, t);
  };
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const email = form.elements.email.value.trim();
    const what = form.elements.what.value;
    submit.classList.add('is-checking');
    $('span', submit).textContent = 'Checking…';
    await new Promise((r) => setTimeout(r, motion ? 700 : 0));
    const done = () => { submit.classList.remove('is-checking'); $('span', submit).textContent = 'Apply as a design partner'; };
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
      done();
      say('block', 'Blocked', 'Please enter a valid work email.');
      form.elements.email.focus();
      return;
    }
    const endpoint = form.dataset.endpoint;
    const to = form.dataset.email;
    if (endpoint) {
      try {
        const res = await fetch(endpoint, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
          body: JSON.stringify({ email, what }),
        });
        if (!res.ok) throw new Error(String(res.status));
        form.reset();
        done();
        say('ok', 'Allowed', 'Thanks. We reply to every application personally.');
      } catch {
        done();
        say('hold', 'Held', 'That didn’t go through. Please try again in a moment.');
      }
    } else if (to) {
      done();
      const subject = encodeURIComponent('Qedra design partner');
      const bodyText = encodeURIComponent(`Email: ${email}\nWhat moves money for us: ${what}\n`);
      window.location.href = `mailto:${to}?subject=${subject}&body=${bodyText}`;
      say('ok', 'Allowed', `Opening your email app. If nothing opens, write to ${to}.`);
    } else {
      done();
      say('hold', 'Held', 'Applications open soon. Please check back shortly.');
    }
  });
})();
