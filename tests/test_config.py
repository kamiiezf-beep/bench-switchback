import tempfile
import unittest
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from bench_switchback.config import (
    CONFIG_SCHEMA_VERSION,
    STRICT_BLOCKED,
    STRICT_EXPLICIT_DIRECT,
    STRICT_MODES,
    STRICT_PROXY_REQUIRED,
    Config,
    load_config,
    parse_config,
)


class DefaultsTest(unittest.TestCase):
    def test_defaults_match_spec(self):
        config = Config()
        self.assertEqual(config.proxy.host, "127.0.0.1")
        self.assertEqual(config.proxy.port, 41987)
        self.assertEqual(config.proxy.strict_mode, STRICT_PROXY_REQUIRED)
        self.assertEqual(config.route.name, "warp-userspace")
        self.assertEqual(config.tor.cooldown_s, 75)
        self.assertFalse(config.lockout.enabled)
        self.assertEqual(config.pool.nodes, ())

    def test_empty_table_gives_defaults(self):
        config, issues = parse_config({})
        self.assertEqual(issues, [])
        self.assertEqual(config, Config())


class SchemaVersionTest(unittest.TestCase):
    def test_absent_version_means_current(self):
        config, issues = parse_config({})
        self.assertEqual(issues, [])
        self.assertEqual(config, Config())

    def test_current_version_accepted(self):
        config, issues = parse_config({"schema_version": CONFIG_SCHEMA_VERSION})
        self.assertEqual(issues, [])
        self.assertEqual(config, Config())

    def test_newer_version_refused_with_upgrade_message(self):
        config, issues = parse_config({"schema_version": CONFIG_SCHEMA_VERSION + 1})
        self.assertIsNone(config)
        self.assertTrue(any("newer than this build supports" in issue for issue in issues))
        self.assertTrue(any("upgrade bench-switchback" in issue for issue in issues))

    def test_wrong_type_refused(self):
        _, issues = parse_config({"schema_version": "1"})
        self.assertTrue(any("schema_version: expected int" in issue for issue in issues))

    def test_older_version_without_migration_refused(self):
        _, issues = parse_config({"schema_version": 0})
        self.assertTrue(any("no migration registered" in issue for issue in issues))

    def test_version_does_not_appear_as_unknown_section(self):
        _, issues = parse_config({"schema_version": 1})
        self.assertFalse(any("unknown section" in issue for issue in issues))


class StrictModeTest(unittest.TestCase):
    def test_all_three_modes_accepted(self):
        for mode in STRICT_MODES:
            with self.subTest(mode=mode):
                config, issues = parse_config({"proxy": {"strict_mode": mode}})
                self.assertEqual(issues, [])
                self.assertEqual(config.proxy.strict_mode, mode)

    def test_unknown_mode_refused(self):
        _, issues = parse_config({"proxy": {"strict_mode": "lax"}})
        self.assertTrue(any("proxy.strict_mode" in issue for issue in issues))

    def test_blocked_is_a_mode(self):
        config, issues = parse_config({"proxy": {"strict_mode": STRICT_BLOCKED}})
        self.assertEqual(issues, [])
        self.assertEqual(config.proxy.strict_mode, STRICT_BLOCKED)

    def test_explicit_direct_is_a_mode(self):
        config, issues = parse_config({"proxy": {"strict_mode": STRICT_EXPLICIT_DIRECT}})
        self.assertEqual(issues, [])
        self.assertEqual(config.proxy.strict_mode, STRICT_EXPLICIT_DIRECT)


class RejectionTest(unittest.TestCase):
    def test_unknown_key(self):
        _, issues = parse_config({"proxy": {"prot": 1}})
        self.assertTrue(any("proxy.prot: unknown key" in issue for issue in issues))

    def test_unknown_section(self):
        _, issues = parse_config({"proxxy": {"port": 1}})
        self.assertTrue(any("proxxy: unknown section" in issue for issue in issues))

    def test_wrong_type(self):
        _, issues = parse_config({"proxy": {"port": "41987"}})
        self.assertTrue(any("proxy.port: expected int, got str" in issue for issue in issues))

    def test_bool_is_not_an_int(self):
        _, issues = parse_config({"proxy": {"port": True}})
        self.assertTrue(any("proxy.port: expected int, got bool" in issue for issue in issues))

    def test_port_range(self):
        _, issues = parse_config({"proxy": {"port": 70000}})
        self.assertTrue(any("proxy.port" in issue for issue in issues))

    def test_lan_bind_rejected(self):
        _, issues = parse_config({"proxy": {"host": "0.0.0.0"}})
        self.assertTrue(any("loopback" in issue for issue in issues))

    def test_unknown_route(self):
        _, issues = parse_config({"route": {"name": "vpn"}})
        self.assertTrue(any("route.name" in issue for issue in issues))

    def test_section_not_a_table(self):
        _, issues = parse_config({"proxy": 5})
        self.assertTrue(any("proxy: expected a table" in issue for issue in issues))


class PoolTest(unittest.TestCase):
    def test_nodes_parse(self):
        config, issues = parse_config(
            {"pool": {"nodes": ["socks5://127.0.0.1:1080", "http://10.0.0.2:8080"]}}
        )
        self.assertEqual(issues, [])
        self.assertEqual(len(config.pool.nodes), 2)

    def test_node_needs_scheme(self):
        _, issues = parse_config({"pool": {"nodes": ["127.0.0.1:1080"]}})
        self.assertTrue(any("scheme" in issue for issue in issues))

    def test_node_needs_port(self):
        _, issues = parse_config({"pool": {"nodes": ["socks5://127.0.0.1"]}})
        self.assertTrue(any("needs a host and a port" in issue for issue in issues))

    def test_node_with_credentials_rejected(self):
        for node in (
            "socks5://user:pass@127.0.0.1:1080",
            "socks5://user@127.0.0.1:1080",
            "https://:pass@127.0.0.1:8080",
        ):
            with self.subTest(node=node):
                _, issues = parse_config({"pool": {"nodes": [node]}})
                self.assertTrue(any("must not carry a username or password" in i for i in issues))

    def test_malformed_node_returns_issues_never_raises(self):
        for node in (
            "socks5://[::1:1080",
            "socks5://[::1]extra:1080",
            "socks5://127.0.0.1:99999",
            "socks5://127.0.0.1:notaport",
            "socks5://127.0.0.1:1080/some/path",
            "socks5://127.0.0.1:1080?x=1",
            "socks5://127.0.0.1:1080#frag",
            "://",
        ):
            with self.subTest(node=node):
                config, issues = parse_config({"pool": {"nodes": [node]}})
                self.assertIsNone(config)
                self.assertTrue(issues)

    def test_pool_route_without_nodes_rejected(self):
        _, issues = parse_config({"route": {"name": "pool"}})
        self.assertTrue(any("pool.nodes is empty" in issue for issue in issues))

    def test_pool_route_with_nodes_accepted(self):
        config, issues = parse_config(
            {"route": {"name": "pool"}, "pool": {"nodes": ["socks5://127.0.0.1:1080"]}}
        )
        self.assertEqual(issues, [])
        self.assertEqual(config.route.name, "pool")


class GuardPatternTest(unittest.TestCase):
    def test_empty_pattern_allowed_while_unconfirmed(self):
        config, issues = parse_config({"guard": {"limit_pattern": ""}})
        self.assertEqual(issues, [])
        self.assertEqual(config.guard.limit_pattern, "")

    def test_pattern_that_matches_everything_rejected(self):
        _, issues = parse_config({"guard": {"limit_pattern": ".*"}})
        self.assertTrue(any("matches empty text" in issue for issue in issues))

    def test_broken_regex_rejected(self):
        _, issues = parse_config({"guard": {"limit_pattern": "(["}})
        self.assertTrue(any("invalid regex" in issue for issue in issues))

    def test_real_pattern_accepted(self):
        config, issues = parse_config({"guard": {"limit_pattern": r"rate limit exceeded"}})
        self.assertEqual(issues, [])
        self.assertEqual(config.guard.limit_pattern, r"rate limit exceeded")


class EgressConfigTest(unittest.TestCase):
    def test_defaults(self):
        config = Config()
        self.assertEqual(len(config.egress.sources), 3)
        self.assertEqual(config.egress.quorum, 2)
        self.assertEqual(config.egress.timeout_s, 5)
        self.assertEqual(config.egress.proxy, "")

    def test_sources_quorum_timeout_and_proxy_accepted(self):
        config, issues = parse_config(
            {
                "egress": {
                    "sources": ["https://alpha.example/json", "https://beta.example/trace"],
                    "quorum": 2,
                    "timeout_s": 3,
                    "proxy": "socks5h://127.0.0.1:9050",
                }
            }
        )
        self.assertEqual(issues, [])
        self.assertEqual(len(config.egress.sources), 2)
        self.assertEqual(config.egress.timeout_s, 3)
        self.assertEqual(config.egress.proxy, "socks5h://127.0.0.1:9050")

    def test_plain_http_source_rejected(self):
        _, issues = parse_config(
            {"egress": {"sources": ["http://alpha.example/json", "https://beta.example/json"]}}
        )
        self.assertTrue(any("must be https" in issue for issue in issues))

    def test_source_with_credentials_rejected(self):
        _, issues = parse_config(
            {"egress": {"sources": ["https://user:pass@alpha.example/json", "https://beta.example/json"]}}
        )
        self.assertTrue(any("must not carry credentials" in issue for issue in issues))

    def test_duplicate_source_host_rejected(self):
        _, issues = parse_config(
            {
                "egress": {
                    "sources": ["https://alpha.example/json", "https://alpha.example/other"]
                }
            }
        )
        self.assertTrue(any("duplicate host" in issue for issue in issues))

    def test_single_source_rejected(self):
        _, issues = parse_config({"egress": {"sources": ["https://alpha.example/json"]}})
        self.assertTrue(any("at least 2 independent sources" in issue for issue in issues))

    def test_quorum_above_the_source_count_rejected(self):
        _, issues = parse_config(
            {
                "egress": {
                    "sources": ["https://alpha.example/json", "https://beta.example/json"],
                    "quorum": 3,
                }
            }
        )
        self.assertTrue(any("more than the 2 configured sources" in issue for issue in issues))

    def test_minority_quorum_rejected(self):
        _, issues = parse_config(
            {
                "egress": {
                    "sources": [
                        "https://alpha.example/json",
                        "https://beta.example/json",
                        "https://gamma.example/json",
                    ],
                    "quorum": 1,
                }
            }
        )
        self.assertTrue(any("not a majority" in issue for issue in issues))

    def test_unknown_egress_key_rejected(self):
        _, issues = parse_config({"egress": {"source": ["https://alpha.example/json"]}})
        self.assertTrue(any("egress.source: unknown key" in issue for issue in issues))

    def test_bad_proxy_scheme_rejected(self):
        _, issues = parse_config({"egress": {"proxy": "https://127.0.0.1:8080"}})
        self.assertTrue(any("scheme must be one of" in issue for issue in issues))

    def test_proxy_with_a_path_rejected(self):
        _, issues = parse_config({"egress": {"proxy": "socks5://127.0.0.1:1080/path"}})
        self.assertTrue(any("no path" in issue for issue in issues))


class LoadTest(unittest.TestCase):
    def test_missing_default_file_uses_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "absent.toml"
            config, issues = load_config(path)
            self.assertIsNone(config)
            self.assertTrue(any("not found" in issue for issue in issues))

    def test_valid_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text(
                "schema_version = 1\n\n[proxy]\nport = 42000\n"
                'strict_mode = "explicit_direct_allowed"\n\n[route]\nname = "tor"\n',
                encoding="utf-8",
            )
            config, issues = load_config(path)
            self.assertEqual(issues, [])
            self.assertEqual(config.proxy.port, 42000)
            self.assertEqual(config.proxy.strict_mode, STRICT_EXPLICIT_DIRECT)
            self.assertEqual(config.route.name, "tor")

    def test_malformed_toml(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text("[proxy\nport = 1\n", encoding="utf-8")
            config, issues = load_config(path)
            self.assertIsNone(config)
            self.assertTrue(any("invalid TOML" in issue for issue in issues))

    def test_unreadable_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.mkdir()
            config, issues = load_config(path)
            self.assertIsNone(config)
            self.assertTrue(any("cannot read" in issue for issue in issues))


if __name__ == "__main__":
    unittest.main()
