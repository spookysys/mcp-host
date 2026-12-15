# mcp-host

Prepare multi-user deployments and publication for servers built with [mcp-daemon](https://github.com/spookysys/mcp-daemon).
For personal SSH access, use the framework's HOSTING.md directly.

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
The location of a future HTTP gateway remains open.
