// The phone app's entry (#1): a third Vite build, served by the desktop's
// remote-control server (engine/remote_control.py) and installable as a PWA.
import RemoteApp from "./RemoteApp.svelte";

const app = new RemoteApp({ target: document.getElementById("app") as HTMLElement });

// A service worker needs a secure context, which a trusted HTTPS page is.
// Before the phone trusts the computer's certificate it is not, and the app
// still works as a page.
if ("serviceWorker" in navigator && window.isSecureContext) {
  navigator.serviceWorker.register("sw.js").catch(() => {});
}

export default app;
