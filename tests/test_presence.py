"""Shared p2p group presence model."""

from __future__ import annotations

import pytest

from hsync_common.models.presence import (
    ActivityState,
    Backlog,
    ConnectionState,
    DevicePresence,
    GroupPresence,
    InventoryState,
    build_device,
)


def _device(cid: str, **kw) -> DevicePresence:
    defaults = {
        "cid": cid,
        "label": cid,
        "role": "member",
        "connection": ConnectionState.CONNECTED,
        "activity": ActivityState.IDLE,
        "inventory": InventoryState.PUBLISHED,
        "last_seen": 1.0,
        "backlog": None,
    }
    defaults.update(kw)
    return DevicePresence(**defaults)


def test_group_presence_round_trips_and_derives_counts():
    group = GroupPresence(
        authority_cid="A",
        authority_instance="term-1",
        generation=3,
        revision=9,
        devices=(
            _device("A", role="master", inventory=InventoryState.NOT_APPLICABLE),
            _device("B", inventory=InventoryState.PENDING),
            _device("C", connection=ConnectionState.OFFLINE),
        ),
        updated_at=2.0,
    )

    payload = group.to_payload()
    restored = GroupPresence.from_payload(payload)

    assert restored == group
    assert restored.known_count == 3
    assert restored.connected_count == 2
    assert restored.indexing_count == 1
    assert restored.offline_count == 1
    assert restored.up_to_date_count == 0


def test_up_to_date_requires_a_zero_backlog():
    group = GroupPresence(
        authority_cid="A",
        authority_instance="t",
        generation=1,
        revision=1,
        devices=(
            _device("A", role="master", inventory=InventoryState.NOT_APPLICABLE),
            _device("B", backlog=Backlog()),
            _device("C", backlog=Backlog(pending_there=1)),
        ),
        updated_at=1.0,
    )

    assert group.up_to_date_count == 1


def test_authority_must_be_in_the_roster_and_cids_unique():
    with pytest.raises(ValueError):
        GroupPresence.from_payload(
            {
                "authority_cid": "A",
                "authority_instance": "t",
                "generation": 1,
                "revision": 1,
                "devices": [_device("B").to_payload()],
                "updated_at": 1.0,
            }
        )

    with pytest.raises(ValueError):
        GroupPresence.from_payload(
            {
                "authority_cid": "A",
                "authority_instance": "t",
                "generation": 1,
                "revision": 1,
                "devices": [_device("A").to_payload(), _device("A").to_payload()],
                "updated_at": 1.0,
            }
        )


@pytest.mark.parametrize("label", ["", " nas", "nas\nforged", "n" * 65, None])
def test_roster_label_must_be_a_valid_device_name(label):
    payload = _device("A").to_payload() | {"label": label}
    with pytest.raises(ValueError, match="label"):
        DevicePresence.from_payload(payload)


def test_unnamed_device_is_labelled_by_its_short_cid():
    assert build_device("AlphaMaster1234567890").label == "AlphaMas"
    assert build_device("AlphaMaster1234567890", label="nas").label == "nas"
