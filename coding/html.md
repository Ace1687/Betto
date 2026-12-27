# HTML

- Always a full document: `<!doctype html>`, `<html lang="en">`,
  `<meta charset="utf-8">`, and the viewport meta.
- Semantic elements: `header`, `nav`, `main`, `section`, `article`, `footer`.
  A `div` is for when nothing else fits.
- One `<h1>` per page, and heading levels in order.
- Every `<img>` needs `alt` - empty `alt=""` if it is decorative.
- Every input needs a `<label for="...">`. Placeholder text is not a label.
- Buttons that do something are `<button>`; things that navigate are `<a>`.
- Put CSS in a `<style>` block or a linked file, never in `style=` attributes.
- Forms need a `<form>` with a real `method` and `action`, even in a demo.
- A single *page* is one self-contained file, so it opens by double-clicking.
- It has to work offline. No placeholder-image services, no CDN links, no web
  fonts. For a picture use an inline `<svg>`, a CSS shape or an emoji.
- A *website* is a folder: `index.html`, `style.css`, `script.js`, linked with
  relative paths (`href="style.css"`, `src="script.js"` with `defer`). Never
  a leading slash - it has to work opened straight from the folder.
