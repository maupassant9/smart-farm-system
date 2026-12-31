# Vendored front-end assets

These files are served locally so charts and typography do not depend on a CDN
or an external font request at runtime.

| File | Package | Version | License | Source |
| --- | --- | --- | --- | --- |
| `chart.umd.min.js` | [Chart.js](https://www.chartjs.org/) | 4.4.1 | MIT | https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js |
| `chartjs-adapter-date-fns.bundle.min.js` | [chartjs-adapter-date-fns](https://github.com/chartjs/chartjs-adapter-date-fns) | 3.0.0 | MIT | https://cdn.jsdelivr.net/npm/chartjs-adapter-date-fns@3.0.0/dist/chartjs-adapter-date-fns.bundle.min.js |
| `manrope-latin-wght-normal.woff2` | [Manrope](https://fonts.google.com/specimen/Manrope) via Fontsource | 5.0.20 package | SIL Open Font License 1.1 | https://cdn.jsdelivr.net/npm/@fontsource-variable/manrope@5.0.20/files/manrope-latin-wght-normal.woff2 |

The date-fns bundle includes the date adapter's own dependency code, as
published by the package.
