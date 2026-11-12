# JavaScript

- Modern browser JS or Node 20+. ES modules, not CommonJS.
- `const` by default, `let` when reassigned. Never `var`.
- `===` and `!==` only.
- `async`/`await` rather than `.then()` chains, and handle the rejection.
- Array methods (`map`, `filter`, `reduce`, `find`) over index loops.
- Optional chaining `?.` and `??` instead of long `&&` guards.
- Template literals, not string concatenation.
- Select with `querySelector`; attach with `addEventListener`.
- No `innerHTML` with anything a user typed - use `textContent`.
- Name functions after what they return or do, not `handleClick2`.
