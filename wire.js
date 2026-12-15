const name = location.pathname.split("/").at(-2);
const { services: members, main } = document.querySelector("script[data-services]").dataset;
const services = members.split(" ");
const doors = new Map([["admin", services], ["", main.split(" ").filter(Boolean)]]);
if (services.length > 1 && !location.hash) history.replaceState(null, "", "#" + name);
globalThis.mcpPageHost = {
    clientInfo: { name: "hosted-settings", version: "1" },
    available: (backend, door) => doors.get(door)?.includes(backend) ?? false,
    async openDoor(backend, door) {
        if (!this.available(backend, door)) throw Error("Settings unavailable");
        const ws = new WebSocket("/wire/" + backend + (door === "" ? "/main" : ""));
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
