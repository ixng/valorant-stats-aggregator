# Vendored JavaScript

Committed copies, so the dashboard makes no request to a third party when it
opens and keeps working offline. The version is in each file name; replacing a
file is how either is upgraded.

| File | Package | Source | Licence | SHA-256 |
|---|---|---|---|---|
| `htmx-2.0.11.min.js` | `htmx.org` 2.0.11 | `https://cdn.jsdelivr.net/npm/htmx.org@2.0.11/dist/htmx.min.js` | 0BSD | `d6fdc75f204e6bdefa99b69bf1e6d4ac69b8a364f77929f45c13476b4000f717` |
| `chart-4.6.3.umd.min.js` | `chart.js` 4.6.3 | `https://cdn.jsdelivr.net/npm/chart.js@4.6.3/dist/chart.umd.min.js` | MIT | `aa7281a46b2bee72d57d87f710ff7d4e085b6c44681b0eb79556dd2513c96ea8` |

Check a file against its hash with `shasum -a 256 static/vendor/<file>`.
