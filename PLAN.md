# From a local MCP to a hosted service

Start with the [offline tools](README.md#available-today). The steps below describe proposed work.
Use the same Hello backend throughout. Keep the trial private and use synthetic accounts.

## 1. Call Hello through a local gateway

Build `mcp-expose` here. Run it as the user who runs Hello.
Use a temporary runtime directory and a loopback listener for the test.
Give one Streamable HTTP endpoint access to Hello's default Unix socket.
Check the selection against the backend's `--doors` output. Never expose every socket by discovery.

Start with the default build. Keep one newline-delimited JSON-RPC connection per active MCP session.
Use an independent client to initialize, list tools and call `greet`.
Expect `Hello, Ada!` for Ada. Verify that the client cannot list or call `set_greeting`.
Test two concurrent sessions, disconnects and a stopped backend. Release sockets when sessions end.
Report a failed call without replaying it.

No framework change is needed for this trial. Test the modern build separately with `server/discover` before claiming support.

## 2. Prove private HTTPS access and isolation

Use an existing HTTPS proxy and identity provider in a private test environment.
First connect one account. Then run the same service under two separate Linux accounts.
Give each account its own gateway, runtime directory and backend.
Keep the internal connections private. Only the authenticated entry point can select a gateway.

Validate the token for this service. Map the verified issuer and subject to an allowed account using the checked assignment plan.
Check access on every request. Bind sessions to their owner.
Reject missing, expired, unknown and revoked identities before contacting a backend.

Set different greetings through the local admin sockets. Call the same HTTPS URL as both users.
Verify that neither account can use the other's session, socket or files.
Test caller-supplied identity fields, a failed backend and revocation during an open session.
Close revoked access and verify that the other account still works.

Restart the gateway and repeat the checks. Restart the daemons separately.
Hello keeps its greeting in memory. Confirm the reset and set distinct greetings again.
Use separate synthetic files to check persistent data isolation. Verify that revocation survives restart.

## 3. Let people configure their MCPs

Coordinate the shared UI change with `mcp-daemon` before implementing hosted settings.

- The framework should let pages receive a connection and discover available services without Cockpit.
  Keep Cockpit as the local default. Supply the actual client name in both protocol modes.
- Implement the hosted connection here using the framework's `Wire` interface.
  Give the signed-in person a separate settings route with access only to their own approved services.
  Keep operator controls and settings credentials out of the agent route.

Load the existing Hello page in a browser. Change one greeting and verify both users' replies.
Check sign-out, expired access and recovery. Confirm that local Cockpit still works.

## 4. Deploy one MCP and a suite

Write a short operator guide for installation, updates, status, rollback and removal.
Reuse the framework's installation tools. Derive routes from declared services and explicit selections.
Repeat the deployment and check that settings survive an update.

Test an independent Essentials service and a cooperating Comms pair with synthetic data.
Check secrets after a headless restart, file access and private communication between daemons.
Verify that sensitive actions require real approval. A client name cannot prove consent.
Keep unsupported services private until these checks pass.

## 5. Prepare distribution

Fix the domain check in `host.py` before using drafts for distribution.
It accepts IPv4 addresses, labels with outer hyphens and labels longer than 63 characters.
Test these cases and valid boundary lengths to prevent invalid listings.

Generate drafts only for selected services. Validate them against the Registry schema.
Review each public field and test the connection instructions with a fresh account.
Follow discovery, sign-in, permissions, setup, first use and recovery without a terminal.
Keep publication separate. Obtain explicit approval before publishing any listing.

## First implementation goal

```text
/goal Implement and verify step 1 of PLAN.md in mcp-host. Use the real, unchanged Hello daemon
and an independent Streamable HTTP client on loopback. Demonstrate a successful greeting,
separate concurrent sessions, denied admin access and recovery after a backend failure.
Add repeatable tests and a short local how-to. Report the exact checks and remaining gaps.
Stop before external access, account provisioning, framework changes or publication.
```
