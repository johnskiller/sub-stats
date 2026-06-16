"""Tests for the consumer_metrics.subscriber module.

Covers:
  - Negative latency clamping (P1 robustness)
  - ConnectionRefusedError / OSError handling (P1 robustness)
  - Graceful _on_connect with rc != 0
  - Short payload rejection
"""

from __future__ import annotations

import signal
import struct
import threading
from unittest.mock import MagicMock, patch, call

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
        """Second message with stable ts_ns latency preserves relative difference."""
        with patch("consumer_metrics.subscriber.time.monotonic_ns", return_value=2000):
            with patch("consumer_metrics.subscriber.time.time_ns", return_value=2000):
                msg = _make_msg(_make_payload(ts_ns=1000))  # first: offset=1000, lat=0
                sub._on_message(None, None, msg)
        msg2 = _make_msg(_make_payload(ts_ns=500))
        with patch("consumer_metrics.subscriber.time.monotonic_ns", return_value=2000):
            with patch("consumer_metrics.subscriber.time.time_ns", return_value=2000):
                sub._on_message(None, None, msg2)  # lat = max(0,2000-(500+1000))=500
        assert sub._received[1]["latency_ns"] == 500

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
        """After rebase: future timestamps clamped, past preserved as relative delta."""
        with patch("consumer_metrics.subscriber.time.monotonic_ns") as mock_mono:
            with patch("consumer_metrics.subscriber.time.time_ns") as mock_real:
                # First message sets the rebase offset (lat=0)
                mock_mono.return_value = 2000
                mock_real.return_value = 2000
                sub._on_message(None, None, _make_msg(_make_payload(ts_ns=500)))
                # Future (ts_ns > now_ns) → clamped
                mock_mono.return_value = 2000
                mock_real.return_value = 2000
                sub._on_message(None, None, _make_msg(_make_payload(ts_ns=3500)))
                # Past (smaller ts_ns than first, so larger true latency) → positive
                mock_mono.return_value = 2000
                mock_real.return_value = 2000
                sub._on_message(None, None, _make_msg(_make_payload(ts_ns=100)))

        assert sub._received[0]["latency_ns"] == 0  # first message rebased to 0
        assert sub._received[1]["latency_ns"] == 0  # 2000-(3500+1500) < 0
        assert sub._received[2]["latency_ns"] == 400  # 2000-(100+1500) = 400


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


# ---------------------------------------------------------------------------
# Dynamic Event Time: Signal (SIGUSR1) + Event Delay  (feature/event_time)
# ---------------------------------------------------------------------------


class TestSignalEvent:
    """Subscriber must support dynamic event-time capture via SIGUSR1."""

    # -- _set_event ------------------------------------------------------------

    def test_set_event_records_monotonic_and_realtime(self, sub):
        """_set_event captures both monotonic and realtime timestamps."""
        with patch("consumer_metrics.subscriber.time.monotonic_ns", return_value=123_000_000):
            with patch("consumer_metrics.subscriber.time.time_ns", return_value=456_000_000):
                sub._set_event(source="test")
        assert sub._event_time_ns == 123_000_000
        assert sub._event_time_realtime_ns == 456_000_000

    def test_set_event_prints_log(self, sub):
        """_set_event prints an event marker log to stderr."""
        with patch("consumer_metrics.subscriber.time.monotonic_ns", return_value=100):
            with patch("consumer_metrics.subscriber.time.time_ns", return_value=200):
                with patch("consumer_metrics.subscriber.print") as mock_print:
                    sub._set_event(source="SIGUSR1")

        assert any(
            "Event marker set via SIGUSR1" in str(c) and "monotonic=100" in str(c)
            for c in mock_print.call_args_list
        )

    def test_set_event_called_twice_updates(self, sub):
        """Calling _set_event twice updates the stored timestamps."""
        with patch("consumer_metrics.subscriber.time.monotonic_ns", side_effect=[100, 200]):
            with patch("consumer_metrics.subscriber.time.time_ns", side_effect=[300, 400]):
                sub._set_event()
                sub._set_event()
        assert sub._event_time_ns == 200
        assert sub._event_time_realtime_ns == 400

    # -- _signal_handler -------------------------------------------------------

    def test_signal_handler_delegates_to_set_event(self, sub):
        """_signal_handler calls _set_event with source='SIGUSR1'."""
        with patch.object(sub, "_set_event") as mock_set:
            sub._signal_handler(signal.SIGUSR1, None)
        mock_set.assert_called_once_with(source="SIGUSR1")

    # -- _setup_signal_handler -------------------------------------------------

    def test_setup_signal_handler_registers_sigusr1(self, sub):
        """_setup_signal_handler calls signal.signal(SIGUSR1, handler)."""
        with patch("consumer_metrics.subscriber.signal.signal") as mock_signal:
            sub._setup_signal_handler()
        mock_signal.assert_called_once_with(signal.SIGUSR1, sub._signal_handler)

    # -- event_delay timer -----------------------------------------------------

    def test_event_delay_starts_timer(self, sub):
        """run() with event_delay > 0 starts a threading.Timer."""
        with patch("consumer_metrics.subscriber.threading.Timer") as mock_timer:
            with patch("consumer_metrics.subscriber.signal.signal"):
                with patch("consumer_metrics.subscriber.Subscriber._setup_signal_handler"):
                    with patch.object(sub, "_client"):
                        with patch("consumer_metrics.subscriber.time.sleep"):
                            sub._event_delay = 5.0
                            sub.run()

        mock_timer.assert_called_once()
        timer_args = mock_timer.call_args[0]
        assert timer_args[0] == 5.0  # delay seconds
        assert timer_args[1] == sub._set_event  # callback

    def test_event_delay_zero_skips_timer(self, sub):
        """run() with event_delay=0 does NOT start a timer."""
        with patch("consumer_metrics.subscriber.threading.Timer") as mock_timer:
            with patch("consumer_metrics.subscriber.signal.signal"):
                with patch("consumer_metrics.subscriber.Subscriber._setup_signal_handler"):
                    with patch.object(sub, "_client"):
                        with patch("consumer_metrics.subscriber.time.sleep"):
                            sub._event_delay = 0.0
                            sub.run()
        mock_timer.assert_not_called()

    # -- Window assignment with signal event time ------------------------------

    def test_window_assignment_uses_signal_event(self, sub):
        """Window labels assigned from signal-triggered _event_time_ns."""
        from consumer_metrics.subscriber import run_subscriber
        from consumer_metrics.config import Config, MqttConfig, TestConfig, EventWindowConfig, OutputConfig

        cfg = Config(
            mqtt=MqttConfig(),
            test=TestConfig(message_count=5),
            output=OutputConfig(mode="json"),
            event_window=EventWindowConfig(
                before_duration=10, during_duration=10, after_duration=10,
            ),
        )

        event_ns = 25_000_000_000  # event at 25s
        #  before: [15s, 24.9s)  during: (25.1s, 34.9s)  after: (35.1s, 45s)
        recs = [
            {"seq": 0, "latency_ns": 0, "receive_monotonic_ns": 5_000_000_000,
             "receive_realtime_ns": 5_000_000_000, "payload_id": 0},
            {"seq": 1, "latency_ns": 0, "receive_monotonic_ns": 18_000_000_000,
             "receive_realtime_ns": 18_000_000_000, "payload_id": 0},
            {"seq": 2, "latency_ns": 0, "receive_monotonic_ns": 28_000_000_000,
             "receive_realtime_ns": 28_000_000_000, "payload_id": 0},
            {"seq": 3, "latency_ns": 0, "receive_monotonic_ns": 38_000_000_000,
             "receive_realtime_ns": 38_000_000_000, "payload_id": 0},
            {"seq": 4, "latency_ns": 0, "receive_monotonic_ns": 50_000_000_000,
             "receive_realtime_ns": 50_000_000_000, "payload_id": 0},
        ]

        with patch("consumer_metrics.subscriber.Subscriber") as MockSub:
            instance = MockSub.return_value
            instance.run.return_value = recs
            instance._event_time_ns = event_ns
            instance._event_time_realtime_ns = event_ns

            with patch("consumer_metrics.subscriber.os.makedirs"):
                with patch("builtins.open"):
                    run_subscriber(cfg, output_path="/tmp/test.json")

        windows = {r["seq"]: r["window"] for r in instance.run.return_value}
        assert windows[0] == "transition"     # t=5s  → before before window
        assert windows[1] == "before"          # t=18s → before zone
        assert windows[2] == "during"          # t=28s → during zone
        assert windows[3] == "after"           # t=38s → after zone
        assert windows[4] == "transition"      # t=50s → past after window


# ---------------------------------------------------------------------------
# Auto-Rebase: k6 Wall Clock  (P4)
# ---------------------------------------------------------------------------


class TestAutoRebaseK6WallClock:
    """Subscriber must auto-rebase k6's wall-clock timestamps (Date.now()*1e6)
    into reasonable latency values relative to subscriber monotonic clock."""

    WALL_CLOCK_BASE = 1_781_576_000_000_000_000  # typical Unix-ns wall clock

    def test_first_message_rebased_to_zero(self, sub):
        """First message always yields 0 latency regardless of clock magnitude."""
        with patch("consumer_metrics.subscriber.time.monotonic_ns", return_value=45_000_000_000):
            with patch("consumer_metrics.subscriber.time.time_ns", return_value=self.WALL_CLOCK_BASE):
                msg = _make_msg(_make_payload(ts_ns=self.WALL_CLOCK_BASE))
                sub._on_message(None, None, msg)
        assert sub._received[0]["latency_ns"] == 0

    def test_second_message_preserves_delta(self, sub):
        """Wall-clock delta between messages is preserved as relative latency."""
        with patch("consumer_metrics.subscriber.time.monotonic_ns") as mock_mono:
            with patch("consumer_metrics.subscriber.time.time_ns") as mock_real:
                # First: offset = 45e9 - 1.78e18 = huge negative
                mock_mono.return_value = 45_000_000_000
                mock_real.return_value = self.WALL_CLOCK_BASE
                sub._on_message(None, None, _make_msg(_make_payload(ts_ns=self.WALL_CLOCK_BASE)))

                # Second: ts_ns advanced by 500_000 (0.5ms), now_ns also by 500_000
                mock_mono.return_value = 45_000_500_000
                mock_real.return_value = self.WALL_CLOCK_BASE + 500_000
                sub._on_message(None, None, _make_msg(_make_payload(
                    ts_ns=self.WALL_CLOCK_BASE + 500_000, seq=1,
                )))

        # Both clocks advanced by same amount → latency ≈ 0
        assert sub._received[1]["latency_ns"] < 100  # sub-μs due to clock granularity

    def test_k6_clock_cross_type(self, sub):
        """Wall-clock ts_ns with different monotonic now_ns yields relative latency."""
        with patch("consumer_metrics.subscriber.time.monotonic_ns") as mock_mono:
            with patch("consumer_metrics.subscriber.time.time_ns") as mock_real:
                # First: rebase
                mock_mono.return_value = 50_000_000_000
                mock_real.return_value = self.WALL_CLOCK_BASE
                sub._on_message(None, None, _make_msg(_make_payload(ts_ns=self.WALL_CLOCK_BASE)))

                # Second: ts_ns advanced by 1ms, now_ns advanced by 1.5ms → 0.5ms latency
                mock_mono.return_value = 50_001_500_000
                mock_real.return_value = self.WALL_CLOCK_BASE + 1_000_000
                sub._on_message(None, None, _make_msg(_make_payload(
                    ts_ns=self.WALL_CLOCK_BASE + 1_000_000, seq=1,
                )))

        # Latency = (now2 - now1) - (ts2 - ts1) = 1.5ms - 1.0ms = 0.5ms = 500_000ns
        assert abs(sub._received[1]["latency_ns"] - 500_000) < 1000  # allow jitter


# ---------------------------------------------------------------------------
# Auto-Rebase: pub.go Monotonic  (P4)
# ---------------------------------------------------------------------------


class TestAutoRebasePubGoMonotonic:
    """Subscriber must auto-rebase pub.go's monotonic timestamps
    (CLOCK_UPTIME_RAW) with no special handling needed."""

    def test_first_msg_is_zero(self, sub):
        """First pub.go message → latency 0 (rebased)."""
        with patch("consumer_metrics.subscriber.time.monotonic_ns", return_value=100_000):
            with patch("consumer_metrics.subscriber.time.time_ns", return_value=500_000):
                msg = _make_msg(_make_payload(ts_ns=99_500))  # 500µs true latency
                sub._on_message(None, None, msg)
        assert sub._received[0]["latency_ns"] == 0

    def test_relative_latency_preserved(self, sub):
        """Relative latency shift between messages is preserved."""
        with patch("consumer_metrics.subscriber.time.monotonic_ns") as mock_mono:
            with patch("consumer_metrics.subscriber.time.time_ns") as mock_real:
                # First msg: true latency = 100_100 - 100_000 = 100µs
                mock_mono.return_value = 100_100
                mock_real.return_value = 200_000
                sub._on_message(None, None, _make_msg(_make_payload(ts_ns=100_000)))
                assert sub._received[0]["latency_ns"] == 0  # rebased

                # Second msg: true latency = 200_200 - 200_000 = 200µs
                # Rebased = 200µs - 100µs = 100µs
                mock_mono.return_value = 200_200
                mock_real.return_value = 300_000
                sub._on_message(None, None, _make_msg(_make_payload(ts_ns=200_000, seq=1)))

        # Second message latency = (200_200-100_100) - (200_000-100_000) = 100_100 - 100_000 = 100ns
        # Wait, let me recalculate.
        # offset = 100_100 - 100_000 = 100
        # latency2 = max(0, 200_200 - (200_000 + 100)) = max(0, 200_200 - 200_100) = 100
        assert sub._received[1]["latency_ns"] == 100

    def test_first_msg_rebase_logged(self, sub):
        """First message triggers a stderr log line about clock alignment."""
        with patch("consumer_metrics.subscriber.time.monotonic_ns", return_value=1000):
            with patch("consumer_metrics.subscriber.time.time_ns", return_value=1000):
                with patch("consumer_metrics.subscriber.print") as mock_print:
                    msg = _make_msg(_make_payload(ts_ns=500))
                    sub._on_message(None, None, msg)

        # Verify the rebase log was printed (contains the offset)
        calls = [str(c) for c in mock_print.call_args_list]
        assert any("Clock aligned" in c and "offset=500" in c for c in calls)
        assert sub._rebase_offset == 500
