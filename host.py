"""Check a private deployment plan and print public MCP Registry drafts."""

import argparse
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

REGISTRY_SCHEMA = "https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json"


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


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=unique)


NAME = re.compile(r"[a-zA-Z0-9_-]+")


def settings_page(name, info):
    page = info["settings"]
    if isinstance(page, bool):
        return name if page else None
    if isinstance(page, str) and NAME.fullmatch(page):
        return page
    raise ValueError("Set settings to true, false or a page name")


def services(site):
    entries = site["services"]
    if not isinstance(entries, dict) or not entries:
        raise ValueError("Select at least one service")
    origin = urlsplit(site["origin"])
    if (
        origin.scheme != "https"
        or not origin.hostname
        or origin.username is not None
        or site["origin"] != "https://" + origin.netloc
    ):
        raise ValueError("Use an HTTPS origin without a path")
    for name, info in entries.items():
        if not NAME.fullmatch(name):
            raise ValueError("Invalid service name")
        if not all(
            isinstance(info[k], str) and info[k].strip()
            for k in ("title", "description", "first_use")
        ):
            raise ValueError("Supply the listing and first use instructions")
        page = settings_page(name, info)
        main = info.get("settings_main", False)
        if (type(main) is not bool and main != "only") or (main and not page):
            raise ValueError("Use true or 'only' for settings_main with an enabled page")
        if type(info["publish"]) is not bool:
            raise ValueError("Set publish to true or false")
    return entries


def settings_doors(info):
    if not info["settings"]:
        return ()
    main = info.get("settings_main", False)
    if main == "only":
        return ("main",)
    return ("admin", "main") if main else ("admin",)


def endpoint(origin, name):
    return origin + "/mcp/" + name


def card_id(name):
    return "service-" + name


def drafts(servers):
    site = servers if isinstance(servers, dict) else None
    if site is not None:
        servers = [
            dict(info, url=endpoint(site["origin"], name), card=card_id(name))
            for name, info in services(site).items()
        ]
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
        if site is not None:
            public["title"] = server["title"]
            public["websiteUrl"] = site["origin"] + "/#" + server["card"]
        url = server["url"]
        if not isinstance(url, str) or not re.fullmatch(
            r"https://[a-z0-9.-]+/[a-zA-Z0-9_/-]+", url
        ):
            raise ValueError("Use a plain HTTPS endpoint without credentials or parameters")
        host = urlsplit(url).hostname
        labels = host.split(".")
        if (
            len(host) > 253
            or len(labels) < 2
            or re.fullmatch(r"[0-9]+|0x[0-9a-f]*", labels[-1])
            or any(
                not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels
            )
        ):
            raise ValueError("Supply a domain name")
        if public["name"] in names or url in urls:
            raise ValueError("Duplicate server name or endpoint")
        names.add(public["name"])
        urls.add(url)
        result.append(
            {
                "$schema": REGISTRY_SCHEMA,
                **public,
                "remotes": [{"type": "streamable-http", "url": url}],
            }
        )
    return result


def validate_drafts(listings, schema):
    if not isinstance(schema, dict) or schema.get("$id") != REGISTRY_SCHEMA:
        raise ValueError(f"Use the Registry schema from {REGISTRY_SCHEMA}")
    try:
        import jsonschema
    except ImportError:
        raise ValueError("Install jsonschema to validate Registry drafts") from None

    validator = jsonschema.validators.validator_for(schema)
    try:
        validator.check_schema(schema)
    except jsonschema.SchemaError as error:
        raise ValueError(f"Invalid Registry schema: {error.message}") from error
    check = validator(schema)
    for listing in listings:
        try:
            check.validate(listing)
        except jsonschema.ValidationError as error:
            raise ValueError(f"{listing['name']} {error.json_path}: {error.message}") from error


def write_drafts(directory, listings):
    for listing in listings:
        name = listing["name"]
        if not re.fullmatch(r"[a-zA-Z0-9.-]+/[a-zA-Z0-9._-]+", name) or any(
            part in (".", "..") for part in name.split("/")
        ):
            raise ValueError("Use a Registry name of the form namespace/server")
    # A fresh directory cannot contain stale drafts for newly private services.
    directory.mkdir()
    for listing in listings:
        folder = directory / listing["name"]
        folder.mkdir(parents=True)
        (folder / "server.json").write_text(json.dumps(listing, indent=2) + "\n", encoding="utf-8")


def unique(pairs):
    record = dict(pairs)
    if len(record) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return record


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check-users", "draft"])
    parser.add_argument("plan", type=argparse.FileType("r", encoding="utf-8"))
    parser.add_argument(
        "--schema", type=Path, help="Validate each draft against a local Registry schema"
    )
    parser.add_argument("--output", type=Path, help="Write drafts under a new directory")
    args = parser.parse_args()
    if args.action == "check-users" and (args.schema or args.output):
        parser.error("--schema and --output apply only to draft")
    try:
        data = json.load(args.plan, object_pairs_hook=unique)
        if args.action == "check-users":
            check_users(data)
            print("Each identity has a distinct UID.")
        else:
            listings = drafts(data)
            if args.schema:
                validate_drafts(listings, read(args.schema))
            if args.output:
                write_drafts(args.output, listings)
            else:
                for draft in listings:
                    print(json.dumps(draft))
    except (ValueError, KeyError, TypeError, OSError) as error:
        parser.error(str(error))
