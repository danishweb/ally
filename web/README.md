# web

The screen: Vite + React + TypeScript, plain CSS. `npm run build` writes static files to `web/dist`, which the Python server serves.

```bash
npm install
npm run dev                    # proxies /ws and /healthz to localhost:8000
```

- `?samples=kitchen` or `?samples=garage`: render the sample messages with no server (dev only; never in the build).
- `?view=owner`: open the owner view directly. `?demo=1`: show the pack switcher. `#key=...`: presenter key sent in `hello`.
- The text box in the footer sends `text_input`; use it if audio fails.
