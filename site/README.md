# Qedra landing page

A static site with no build step: `index.html`, `styles.css`, `main.js` and `assets/`. It works without JavaScript; the
script only adds the 3D logo depth, the menu, the animated "old way" list, the policy toggles and the form.

## Preview locally

```bash
python3 -m http.server 8000 --directory site
```

Then open http://localhost:8000.

## Before going live

- **Design-partner form.** The form has no backend yet, so it tells visitors that applications open soon. In
  `index.html`, set `data-endpoint` on `#partner-form` to a form service URL that accepts a JSON POST, or set
  `data-email` to an address that should receive applications by email.
- **Hosting.** Any static host works (GitHub Pages, Cloudflare Pages, Netlify, S3). Point it at the `site/` folder.
- **Claims.** Every statement on the page matches `README.md` and `PROGRESS.md` as of pre-alpha (M0). Update the
  FAQ and the footer line ("Pre-alpha. Not certified. Not open source.") as that changes.

Fonts load from Google Fonts (Inter, Inter Tight, JetBrains Mono). The policy snippets are PLX from `docs/PLX.md`;
the decision log and the Verify report are illustrative.
