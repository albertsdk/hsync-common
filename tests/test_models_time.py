"""Tests for the ``GET /api/v1/time`` wire model (``hsync_common.models.time``)."""

from dataclasses import fields

import pytest

from hsync_common.clock import ClockSource
from hsync_common.models.time import (
    TimeSyncReply,
    WireReference,
    parse_time_sync_reply,
    time_sync_reply_schema,
)


class TestWireVocabulary:
    """The wire reports the anchor of *this* node, never one it adopted."""

    def test_a_master_is_not_a_wire_reference(self):
        values = {reference.value for reference in WireReference}
        assert ClockSource.MASTER.value not in values
        assert values == {
            ClockSource.LOCAL.value,
            ClockSource.SERVER.value,
            ClockSource.NTP.value,
            ClockSource.RENDEZVOUS.value,
        }

    def test_every_wire_value_exists_in_the_store_vocabulary(self):
        # A consumer maps a reply to the anchor it records by value, so the two
        # enums must never diverge on a string.
        assert {reference.value for reference in WireReference} <= {
            source.value for source in ClockSource
        }

    def test_a_consumer_side_anchor_is_not_constructible(self):
        with pytest.raises(TypeError, match="not a wire reference"):
            TimeSyncReply(timestamp=1_700_000_000.0, reference=ClockSource.MASTER)


class TestTimeSyncReplyConstruction:
    """The serving side cannot build an inconsistent body."""

    def test_the_server_reference_carries_no_measurement(self):
        reply = TimeSyncReply(timestamp=1_700_000_000.0, reference=WireReference.SERVER)
        assert reply.to_wire() == {
            "timestamp": 1_700_000_000.0,
            "reference": "server",
            "uncertainty_s": None,
            "age_s": None,
        }

    def test_a_measured_reference_round_trips(self):
        reply = TimeSyncReply(
            timestamp=1_700_000_000.5,
            reference=WireReference.NTP,
            uncertainty_s=0.012,
            age_s=41.0,
        )
        assert parse_time_sync_reply(reply.to_wire()) == reply

    def test_an_unanchored_node_reports_nulls(self):
        reply = TimeSyncReply(timestamp=1_700_000_000.0)
        assert reply.to_wire()["reference"] is None

    @pytest.mark.parametrize("source", [WireReference.NTP, WireReference.RENDEZVOUS])
    def test_a_measured_reference_requires_its_measurement(self, source):
        with pytest.raises(ValueError, match="required for a measured reference"):
            TimeSyncReply(timestamp=1_700_000_000.0, reference=source)
        with pytest.raises(ValueError, match="required for a measured reference"):
            TimeSyncReply(timestamp=1_700_000_000.0, reference=source, uncertainty_s=0.1)

    def test_a_local_basis_carries_no_measurement(self):
        reply = TimeSyncReply(timestamp=1_700_000_000.0, reference=WireReference.LOCAL)
        assert reply.to_wire() == {
            "timestamp": 1_700_000_000.0,
            "reference": "local",
            "uncertainty_s": None,
            "age_s": None,
        }

    @pytest.mark.parametrize("source", [WireReference.SERVER, WireReference.LOCAL, None])
    def test_an_unmeasured_reference_forbids_a_measurement(self, source):
        with pytest.raises(ValueError, match="forbidden otherwise"):
            TimeSyncReply(timestamp=1_700_000_000.0, reference=source, uncertainty_s=0.1, age_s=1.0)

    @pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
    def test_a_non_finite_timestamp_is_rejected(self, bad):
        with pytest.raises(ValueError, match="finite"):
            TimeSyncReply(timestamp=bad)


class TestParseTimeSyncReply:
    """Untrusted input is validated whole, never interpreted partially."""

    def test_a_well_formed_body_is_parsed(self):
        reply = parse_time_sync_reply(
            {
                "timestamp": 1_700_000_000.25,
                "reference": "rendezvous",
                "uncertainty_s": 0.6,
                "age_s": 3.0,
            }
        )
        assert reply is not None
        assert reply.reference is WireReference.RENDEZVOUS
        assert reply.uncertainty_s == 0.6

    def test_a_numeric_string_timestamp_is_accepted(self):
        reply = parse_time_sync_reply({"timestamp": "1700000000.5", "reference": None})
        assert reply is not None
        assert reply.timestamp == 1_700_000_000.5

    @pytest.mark.parametrize(
        "payload",
        [
            None,
            [],
            "timestamp",
            {},
            {"reference": None},
            {"timestamp": True, "reference": None},
            {"timestamp": "nope", "reference": None},
            {"timestamp": float("nan"), "reference": None},
            {"timestamp": float("inf"), "reference": None},
            {"timestamp": -1.0, "reference": None},
        ],
    )
    def test_an_unusable_timestamp_is_discarded(self, payload):
        assert parse_time_sync_reply(payload) is None

    @pytest.mark.parametrize(
        "payload",
        [
            {"timestamp": 1.0, "reference": "master"},
            {"timestamp": 1.0, "reference": "bogus"},
            {"timestamp": 1.0, "reference": 7},
            {"timestamp": 1.0, "reference": "ntp"},
            {"timestamp": 1.0, "reference": "ntp", "uncertainty_s": 0.1},
            {"timestamp": 1.0, "reference": "server", "uncertainty_s": 0.1, "age_s": 1.0},
            {"timestamp": 1.0, "reference": None, "age_s": 1.0},
        ],
    )
    def test_an_incoherent_reference_is_discarded(self, payload):
        assert parse_time_sync_reply(payload) is None

    @pytest.mark.parametrize("value", [-0.5, "NaN", "Infinity", True, [], {}])
    def test_a_malformed_measurement_is_discarded(self, value):
        payload = {"timestamp": 1.0, "reference": "ntp", "uncertainty_s": value, "age_s": 1.0}
        assert parse_time_sync_reply(payload) is None

    def test_the_legacy_boolean_flag_is_not_a_reference(self):
        # ``trusted`` is not part of the contract: a body carrying only it is
        # unanchored, so a stale peer cannot claim trust with an old field.
        reply = parse_time_sync_reply({"timestamp": 1.0, "trusted": True})
        assert reply is not None
        assert reply.reference is None


class TestTimeSyncReplySchema:
    """The published schema is derived from the model, never restated."""

    def test_the_schema_lists_exactly_the_model_fields(self):
        schema = time_sync_reply_schema()
        declared = [field.name for field in fields(TimeSyncReply)]
        assert schema["required"] == declared
        assert list(schema["properties"]) == declared
        assert schema["additionalProperties"] is False

    def test_the_accepted_references_are_the_wire_sources(self):
        schema = time_sync_reply_schema()
        reference = schema["properties"]["reference"]["oneOf"]
        assert reference[1] == {"type": "null"}
        assert set(reference[0]["enum"]) == {member.value for member in WireReference}
        # A consumer-side label is never advertised.
        assert ClockSource.MASTER.value not in reference[0]["enum"]

    @pytest.mark.parametrize(
        "reply",
        [
            TimeSyncReply(timestamp=1_700_000_000.0, reference=WireReference.SERVER),
            TimeSyncReply(timestamp=1_700_000_000.0, reference=WireReference.LOCAL),
            TimeSyncReply(
                timestamp=1_700_000_000.5,
                reference=WireReference.NTP,
                uncertainty_s=0.012,
                age_s=41.0,
            ),
            TimeSyncReply(timestamp=1_700_000_000.0),
        ],
    )
    def test_every_served_body_conforms_to_the_schema(self, reply):
        schema = time_sync_reply_schema()
        body = reply.to_wire()
        properties = schema["properties"]
        assert set(body) == set(properties)
        allowed = properties["reference"]["oneOf"][0]["enum"]
        assert body["reference"] is None or body["reference"] in allowed
        assert isinstance(body["timestamp"], float)
        for name in ("uncertainty_s", "age_s"):
            value = body[name]
            assert value is None or isinstance(value, float)
            if value is not None:
                assert value >= properties[name]["anyOf"][0]["minimum"]

    def test_the_schema_is_json_serialisable(self):
        import json

        assert json.loads(json.dumps(time_sync_reply_schema())) == time_sync_reply_schema()
