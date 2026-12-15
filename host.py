#!/usr/bin/env python3
"""Check a private deployment plan and print public MCP Registry drafts."""

import argparse
import json
import re
from urllib.parse import urlsplit


def check_users(users):
    if not isinstance(users, list) or not users:
        raise ValueError("Supply at least one user")
    identities, accounts = set(), set()
    for user in users:
        identity = (user["issuer"], user["subject"])
        uid = user["uid"]
        if not all(isinstance(s, str) and s and s == s.strip() for s in identity):
            raise ValueError("Supply an issuer and subject for each user")
        if type(uid) is not int or not 0 < uid < 4294967295:
            raise ValueError("Use a non-root Linux UID")
        if identity in identities or uid in accounts:
            raise ValueError("Each identity must have its own Linux account")
        identities.add(identity)
        accounts.add(uid)


def drafts(servers):
    if not isinstance(servers, list) or not servers:
        raise ValueError("Supply at least one server")
    names, urls, result = set(), set(), []
    for server in servers:
        if server["publish"] is False:
            continue
        if server["publish"] is not True:
            raise ValueError("Set publish to true or false")
        public = {key: server[key] for key in ("name", "description", "version")}
        if not all(isinstance(v, str) and v.strip() for v in public.values()):
            raise ValueError("Missing public metadata")
        url = server["url"]
        if not isinstance(url, str) or not re.fullmatch(
            r"https://[a-z0-9.-]+/[a-zA-Z0-9_/-]+", url
        ):
            raise ValueError("Use a plain HTTPS endpoint without credentials or parameters")
        host = urlsplit(url).hostname
        if "." not in host or any(not part for part in host.split(".")):
            raise ValueError("Supply a domain name")
        if public["name"] in names or url in urls:
            raise ValueError("Duplicate server name or endpoint")
        names.add(public["name"])
        urls.add(url)
        result.append({
            "$schema": "https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json",
            **public,
            "remotes": [{"type": "streamable-http", "url": url}],
        })
    return result


def unique(pairs):
    record = dict(pairs)
    if len(record) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return record


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check-users", "draft"])
    parser.add_argument("plan", type=argparse.FileType("r", encoding="utf-8"))
    args = parser.parse_args()
    try:
        data = json.load(args.plan, object_pairs_hook=unique)
        if args.action == "check-users":
            check_users(data)
            print("Each identity has a distinct UID.")
        else:
            for draft in drafts(data):
                print(json.dumps(draft))
    except (ValueError, KeyError, TypeError, OSError) as error:
        parser.error(str(error))
