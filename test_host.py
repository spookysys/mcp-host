import json
import unittest
from pathlib import Path

from host import check_users, drafts, unique


class Checks(unittest.TestCase):
    def setUp(self):
        self.users = json.loads(Path("users.example.json").read_text())
        self.servers = json.loads(Path("servers.example.json").read_text())

    def test_isolation(self):
        check_users(self.users)
        a, b = self.users
        check_users([a, dict(b, subject=a["subject"], issuer="https://other.example")])
        for change in (dict(uid=0), dict(uid=True), dict(uid=a["uid"]), dict(subject=a["subject"])):
            with self.assertRaises(ValueError):
                check_users([a, dict(b, **change)])

    def test_only_public_fields(self):
        self.servers[0]["notes"] = "private"
        listing, = drafts(self.servers)
        self.assertEqual(set(listing), {"$schema", "name", "description", "version", "remotes"})
        self.assertEqual(listing["remotes"][0]["url"], self.servers[0]["url"])
        self.assertEqual(drafts([self.servers[1]]), [])

    def test_ambiguous_or_unsafe_input(self):
        a = self.servers[0]
        for url in ("http://example.org/a", "https://user@example.org/a", "https://example.org/a?key=x"):
            with self.assertRaises(ValueError):
                drafts([dict(a, url=url)])
        with self.assertRaises(ValueError):
            drafts([a, a])
        with self.assertRaises(ValueError):
            drafts([dict(a, publish="yes")])
        with self.assertRaises(ValueError):
            json.loads('{"publish":false,"publish":true}', object_pairs_hook=unique)
