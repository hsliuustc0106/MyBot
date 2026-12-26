const TOKEN_KEY = "mybot.launch.token";
const WS_KEY = "mybot.launch.ws";

export interface LaunchConfig {
  token: string;
  wsUrl: string;
}

export function readLaunchConfig(location: Location, storage: Storage): LaunchConfig | null {
  const params = new URLSearchParams(location.search);
  const hash = new URLSearchParams(location.hash.startsWith("#") ? location.hash.slice(1) : location.hash);
  const tokenFromUrl = firstNonEmpty(params.get("token"), hash.get("token"));
  const wsFromUrl = firstNonEmpty(params.get("ws"), hash.get("ws"));
  const token = tokenFromUrl ?? storage.getItem(TOKEN_KEY);
  const wsUrl = wsFromUrl ?? storage.getItem(WS_KEY) ?? defaultWsUrl(location);
  if (token === null || token === "" || wsUrl === "") {
    return null;
  }
  storage.setItem(TOKEN_KEY, token);
  storage.setItem(WS_KEY, wsUrl);
  return { token, wsUrl };
}

export function stripLaunchSecrets(location: Location, history: History): void {
  const url = new URL(location.href);
  url.searchParams.delete("token");
  const hashParams = new URLSearchParams(url.hash.startsWith("#") ? url.hash.slice(1) : url.hash);
  if (hashParams.has("token")) {
    hashParams.delete("token");
    const nextHash = hashParams.toString();
    url.hash = nextHash === "" ? "" : nextHash;
  }
  const next = `${url.pathname}${url.search}${url.hash}`;
  history.replaceState(history.state, "", next);
}

function defaultWsUrl(location: Location): string {
  const protocol = location.protocol === "https:" ? "wss:" : "ws:";
  return `${protocol}//${location.host}`;
}

function firstNonEmpty(...values: Array<string | null>): string | null {
  for (const value of values) {
    if (value !== null && value !== "") {
      return value;
    }
  }
  return null;
}
