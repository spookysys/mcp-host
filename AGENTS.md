# Working in mcp-host

Visibility: publishable

Help developers deploy, operate and publish one MCP or a suite built with `mcp-daemon`.
A developer should be able to take an MCP that works locally and offer it to people anywhere.

## Two audiences

Developers build, host and publish MCPs. Assume technical competence.
Give them useful tools, sensible defaults and short instructions.

People who discover an MCP may know nothing about Linux, programming or server administration.
Design for discovery, connection, sign-in, permissions, configuration, first use and recovery.
Let people configure their own MCPs without access to the operating system.

## Lean, mean and clean

Use existing tools where they do the job well. A short how-to with a link can be enough.
Automate repeated work specific to hosting and publishing MCPs.

- Declare each fact once. Derive what you can.
- Keep personal hosting of one MCP simple.
- Let developers operate a suite without repeating the same work for every server.
- Keep private hosting independent of publication.
- Before adding a component, ask whether we need it.

## Repository boundaries

Follow the [project scope](README.md#scope). The dependency runs from `mcp-host` to `mcp-daemon` only.
Keep local Linux operation, personal SSH access, the shared UI and Cockpit integration in `mcp-daemon`.
Web access belongs here, even for one person. This includes the planned `mcp-expose` gateway and hosted settings transport.
Reuse each application's settings page. Keep its logic independent of the hosting environment.

Read the framework's `AGENTS.md` before changing a shared interface.
See its `HOSTING.md` for the boundary and design proposals.

## Hosting

Keep each backend single-user. The hosting layer manages access to isolated instances.

- Route requests by verified identity. Never trust a user ID supplied by the caller.
- Keep administration separate from agent access.
- Keep sign-in, access rights, approval of individual actions and optional payments separate.
- Preserve the backend's consent and privacy guarantees.
- Leave application data, credentials and business logic with the backend.

The gateway should need no knowledge of individual tools.

## Distribution

Describe what the MCP does for the person who will use it.
Reuse existing metadata. Make the public information easy to inspect.
Keep private deployment details out of listings. Require an explicit decision to publish.

## Verification

Start with Hello. Check broader design assumptions against both sibling suites.
`mcp-essentials` has independent MCPs with different account and configuration needs.
`mcp-comms` has cooperating daemons with private channels and sensitive data.

Verify isolation with independent users on a running system. Include restart, revocation and failure cases.
An offline configuration check cannot establish runtime isolation.
Test the journey from the published listing to the first successful tool call.

## Working here

Keep all user data and credentials outside the repository. Use synthetic fixtures.
Keep the primary checkout on main. Use worktrees/ for subsequent edits.

See the [available commands](README.md#available-today) and the [implementation plan](PLAN.md).
