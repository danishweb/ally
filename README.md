# Ally for Busy Hands

The extra pair of hands you just talk to.

Ally is a voice helper for work where both hands are busy. A cook talks, in Hindi, English, or a mix. Ally answers out loud and updates orders and stock. The server enforces the rules. The model does not. One file describes a job. `packs/kitchen.yaml` is the cloud kitchen. `packs/garage.yaml` is a two-wheeler garage and loads with the same core.

Orders in this demo are simulated. Ally is not connected to Zomato or Swiggy.

## Run

Python 3.12 and Node 22.

```bash
python3 -m venv .venv
.venv/bin/pip install -r server/requirements.txt pytest
cd web && npm ci && npm run build && cd ..
export GEMINI_API_KEY=your-key
.venv/bin/uvicorn server.main:app --host 0.0.0.0 --port 8080
```

Open http://127.0.0.1:8080. Health check: http://127.0.0.1:8080/healthz.

Set `PRESENTER_KEY` if someone other than the person holding the mic should reset the demo. Keep both keys in the environment. Do not put them in a file.

```bash
.venv/bin/python -m pytest server
```

## License

MIT
