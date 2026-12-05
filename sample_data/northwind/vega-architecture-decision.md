---
title: "Vega ADR: Offline Sync Architecture"
type: document
project: VEGA
author: Carol Singh
author_email: carol.singh@northwind.example
date: 2026-11-05
related: [VEGA-301]
---
# Vega ADR: Offline Sync Architecture

> SYNTHETIC SAMPLE DATA — fictional content for demos and tests.

## Context

Field technicians often work in basements and rural areas without connectivity (VEGA-301).

## Decision

Store work orders locally in **SQLite** on the device and synchronise with the server using a
**last-writer-wins per field** strategy with a server-side audit log. We rejected full CRDTs as
too complex for the first release.

## Consequences

- Conflicts on the same field are rare; the audit log lets support restore overwritten values.
- Push notifications (VEGA-302) will trigger a background sync when connectivity returns.
