# Operate a private site

Use a dedicated Linux test host first. Start with Hello and two synthetic accounts.
Use only trusted backend binaries and browser bundles. A settings page runs under the site's origin.
Every assigned identity gets the selected suite. Use a separate site for a different access policy.

## Prepare a release

Use Python 3.11 or later with aiohttp 3.13 or later in the 3.x series.
Keep each release in a separate directory. These examples use `/srv/mcp/current` for the active release.
Give the gateway and access accounts read and search permission on the release directory. Only the operator should modify it.
Keep private configuration in `/etc/mcp-host`. Keep secrets out of the checkout and the site file.
Both processes need to read `site.json`. Only the access service needs `users.json` and the client secret.

1. Copy [site.example.json](site.example.json) to `/etc/mcp-host/site.json`.
   Set the public HTTPS origin and the provider URLs. Use the provider's metadata.
2. Add one entry under `services` per selected backend. Use the backend name as the key.
   Signed-in users see the suite. Only `publish: true` selects a public directory card and a Registry draft.
   Set `settings` to `false` until you review the admin tools and the page.
   Use `true` for a page with the backend name. For a shared page, give each participating backend the same page name.
   For example, `"settings": "essentials"` loads files from `assets/essentials`.
   By default, the page can open only the selected admin connections.
   Add `"settings_main": true` only if the page also needs the service's main connection.
   Set `"settings_main": "only"` to give the page the main connection without admin access.
   Both modes grant all main tools to the signed-in user. Review their permissions first.
   Use `"only"` for hosted Comms. Its main tools include contact changes.
   Its admin tools can read exports by server path and delete a channel from the index.
   Hiding a button does not restrict a connection.
   Check the routes with `--check`. The host validates each connection separately.
3. Register a confidential OAuth client with the provider. Use the site's `/callback` as its exact redirect URI.
   Enable authorization code with S256 PKCE and HTTP Basic client authentication.
   Give this client introspection access. Keep its secret in the access service's private environment as `MCP_CLIENT_SECRET`.
4. Register the settings resource at `https://mcp.example.org/settings` with scope `settings`.
   Register each agent resource at its exact `/mcp/<name>` URL with scope `mcp`.
   Replace the example origin throughout. Allow only the settings client to request the settings scope.
   Configure agent clients separately with the provider. Use stable subjects across clients.
   Introspection must return active status, issuer, subject, audience, expiry and scope.
   Allow for two checks per assistant call. The host checks access before forwarding the call and before returning its result.
5. Give each person a distinct Linux account and a private home.
   Copy [users.example.json](users.example.json) outside the checkout. Use verified issuer and subject pairs.
   Run `python3 host.py check-users /etc/mcp-host/users.json`.
   Verify the actual accounts and permissions separately.

### Offer services without a settings page

Set `settings` to `false` for every service. Omit `assets`, `authorization` and `token` to disable browser sign-in.
Skip the callback and settings resource registration. Keep the confidential client for token introspection and register each agent resource.
The directory shows only services with `publish: true`. If none qualify, the site serves no directory.
Keep `site.css` beside `settings.py` for the directory. Skip the Bun build.

### Keycloak example for Hello

Use the realm issuer and the endpoints from its OpenID Connect discovery document.
The [Keycloak administration guide](https://www.keycloak.org/docs/latest/server_admin/) describes client scopes and audience mappers.

- Register the settings client and the assistant separately. Enable consent and require S256 PKCE on both.
  The trial used a public assistant client with a registered redirect URI.
- Keep the `basic` scope with its subject mapper on both clients. Assign the optional `settings` scope only to the settings client.
  Assign the optional `mcp` scope only to the assistant.
- Add two audience mappers to each optional scope. Set the custom audience to the exact resource URL from step 4.
  Set the client audience to the confidential client that checks tokens.
  Include both audiences and the subject in access tokens and introspection responses.
  Include the requested scope in the token scope.

Keycloak rejected introspection when the confidential client was absent from the audience.
The host also checks the resource URL. Keep each token limited to its intended resource.
For a suite, test each URL separately. A fixed audience for Hello cannot select another service.

## Run one gateway per account

Install selected backends as each account with `cargo xtask install hello` in the framework checkout.
For a suite, give its installer the selected backend names together.
See [installation and removal](https://github.com/spookysys/mcp-daemon#managing-an-installation).
Ensure the user service manager runs without a desktop login.
Check the account's own keyring after a fresh start. Never share a keyring between accounts.

Build pages with Bun in the application's UI directory.
For Hello, run `XDG_DATA_HOME=/srv/mcp/build bun run build.ts hello` in the framework's `ui` directory.
Place the resulting `cockpit/hello` directory under the site's `assets` directory.
Use operator-owned files. The hosted shell loads `main.js`, `style.css` and the optional `main.css`.

Create a dedicated access account. Give the gateway its numeric UID as `ACCESS_UID`.
For each backend account, prepare `/run/mcp-host/<uid>` at boot.
Give that account ownership and the access service group permission to traverse the directory.
Keep the parent under operator control. Use a setgid directory with mode 2710 and a gateway umask of 007.
The access account must be able to connect to the gateway socket. Keep all backend sockets private.

Run the following from the active release as the backend account, under its user service manager.
Use the same runtime directory as the backend.
The check reads each executable's declarations. It rejects mismatched service names and duplicate sockets, including private ones.
It does not check running sockets. Test an actual call after startup.
Supply `--site` for settings access. Selecting binaries directly enables only agent routes.

```sh
python3 expose.py --site /etc/mcp-host/site.json --check
umask 007
python3 expose.py --site /etc/mcp-host/site.json --proxy-uid "$ACCESS_UID" \
    --socket "/run/mcp-host/$(id -u)/gateway.sock"
```

The gateway verifies the caller's Linux UID. The access service verifies the gateway's UID.
Do not place a socket proxy between these two processes.

## Connect HTTPS

Run the following as the access account. Give only that account and Caddy access to the listener directory.
Use the same group and setgid arrangement as above, with Caddy as the connecting process.
Check the release before starting it. Use the access service's environment for both commands.

```sh
set -- /etc/mcp-host/site.json /etc/mcp-host/users.json /run/mcp-host /run/mcp-edge/access.sock
umask 007
python3 access.py --check "$@" && python3 access.py "$@"
```

The check reads the site and assignments. At least one account must use the configured issuer.
It checks each selected page once, including shared pages. It opens no listener and makes no network requests.
Verify provider credentials, socket access and the rendered pages in the running trial.

Point Caddy at the listener. Keep request logs free of credentials, cookies and authorization codes.
Do not retry failed tool calls automatically.

```caddyfile
mcp.example.org {
    reverse_proxy unix//run/mcp-edge/access.sock
}
```

Test the private site before enabling external access. Check the directory, settings, sign-out and a tool call.
Test denial with a second identity. Verify the [socket permissions](TESTING.md#check-the-installed-sockets) after each restart.
Use only the default protocol build and request-response tools.
Keep services private if they need a desktop or a local file picker.

### Check action consent

The client or agent obtains consent before it calls a tool. Sign-in grants access to the service.
The gateway preserves the tools, instructions and confirmation metadata that the backend offers.
The host has no separate confirmation screen. A client that ignores the metadata still needs to follow the instructions.
Test refusal with each intended assistant. If it proceeds without consent, keep the affected tools private.

## Operate and recover

- Check `cargo xtask status` in the suite checkout and the service manager's logs.
  A 401 means the client needs valid access. A 503 can indicate a provider or assignment problem.
  If the host cannot confirm access after a call, it withholds the result with a 403.
  Check the outcome before repeating the action. The service might have completed it.
  If the directory cannot check access, verify the assignment file and provider. Users can still sign out.
  If a settings page reports that it is unavailable, repeat the release check. Restore missing files and reload the page.
  For a 502, check the gateway, sockets and backend. Check the outcome before repeating a write.
- To suspend access, remove the assignment atomically. An empty assignment list fails closed.
  Restoring the assignment can restore access with an existing valid token.
  For permanent revocation, revoke the grants at the provider too. Verify that old tokens fail introspection.
  Restart the affected gateway to discard its MCP sessions. Requests already sent can finish.
  End active processes before reassigning an account. Never reuse another person's data directory.
- For an update, back up application data and configuration privately. Prepare the new release and run the checks.
  Repeat the backend installation. Switch the active release and restart the gateways and access service.
  Sign in again. Verify saved settings and both accounts.
- To roll back, restore the previous release, compatible backend versions and configuration.
  Follow the application's recovery instructions for any data migration.
- To retire a site, remove HTTPS routing and revoke the clients. Stop the access service and gateways.
  Run `cargo xtask uninstall <server>` only for backends that are no longer needed.
  Verify that the units and their socket paths are gone. Older installers can leave inactive sockets behind.
  Keep user data until its owner authorizes deletion.

## Prepare listings

Save the [Registry schema](https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json) as `server.schema.json`.
Install the Python jsonschema package. Choose a new directory for each review to exclude stale listings.
Use a trusted copy of the schema. The command checks its version identifier and validates every listing before writing files.

```sh
python3 host.py draft /etc/mcp-host/site.json --schema server.schema.json --output review
```

Review each `review/<namespace>/<server>/server.json`.
Site drafts link to the public card with the connection address and first use instructions.
Test the listed URL and first use instructions with a fresh account.
Obtain explicit approval for each publication. Then follow the [Registry guide](https://modelcontextprotocol.io/registry/remote-servers).
The draft command never submits a listing.
