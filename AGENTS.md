# Working in mcp-host

Visibility: publishable

Keep all user data and credentials outside the repository. Use synthetic fixtures.
Keep the primary checkout on main. Use worktrees/ for subsequent edits.

See [Scope](README.md#scope) for the boundary with `mcp-daemon`.
This project owns web exposure for personal and multi-user deployments, including the planned `mcp-expose` gateway.
