Bridge remote control's phone app (#1). The files beside this one are BUILD
OUTPUT of `npm run build:remote` (vite.remote.config.ts, sources in remote/
and src/remote/), shipped by tauri.conf.json as the "remote-ui" resource and
served by engine/remote_control.py. Only this README is committed, so the
folder exists for `cargo check` and `tauri dev` before any build; the build
copies it back from remote/public/ every time.
