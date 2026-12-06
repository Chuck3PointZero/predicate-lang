// Serve from the same HTTPS origin as Linda. Keep primary credentials out of URLs.
export async function connectLinda(base, client, key) {
  const api = new URL(base.replace(/\/$/, ""), window.location.href);
  if (api.origin !== window.location.origin || api.protocol !== "https:" ||
      api.search || api.hash || api.username || api.password) {
    throw new Error("Browser Linda connections require the same HTTPS origin");
  }
  const response = await fetch(api.href + "/ws-ticket", {
    method: "POST",
    headers: {Authorization: "Bearer " + key, "Content-Type": "application/json"},
    body: JSON.stringify({client}),
    credentials: "same-origin",
    cache: "no-store",
    signal: AbortSignal.timeout(10000),
  });
  if (!response.ok) throw new Error("WebSocket ticket request failed: " + response.status);
  const endpoint = new URL(api.href + "/ws");
  endpoint.protocol = "wss:";
  endpoint.searchParams.set("client", client);
  const socket = new WebSocket(endpoint);
  return await new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      socket.close();
      reject(new Error("WebSocket handshake timed out"));
    }, 10000);
    socket.addEventListener("open", () => { clearTimeout(timer); resolve(socket); }, {once: true});
    socket.addEventListener("error", () => {
      clearTimeout(timer);
      reject(new Error("WebSocket handshake failed"));
    }, {once: true});
  });
}
