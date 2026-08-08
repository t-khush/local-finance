# Contributing

Contributions should preserve source auditability, account separation, and
explicit data coverage. A parser must fail closed when totals do not reconcile.

Before opening a pull request:

```bash
make lint
make test
docker compose build
```

Never add real financial statements as fixtures. Create minimal synthetic
examples with fictional account identifiers and values.
