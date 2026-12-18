# AUH12 Claims Advisor — Agent Version (Shared)

This is the **shared, collaboration-ready** copy of the Agent app. It contains the
full source but **not** the heavy or secret files (`.venv`, `node_modules`, `.env`) —
each developer recreates those locally.

- Backend: FastAPI (Python 3.13+) on **:8003**
- Frontend: Vite + React (Node.js LTS) on **:5177**

---

## Prerequisites

| Tool | Version | Notes |
|------|---------|-------|
| Python | 3.13+ | "Add to PATH" on install |
| Node.js | LTS (20 or 22) | includes `npm` |
| VS Code | latest | + Python and ESLint extensions |

---

## First-time setup

```powershell
# 1. Backend
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 2. API key (OPTIONAL — the app runs fully in deterministic mode without one)
copy .env.example .env
#    then edit .env and paste AZURE_OPENAI_API_KEY=... (or ANTHROPIC_API_KEY=...)

# 3. Frontend (new terminal)
cd frontend
npm install
```

## Run (two terminals)

```powershell
# Terminal 1 — backend
cd backend
.\.venv\Scripts\Activate.ps1
$env:PYTHONIOENCODING='utf-8'
python -m uvicorn api.main:app --reload --port 8003

# Terminal 2 — frontend
cd frontend
npm run dev
```

Open **http://localhost:5177**.

### Or use the launcher
`.\start-agent.ps1` starts both. ⚠️ **The committed `start-agent.ps1` hardcodes a personal
Node path (`C:\Users\<someone>\nodejs`).** On your machine, once Node is installed normally,
either edit those two `& '$nodePath\npm.cmd'` lines to just `npm`, or use the two-terminal
method above.

---

## LLM behavior

The app runs **fully without an API key** — claim outcomes and all pricing are deterministic.
When `AZURE_OPENAI_API_KEY` (or `ANTHROPIC_API_KEY`) is set in `backend/.env`, these paths use
the LLM: per-claim recommendation text, the AI Insights chat, PDF→flow extraction on DLP upload,
and node-edit change summaries. Leave the key blank to make zero LLM calls.

---

## Adding new DLPs

Drop a `*.flow.json` into `backend/agent/flows/`. It is auto-discovered (no code change) as long
as it has a `dlp_id` and a `dlp_name` starting with its hold code (e.g. `"AUH12 — ..."`). Claims
carrying that hold code are then triaged and walked automatically; branches the engine can't
resolve raise a human-in-the-loop dialog.

---

## ⚠️ Never commit
`.env` (real API keys), `.venv/`, `node_modules/`. These are already in `.gitignore`.
