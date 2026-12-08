# Architecture decision records

Each record states one design decision, the options considered, and its consequences. They are written for contributors and backend authors.

| ADR | Decision |
|---|---|
| [0001](0001-changeset-baseline-chaining.md) | Changeset baselines are chained by window end and filter signature |
| [0002](0002-feature-table-backend-seam.md) | Backends convert from a core-owned feature table, and core owns all geometry work with pyproj |
| [0003](0003-public-surface-and-deprecation-policy.md) | The public surface is defined explicitly, and only it is protected by deprecation until 1.0 |
