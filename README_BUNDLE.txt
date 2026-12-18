Claims Advisor (AUH12 agent) + DTP Catalyst - source bundle
==========================================================
Code only: no node_modules, Python virtual environments, build output or secrets.

  backend/        FastAPI backend + agents (Python)      -> backend/requirements.txt
  frontend/       React/Vite UI                          -> frontend/package.json
  Mockdata/       sample claims / scenarios
  cdid_sandbox/, feeschedule_sandbox/, dme26b/, rvu26b/   DME contract + CMS fee-schedule data (MAS7012 flow)
  backend/agent/uploaded_dlps, backend/agent/docs         DLP procedure documents used by DTP Catalyst

Setup: see SETUP.md (or run start-agent.ps1 on Windows).
  1. Copy backend/.env.example to backend/.env and fill in your own Azure OpenAI
     endpoint / key / deployment (AZURE_OPENAI_ENDPOINT, AZURE_OPENAI_API_KEY,
     AZURE_OPENAI_API_VERSION, AZURE_OPENAI_DEPLOYMENT). Keys are NOT included.
  2. Backend:  cd backend; python -m venv .venv; .venv\Scripts\pip install -r requirements.txt
               python -m uvicorn api.main:app --port 8002
  3. Frontend: cd frontend; npm install; npm run dev