// Test only. The provider's development login accepts synthetic accounts.
import { Provider } from "oidc-provider";
import https from "node:https";
import fs from "node:fs";

const [issuer, origin, cert, key, ...resources] = process.argv.slice(2);
const provider = new Provider(issuer, {
    clients: [{
        client_id: "trial",
        client_secret: process.env.MCP_CLIENT_SECRET,
        redirect_uris: [origin + "/callback"],
        token_endpoint_auth_method: "client_secret_basic",
    }, {
        client_id: "assistant",
        redirect_uris: [origin + "/agent-callback"],
        token_endpoint_auth_method: "none",
    }],
    cookies: { keys: [process.env.MCP_CLIENT_SECRET] },
    features: {
        introspection: { enabled: true, allowedPolicy: (ctx, client) => client.clientId === "trial" },
        resourceIndicators: {
            enabled: true,
            getResourceServerInfo(ctx, resource, client) {
                if (client.clientId === "trial" && resource === origin + "/settings") return { scope: "settings", audience: resource };
                if (client.clientId === "assistant" && resources.includes(resource)) return { scope: "mcp", audience: resource };
                throw Error("Unknown service");
            },
        },
    },
});
https.createServer({ cert: fs.readFileSync(cert), key: fs.readFileSync(key) },
    provider.callback()).listen(Number(new URL(issuer).port), "127.0.0.1", () => console.log("ready"));
