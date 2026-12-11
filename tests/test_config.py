import tempfile
import unittest
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from bench_switchback.config import Config, load_config, parse_config


class DefaultsTest(unittest.TestCase):
    def test_defaults_match_spec(self):
        config = Config()
        self.assertEqual(config.proxy.host, "127.0.0.1")
        self.assertEqual(config.proxy.port, 41987)
        self.assertFalse(config.proxy.strict)
        self.assertEqual(config.route.name, "warp-userspace")
        self.assertEqual(config.tor.cooldown_s, 75)
        self.assertFalse(config.lockout.enabled)
        self.assertEqual(config.pool.nodes, ())

    def test_empty_table_gives_defaults(self):
        config, issues = parse_config({})
        self.assertEqual(issues, [])
        self.assertEqual(config, Config())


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
            {"pool": {"nodes": ["socks5://127.0.0.1:1080", "http://user@10.0.0.2:8080"]}}
        )
        self.assertEqual(issues, [])
        self.assertEqual(len(config.pool.nodes), 2)

    def test_node_needs_scheme(self):
        _, issues = parse_config({"pool": {"nodes": ["127.0.0.1:1080"]}})
        self.assertTrue(any("scheme" in issue for issue in issues))

    def test_node_needs_port(self):
        _, issues = parse_config({"pool": {"nodes": ["socks5://127.0.0.1"]}})
        self.assertTrue(any("needs a host and a port" in issue for issue in issues))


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
                "[proxy]\nport = 42000\nstrict = true\n\n[route]\nname = \"tor\"\n",
                encoding="utf-8",
            )
            config, issues = load_config(path)
            self.assertEqual(issues, [])
            self.assertEqual(config.proxy.port, 42000)
            self.assertTrue(config.proxy.strict)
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
