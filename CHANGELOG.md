# Changelog

All notable changes to entirius-django-atlas are documented here. Format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and this project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

- Fixed: `product_link_service.upsert_for_push(..., set_primary_if_first=True)` ignores links of `monitoring` and
  `enrichment` sources when it decides whether the new link is the first for its SKU. Such a link can never be primary,
  yet its presence left the first procurement link non-primary, so its cost could be ignored. SKUs with only
  procurement links, and calls without `set_primary_if_first`, behave as before.

## [2.2.0] — 2026-12-22

- Added: `product_link_service.replace_sp_link(old_sp_pk, new_sp_pk, user)` — moves a source's hold on a
  RealProduct from one SourceProduct to another without creating a RealProduct. One transaction: the old SP is
  detached, the `SourceProductLink`'s `external_id` is repointed to the new SP, the new SP is attached, and
  both SPs get a `sp_link_replaced` IntegrationEvent plus a change-log row. It writes no PIM row, so the
  `kind_guard` gate does not apply and every `Source.kind` may use it — this is the unlink an
  enrichment/monitoring SP was missing (`unlink_sp_from_realproduct` creates a fresh RealProduct and stays
  procurement-only). Preconditions (same source, old linked, new unlinked, link row present) raise
  `ValueError` before the first write.
- Added: `product_link_service.detach_sp_from_realproduct(sp_pk, user)` — a plain detach
  (`real_product = None`, no RealProduct created, `sp_detached` event + change-log row, `applied_to_pim=False`).
  Allowed for every kind, and the undo for a manual link on monitoring/enrichment sources. The
  `SourceProductLink` is deleted only when its `external_id` is this SP's; a row naming another SP is left
  alone and the result reports `link_deleted: false`.
- Changed: `link_sp_to_realproduct` now raises `ValueError` instead of silently double-holding. The
  `(real_product_sku, source)` link row is unique, so `get_or_create` reused the holder's row when a second
  SP of the same source was linked to the same RealProduct: both SPs ended up on it while the row kept naming
  the OTHER SP's `external_id`. The attach now refuses while another SP of that source is still linked to
  that RealProduct through the row; a row whose holder is gone (unlinked, or on a different RealProduct) is
  still reused as before.
- Migration `0008` (choices only: `integrationevent.event_type`, `sourceproductchangelog.source`). No schema
  change, no data change.

## 2.1.1 — 2026-11-29

- Changed: a retention of 0 days keeps everything. `prune_older_than` of the observation, integration event, change log and
  import log services used to delete every row (events: every non-critical row) for 0 and raise `ValueError` for a
  negative value; now 0 or a negative value deletes nothing and returns 0, so a retention setting of 0 (or
  `prune_source_change_logs --days 0`) turns pruning off instead of wiping the table. The two prune commands then
  print that pruning is off, and a negative `--days` on the command line is still an error. Emptying a table on
  purpose now needs another route (a direct delete in the shell or SQL).
- URL guard refuses every non-public address: an address counts as internal unless the `ipaddress` stdlib marks it
  globally reachable (shared address space `100.64.0.0/10` included), an IPv4-mapped IPv6 address is judged by its
  IPv4 address, and an address that does not parse is refused. `ATLAS_BLOCK_PRIVATE_HOSTS` works as before.

## [2.1.0] — 2026-10-12

- Access: the module declares its own access areas on its AppConfig and its admin views (copied from the
  entirius-django-access defaults; behaviour unchanged).

## [2.0.0] — 2026-08-09

Initial public release.

- Source registry discriminated by `kind` (`procurement` / `monitoring` / `enrichment`) — one
  engine, one data model shared across all three kinds. Successor to `django-suppliers`
  (frozen, deprecated).
- Feed-driven import pipeline (full + delta sync), review/approval workflow, EAN auto-match,
  primary-source selection, per-field audit log, append-only observation log.
- Kind-aware push gates: only `procurement` sources may write to PIM (enforced at
  `push_service.preflight_check`, `pim_writer`, and `pricemanager_writer` independently).
- Pluggable connector framework (`atlas_connectors` entry-point group) with `xml_feed` and
  `scraper` connectors; cron-scheduled feed dispatch.
- Admin API v2 (`/api/atlas/v2/admin/`) with supplier/competitor facades, OpenAPI via
  drf-spectacular.
- Soft integrations: `django_qms` (stock writes) and `django_pricemanager`
  (`cost_updated_signal`) — both optional at runtime.
