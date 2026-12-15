const name = location.pathname.split("/").pop();
globalThis.mcpPageHost = {
    clientInfo: { name: "hosted-settings", version: "1" },
    available: (backend, door) => backend === name && door === "admin",
    async openDoor(backend, door) {
        if (!this.available(backend, door)) throw Error("Settings unavailable");
        const ws = new WebSocket("/wire/" + name);
        await new Promise((resolve, reject) => {
            ws.onopen = resolve;
            ws.onerror = () => reject(Error("Cannot connect. Reload to sign in again."));
        });
        return {
            send: message => ws.send(JSON.stringify(message)),
            onMessage(handler) { ws.onmessage = event => handler(JSON.parse(event.data)); },
            onClose(handler) {
                ws.onclose = () => handler("Connection closed. Reload to sign in again.");
            },
            close: () => ws.close(),
        };
    },
};
await import("/assets/" + name + "/main.js");
