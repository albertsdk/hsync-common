"""P2P group presence: one authoritative roster for the serving node and its peers.

The serving node (the elected master) is the single source of truth for who is
in the p2p group and what state each device is in. A slave renders the snapshot
it receives over the authenticated presence bootstrap and WebSocket control
channel; it never derives membership from mDNS, a scalar TXT count, or a guessed
self entry.

Consumers: ``hsync-client`` (coordinator and UI event emitter),
``hsync-desktop`` (device summary/list and live activity),
``hsync-android`` (p2p presence mirror), shared protocol fixtures/tests.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from hsync_common.coercion import is_strict_int
from hsync_common.device_name import is_valid_device_name
from hsync_common.ids import short_cid


class ConnectionState(StrEnum):
    """Whether the serving node has a live, admitted path to the device."""

    DISCOVERED = "discovered"
    CONNECTED = "connected"
    OFFLINE = "offline"


class ActivityState(StrEnum):
    """Coarse transfer activity; per-file detail stays with the observer."""

    UNKNOWN = "unknown"
    IDLE = "idle"
    TRANSFERRING = "transferring"


class InventoryState(StrEnum):
    """Whether the device's inventory is expected and committed."""

    UNKNOWN = "unknown"
    PENDING = "pending"
    PUBLISHED = "published"
    NOT_APPLICABLE = "not_applicable"


@dataclass(frozen=True)
class Backlog:
    """One device's backlog against the share it is compared with."""

    pending_here: int = 0
    pending_there: int = 0
    held: int = 0

    def to_payload(self) -> dict[str, int]:
        return {
            "pending_here": self.pending_here,
            "pending_there": self.pending_there,
            "held": self.held,
        }

    @classmethod
    def from_payload(cls, value: object) -> Backlog | None:
        if value is None:
            return None
        if not isinstance(value, dict):
            raise ValueError("backlog must be an object")
        return cls(
            pending_here=_non_negative_int(value.get("pending_here"), "pending_here"),
            pending_there=_non_negative_int(value.get("pending_there"), "pending_there"),
            held=_non_negative_int(value.get("held"), "held"),
        )


@dataclass(frozen=True)
class DevicePresence:
    """One device in the authoritative p2p roster.

    ``label`` is the device name the peer declared at admission, or its short CID
    while no name is known. It is display text: every lookup uses ``cid``.
    """

    cid: str
    label: str
    role: str
    connection: ConnectionState
    activity: ActivityState = ActivityState.UNKNOWN
    inventory: InventoryState = InventoryState.UNKNOWN
    last_seen: float | None = None
    backlog: Backlog | None = None

    def to_payload(self) -> dict[str, Any]:
        return {
            "cid": self.cid,
            "label": self.label,
            "role": self.role,
            "connection": self.connection.value,
            "activity": self.activity.value,
            "inventory": self.inventory.value,
            "last_seen": self.last_seen,
            "backlog": self.backlog.to_payload() if self.backlog is not None else None,
        }

    @classmethod
    def from_payload(cls, value: object) -> DevicePresence:
        if not isinstance(value, dict):
            raise ValueError("device must be an object")
        cid = value.get("cid")
        label = value.get("label")
        role = value.get("role")
        if not isinstance(cid, str) or not cid:
            raise ValueError("device.cid must be a non-empty string")
        if not isinstance(label, str) or not is_valid_device_name(label):
            raise ValueError("device.label must be a valid device name")
        if not isinstance(role, str) or not role:
            raise ValueError("device.role must be a non-empty string")
        last_seen = value.get("last_seen")
        if last_seen is not None and not isinstance(last_seen, (int, float)):
            raise ValueError("device.last_seen must be a number or null")
        return cls(
            cid=cid,
            label=label,
            role=role,
            connection=ConnectionState(_enum_value(value.get("connection"), "connection")),
            activity=ActivityState(_enum_value(value.get("activity"), "activity")),
            inventory=InventoryState(_enum_value(value.get("inventory"), "inventory")),
            last_seen=float(last_seen) if last_seen is not None else None,
            backlog=Backlog.from_payload(value.get("backlog")),
        )


@dataclass(frozen=True)
class GroupPresence:
    """Authoritative snapshot of the p2p group, bounded and display-ready."""

    authority_cid: str
    authority_instance: str
    generation: int
    revision: int
    devices: tuple[DevicePresence, ...]
    updated_at: float

    def count(self, state: ConnectionState) -> int:
        return sum(1 for device in self.devices if device.connection is state)

    @property
    def known_count(self) -> int:
        return len(self.devices)

    @property
    def connected_count(self) -> int:
        return sum(1 for device in self.devices if device.connection is ConnectionState.CONNECTED)

    @property
    def syncing_count(self) -> int:
        return sum(
            1
            for device in self.devices
            if device.connection is ConnectionState.CONNECTED
            and device.activity is ActivityState.TRANSFERRING
        )

    @property
    def indexing_count(self) -> int:
        return sum(
            1
            for device in self.devices
            if device.connection is ConnectionState.CONNECTED
            and device.inventory is InventoryState.PENDING
        )

    @property
    def offline_count(self) -> int:
        return sum(1 for device in self.devices if device.connection is ConnectionState.OFFLINE)

    @property
    def up_to_date_count(self) -> int:
        return sum(
            1
            for device in self.devices
            if device.connection is ConnectionState.CONNECTED
            and device.inventory is InventoryState.PUBLISHED
            and device.backlog is not None
            and device.backlog.pending_here == 0
            and device.backlog.pending_there == 0
        )

    def to_payload(self) -> dict[str, Any]:
        return {
            "authority_cid": self.authority_cid,
            "authority_instance": self.authority_instance,
            "generation": self.generation,
            "revision": self.revision,
            "devices": [device.to_payload() for device in self.devices],
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_payload(cls, value: object) -> GroupPresence:
        if not isinstance(value, dict):
            raise ValueError("presence must be an object")
        authority_cid = value.get("authority_cid")
        authority_instance = value.get("authority_instance")
        if not isinstance(authority_cid, str) or not authority_cid:
            raise ValueError("authority_cid must be a non-empty string")
        if not isinstance(authority_instance, str) or not authority_instance:
            raise ValueError("authority_instance must be a non-empty string")
        devices_raw = value.get("devices")
        if not isinstance(devices_raw, list):
            raise ValueError("devices must be a list")
        devices = tuple(DevicePresence.from_payload(device) for device in devices_raw)
        if not any(device.cid == authority_cid for device in devices):
            raise ValueError("devices must include the authority")
        if len({device.cid for device in devices}) != len(devices):
            raise ValueError("devices must have unique CIDs")
        updated_at = value.get("updated_at")
        if not isinstance(updated_at, (int, float)):
            raise ValueError("updated_at must be a number")
        return cls(
            authority_cid=authority_cid,
            authority_instance=authority_instance,
            generation=_non_negative_int(value.get("generation"), "generation"),
            revision=_non_negative_int(value.get("revision"), "revision"),
            devices=devices,
            updated_at=float(updated_at),
        )


def _enum_value(value: object, field_name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string")
    return value


def _non_negative_int(value: object, field_name: str) -> int:
    if not is_strict_int(value):
        raise ValueError(f"{field_name} must be a non-negative integer")
    return value


def build_device(
    cid: str,
    *,
    label: str | None = None,
    role: str = "member",
    connection: ConnectionState = ConnectionState.DISCOVERED,
    activity: ActivityState = ActivityState.UNKNOWN,
    inventory: InventoryState = InventoryState.UNKNOWN,
    last_seen: float | None = None,
    backlog: Backlog | None = None,
) -> DevicePresence:
    """Build a roster entry; a device without a known name is labelled by its short CID."""
    return DevicePresence(
        cid=cid,
        label=label or short_cid(cid),
        role=role,
        connection=connection,
        activity=activity,
        inventory=inventory,
        last_seen=last_seen,
        backlog=backlog,
    )
