import ipaddress
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from bench_switchback import egress
from bench_switchback.config import EgressConfig
from bench_switchback.egress import (
    CHANGED,
    CHANGE_STATUSES,
    DISAGREEMENT,
    UNCHANGED,
    UNVERIFIED,
    INCOMPLETE,
    INVALID_CONFIG,
    MALFORMED,
    QUORUM_NOT_MET,
    TIMEOUT,
    UNREACHABLE,
    EgressFailure,
    HttpTransport,
    VerifiedExit,
    compare_exit,
    exit_key,
    parse_answer,
    verify_exit,
)

A = "https://alpha.example/json"
B = "https://beta.example/json"
C = "https://gamma.example/trace"

IPV4 = b'{"ip": "203.0.113.7", "country": "US", "org": "AS64500 Example LLC"}'
IPV4_OTHER = b'{"ip": "203.0.113.7", "country_iso": "US", "asn": "AS64500"}'
TRACE = b"fl=abc\nip=203.0.113.7\nloc=US\nwarp=off\n"


def config(**overrides):
    values = dict(sources=(A, B, C), quorum=2, timeout_s=5, max_body_bytes=4096, proxy="")
    values.update(overrides)
    return EgressConfig(**values)


class FakeTransport:
    def __init__(self, replies):
        self.replies = dict(replies)
        self.calls = []

    def fetch(self, url, timeout_s, proxy, max_bytes):
        self.calls.append((url, timeout_s, proxy, max_bytes))
        reply = self.replies[url]
        if isinstance(reply, Exception):
            raise reply
        return reply


OTHER = "https://delta.example/json"


def verify_one(body, source=A):
    """Run one body through two agreeing sources: quorum 1 is not a valid config."""
    return verify_exit(
        config(sources=(source, OTHER), quorum=2),
        FakeTransport({source: body, OTHER: body}),
        now=1.0,
    )


def exit_of(address, **overrides):
    parsed = ipaddress.ip_address(address)
    family = "ipv6" if parsed.version == 6 else "ipv4"
    prefix = str(ipaddress.IPv6Network(f"{parsed}/64", strict=False)) if parsed.version == 6 else None
    values = dict(
        address=str(parsed),
        family=family,
        prefix=prefix,
        country="US",
        asn="AS64500",
        warp=None,
        via="direct",
        sources=(A,),
        answers=(),
        checked_at=1.0,
        notes=(),
    )
    values.update(overrides)
    return VerifiedExit(**values)


class ParseTest(unittest.TestCase):
    def test_json_answer_reads_address_country_and_org_asn(self):
        answer = parse_answer(A, IPV4)
        self.assertEqual(answer.address, "203.0.113.7")
        self.assertEqual(answer.family, "ipv4")
        self.assertIsNone(answer.prefix)
        self.assertEqual(answer.country, "US")
        self.assertEqual(answer.asn, "AS64500")
        self.assertIsNone(answer.warp)
        self.assertIn("203.0.113.7", answer.raw)

    def test_json_answer_reads_iso_country_and_asn(self):
        answer = parse_answer(B, IPV4_OTHER)
        self.assertEqual(answer.country, "US")
        self.assertEqual(answer.asn, "AS64500")

    def test_text_trace_answer_reads_ip_location_and_warp(self):
        answer = parse_answer(C, TRACE)
        self.assertEqual(answer.address, "203.0.113.7")
        self.assertEqual(answer.country, "US")
        self.assertIs(answer.warp, False)
        self.assertIsNone(answer.asn)

    def test_ipv6_records_the_64_prefix(self):
        answer = parse_answer(A, b'{"ip": "2a09:bac5:1234:5678:9abc:def0:1234:5678", "country": "NL", "asn": 64500}')
        self.assertEqual(answer.family, "ipv6")
        self.assertEqual(answer.prefix, "2a09:bac5:1234:5678::/64")
        self.assertEqual(answer.asn, "AS64500")

    def test_ipv6_address_is_normalized(self):
        answer = parse_answer(A, b'{"ip": "2A09:BAC5:0:0::1"}')
        self.assertEqual(answer.address, "2a09:bac5::1")
        self.assertEqual(answer.prefix, "2a09:bac5::/64")

    def test_ipv4_has_no_prefix(self):
        self.assertIsNone(parse_answer(A, b'{"ip": "198.51.100.4"}').prefix)

    def test_warp_on_is_parsed(self):
        self.assertIs(parse_answer(C, b"ip=203.0.113.7\nwarp=on\n").warp, True)

    def test_warp_true_is_parsed_from_json(self):
        self.assertIs(parse_answer(A, b'{"ip": "203.0.113.7", "warp": true}').warp, True)

    def test_full_country_name_is_not_guessed(self):
        answer = parse_answer(A, b'{"ip": "203.0.113.7", "country": "United States"}')
        self.assertIsNone(answer.country)

    def test_ipinfo_coordinate_loc_is_not_a_country(self):
        body = b'{"ip": "203.0.113.7", "country": "US", "loc": "45.8399,-119.7006"}'
        self.assertEqual(parse_answer(A, body).country, "US")

    def test_coordinate_loc_alone_leaves_the_country_empty(self):
        body = b'{"ip": "203.0.113.7", "loc": "45.8399,-119.7006"}'
        self.assertIsNone(parse_answer(A, body).country)

    def test_text_loc_is_a_country_code(self):
        self.assertEqual(parse_answer(C, b"ip=203.0.113.7\nloc=NL\n").country, "NL")

    def test_body_that_is_not_utf8_is_malformed(self):
        result = verify_one(b"\xff\xfe\x00")
        self.assertIsInstance(result, EgressFailure)
        self.assertEqual(result.kind, MALFORMED)
        self.assertIn("UTF-8", result.detail)

    def test_empty_body_is_malformed(self):
        result = verify_one(b"   \n")
        self.assertEqual(result.kind, MALFORMED)
        self.assertIn("empty", result.detail)

    def test_answer_without_address_is_malformed(self):
        result = verify_one(b'{"country": "US", "asn": "AS64500"}')
        self.assertEqual(result.kind, MALFORMED)
        self.assertIn("no exit address", result.detail)

    def test_invalid_json_is_malformed(self):
        result = verify_one(b'{"ip": ')
        self.assertEqual(result.kind, MALFORMED)
        self.assertIn("invalid JSON", result.detail)

    def test_address_that_is_not_an_ip_is_malformed(self):
        result = verify_one(b'{"ip": "alpha.example"}')
        self.assertEqual(result.kind, MALFORMED)
        self.assertIn("not an IP address", result.detail)

    def test_non_object_json_is_malformed(self):
        result = verify_one(b'["203.0.113.7"]')
        self.assertEqual(result.kind, MALFORMED)

    def test_bad_country_code_is_malformed(self):
        result = verify_one(b'{"ip": "203.0.113.7", "country_iso": "USA"}')
        self.assertEqual(result.kind, MALFORMED)
        self.assertIn("country code", result.detail)

    def test_bad_asn_is_malformed(self):
        result = verify_one(b'{"ip": "203.0.113.7", "asn": "not-an-asn"}')
        self.assertEqual(result.kind, MALFORMED)
        self.assertIn("AS number", result.detail)

    def test_bad_warp_value_is_malformed(self):
        result = verify_one(b"ip=203.0.113.7\nwarp=maybe\n")
        self.assertEqual(result.kind, MALFORMED)
        self.assertIn("warp", result.detail)

    def test_oversized_body_is_malformed(self):
        result = verify_one(b"x" * 5000)
        self.assertEqual(result.kind, MALFORMED)
        self.assertIn("over", result.detail)


class ConfigGateTest(unittest.TestCase):
    """verify_exit is public: a hand-built config must pass the same gate."""

    def refused(self, cfg, detail_fragment):
        transport = FakeTransport({A: IPV4})
        result = verify_exit(cfg, transport)
        self.assertEqual(result.kind, INVALID_CONFIG)
        self.assertIn(detail_fragment, result.detail)
        self.assertEqual(transport.calls, [], "an invalid config must not touch the network")

    def test_minority_quorum_is_refused(self):
        self.refused(EgressConfig(sources=(A, B, C), quorum=1), "not a majority")

    def test_single_source_is_refused(self):
        self.refused(EgressConfig(sources=(A,), quorum=1), "at least two")

    def test_duplicate_host_is_refused(self):
        self.refused(
            EgressConfig(sources=(A, "https://alpha.example/other"), quorum=2),
            "repeats host",
        )

    def test_quorum_above_the_source_count_is_refused(self):
        self.refused(EgressConfig(sources=(A, B), quorum=3), "more than")

    def test_non_https_source_is_refused(self):
        self.refused(
            EgressConfig(sources=("http://alpha.example/json", B), quorum=2),
            "must be https",
        )

    def test_zero_timeout_is_refused(self):
        self.refused(config(sources=(A, B), timeout_s=0), "timeout_s")

    def test_bad_proxy_is_refused(self):
        self.refused(config(sources=(A, B), proxy="https://127.0.0.1:8080"), "socks5")

    def test_valid_config_still_verifies(self):
        result = verify_exit(config(), FakeTransport({A: IPV4, B: IPV4_OTHER, C: TRACE}))
        self.assertIsInstance(result, egress.VerifiedExit)


class QuorumTest(unittest.TestCase):
    def test_two_of_three_sources_agree_with_one_timeout(self):
        transport = FakeTransport({A: IPV4, B: IPV4_OTHER, C: TimeoutError("slow")})
        result = verify_exit(config(), transport, now=2.0)
        self.assertIsInstance(result, egress.VerifiedExit)
        self.assertEqual(result.address, "203.0.113.7")
        self.assertEqual(result.country, "US")
        self.assertEqual(result.asn, "AS64500")
        self.assertEqual(result.sources, (A, B))
        self.assertEqual(len(result.answers), 2)
        self.assertEqual(result.checked_at, 2.0)
        self.assertEqual(len(result.notes), 1)
        self.assertIn("timeout", result.notes[0])

    def test_quorum_not_met_with_one_usable_answer(self):
        transport = FakeTransport({A: IPV4, B: ConnectionRefusedError("refused"), C: TimeoutError("slow")})
        result = verify_exit(config(), transport)
        self.assertEqual(result.kind, QUORUM_NOT_MET)
        self.assertEqual(len(result.answers), 1)
        self.assertIn("quorum is 2", result.detail)
        self.assertIn("beta.example", result.detail)
        self.assertIn("timeout", result.detail)

    def test_all_timeouts_report_timeout(self):
        transport = FakeTransport({A: TimeoutError("a"), B: TimeoutError("b"), C: TimeoutError("c")})
        result = verify_exit(config(), transport)
        self.assertEqual(result.kind, TIMEOUT)

    def test_all_unreachable_report_unreachable(self):
        transport = FakeTransport({A: OSError("down"), B: OSError("down"), C: OSError("down")})
        result = verify_exit(config(), transport)
        self.assertEqual(result.kind, UNREACHABLE)

    def test_mixed_failures_report_quorum_not_met(self):
        transport = FakeTransport({A: TimeoutError("a"), B: b"", C: OSError("down")})
        result = verify_exit(config(), transport)
        self.assertEqual(result.kind, QUORUM_NOT_MET)

    def test_disagreement_is_reported_not_averaged(self):
        other = b'{"ip": "198.51.100.9", "country": "US", "asn": "AS64500"}'
        transport = FakeTransport({A: IPV4, B: other, C: IPV4})
        result = verify_exit(config(), transport)
        self.assertEqual(result.kind, DISAGREEMENT)
        self.assertIn("203.0.113.7", result.detail)
        self.assertIn("198.51.100.9", result.detail)
        self.assertEqual(len(result.answers), 3)
        self.assertFalse(hasattr(result, "address"))

    def test_country_disagreement_is_reported(self):
        other = b'{"ip": "203.0.113.7", "country": "DE", "asn": "AS64500"}'
        result = verify_exit(config(), FakeTransport({A: IPV4, B: other, C: IPV4}))
        self.assertEqual(result.kind, DISAGREEMENT)
        self.assertIn("country", result.detail)

    def test_asn_disagreement_is_reported(self):
        other = b'{"ip": "203.0.113.7", "country": "US", "asn": "AS64501"}'
        result = verify_exit(config(), FakeTransport({A: IPV4, B: other, C: IPV4}))
        self.assertEqual(result.kind, DISAGREEMENT)
        self.assertIn("asn", result.detail)

    def test_warp_disagreement_is_reported(self):
        on = b"ip=203.0.113.7\nloc=US\nwarp=on\n"
        result = verify_exit(
            config(sources=(A, B), quorum=2),
            FakeTransport({A: on, B: TRACE}),
        )
        self.assertEqual(result.kind, DISAGREEMENT)
        self.assertIn("warp", result.detail)

    def test_no_asn_anywhere_is_incomplete(self):
        trace = b"ip=203.0.113.7\nloc=US\n"
        result = verify_exit(config(sources=(A, B), quorum=2), FakeTransport({A: trace, B: trace}))
        self.assertEqual(result.kind, INCOMPLETE)
        self.assertIn("asn", result.detail)
        self.assertEqual(len(result.answers), 2)

    def test_no_country_anywhere_is_incomplete(self):
        body = b'{"ip": "203.0.113.7", "asn": "AS64500"}'
        result = verify_exit(config(sources=(A, B), quorum=2), FakeTransport({A: body, B: body}))
        self.assertEqual(result.kind, INCOMPLETE)
        self.assertIn("country", result.detail)

    def test_unexpected_transport_error_is_typed(self):
        transport = FakeTransport({A: RuntimeError("boom"), B: RuntimeError("boom"), C: RuntimeError("boom")})
        result = verify_exit(config(), transport)
        self.assertEqual(result.kind, UNREACHABLE)
        self.assertIn("RuntimeError", result.detail)

    def test_verified_exit_keeps_every_raw_answer(self):
        result = verify_exit(config(), FakeTransport({A: IPV4, B: IPV4_OTHER, C: TRACE}))
        self.assertIsInstance(result, egress.VerifiedExit)
        self.assertEqual(len(result.answers), 3)
        self.assertEqual(len({answer.source for answer in result.answers}), 3)
        self.assertTrue(all(answer.raw for answer in result.answers))
        self.assertIs(result.warp, False)

    def test_config_proxy_endpoint_is_used_and_recorded(self):
        transport = FakeTransport({A: IPV4, B: IPV4_OTHER})
        result = verify_exit(config(sources=(A, B), proxy="socks5h://127.0.0.1:9050"), transport)
        self.assertEqual(result.via, "socks5h://127.0.0.1:9050")
        self.assertEqual(transport.calls[0][2], "socks5h://127.0.0.1:9050")

    def test_explicit_proxy_overrides_the_config(self):
        transport = FakeTransport({A: IPV4, B: IPV4_OTHER})
        result = verify_exit(config(sources=(A, B), proxy="socks5h://127.0.0.1:9050"), transport, proxy="http://127.0.0.1:8080")
        self.assertEqual(result.via, "http://127.0.0.1:8080")

    def test_direct_is_recorded_when_no_proxy_is_set(self):
        result = verify_exit(config(sources=(A, B)), FakeTransport({A: IPV4, B: IPV4_OTHER}))
        self.assertEqual(result.via, "direct")

    def test_transport_receives_timeout_proxy_and_limit(self):
        transport = FakeTransport({A: IPV4, B: IPV4_OTHER})
        verify_exit(config(sources=(A, B), timeout_s=7, max_body_bytes=2048), transport)
        self.assertEqual(transport.calls[0], (A, 7.0, None, 2048))

    def test_no_sources_is_a_typed_failure(self):
        result = verify_exit(config(sources=(), quorum=1), FakeTransport({}))
        self.assertEqual(result.kind, INVALID_CONFIG)
        self.assertIn("at least two independent sources", result.detail)


class CompareTest(unittest.TestCase):
    def test_first_verification_is_unverified_not_unchanged(self):
        result = compare_exit(exit_of("203.0.113.7"), None)
        self.assertEqual(result.status, UNVERIFIED)
        self.assertFalse(result.changed)
        self.assertIn("no recorded previous exit", result.detail)

    def test_same_ipv4_is_unchanged(self):
        result = compare_exit(exit_of("203.0.113.7"), "203.0.113.7")
        self.assertEqual(result.status, UNCHANGED)
        self.assertFalse(result.changed)

    def test_different_ipv4_is_changed(self):
        result = compare_exit(exit_of("203.0.113.7"), "198.51.100.9")
        self.assertEqual(result.status, CHANGED)
        self.assertTrue(result.changed)
        self.assertIn("198.51.100.9", result.detail)

    def test_same_64_with_a_new_host_address_is_unchanged(self):
        result = compare_exit(exit_of("2a09:bac5:1234:5678::1"), "2a09:bac5:1234:5678::99")
        self.assertEqual(result.status, UNCHANGED)
        self.assertFalse(result.changed)

    def test_different_64_is_changed(self):
        result = compare_exit(exit_of("2a09:bac5:1234:5678::1"), "2a09:bac5:aaaa:bbbb::1")
        self.assertEqual(result.status, CHANGED)
        self.assertTrue(result.changed)

    def test_changed_is_only_a_convenience_for_changed_status(self):
        self.assertIn(UNVERIFIED, CHANGE_STATUSES)
        self.assertFalse(egress.ExitChange(UNVERIFIED, "no proof").changed)
        self.assertTrue(egress.ExitChange(CHANGED, "proved").changed)

    def test_every_status_is_in_the_machine_readable_set(self):
        cases = (
            (compare_exit(exit_of("203.0.113.7"), "198.51.100.9"), CHANGED),
            (compare_exit(exit_of("203.0.113.7"), "203.0.113.7"), UNCHANGED),
            (compare_exit(exit_of("203.0.113.7"), None), UNVERIFIED),
        )
        for result, status in cases:
            self.assertEqual(result.status, status)
            self.assertIn(result.status, CHANGE_STATUSES)

    def test_inconsistent_prefix_is_unverified_not_unchanged(self):
        broken = exit_of("198.51.100.9", prefix="203.0.113.7")
        result = compare_exit(broken, "203.0.113.7")
        self.assertEqual(result.status, UNVERIFIED)
        self.assertFalse(result.changed)
        self.assertIn("inconsistent", result.detail)
        self.assertIn("prefix", result.detail)

    def test_inconsistent_prefix_cannot_claim_a_change(self):
        broken = exit_of("203.0.113.7", prefix="198.51.100.0/24")
        result = compare_exit(broken, "203.0.113.7")
        self.assertEqual(result.status, UNVERIFIED)
        self.assertFalse(result.changed)
        self.assertIn("inconsistent", result.detail)

    def test_inconsistent_family_is_unverified(self):
        broken = exit_of("203.0.113.7", family="ipv6")
        result = compare_exit(broken, "198.51.100.9")
        self.assertEqual(result.status, UNVERIFIED)
        self.assertFalse(result.changed)
        self.assertIn("family", result.detail)

    def test_ipv6_exit_without_its_64_is_unverified(self):
        broken = exit_of("2a09:bac5:1234:5678::1", prefix=None)
        result = compare_exit(broken, "2a09:bac5:aaaa:bbbb::1")
        self.assertEqual(result.status, UNVERIFIED)
        self.assertFalse(result.changed)
        self.assertIn("inconsistent", result.detail)

    def test_unparsable_verified_address_is_refused(self):
        broken = exit_of("203.0.113.7")
        broken = VerifiedExit(
            address="not-an-ip",
            family=broken.family,
            prefix=broken.prefix,
            country=broken.country,
            asn=broken.asn,
            warp=broken.warp,
            via=broken.via,
            sources=broken.sources,
            answers=broken.answers,
            checked_at=broken.checked_at,
        )
        result = compare_exit(broken, "203.0.113.7")
        self.assertEqual(result.status, UNVERIFIED)
        self.assertFalse(result.changed)
        self.assertIn("not an IP address", result.detail)

    def test_unparsable_previous_exit_is_unverified(self):
        result = compare_exit(exit_of("203.0.113.7"), "unknown")
        self.assertEqual(result.status, UNVERIFIED)
        self.assertFalse(result.changed)
        self.assertIn("not an IP address", result.detail)

    def test_expected_value_matches(self):
        result = compare_exit(exit_of("203.0.113.7"), "198.51.100.9", expected="203.0.113.7")
        self.assertEqual(result.status, CHANGED)
        self.assertTrue(result.changed)
        self.assertIn("expected", result.detail)

    def test_expected_value_mismatch_is_unchanged(self):
        result = compare_exit(exit_of("203.0.113.7"), None, expected="198.51.100.9")
        self.assertEqual(result.status, UNCHANGED)
        self.assertFalse(result.changed)
        self.assertIn("does not match", result.detail)

    def test_unparsable_expected_value_is_unverified(self):
        result = compare_exit(exit_of("203.0.113.7"), None, expected="exit-seven")
        self.assertEqual(result.status, UNVERIFIED)
        self.assertFalse(result.changed)
        self.assertIn("not an IP address", result.detail)

    def test_exit_key_uses_the_64_for_ipv6(self):
        self.assertEqual(exit_key("2a09:bac5:1:2::3"), "2a09:bac5:1:2::/64")
        self.assertEqual(exit_key("203.0.113.7"), "203.0.113.7")
        self.assertIsNone(exit_key("not-an-ip"))


def read_response(sock, limit=100):
    return egress._read_response(sock, limit, time.monotonic() + 5.0, 5.0)


class TrickleSocket:
    """A peer that sends one byte, waits, and sends another, forever."""

    def __init__(self, delay=0.05, chunk=b"x"):
        self.delay = delay
        self.chunk = chunk
        self.calls = 0
        self.timeout = None

    def settimeout(self, value):
        self.timeout = value

    def recv(self, size):
        time.sleep(self.delay)
        self.calls += 1
        return self.chunk


class FakeSocket:
    def __init__(self, replies=()):
        self.replies = list(replies)
        self.buffer = b""
        self.sent = []
        self.timeouts = []
        self.closed = False

    def sendall(self, data):
        self.sent.append(data)

    def recv(self, size):
        while not self.buffer and self.replies:
            self.buffer = self.replies.pop(0)
        chunk, self.buffer = self.buffer[:size], self.buffer[size:]
        return chunk

    def settimeout(self, value):
        self.timeouts.append(value)

    def close(self):
        self.closed = True


class ResponseReaderTest(unittest.TestCase):
    def test_content_length_body(self):
        sock = FakeSocket([b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nhello"])
        self.assertEqual(read_response(sock), b"hello")

    def test_body_split_across_reads(self):
        sock = FakeSocket(
            [b"HTTP/1.1 200 OK\r\nContent-", b"Length: 5\r\n\r\nhe", b"llo"]
        )
        self.assertEqual(read_response(sock), b"hello")

    def test_chunked_body(self):
        sock = FakeSocket(
            [b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhello\r\n0\r\n\r\n"]
        )
        self.assertEqual(read_response(sock), b"hello")

    def test_body_until_close_without_a_length(self):
        sock = FakeSocket([b"HTTP/1.1 200 OK\r\n\r\nbody"])
        self.assertEqual(read_response(sock), b"body")

    def test_http_error_is_unreachable(self):
        sock = FakeSocket([b"HTTP/1.1 503 Service Unavailable\r\n\r\n"])
        with self.assertRaises(egress._FetchError) as caught:
            read_response(sock)
        self.assertEqual(caught.exception.kind, UNREACHABLE)
        self.assertIn("503", caught.exception.detail)

    def test_content_length_over_the_limit_is_malformed(self):
        sock = FakeSocket([b"HTTP/1.1 200 OK\r\nContent-Length: 5000\r\n\r\n"])
        with self.assertRaises(egress._FetchError) as caught:
            read_response(sock)
        self.assertEqual(caught.exception.kind, MALFORMED)

    def test_bad_status_line_is_malformed(self):
        sock = FakeSocket([b"SMTP ready\r\n\r\n"])
        with self.assertRaises(egress._FetchError) as caught:
            read_response(sock)
        self.assertEqual(caught.exception.kind, MALFORMED)


class DeadlineTest(unittest.TestCase):
    def test_trickling_peer_cannot_extend_a_header_read(self):
        sock = TrickleSocket(delay=0.05)
        reader = egress._Reader(sock, time.monotonic() + 0.2, 5.0)
        started = time.monotonic()
        with self.assertRaises(egress._FetchError) as caught:
            reader.read_until(b"\r\n", 10000)
        elapsed = time.monotonic() - started
        self.assertEqual(caught.exception.kind, TIMEOUT)
        self.assertLess(elapsed, 1.0)
        self.assertLess(sock.calls, 10)

    def test_trickling_peer_cannot_extend_a_handshake_read(self):
        sock = TrickleSocket(delay=0.05)
        with self.assertRaises(egress._FetchError) as caught:
            egress._recv_exact(sock, 5, time.monotonic() + 0.2, 5.0)
        self.assertEqual(caught.exception.kind, TIMEOUT)

    def test_trickling_peer_cannot_extend_a_fixed_length_body(self):
        class HeadThenTrickle:
            def __init__(self, head):
                self.head = head

            def settimeout(self, value):
                pass

            def recv(self, size):
                if self.head:
                    chunk, self.head = self.head[:size], self.head[size:]
                    return chunk
                time.sleep(0.05)
                return b"x"

        sock = HeadThenTrickle(b"HTTP/1.1 200 OK\r\nContent-Length: 4000\r\n\r\nhe")
        started = time.monotonic()
        with self.assertRaises(egress._FetchError) as caught:
            egress._read_response(sock, 5000, time.monotonic() + 0.2, 5.0)
        self.assertEqual(caught.exception.kind, TIMEOUT)
        self.assertLess(time.monotonic() - started, 1.0)

    def test_expired_deadline_is_a_timeout(self):
        with self.assertRaises(egress._FetchError) as caught:
            egress._remaining(time.monotonic() - 1.0, 5.0)
        self.assertEqual(caught.exception.kind, TIMEOUT)
        self.assertIn("deadline", caught.exception.detail)


class HandshakeTest(unittest.TestCase):
    def test_socks5_sends_the_host_name_and_the_port(self):
        sock = FakeSocket([b"\x05\x00", b"\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x50"])
        egress._socks5_handshake(sock, "alpha.example", 443, time.monotonic() + 5.0, 5.0)
        self.assertEqual(sock.sent[0], b"\x05\x01\x00")
        self.assertIn(b"alpha.example", sock.sent[1])
        self.assertTrue(sock.sent[1].endswith(b"\x01\xbb"))

    def test_socks5_refusal_is_unreachable(self):
        sock = FakeSocket([b"\x05\x00", b"\x05\x05\x00\x01\x00\x00\x00\x00\x00\x00"])
        with self.assertRaises(egress._FetchError) as caught:
            egress._socks5_handshake(sock, "alpha.example", 443, time.monotonic() + 5.0, 5.0)
        self.assertEqual(caught.exception.kind, UNREACHABLE)

    def test_socks5_version_mismatch_is_malformed(self):
        sock = FakeSocket([b"\x04\x00"])
        with self.assertRaises(egress._FetchError) as caught:
            egress._socks5_handshake(sock, "alpha.example", 443, time.monotonic() + 5.0, 5.0)
        self.assertEqual(caught.exception.kind, MALFORMED)

    def test_socks5_auth_required_is_unreachable(self):
        sock = FakeSocket([b"\x05\x02"])
        with self.assertRaises(egress._FetchError) as caught:
            egress._socks5_handshake(sock, "alpha.example", 443, time.monotonic() + 5.0, 5.0)
        self.assertEqual(caught.exception.kind, UNREACHABLE)

    def test_http_connect_success(self):
        sock = FakeSocket([b"HTTP/1.1 200 Connection established\r\n\r\n"])
        egress._http_connect(sock, "alpha.example", 443, time.monotonic() + 5.0, 5.0)
        self.assertTrue(sock.sent[0].startswith(b"CONNECT alpha.example:443 "))

    def test_http_connect_refused_is_unreachable(self):
        sock = FakeSocket([b"HTTP/1.1 403 Forbidden\r\n\r\n"])
        with self.assertRaises(egress._FetchError) as caught:
            egress._http_connect(sock, "alpha.example", 443, time.monotonic() + 5.0, 5.0)
        self.assertEqual(caught.exception.kind, UNREACHABLE)

    def test_proxy_with_an_unsupported_scheme_is_malformed_before_connecting(self):
        transport = HttpTransport()
        with mock.patch(
            "bench_switchback.egress.socket.create_connection",
            side_effect=AssertionError("must not connect"),
        ):
            with self.assertRaises(egress._FetchError) as caught:
                transport.fetch("https://alpha.example/json", 5.0, "https://127.0.0.1:8080", 1024)
        self.assertEqual(caught.exception.kind, MALFORMED)

    def test_non_https_source_is_malformed_before_connecting(self):
        transport = HttpTransport()
        with mock.patch(
            "bench_switchback.egress.socket.create_connection",
            side_effect=AssertionError("must not connect"),
        ):
            with self.assertRaises(egress._FetchError) as caught:
                transport.fetch("http://alpha.example/json", 5.0, None, 1024)
        self.assertEqual(caught.exception.kind, MALFORMED)
        self.assertIn("https", caught.exception.detail)


if __name__ == "__main__":
    unittest.main()
