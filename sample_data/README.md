# Sample data — SYNTHETIC

Everything in this folder is **fictional** ("Northwind Labs"). It exists for offline
development, automated tests, the retrieval evaluation and demos (report §7). When imported,
mark the source as *synthetic* — the UI then labels it "Synthetic sample data" everywhere.

| File | Contents |
|------|----------|
| `northwind/northwind.json` | 6 people, 3 projects (APP, ORI, VEGA), 10 work items with assignees, reporters, blockers |
| `northwind/*.md` | 4 documents + 1 meeting note, linked to work items by key |

This matches test case TC-01 (3 projects, 10 work items, 5 documents).

Import via the UI (**Sources → Import files**, tick *Synthetic*) or the API:

```bash
curl -b cookies.txt -H "X-CSRF-Token: $CSRF" \
  -F synthetic=true -F source_name="Northwind (synthetic)" \
  -F files=@sample_data/northwind/northwind.json \
  -F files=@sample_data/northwind/api-integration-plan.md \
  http://localhost:8000/api/ingestion/import
```

File formats are documented in [docs/data-formats.md](../docs/data-formats.md).
