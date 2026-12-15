const name = location.pathname.split("/").at(-2);
const { admin, main } = document.querySelector("script[data-admin]").dataset;
const names = list => list.split(" ").filter(Boolean);
const doors = new Map([["admin", names(admin)], ["", names(main)]]);
if (!location.hash && [...doors.values()].some(list => list.some(service => service !== name))) history.replaceState(null, "", "#" + name);
globalThis.mcpPageHost = {
    clientInfo: { name: "hosted-settings", version: "1" },
    available: (backend, door) => doors.get(door)?.includes(backend) ?? false,
    async openDoor(backend, door) {
        if (!this.available(backend, door)) throw Error("Settings unavailable");
        const ws = new WebSocket("/wire/" + backend + (door === "" ? "/main" : ""));
        await new Promise((resolve, reject) => {
            ws.onopen = resolve;
            ws.onclose = ws.onerror = () => reject(Error("Cannot connect. Reload to sign in again."));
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
