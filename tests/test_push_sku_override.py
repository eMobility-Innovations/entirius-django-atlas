# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""`SourceProduct.sku_override`: an optional caller-supplied SKU for the RealProduct a push creates.

Unset (NULL) keeps the generated `{sku_prefix}-{sha1(external_id)[:12]}` SKU and every legacy rule
byte for byte. Set, the push creates exactly that SKU or refuses: an empty value, a reserved route
word or a SKU that already exists in the PIM raises, and nothing falls back to the generated SKU.
"""

from decimal import Decimal

import pytest
from django_pim.models.product import Product
from django_pim.models.real_product import RealProduct

from django_atlas.enums import EventType
from django_atlas.models import AttributeMappingTargetType, IntegrationEvent, SourceProduct
from django_atlas.services import pim_writer, product_service
from tests.factories import AttributeMappingFactory, MappingProfileFactory, SourceFactory, SourceProductFactory

pytestmark = pytest.mark.django_db

_EAN = "5906214804074"


@pytest.fixture
def scaffolding(language, currency, pim_channel_factory, pim_feature_set_factory, pim_typed_feature_factory):
    """Channel + feature set + a source whose profile maps `__name__` and `weight`."""
    from django_pim.models.feature import FeatureTypeEnum
    from django_pim.models.feature_set import FeatureInFeatureSet

    channel = pim_channel_factory("ch-sku-override")
    feature_set = pim_feature_set_factory("fs-sku-override")
    feature = pim_typed_feature_factory("nm-so", int(FeatureTypeEnum.TEXT))
    FeatureInFeatureSet.objects.get_or_create(feature=feature, feature_set=feature_set)
    source = SourceFactory(
        idx="acme-so",
        sku_prefix="AC",
        default_language=language,
        default_currency=currency,
        default_feature_set_idx=feature_set.idx,
    )
    profile = MappingProfileFactory(source=source, target_channel_idxs=[channel.idx], feature_set_idx=feature_set.idx)
    AttributeMappingFactory(
        profile=profile,
        source_field="__name__",
        target_type=AttributeMappingTargetType.FEATURE.value,
        target_identifier=feature.idx,
    )
    AttributeMappingFactory(
        profile=profile,
        source_field="weight",
        target_type=AttributeMappingTargetType.REAL_PRODUCT.value,
        target_identifier="weight",
    )
    return channel, profile, source


# --- option unused: legacy behaviour pinned ---------------------------------------------------


def test_sku_override_defaults_to_none():
    sp = SourceProductFactory()
    assert sp.sku_override is None


def test_unset_override_pushes_the_generated_sku_unchanged(admin_user, scaffolding):
    """Pins the pre-feature contract: no override ⇒ `AC-` + sha1('X-100')[:12], nothing else."""
    channel, profile, source = scaffolding
    sp = SourceProductFactory(source=source, external_id="X-100", data={"weight": "0.150"})

    product = pim_writer.init_push_to_channel(sp, profile, channel.idx, admin_user)

    assert product.real_product.sku == "AC-ec9d23398cb1"
    assert product.real_product.sku == pim_writer.generate_sku(source, "X-100")
    assert RealProduct.objects.count() == 1


def test_unset_override_still_auto_links_by_ean(admin_user, scaffolding):
    channel, profile, source = scaffolding
    existing = RealProduct.objects.create(sku="PIM-EXISTING", ean=_EAN, weight=Decimal("0.150"))
    sp = SourceProductFactory(source=source, external_id="X-101", ean=_EAN, data={"weight": "0.150"})

    product = pim_writer.init_push_to_channel(sp, profile, channel.idx, admin_user)

    assert product.real_product_id == existing.id
    assert RealProduct.objects.count() == 1


def test_unset_override_reuses_the_generated_sku_row(admin_user, scaffolding):
    """Legacy `get_or_create`: an existing generated-SKU row is reused, not refused."""
    channel, profile, source = scaffolding
    generated = RealProduct.objects.create(sku=pim_writer.generate_sku(source, "X-102"))
    sp = SourceProductFactory(source=source, external_id="X-102", data={"weight": "0.150"})

    product = pim_writer.init_push_to_channel(sp, profile, channel.idx, admin_user)

    assert product.real_product_id == generated.id


# --- option used ------------------------------------------------------------------------------


def test_override_creates_the_supplied_sku(admin_user, scaffolding):
    channel, profile, source = scaffolding
    sp = SourceProductFactory(source=source, external_id="X-200", data={"weight": "0.150"}, sku_override="OWN-200")

    product = pim_writer.init_push_to_channel(sp, profile, channel.idx, admin_user)

    assert product.real_product.sku == "OWN-200"
    assert not RealProduct.objects.filter(sku=pim_writer.generate_sku(source, "X-200")).exists()
    assert product.real_product.weight == Decimal("0.150")
    sp.refresh_from_db()
    assert sp.real_product_id == product.real_product_id


def test_override_is_stripped(admin_user, scaffolding):
    channel, profile, source = scaffolding
    sp = SourceProductFactory(source=source, external_id="X-201", sku_override="  OWN-201  ")

    product = pim_writer.init_push_to_channel(sp, profile, channel.idx, admin_user)

    assert product.real_product.sku == "OWN-201"


def test_override_collision_refuses_and_writes_nothing(admin_user, scaffolding):
    channel, profile, source = scaffolding
    RealProduct.objects.create(sku="TAKEN-1")
    sp = SourceProductFactory(source=source, external_id="X-202", sku_override="TAKEN-1")

    with pytest.raises(ValueError, match="TAKEN-1"):
        pim_writer.init_push_to_channel(sp, profile, channel.idx, admin_user)

    assert list(RealProduct.objects.values_list("sku", flat=True)) == ["TAKEN-1"]
    assert not Product.objects.exists()
    sp.refresh_from_db()
    assert sp.real_product_id is None


@pytest.mark.parametrize("value", ["", "   "])
def test_empty_override_refuses(admin_user, scaffolding, value):
    channel, profile, source = scaffolding
    sp = SourceProductFactory(source=source, external_id="X-203", sku_override=value)

    with pytest.raises(ValueError, match="sku_override"):
        pim_writer.init_push_to_channel(sp, profile, channel.idx, admin_user)

    assert not RealProduct.objects.exists()


def test_override_reserved_route_word_refuses(admin_user, scaffolding):
    channel, profile, source = scaffolding
    sp = SourceProductFactory(source=source, external_id="X-204", sku_override="bulk")

    with pytest.raises(ValueError):
        pim_writer.init_push_to_channel(sp, profile, channel.idx, admin_user)

    assert not RealProduct.objects.exists()


def test_override_skips_ean_auto_match_and_does_not_fall_back(admin_user, scaffolding):
    """A supplied SKU is the caller's decision: an EAN match never silently replaces it."""
    channel, profile, source = scaffolding
    existing = RealProduct.objects.create(sku="PIM-EAN", ean=_EAN, weight=Decimal("0.150"))
    sp = SourceProductFactory(
        source=source, external_id="X-205", ean=_EAN, data={"weight": "0.150"}, sku_override="OWN-205"
    )

    product = pim_writer.init_push_to_channel(sp, profile, channel.idx, admin_user)

    assert product.real_product.sku == "OWN-205"
    assert product.real_product_id != existing.id
    assert not IntegrationEvent.objects.filter(event_type=EventType.AUTO_LINKED_TO_EXISTING_REALPRODUCT.value).exists()


def test_existing_link_outranks_override(admin_user, scaffolding):
    channel, profile, source = scaffolding
    linked = RealProduct.objects.create(sku="PIM-LINKED")
    sp = SourceProductFactory(source=source, external_id="X-206", real_product=linked, sku_override="OWN-206")

    product = pim_writer.init_push_to_channel(sp, profile, channel.idx, admin_user)

    assert product.real_product_id == linked.id
    assert not RealProduct.objects.filter(sku="OWN-206").exists()


def test_force_repush_unlinked_override_creates_the_supplied_sku(admin_user, scaffolding):
    channel, profile, source = scaffolding
    sp = SourceProductFactory(source=source, external_id="X-207", sku_override="OWN-207")

    product = pim_writer.force_repush_to_channel(sp, profile, channel.idx, admin_user)

    assert product.real_product.sku == "OWN-207"


def test_force_repush_unlinked_override_never_writes_onto_a_foreign_sku(admin_user, scaffolding):
    """An unlinked SP whose supplied SKU already exists does not adopt that row; it refuses."""
    channel, profile, source = scaffolding
    RealProduct.objects.create(sku="TAKEN-2")
    sp = SourceProductFactory(source=source, external_id="X-208", sku_override="TAKEN-2")

    with pytest.raises(ValueError, match="TAKEN-2"):
        pim_writer.force_repush_to_channel(sp, profile, channel.idx, admin_user)

    assert not Product.objects.exists()


# --- caller path: update_sp -------------------------------------------------------------------


def test_update_sp_sets_and_clears_override():
    sp = SourceProductFactory()

    product_service.update_sp(sp.pk, sku_override="OWN-300")
    assert SourceProduct.objects.get(pk=sp.pk).sku_override == "OWN-300"

    product_service.update_sp(sp.pk, sku_override="")
    assert SourceProduct.objects.get(pk=sp.pk).sku_override is None
