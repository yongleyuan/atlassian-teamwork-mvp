---
title: Data Retention Policy (Draft)
type: document
project: ORI
author: Emma Novak
author_email: emma.novak@northwind.example
date: 2026-11-15
related: [ORI-202]
---
# Data Retention Policy (Draft)

> SYNTHETIC SAMPLE DATA — fictional content for demos and tests.

## Proposed retention periods

| Data | Retention |
|------|-----------|
| Raw events | 90 days |
| Aggregated metrics | 2 years |
| Customer support transcripts | 1 year |

Personal data in raw events is deleted or anonymised after 90 days to meet GDPR storage
limitation. Aggregates contain no personal data.

## Open questions

- Legal must confirm whether support transcripts need a longer period for dispute handling.
- Backups follow the same periods; restore tests must not resurrect deleted data.
