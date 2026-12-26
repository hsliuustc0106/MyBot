import "./styles.css";
import { mountApp } from "./app";
import { readLaunchConfig, stripLaunchSecrets } from "./launch";
import { ChatSession } from "./session";
import { strings } from "./strings";

const root = document.getElementById("app");
if (root === null) {
  throw new Error("missing #app");
}

const launch = readLaunchConfig(window.location, window.sessionStorage);
stripLaunchSecrets(window.location, window.history);
if (launch === null) {
  root.textContent = strings.missingLaunch;
} else {
  let render = (): void => undefined;
  const session = new ChatSession(launch.wsUrl, launch.token, () => {
    render();
  });
  mountApp(root, session, (next) => {
    render = next;
  });
}
