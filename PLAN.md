# From a local MCP to a hosted service

Start with the [offline tools](README.md#available-today). Use these steps to verify the full hosting workflow.
Use the same Hello backend throughout. Keep the trial private and use synthetic accounts.

## 1. Call Hello through a local gateway

Use `expose.py` for the `mcp-expose` gateway. Run it as the user who runs Hello.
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

Use the framework's `PageHost` interface. Keep the application bundle unchanged.

- The framework lets pages receive a connection and discover services without Cockpit.
  Keep Cockpit as the local default. Supply the actual client name in both protocol modes.
- Implement the hosted connection here using the framework's `Wire` interface.
  Give the signed-in person a separate settings route with access only to their own approved services.
  Keep operator controls and settings credentials out of the agent route.

Load the existing Hello page in a browser. Change one greeting and verify both users' replies.
Check sign-out, expired access and recovery. Confirm that local Cockpit still works.

## 4. Deploy one MCP and a suite

Follow the [operator guide](OPERATIONS.md) for installation, updates, status, rollback and removal.
Reuse the framework's installation tools. Derive routes from declared services and explicit selections.
Repeat the deployment and check that settings survive an update.

Test an independent Essentials service and a cooperating Comms pair with synthetic data.
Check secrets after a headless restart, file access and private communication between daemons.
Verify that sensitive actions require real approval. A client name cannot prove consent.
Keep unsupported services private until these checks pass.

## 5. Prepare distribution

Keep the offline domain checks covered by boundary tests.

Generate drafts only for selected services. Validate them against the Registry schema.
Review each public field and test the connection instructions with a fresh account.
Follow discovery, sign-in, permissions, setup, first use and recovery without a terminal.
Keep publication separate. Obtain explicit approval before publishing any listing.

## Verification status

The [repeatable trials](TESTING.md) cover the following cases on Linux.

- The independent Python SDK called the default Hello build. Two sessions stayed separate. Admin calls failed on the agent route.
- The Codex app server requested the June protocol. The gateway now checks the version against each session.
  Codex called Hello over private HTTPS with a synthetic token. This check uses no model or external account.
- Caddy served HTTPS on loopback. Two Linux UIDs ran independent gateways and daemons inside a temporary user namespace.
  Synthetic introspection responses let the test change access during a session.
  It checked private files and sockets, revocation, assignment removal and independent restarts.
  A simulated upload lost access before its last bytes arrived. The host checked the completed request and denied it.
  The test provider also revoked a grant immediately after the first check. The host withheld the Hello reply.
  A simulated provider outage returned 503 before a call and 403 when the host could not verify access after the call.
  A 401 can prompt a new login and a repeat of the original request. A 503 can suggest a retry.
  Signing out during the provider exchange canceled the pending login. A fresh login succeeded.
- A separate Linux trial ran Caddy, the access service and two Hello accounts under four unprivileged UIDs.
  The command-line checks and startup passed with a readable release directory. Search permission alone prevented Python imports.
  The [socket checks](TESTING.md#check-the-installed-sockets) passed. Both assistant sessions worked after an access service restart.
  This trial used loopback HTTPS and synthetic token responses.
- Chrome used the framework's Hello bundle and a development OAuth provider.
  Each site draft links to its service card, even when the site has no settings bundle.
  A separate HTTP trial checked the public card, private service exclusion and absence of browser sign-in without a bundle.
  Chrome checked both directories at 360 pixels and the signed-in site on desktop.
  Canceling sign-in discarded the pending request. A retry returned to the selected settings page.
  Two accounts used fresh SDK clients to authorize Hello and Chat separately from the listed URLs.
  Only the first account saw its changed greeting and the synthetic message. Each other service rejected the token.
  The trial also checked recovery after session expiry and sign-out.
  Without the assignment file, both pages hid service details. Restoring the file allowed a reload. Sign-out worked during the outage.
  A missing settings script returned a recovery page with a sign-out button. Reloading after restoration worked.
  The access service can check required files before startup. The gateway checks each executable against its selected service.
  The gateway rejected swapped Hello and Chat binaries. Simulated declarations also checked collisions between private and agent sockets.
  The same Hello page also changed the greeting through a private local Cockpit session.
- A separate [Keycloak trial](OPERATIONS.md#keycloak-example-for-hello) used version 26.8.3 in production mode on loopback.
  Chrome used generated accounts and separate consent prompts for settings and assistant access.
  Two SDK clients started from the listing. Only the first received the changed greeting. Sign-out cleared the settings session.
  This trial used direct HTTPS, temporary storage and one service. It did not test a public deployment or provider account recovery.
- A private systemd manager tested Hello installation, activation, a modern backend upgrade and rollback.
  The modern backend answered `server/discover` locally. The gateway still uses the default protocol.
  An upgrade from the older socket template to one with `RemoveOnStop=yes` removed both paths on uninstall.
- Essentials uses one page for several services. The host now groups selected admin connections by page name.
  Chrome opened Botparty and switched to Drive and History. Only the selected tabs appeared.
  Each page has its own directory so relative links stay with the selected service.
  Sign-in returned the second account directly to its empty chat window.
  Two windows on the first account received the same update. Closing one left the other subscribed.
  The second account still had an empty room after reload.
- History refresh and Chat search use the main connection. The operator must enable it separately for each settings page backend.
  Chrome refreshed an empty History index. Only the first account could find and open a synthetic Signal message.
  The host rejected the Botparty main connection. Both the site and gateway denied Chat admin and ingest access.
  Chat needs only the main connection. Admin access would let users read exports by server path and delete indexed data.
  Chrome recovered from a simulated disconnect with Reload. The page omitted unselected tabs and local setup instructions.
- Botparty, Drive, Signal and Chat ran with synthetic data.
  Drive returned the same tool list locally and through the gateway, including its confirmation marker and consent text.
  Drive waited for an enforced decision and honored refusal despite a client name that claimed local confirmation.
  In Chrome, two accounts reviewed simultaneous cell updates. Each saw its own cell, the spreadsheet ID and the proposed value.
  Rejecting one left the other pending. Each assistant received its own rejection note. Neither assistant could list or call the admin decision tool.
  A one-time approval left the next write pending. A temporary grant covered a fresh assistant session for the same account.
  A file restore in another permission group and a write by the second account still required separate decisions.
  The approved calls reached the Drive credential check. The isolated daemons had no external network or Google credentials.
  An isolated GNOME keyring retained a synthetic secret across sessions.
  Reinstalling the same binaries preserved a setting and the searchable Chat index.
- Two selected services passed the Registry schema. The output directory excluded the private service.
  The command rejected a missing schema identifier and an invalid second listing before creating the directory.
  A second run left existing drafts unchanged. The trials do not publish or create external accounts.

## Before opening a site

The trials exercise different parts separately. Test the complete deployment with the intended provider, assistant and service versions.
Verify the host's login keyring, rollback, access policy and network boundaries.
The development login in `provider.mjs` accepts synthetic credentials. Keep it out of deployments.
A real public listing requires separate approval.

The agent gateway supports JSON replies for protocols 2025-06-18 and 2025-11-25.
It does not relay server requests or notifications. Do not rely on subscriptions, streaming or the modern build.
The settings connection uses a separate bidirectional channel.
Verify each backend's approval behavior, local files and desktop dependencies before enabling it.
A private Botparty installation needs the daemon alone. Its adjacent desktop helper tried to start during the trial.
Check the installation layout again if native delivery changes.

The shared approval card names the gateway as the requesting client. It cannot identify a particular assistant.
In the framework's `mcps/libs/src/consent.rs`, "Allow 15 min" covers the whole permission group across that user's connections.
Check that the deployed card names the group and explains that all assistants share the grant.
Chrome showed this notice to both synthetic accounts. The trial did not measure grant expiry or test user comprehension.
These checks depend on a backend that waits for the decision.
If a backend delegates confirmation to the assistant, verify that the intended assistant actually asks before it acts.
A marker in the tool list cannot establish that the assistant asked. Keep unverified actions private.

Keep these suite pages private until the following checks pass.

- Drive uses a desktop OAuth client. The callback goes to the browser's machine, so remote sign-in cannot finish.
  Verify an operator-managed web client, an HTTPS callback and separate user grants before offering Drive.
- Chat search uses synthetic data. Review contact changes on the main connection and the source of each user's messages.
  Keep channel setup and Captioner private until their credentials, permissions and retention warnings pass separate checks.
- History asks for paths on the host and an rclone destination. Verify how users can supply data without server access.
  Check file isolation and archive permissions before enabling these controls.

Revocation prevents new calls. A call already sent can still complete.
The host checks access again before returning a response body. It cannot recall data already sent.
Browser sessions live in one access process. Restarting it requires a new sign-in.
Keep these constraints in the deployment checks when the design changes.
