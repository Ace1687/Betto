# CSS

- Define colours, spacing and radii as custom properties on `:root`, then use
  `var(--name)` everywhere. No raw hex twice in a file.
- Flexbox and Grid for layout. Never floats, never absolute positioning for
  something that could flow.
- `rem` for type and spacing, `px` only for borders and hairlines.
- Mobile first: write the small-screen rules, then widen with
  `@media (min-width: ...)`.
- Keep contrast at 4.5:1 or better for body text.
- Support dark mode with `@media (prefers-color-scheme: dark)`.
- Wrap motion in `@media (prefers-reduced-motion: no-preference)`.
- Transitions: 120-250ms, and only on `transform` and `opacity` - animating
  `width` or `top` forces a layout on every frame.
- Give interactive elements a visible `:focus-visible` outline. Never
  `outline: none` without a replacement.
