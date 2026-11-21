---
created: 2026-04-25T16:00:00+02:00
tags: [pantry, learning]
---
# HTMX notes from Pantry

- `hx-post` on the checkbox, `hx-swap="outerHTML"` on the list item. No JavaScript written by hand.
- Out-of-band swaps (`hx-swap-oob`) update the item counter in the header.
- For live updates between two shoppers, server-sent events were simpler than WebSockets.

The whole front end is about 300 lines of templates.
