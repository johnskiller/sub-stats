"""Tests for the consumer_metrics.subscriber module.

Covers:
  - Negative latency clamping (P1 robustness)
  - ConnectionRefusedError / OSError handling (P1 robustness)
  - Graceful _on_connect with rc != 0
  - Short payload rejection
"""

from __future__ import annotations

import struct
from unittest.mock import MagicMock, patch

import pytest

from consumer_metrics.config import Config, MqttConfig, TestConfig
from consumer_metrics.subscriber import HEADER_FMT, Subscriber

# ---------------------------------------------------------------------------
# Fixtures / Helpers
# ---------------------------------------------------------------------------


def _make_config(**kwargs) -> Config:
    """Create a Config with subscriber-appropriate defaults."""
    return Config(
        mqtt=MqttConfig(
            host=kwargs.get("host", "localhost"),
            port=kwargs.get("port", 1883),
            topic=kwargs.get("topic", "test/latency"),
        ),
        test=TestConfig(
            message_count=kwargs.get("count", 10),
            test_timeout=kwargs.get("timeout", 5.0),
        ),
    )


def _make_payload(ts_ns: int, seq: int = 1, payload_id: int = 0) -> bytes:
    """Build a valid 28-byte PAYLOAD_SPEC message."""
    return struct.pack(HEADER_FMT, ts_ns, seq, 0, payload_id)


def _make_msg(payload: bytes) -> MagicMock:
    msg = MagicMock()
    msg.payload = payload
    return msg


@pytest.fixture
def sub():
    """Fresh Subscriber instance with default config."""
    return Subscriber(_make_config())


# ---------------------------------------------------------------------------
# Negative Latency Clamping  (P1)
# ---------------------------------------------------------------------------


class TestNegativeLatencyClamping:
    """_on_message must clamp negative latency to 0 (clock-skew protection)."""

    def test_future_timestamp_clamped(self, sub):
        """ts_ns > now_ns → latency clamped to 0."""
        with patch("consumer_metrics.subscriber.time.monotonic_ns", return_value=1000):
            with patch("consumer_metrics.subscriber.time.time_ns", return_value=1000):
                msg = _make_msg(_make_payload(ts_ns=2000))
                sub._on_message(None, None, msg)
        assert sub._received[0]["latency_ns"] == 0

    def test_past_timestamp_preserved(self, sub):
        """ts_ns < now_ns → positive latency unchanged."""
        with patch("consumer_metrics.subscriber.time.monotonic_ns", return_value=2000):
            with patch("consumer_metrics.subscriber.time.time_ns", return_value=2000):
                msg = _make_msg(_make_payload(ts_ns=1000))
                sub._on_message(None, None, msg)
        assert sub._received[0]["latency_ns"] == 1000

    def test_exactly_zero_latency(self, sub):
        """ts_ns == now_ns → zero latency (edge case)."""
        with patch("consumer_metrics.subscriber.time.monotonic_ns", return_value=5000):
            with patch("consumer_metrics.subscriber.time.time_ns", return_value=5000):
                msg = _make_msg(_make_payload(ts_ns=5000))
                sub._on_message(None, None, msg)
        assert sub._received[0]["latency_ns"] == 0

    def test_large_negative_clamped(self, sub):
        """ts_ns >> now_ns (massive clock skew) → clamped to 0."""
        with patch("consumer_metrics.subscriber.time.monotonic_ns", return_value=1000):
            with patch("consumer_metrics.subscriber.time.time_ns", return_value=1000):
                msg = _make_msg(_make_payload(ts_ns=10**15))
                sub._on_message(None, None, msg)
        assert sub._received[0]["latency_ns"] == 0

    def test_multiple_messages_all_clamped(self, sub):
        """All negative latencies in a batch are clamped independently."""
        with patch("consumer_metrics.subscriber.time.monotonic_ns", return_value=1000):
            with patch("consumer_metrics.subscriber.time.time_ns", return_value=1000):
                for ts in [2000, 3000, 5000]:
                    sub._on_message(None, None, _make_msg(_make_payload(ts_ns=ts)))
        assert all(r["latency_ns"] == 0 for r in sub._received)

    def test_mixed_negative_and_positive(self, sub):
        """Mixture of past and future timestamps: past preserved, future clamped."""
        with patch("consumer_metrics.subscriber.time.monotonic_ns") as mock_mono:
            with patch("consumer_metrics.subscriber.time.time_ns") as mock_real:
                # Past first
                mock_mono.return_value = 2000
                mock_real.return_value = 2000
                sub._on_message(None, None, _make_msg(_make_payload(ts_ns=500)))
                # Then future
                mock_mono.return_value = 2000
                mock_real.return_value = 2000
                sub._on_message(None, None, _make_msg(_make_payload(ts_ns=3500)))

        assert sub._received[0]["latency_ns"] == 1500  # 2000-500
        assert sub._received[1]["latency_ns"] == 0  # clamped


# ---------------------------------------------------------------------------
# Connection Error Handling  (P1)
# ---------------------------------------------------------------------------


class TestConnectionErrorHandling:
    """run() must catch ConnectionRefusedError and OSError gracefully."""

    def test_connection_refused(self, sub):
        """ConnectionRefusedError → sys.exit(1) with broker message."""
        sub._client.connect = MagicMock(side_effect=ConnectionRefusedError())

        with pytest.raises(SystemExit) as exc:
            sub.run()
        assert exc.value.code == 1

    def test_oserror_connect(self, sub):
        """Generic OSError → sys.exit(1)."""
        sub._client.connect = MagicMock(side_effect=OSError("socket error"))

        with pytest.raises(SystemExit) as exc:
            sub.run()
        assert exc.value.code == 1

    def test_oserror_subclass_timeout(self, sub):
        """TimeoutError (OSError subclass) → sys.exit(1)."""
        sub._client.connect = MagicMock(side_effect=TimeoutError("timed out"))

        with pytest.raises(SystemExit) as exc:
            sub.run()
        assert exc.value.code == 1

    def test_connect_success_does_not_exit(self, sub):
        """Successful connect → run() continues (no sys.exit)."""
        # Mock connect to succeed, and loop_start to be safe
        sub._client.connect = MagicMock(return_value=None)
        sub._client.loop_start = MagicMock()
        sub._client.loop_stop = MagicMock()
        # Prevent actual sleep in the run loop
        with patch("consumer_metrics.subscriber.time.sleep"):
            records = sub.run()

        sub._client.connect.assert_called_once()
        assert isinstance(records, list)


# ---------------------------------------------------------------------------
# _on_connect with non-zero rc
# ---------------------------------------------------------------------------


class TestOnConnect:
    """_on_connect should signal failure instead of abrupt sys.exit."""

    def test_rc_zero_subscribes(self, sub):
        """rc=0 → subscribe is called."""
        sub._client.subscribe = MagicMock()
        sub._on_connect(None, None, None, 0)
        sub._client.subscribe.assert_called_once_with(sub._topic, sub._qos)
        assert not sub._done

    def test_rc_nonzero_graceful(self, sub):
        """rc!=0 → sets _done=True (does not sys.exit)."""
        sub._on_connect(None, None, None, 5)
        assert sub._done


# ---------------------------------------------------------------------------
# Payload Rejection
# ---------------------------------------------------------------------------


class TestShortPayload:
    """Messages shorter than HEADER_SIZE must be skipped."""

    def test_short_payload_skipped(self, sub):
        """Payload < 28 bytes → rejected, no record appended."""
        msg = _make_msg(b"short")
        sub._on_message(None, None, msg)
        assert len(sub._received) == 0

    def test_payload_exactly_header_size(self, sub):
        """Payload == 28 bytes → accepted."""
        with patch("consumer_metrics.subscriber.time.monotonic_ns", return_value=5000):
            with patch("consumer_metrics.subscriber.time.time_ns", return_value=5000):
                msg = _make_msg(_make_payload(ts_ns=1000))
                sub._on_message(None, None, msg)
        assert len(sub._received) == 1

    def test_empty_payload_skipped(self, sub):
        """Empty payload → rejected."""
        msg = _make_msg(b"")
        sub._on_message(None, None, msg)
        assert len(sub._received) == 0


# ---------------------------------------------------------------------------
# Message Count & Done Signal
# ---------------------------------------------------------------------------


class TestMessageCounting:
    """Subscriber tracks received count and signals done properly."""

    def test_done_after_expected_count(self, sub):
        """After receiving expected_count messages, _done is True."""
        with patch("consumer_metrics.subscriber.time.monotonic_ns", return_value=5000):
            with patch("consumer_metrics.subscriber.time.time_ns", return_value=5000):
                for i in range(sub._expected):
                    sub._on_message(None, None, _make_msg(_make_payload(ts_ns=1000, seq=i)))
        assert sub._done
        assert len(sub._received) == sub._expected

    def test_not_done_before_expected(self, sub):
        """Before reaching expected_count, _done is False."""
        with patch("consumer_metrics.subscriber.time.monotonic_ns", return_value=5000):
            with patch("consumer_metrics.subscriber.time.time_ns", return_value=5000):
                for i in range(sub._expected - 1):
                    sub._on_message(None, None, _make_msg(_make_payload(ts_ns=1000, seq=i)))
        assert not sub._done
        assert len(sub._received) == sub._expected - 1
