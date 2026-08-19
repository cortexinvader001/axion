# AXION — full stack (backend + frontend)

This bundle contains:

- **`backend/`** — the Axion agent (`ai.py`) plus a Flask sidecar
  (`server.py`) that exposes it over HTTP: tool-calling loop, per-conversation
  SQLite memory, and a persisted `tool_logs` table for every tool the agent
  runs (shell / search / news / music).
- **`frontend/`** — the original AXION React source and stylesheet. The
  production runtime can skip React and Node: Flask renders the Jinja
  templates in `backend/templates` and reuses the AXION stylesheet.

## Run it

### Single Python server (direct Flask rendering)

The Flask server renders the UI directly. No React build or Node/Express
runtime is required for this mode.

```powershell
cd backend
pip install -r requirements.txt
$env:AGNES_API_KEY = "your_key"
python server.py
```

Open `http://127.0.0.1:8787`. Set
`AXION_OPEN_BROWSER=0` to disable that behavior. Conversation data is stored
under `%APPDATA%\Axion` on Windows. `AXION_DATA_DIR` can override that path.


### Build a Windows executable

Install PyInstaller in the Python environment used to run the server:

```powershell
pip install -r requirements.txt
pip install pyinstaller

pyinstaller --noconfirm --clean --onedir --name Axion `
  --paths backend `
  backend\server.py
```

Run `dist\Axion\Axion.exe`. Keep the generated folder together; the
frontend files are included beside the executable. Do not embed
`AGNES_API_KEY` in the executable. Set it in the user's environment or use a
`.env` file before launching Axion.

## What's wired up

- **Models** — the picker shows `agnes-2.0-flash` and `agnes-2.5-flash`.
  Whichever one is selected is sent with each chat request and used for that
  turn.
- **Tool call logs** — every tool call the agent makes (name, arguments,
  result, success, duration) is stored in SQLite on the backend
  (`backend/storage/sqlite.db`, table `tool_logs`) against the assistant
  message it belongs to. In the chat UI, each assistant
  reply that used tools shows a collapsed "N tool calls" strip underneath it
  — click to expand and see each call's arguments/result.
- **Agent identity** — the assistant is named **Axion** (system prompt, CLI
  output, UI copy). The `agnes-*` naming is only the model/provider name.

## Notes

- Without `AGNES_API_KEY`, the app runs in local mode and persists messages
  without calling the model provider.
