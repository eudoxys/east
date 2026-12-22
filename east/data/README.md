# County boundaries

`counties-10m.json` is the TopoJSON file of that name in the npm package
[us-atlas](https://github.com/topojson/us-atlas) 3.0.0, unchanged (842 kB,
retrieved 2026-12-22 from the npm registry). It holds the US Census Bureau's
2017 cartographic county boundaries, 3,231 counties and equivalents, in
degrees of longitude and latitude. The `id` of each geometry is its FIPS code.
The license is in `LICENSE.md`.

`east.catalog.locate` uses it to find the county of a line end or plant.
Polygon rings with fewer than four points (simplified islets) are skipped.
