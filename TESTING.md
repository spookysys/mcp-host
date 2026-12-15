# Verify a private release

Use a Linux test machine and synthetic accounts. Run the [offline and Hello checks](README.md#available-today) first.
Use a fresh temporary directory for the browser dependencies. Keep it outside the checkout.

```sh
tools=$(mktemp -d)
hello=../mcp-daemon/target/debug/hellod
npm install --prefix "$tools" --no-audit --ignore-scripts oidc-provider@9.16.1
XDG_DATA_HOME="$tools" bun ../mcp-daemon/ui/build.ts hello
```

For hosted Chat, use a Comms page that can search through the main connection alone (tested at `36e5a2a`).
The framework page at `ac138f9` explains the scope of temporary approvals. Check the rendered card before use.

Put a verified [Caddy binary](https://caddyserver.com/download) at `$tools/caddy`.
Use Python 3.11 or later with aiohttp, httpx and Playwright. Install Chrome and OpenSSL.
The namespace trial also needs these Python libraries in the system installation for its worker processes, except Playwright.
Use a host with subordinate UID and GID ranges and the util-linux `unshare` command.

```sh
timeout -k 5 90 unshare --user --map-auto --map-root-user python3 private_trial.py "$hello" "$tools/caddy"
XDG_DATA_HOME="$tools" bun ../mcp-essentials/ui/build.ts essentials
XDG_DATA_HOME="$tools" bun ../mcp-comms/ui/build.ts chat
timeout -k 5 240 uv run --no-project --with 'mcp>=1.20,<2' --with aiohttp --with playwright python browser_trial.py "$hello" "$tools" ~/.local/libexec/mcp
timeout -k 5 45 uv run --no-project --with 'mcp>=1.20,<2' --with aiohttp python suite_trial.py ~/.local/libexec/mcp
timeout -k 5 25 sh keyring_trial.sh
```

- The namespace trial uses two real Linux UIDs and synthetic token responses.
  It checks isolation, denial, revocation, backend failure and restarts. It needs no permanent accounts.
- The browser trial uses Caddy, a local OAuth provider, a development login and a temporary certificate.
  Chrome follows each draft to the selected card. The trial cancels sign-in once and retries from the recovery page.
  The trial uses a fresh SDK client for each account and listing. Each grant must work only for its service.
  The trial points Hello at a copy without its script. Check that users can still sign out.
  Restoring the bundle and reloading must restore the settings page.
  Check that only the first greeting changes. The shared Essentials page must show only Botparty, Drive and History.
  The trial sends two messages inside a temporary Botparty room. It checks subscription updates, independent close and isolation.
  It also checks that the chat stylesheet loads and sign-in preserves the selected view.
  The suite run also needs History, Chat and Signal. It refreshes an empty History index.
  The trial checks that the gateway and the site deny Chat admin and ingest access.
  Chrome opens an unavailable channel link. A simulated disconnect interrupts the initial Chat request.
  Reload must restore search without showing other channels or shell commands.
  Only the first account can find and open the synthetic Signal message in Chat.
  The trial also requests a different Drive cell update for each account and rejects both in Chrome.
  Check the two approval screenshots. Each must show only that account's request.
  The trial runs the daemons in a separate network namespace without external access.
  Approved updates must reach the missing OAuth client error. No Google account is needed.
  Check that a one-time approval excludes the next call. A temporary grant must work across connections for the same account.
  A different permission group and another account must still wait for approval.
  For Hello alone, omit both suite builds and the last argument to `browser_trial.py`.
  It tests the real authorization code flow. The login accepts synthetic credentials. Never deploy that provider configuration.
  Inspect the screenshots under `$tools`. Remove the temporary directory after the checks.
- The suite trial needs the default builds of Botparty, Drive, Chat and Signal.
  It copies binaries without desktop helpers. It uses isolated storage and an empty keyring.
  It checks an enforced refusal, private Signal import, search after restart and the Botparty roster.
- The keyring trial needs GNOME Keyring, secret-tool, gdbus and dbus-run-session.
  It unlocks a disposable keyring twice. Check the actual host's login and unlock policy separately.

Before enabling a service, review local file access, external providers and every sensitive action.
Test that the intended person sees the exact action and can reject it.
Verify account recovery with the selected provider. Test each supported assistant against the private endpoint.

## Check the installed sockets

Use the separate accounts from [operations](OPERATIONS.md#run-one-gateway-per-account).
Check each listener with `stat -c '%U %G %a %n' /path/to/socket`. Expect mode `770` with the documented umask.

| Socket | Owner | Group | Must not connect |
| --- | --- | --- | --- |
| `access.sock` | Access service | Caddy | Backend accounts |
| Each `gateway.sock` | Its backend account | Access service | Caddy and other backend accounts |

Check that the access account cannot open a backend's admin socket directly.
Set a distinct greeting for each account. Call Hello over HTTPS with both identities.
Restart the access service alone. Repeat both calls with the same assistant sessions.
The gateways keep these sessions. The browser needs a new sign-in.

## Check the Codex client offline

Use the installed Codex app server with an empty profile and a private network namespace.
The test uses the experimental `mcpServer/tool/call` method. It requires the Linux `ip` command.

```sh
timeout -k 5 150 unshare --user --map-auto --map-root-user --net sh -ec '
  ip link set lo up
  exec python3 private_trial.py "$1" --codex
' sh "$hello"
```

Expect `Codex received one, Ada!` and the isolation checks to pass.
The temporary profile can trigger a warning about helper binaries. This test needs no shell tools from Codex.
It uses a synthetic bearer token and direct HTTPS. Test provider login and the production proxy separately.
