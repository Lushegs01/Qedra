// Qedra landing page: small progressive enhancements. The page works without this file.
(() => {
  const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  // Footer year
  const year = document.getElementById('year');
  if (year) year.textContent = String(new Date().getFullYear());

  // Nav: solid background once the page scrolls; menu toggle on small screens
  const nav = document.getElementById('nav');
  const onScroll = () => nav.classList.toggle('is-scrolled', window.scrollY > 40);
  onScroll();
  window.addEventListener('scroll', onScroll, { passive: true });

  const toggle = nav.querySelector('.nav__toggle');
  const links = document.getElementById('nav-links');
  const setMenu = (open) => {
    toggle.setAttribute('aria-expanded', String(open));
    toggle.setAttribute('aria-label', open ? 'Close menu' : 'Open menu');
    links.classList.toggle('is-open', open);
  };
  toggle.addEventListener('click', () => setMenu(toggle.getAttribute('aria-expanded') !== 'true'));
  links.addEventListener('click', (e) => { if (e.target.closest('a')) setMenu(false); });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') setMenu(false); });

  // 3D mark: stack thin layers behind the face to give it depth
  const body = document.getElementById('mark3d');
  if (body) {
    const DEPTH = 28;
    const frag = document.createDocumentFragment();
    for (let i = 0; i < DEPTH; i++) {
      const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
      svg.setAttribute('class', 'mark3d__layer');
      const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
      use.setAttribute('href', '#q');
      svg.appendChild(use);
      const z = 13 - i;
      const shade = Math.round(12 + (i / DEPTH) * 6);
      svg.style.transform = `translateZ(${z}px)`;
      svg.style.fill = `rgb(${shade}, ${shade + 2}, ${shade + 5})`;
      frag.appendChild(svg);
    }
    body.insertBefore(frag, body.firstChild);
  }

  // The old way: highlight one problem at a time; auto-advance until the user picks one
  const problems = Array.from(document.querySelectorAll('.problem'));
  const caption = document.getElementById('gate-caption');
  let current = 0;
  let timer = null;
  const select = (i) => {
    problems.forEach((p, j) => {
      p.classList.toggle('is-active', i === j);
      p.setAttribute('aria-pressed', String(i === j));
    });
    current = i;
    if (caption) caption.textContent = problems[i].dataset.caption || '';
  };
  problems.forEach((p, i) => p.addEventListener('click', () => {
    clearInterval(timer);
    select(i);
  }));
  if (problems.length) {
    select(0);
    if (!reduceMotion) timer = setInterval(() => select((current + 1) % problems.length), 4200);
  }

  // Policy cards: show and hide the PLX snippet
  document.querySelectorAll('.card__btn').forEach((btn) => {
    const code = btn.nextElementSibling;
    btn.addEventListener('click', () => {
      const open = btn.getAttribute('aria-expanded') !== 'true';
      btn.setAttribute('aria-expanded', String(open));
      btn.textContent = open ? 'Hide policy' : 'View policy';
      code.hidden = !open;
    });
  });

  // Reveal on scroll
  const reveals = document.querySelectorAll('.reveal');
  if ('IntersectionObserver' in window && !reduceMotion) {
    const io = new IntersectionObserver((entries) => {
      entries.forEach((e) => {
        if (e.isIntersecting) { e.target.classList.add('is-in'); io.unobserve(e.target); }
      });
    }, { rootMargin: '0px 0px -10% 0px' });
    reveals.forEach((el) => io.observe(el));
  } else {
    reveals.forEach((el) => el.classList.add('is-in'));
  }

  // Design-partner form.
  // Set data-endpoint on the form to POST JSON to a form service, or data-email to open the visitor's mail app.
  const form = document.getElementById('partner-form');
  const status = document.getElementById('form-status');
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const email = form.elements.email.value.trim();
    const what = form.elements.what.value;
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
      status.textContent = 'Please enter a valid work email.';
      form.elements.email.focus();
      return;
    }
    const endpoint = form.dataset.endpoint;
    const to = form.dataset.email;
    if (endpoint) {
      status.textContent = 'Sending…';
      try {
        const res = await fetch(endpoint, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
          body: JSON.stringify({ email, what }),
        });
        if (!res.ok) throw new Error(String(res.status));
        form.reset();
        status.textContent = 'Thanks. We reply to every application personally.';
      } catch {
        status.textContent = 'That didn’t go through. Please try again in a moment.';
      }
    } else if (to) {
      const subject = encodeURIComponent('Qedra design partner');
      const bodyText = encodeURIComponent(`Email: ${email}\nWhat moves money for us: ${what}\n`);
      window.location.href = `mailto:${to}?subject=${subject}&body=${bodyText}`;
      status.textContent = 'Opening your email app…';
    } else {
      status.textContent = 'Applications open soon. Please check back shortly.';
    }
  });
})();
