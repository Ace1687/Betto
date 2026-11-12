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
- Keep it one self-contained file when he asks for a page, so it opens by
  double-clicking.
