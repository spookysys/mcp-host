# mcp-host

Use this project to offer an MCP over the web, even if you are its only user.
For local Linux development or personal access over SSH, use [mcp-daemon](https://github.com/spookysys/mcp-daemon) alone.
That includes desktop agents on Windows and macOS that can start SSH.

## Scope

The dependency runs one way. `mcp-host` builds on `mcp-daemon`.
The framework owns the shared UI and Cockpit integration. Each application owns its settings page.

The planned `mcp-expose` gateway will accept authenticated HTTPS requests from cloud clients.
For multiple users, route each verified identity to its own isolated set of single-user daemons.
Keep the hosted settings transport separate from agent access. Reuse the application's settings page.
Someone who discovers an MCP in a directory should be able to sign in and configure it without Linux knowledge.

Developers can use existing tools for server administration. This project also covers deployment and publication of individual MCPs and collections.

## Available today

The gateway and hosted settings pages are still proposals.

Run the independent checks with Python 3.9 or later. They work offline.

```sh
python3 host.py check-users users.example.json
python3 host.py draft servers.example.json
python3 -m unittest
```

Keep real assignments outside the repository. Never include tokens.
Use the issuer and subject from a verified identity. Each pair needs a separate Linux UID on the host.
The check rejects duplicate assignments and UID zero. It does not create accounts or verify the running system.
Before hosting users, verify authentication, routing, file ownership and isolation with two independent accounts.
Keep administration separate. Never route a request by a user ID supplied by the caller.

Use one entry for each MCP in a suite. Only an explicit JSON true selects a listing.
The draft command prints one JSON object per selected entry. Review every field, including the public URL.
Use a domain and a simple HTTPS path. No URL parameters, credentials or custom ports are supported.
Save each approved line separately as server.json. Follow the [Registry instructions](https://modelcontextprotocol.io/registry/remote-servers)
to validate the schema, prove ownership and publish from the corresponding directory.

These commands do not start a gateway, contact a registry or change the host.
