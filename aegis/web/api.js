// Talking to the twin: requests, the optional API key, and the live WebSocket.
let key = sessionStorage.getItem("aegis-key") || "";
export const setKey = k => { key = k; sessionStorage.setItem("aegis-key", k); };

export class NeedKey extends Error {}

async function call(method, path, body) {
  const headers = {};
  if (body !== undefined) headers["content-type"] = "application/json";
  if (key) headers["x-api-key"] = key;
  const r = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  let data = null;
  try { data = await r.json(); } catch { /* empty body */ }
  if (r.status === 401) throw new NeedKey("needs an API key");
  if (!r.ok) {
    const d = data && data.detail;
    throw new Error(typeof d === "string" ? d : r.status === 422 ? "That request was not valid." : "The server refused that request.");
  }
  return data;
}
export const get = p => call("GET", p);
export const post = (p, b) => call("POST", p, b ?? {});

// Reconnects by itself, so the screen recovers when the server restarts.
export function connect(onMessage, onState) {
  let ws, wait = 500;
  const open = () => {
    ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
    ws.onopen = () => { wait = 500; onState(true); };
    ws.onmessage = e => { try { onMessage(JSON.parse(e.data)); } catch { /* ignore a malformed message */ } };
    ws.onclose = () => { onState(false); setTimeout(open, wait = Math.min(wait * 2, 8000)); };
  };
  open();
}
