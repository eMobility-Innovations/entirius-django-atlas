# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Tests for `replace_sp_link` — one SourceProduct out of a RealProduct, another in.

Why this exists: `unlink_sp_from_realproduct` creates a FRESH RealProduct and is therefore
kind-gated, so an enrichment/monitoring SP (pet-woo is enrichment) linked onto an existing
RealProduct had no supported way off it. Replacing the hold writes no PIM row at all, so every
`Source.kind` may use it — the RealProduct keeps its SKU, its EAN and every other source's
`SourceProductLink`.

The second half of the contract is the double-hold guard in `_attach_sp`: a `(sku, source)` link
row is unique, so silently reusing one for a second SP left the row naming the OTHER SP's
external_id while two SPs sat on the same RealProduct.
"""

from decimal import Decimal

import pytest
from django_pim.models.real_product import RealProduct

from django_atlas.enums import ChangeLogSource, EventType, SourceKind
from django_atlas.models import IntegrationEvent, SourceProductChangeLog, SourceProductLink
from django_atlas.services import lookup_provider, product_link_service
from tests.factories import SourceFactory, SourceProductFactory

pytestmark = pytest.mark.django_db

_EAN = "5906214804074"


def _seed(kind: str = SourceKind.ENRICHMENT.value, idx: str = "woo") -> tuple:
    """An enrichment source holding a draft RealProduct through one SP, plus a replacement SP."""
    source = SourceFactory(idx=idx, sku_prefix="WOO", kind=kind)
    rp = RealProduct.objects.create(sku="WOO-draft-01", ean=_EAN, weight=Decimal("0.150"))
    old_sp = SourceProductFactory(source=source, external_id="woo-draft", ean=_EAN)
    old_sp.real_product = rp
    old_sp.save(update_fields=["real_product"])
    link = SourceProductLink.objects.create(real_product_sku=rp.sku, source=source, external_id=old_sp.external_id)
    new_sp = SourceProductFactory(source=source, external_id="woo-draft-v2", ean=_EAN, real_product=None)
    return rp, source, old_sp, new_sp, link


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


def test_replace_moves_the_hold_and_creates_no_realproduct(admin_user):
    rp, source, old_sp, new_sp, link = _seed()
    rp_pk, link_pk = rp.pk, link.pk

    events: list[dict] = []
    result = product_link_service.replace_sp_link(old_sp.pk, new_sp.pk, admin_user, event_sink=events)

    old_sp.refresh_from_db()
    new_sp.refresh_from_db()
    link.refresh_from_db()

    assert result["real_product_sku"] == rp.sku
    assert result["link_pk"] == link_pk
    assert result["old_source_product_id"] == old_sp.pk
    assert result["new_source_product_id"] == new_sp.pk

    # The hold moved; the RealProduct itself is untouched and nothing new was created.
    assert old_sp.real_product_id is None
    assert new_sp.real_product_id == rp_pk
    assert RealProduct.objects.count() == 1
    assert RealProduct.objects.filter(pk=rp_pk).exists()

    # The link row is the SAME row, now naming the replacement SP.
    assert link.external_id == new_sp.external_id
    assert link.real_product_sku == rp.sku
    assert SourceProductLink.objects.count() == 1

    # Both SPs get an event and an audit row.
    logged = IntegrationEvent.objects.filter(event_type=EventType.SP_LINK_REPLACED.value)
    assert {row.source_product_id for row in logged} == {old_sp.pk, new_sp.pk}
    assert logged.filter(source_product=old_sp).first().details["replaced_by"] == new_sp.pk
    assert logged.filter(source_product=new_sp).first().details["replaces"] == old_sp.pk
    audited = SourceProductChangeLog.objects.filter(source=ChangeLogSource.SP_LINK_REPLACED.value)
    assert {row.source_product_id for row in audited} == {old_sp.pk, new_sp.pk}
    assert [event["event_type"] for event in events] == [
        EventType.SP_LINK_REPLACED.value,
        EventType.SP_LINK_REPLACED.value,
    ]


def test_replace_returns_the_old_sp_to_the_lookup_pool(admin_user):
    """Detach is how a fingerprint row dies: the pool serves `real_product IS NULL`."""
    _, source, old_sp, new_sp, _ = _seed()
    old_ref = lookup_provider.ref_for(old_sp)
    new_ref = lookup_provider.ref_for(new_sp)
    assert new_ref in [item.ref for item in lookup_provider.iter_items()]

    product_link_service.replace_sp_link(old_sp.pk, new_sp.pk, admin_user)

    pool = [item.ref for item in lookup_provider.iter_items()]
    assert old_ref in pool  # detached again -> proposable
    assert new_ref not in pool  # attached -> out of the pool


@pytest.mark.parametrize(
    "kind", [SourceKind.PROCUREMENT.value, SourceKind.MONITORING.value, SourceKind.ENRICHMENT.value]
)
def test_replace_is_allowed_for_every_kind(admin_user, kind):
    """No PIM row is written, so the kind gate does not apply (same reasoning as the manual link)."""
    rp, source, old_sp, new_sp, _ = _seed(kind=kind, idx=f"relink-{kind}")

    product_link_service.replace_sp_link(old_sp.pk, new_sp.pk, admin_user)

    new_sp.refresh_from_db()
    assert new_sp.real_product_id == rp.pk
    assert RealProduct.objects.count() == 1


def test_replace_leaves_other_sources_links_alone(admin_user):
    rp, source, old_sp, new_sp, _ = _seed()
    other = SourceFactory(idx="other-src", sku_prefix="OTH")
    other_sp = SourceProductFactory(source=other, external_id="OTH-1")
    other_sp.real_product = rp
    other_sp.save(update_fields=["real_product"])
    other_link = SourceProductLink.objects.create(
        real_product_sku=rp.sku, source=other, external_id=other_sp.external_id, is_primary=True
    )

    product_link_service.replace_sp_link(old_sp.pk, new_sp.pk, admin_user)

    other_link.refresh_from_db()
    other_sp.refresh_from_db()
    assert other_link.is_primary is True
    assert other_link.external_id == "OTH-1"
    assert other_sp.real_product_id == rp.pk


# ---------------------------------------------------------------------------
# Preconditions
# ---------------------------------------------------------------------------


def test_replace_raises_when_the_old_sp_is_missing(admin_user):
    _, _, old_sp, new_sp, _ = _seed()
    with pytest.raises(ValueError, match="not found"):
        product_link_service.replace_sp_link(99999, new_sp.pk, admin_user)


def test_replace_raises_when_the_new_sp_is_missing(admin_user):
    _, _, old_sp, _, _ = _seed()
    with pytest.raises(ValueError, match="not found"):
        product_link_service.replace_sp_link(old_sp.pk, 99999, admin_user)


def test_replace_raises_when_the_sp_is_its_own_replacement(admin_user):
    _, _, old_sp, _, _ = _seed()
    with pytest.raises(ValueError, match="own link"):
        product_link_service.replace_sp_link(old_sp.pk, old_sp.pk, admin_user)


def test_replace_raises_across_sources(admin_user):
    rp, source, old_sp, _, _ = _seed()
    foreign = SourceFactory(idx="foreign-src")
    foreign_sp = SourceProductFactory(source=foreign, external_id="FRG-1", real_product=None)

    with pytest.raises(ValueError, match="same source"):
        product_link_service.replace_sp_link(old_sp.pk, foreign_sp.pk, admin_user)

    old_sp.refresh_from_db()
    foreign_sp.refresh_from_db()
    assert old_sp.real_product_id == rp.pk
    assert foreign_sp.real_product_id is None


def test_replace_raises_when_the_old_sp_is_not_linked(admin_user):
    _, source, old_sp, new_sp, _ = _seed()
    old_sp.real_product = None
    old_sp.save(update_fields=["real_product"])

    with pytest.raises(ValueError, match="not linked"):
        product_link_service.replace_sp_link(old_sp.pk, new_sp.pk, admin_user)


def test_replace_raises_when_the_new_sp_is_already_linked(admin_user):
    rp, source, old_sp, new_sp, _ = _seed()
    new_sp.real_product = rp
    new_sp.save(update_fields=["real_product"])

    with pytest.raises(ValueError, match="already linked"):
        product_link_service.replace_sp_link(old_sp.pk, new_sp.pk, admin_user)

    old_sp.refresh_from_db()
    assert old_sp.real_product_id == rp.pk


def test_replace_raises_when_no_link_row_exists(admin_user):
    """The SP is attached but the (sku, source) row is gone — nothing to repoint."""
    rp, source, old_sp, new_sp, link = _seed()
    link.delete()

    with pytest.raises(ValueError, match="no SourceProductLink"):
        product_link_service.replace_sp_link(old_sp.pk, new_sp.pk, admin_user)

    old_sp.refresh_from_db()
    new_sp.refresh_from_db()
    assert old_sp.real_product_id == rp.pk
    assert new_sp.real_product_id is None


def test_replace_refuses_a_link_row_naming_a_third_sp(admin_user):
    """The (sku, source) row names some other SP — repointing it would erase that SP's hold."""
    rp, source, old_sp, new_sp, link = _seed()
    link.external_id = "woo-third"
    link.save(update_fields=["external_id"])

    with pytest.raises(ValueError, match="refusing to overwrite"):
        product_link_service.replace_sp_link(old_sp.pk, new_sp.pk, admin_user)

    old_sp.refresh_from_db()
    new_sp.refresh_from_db()
    link.refresh_from_db()
    assert old_sp.real_product_id == rp.pk
    assert new_sp.real_product_id is None
    assert link.external_id == "woo-third"


# ---------------------------------------------------------------------------
# Transaction
# ---------------------------------------------------------------------------


def test_replace_rolls_the_whole_thing_back_when_the_audit_write_fails(admin_user, monkeypatch):
    """A half-applied replace would leave the link row naming an SP that is no longer attached."""

    def boom(**kwargs):
        raise ConnectionError("audit log unreachable")

    monkeypatch.setattr("django_atlas.services.audit_service.log_change", boom)
    rp, source, old_sp, new_sp, link = _seed()

    with pytest.raises(ConnectionError, match="audit log unreachable"):
        product_link_service.replace_sp_link(old_sp.pk, new_sp.pk, admin_user)

    old_sp.refresh_from_db()
    new_sp.refresh_from_db()
    link.refresh_from_db()
    assert old_sp.real_product_id == rp.pk
    assert new_sp.real_product_id is None
    assert link.external_id == "woo-draft"
    assert not IntegrationEvent.objects.filter(event_type=EventType.SP_LINK_REPLACED.value).exists()
    assert not SourceProductChangeLog.objects.exists()
