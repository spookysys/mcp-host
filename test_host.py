import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from host import check_users, drafts, settings_doors, unique, validate_drafts, write_drafts


class Checks(unittest.TestCase):
    def setUp(self):
        self.users = json.loads(Path("users.example.json").read_text())
        self.servers = json.loads(Path("servers.example.json").read_text())

    def test_isolation(self):
        check_users(self.users)
        a, b = self.users
        check_users([a, dict(b, subject=a["subject"], issuer="https://other.example")])
        for change in ({"uid": 0}, {"uid": True}, {"uid": a["uid"]}, {"subject": a["subject"]}):
            with self.assertRaises(ValueError):
                check_users([a, dict(b, **change)])

    def test_only_public_fields(self):
        self.servers[0]["notes"] = "private"
        (listing,) = drafts(self.servers)
        self.assertEqual(set(listing), {"$schema", "name", "description", "version", "remotes"})
        self.assertEqual(listing["remotes"][0]["url"], self.servers[0]["url"])
        self.assertEqual(drafts([self.servers[1]]), [])

    def test_domain(self):
        def draft(domain):
            return drafts([dict(self.servers[0], url=f"https://{domain}/hello")])

        longest = ("a" * 63 + ".") * 3 + "b" * 61
        for valid in ("a.b", "mcp-1.example", longest):
            self.assertTrue(draft(valid))
        for invalid in (
            "127.0.0.1",
            "127.1",
            "0x7f.0x1",
            "a..b",
            "-a.b",
            "a-.b",
            "a" * 64 + ".example",
            longest + "a",
        ):
            with self.subTest(domain=invalid), self.assertRaises(ValueError):
                draft(invalid)

    def test_ambiguous_or_unsafe_input(self):
        a = self.servers[0]
        for url in (
            "http://example.org/a",
            "https://user@example.org/a",
            "https://example.org/a?key=x",
        ):
            with self.assertRaises(ValueError):
                drafts([dict(a, url=url)])
        with self.assertRaises(ValueError):
            drafts([a, a])
        with self.assertRaises(ValueError):
            drafts([dict(a, publish="yes")])
        with self.assertRaises(ValueError):
            json.loads('{"publish":false,"publish":true}', object_pairs_hook=unique)

    def test_site_listing(self):
        site = json.loads(Path("site.example.json").read_text())
        self.assertEqual(drafts(site), [])
        site["services"]["hello"]["publish"] = True
        (listing,) = drafts(site)
        self.assertEqual(listing["remotes"][0]["url"], "https://mcp.example.org/mcp/hello")
        self.assertNotIn("issuer", listing)
        self.assertNotIn("assets", listing)
        self.assertNotIn("settings", listing)
        site["services"]["hello"]["settings"] = "suite"
        self.assertEqual(drafts(site), [listing])
        for invalid in (1, "", "../other", "two pages"):
            site["services"]["hello"]["settings"] = invalid
            with self.subTest(settings=invalid), self.assertRaises(ValueError):
                drafts(site)

    def test_settings_main(self):
        site = json.loads(Path("site.example.json").read_text())
        info = site["services"]["hello"]
        info["publish"] = True
        listing = drafts(site)
        self.assertEqual(settings_doors(info), ("admin",))
        for mode, doors in ((True, ("admin", "main")), ("only", ("main",))):
            info["settings_main"] = mode
            self.assertEqual(drafts(site), listing)
            self.assertEqual(settings_doors(info), doors)
        for page, main in ((False, True), (False, "only"), (True, 1), ("suite", "false")):
            info.update(settings=page, settings_main=main)
            with self.subTest(page=page, main=main), self.assertRaises(ValueError):
                drafts(site)

    def test_wrong_registry_schema(self):
        for schema in ({}, True, {"$id": "https://example.org/other"}):
            with self.subTest(schema=schema), self.assertRaisesRegex(ValueError, "Registry schema"):
                validate_drafts(drafts(self.servers), schema)

    @unittest.skipUnless(importlib.util.find_spec("jsonschema"), "Install jsonschema")
    def test_suite_validation(self):
        (first,) = drafts(self.servers)
        second = dict(first, name="org.example/second", description="too long")
        schema = {"$id": first["$schema"], "properties": {"description": {"maxLength": 5}}}
        with self.assertRaisesRegex(ValueError, r"org.example/second \$\.description"):
            validate_drafts([dict(first, description="Hello"), second], schema)
        with self.assertRaisesRegex(ValueError, "Invalid Registry schema"):
            validate_drafts([], dict(schema, type="unknown"))

    def test_suite_output(self):
        site = json.loads(Path("site.example.json").read_text())
        entries = site["services"]
        for name in ("first", "second"):
            entries[name] = dict(entries["hello"], name="org.example/" + name, publish=True)
        listings = drafts(site)
        self.assertEqual(len(listings), 2)
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "review"
            for invalid in ("../escape", "org.example/..", "/absolute", "a/b/c"):
                with self.assertRaises(ValueError):
                    write_drafts(directory, [listings[0], {"name": invalid}])
                self.assertFalse(directory.exists())
            write_drafts(directory, listings)
            with self.assertRaises(FileExistsError):
                write_drafts(directory, [])
            self.assertEqual(len(list(directory.rglob("server.json"))), 2)
            for name in ("first", "second"):
                path = directory / "org.example" / name / "server.json"
                listing = json.loads(path.read_text())
                self.assertEqual(listing["title"], entries[name]["title"])
                self.assertEqual(listing["websiteUrl"], site["origin"] + "/#service-" + name)
                self.assertEqual(listing["remotes"][0]["url"], site["origin"] + "/mcp/" + name)
                self.assertNotIn("first_use", listing)

    def test_private_service_does_not_need_registry_metadata(self):
        site = json.loads(Path("site.example.json").read_text())
        info = site["services"]["hello"]
        del info["name"], info["version"]
        self.assertEqual(drafts(site), [])
        site["services"]["../other"] = info
        with self.assertRaises(ValueError):
            drafts(site)
