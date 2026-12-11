"""The one comparison of a Function's ``vpc:`` block with its live binding."""

from __future__ import annotations

import pytest

from lambwright.models.vpc import VpcSpec
from lambwright.services.gateway import LiveConfiguration
from lambwright.services.vpc_binding import VpcBindingClassifier


def live(subnets=(), groups=()):
    return LiveConfiguration(
        version="$LATEST",
        image_uri=None,
        command=[],
        memory=256,
        timeout=30,
        ephemeral_storage=512,
        environment={},
        subnets=list(subnets),
        security_groups=list(groups),
    )


BLOCK = VpcSpec(subnets=["subnet-1", "subnet-2"], security_groups=["sg-1"])


@pytest.mark.parametrize(
    ("vpc", "current", "kind", "send"),
    [
        (BLOCK, live(), "binding", True),
        (BLOCK, live(["subnet-1", "subnet-3"], ["sg-1"]), "rebinding", True),
        (BLOCK, live(["subnet-1", "subnet-2"], ["sg-2"]), "rebinding", True),
        (BLOCK, live(["subnet-2", "subnet-1"], ["sg-1"]), "", True),
        (None, live(["subnet-1"], ["sg-1"]), "unbinding", True),
        (None, live(), "", False),
        (BLOCK, live(["subnet-1", "subnet-2"]), "rebinding", True),
        (None, live(["subnet-1"]), "unbinding", True),
    ],
    ids=[
        "binding",
        "subnet-differs",
        "group-differs",
        "same-ids-other-order",
        "unbinding",
        "never-bound",
        "bound-without-groups",
        "unbinding-without-groups",
    ],
)
def test_classify(vpc, current, kind, send):
    change = VpcBindingClassifier().classify(vpc, current)
    assert (change.kind, change.send) == (kind, send)


def test_field_changes_names_only_the_differing_field_sorted():
    current = live(["subnet-2", "subnet-1"], ["sg-9"])
    changes = VpcBindingClassifier().field_changes(BLOCK, current)
    assert changes == [("security_groups", ["sg-9"], ["sg-1"])]


def test_field_changes_reports_both_fields():
    current = live(["subnet-3"], ["sg-9"])
    changes = VpcBindingClassifier().field_changes(BLOCK, current)
    assert changes == [
        ("subnets", ["subnet-3"], ["subnet-1", "subnet-2"]),
        ("security_groups", ["sg-9"], ["sg-1"]),
    ]


def test_field_changes_is_empty_for_equal_sets_in_any_order():
    current = live(["subnet-2", "subnet-1"], ["sg-1"])
    assert VpcBindingClassifier().field_changes(BLOCK, current) == []


def test_field_changes_without_a_block_wants_nothing():
    current = live(["subnet-1"], [])
    assert VpcBindingClassifier().field_changes(None, current) == [
        ("subnets", ["subnet-1"], [])
    ]
