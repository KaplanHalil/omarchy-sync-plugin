"""Synced configuration must stay readable by its owner only.

Run with: python3 -m unittest discover -s tests
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SYNC = Path(__file__).resolve().parent.parent / "sync.py"


def mode(path):
    return path.stat().st_mode & 0o777


class PrivateTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o022))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.remote = self.root / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", self.remote], check=True)

    def home(self, name):
        home = self.root / name
        (home / ".config/hypr").mkdir(parents=True)
        return home

    def sync(self, home, *args):
        env = dict(os.environ, OMARCHY_SYNC_HOME=str(home), HOME=str(home),
                   OMARCHY_SYNC_NO_INSTALL="1", OMARCHY_SYNC_NO_RELOAD="1")
        result = subprocess.run([sys.executable, str(SYNC), *args], env=env,
                                capture_output=True, text=True, check=True)
        payload = json.loads(result.stdout)
        self.assertTrue(payload["ok"], payload)
        return payload

    def exposed(self, top):
        """Files another account could open: every directory down to it is
        traversable and the file itself is readable."""
        found = []
        for path in top.rglob("*"):
            chain = [p for p in path.parents if p == top or top in p.parents]
            if path.is_file() and mode(path) & 0o044 and all(mode(p) & 0o011 for p in chain):
                found.append(path)
        return found

    def test_fresh_link_and_publish(self):
        home = self.home("a")
        secret = home / ".config/hypr/secret.conf"
        secret.write_text("token = abc\n")
        secret.chmod(0o600)
        self.sync(home, "link", str(self.remote))
        self.assertGreater(self.sync(home, "publish")["changed"], 0)
        data = home / ".local/share/omarchy-sync"
        self.assertEqual(mode(data), 0o700)
        self.assertEqual(mode(home / ".local/state/omarchy-sync"), 0o700)
        self.assertEqual(mode(data / "repo/.git"), 0o700)
        self.assertEqual(self.exposed(data), [])

    def test_status_closes_an_existing_install(self):
        home = self.home("a")
        self.sync(home, "link", str(self.remote))
        data = home / ".local/share/omarchy-sync"
        for path in (data, data / "repo/.git", home / ".local/state/omarchy-sync"):
            path.chmod(0o755)
        self.sync(home, "status")
        self.assertEqual(self.exposed(data), [])
        self.assertEqual(mode(home / ".local/state/omarchy-sync"), 0o700)

    def test_linked_local_repository(self):
        home = self.home("a")
        (home / ".config/hypr/a.conf").write_text("a\n")
        own = self.root / "own"
        subprocess.run(["git", "clone", "-q", self.remote, own], check=True, capture_output=True)
        self.sync(home, "link", str(own))
        self.sync(home, "publish")
        self.assertEqual(mode(own / ".git"), 0o700)

    def test_apply_does_not_widen_a_private_file(self):
        one, two = self.home("a"), self.home("b")
        (one / ".config/hypr/x.conf").write_text("new\n")
        (one / ".config/hypr/y.conf").write_text("new\n")
        self.sync(one, "link", str(self.remote))
        self.sync(one, "publish")
        private, public = two / ".config/hypr/x.conf", two / ".config/hypr/y.conf"
        private.write_text("old\n")
        private.chmod(0o600)
        public.write_text("old\n")
        self.sync(two, "link", str(self.remote))
        self.sync(two, "apply")
        self.assertEqual((private.read_text(), mode(private)), ("new\n", 0o600))
        self.assertEqual((public.read_text(), mode(public)), ("new\n", 0o644))
        self.sync(two, "undo")
        self.assertEqual((private.read_text(), mode(private)), ("old\n", 0o600))


if __name__ == "__main__":
    unittest.main()
