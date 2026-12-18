# Stage 1: Build React frontend
FROM node:20-alpine AS frontend-builder
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# Stage 2: Python runtime
FROM python:3.11-slim
WORKDIR /app

# Install Python dependencies
# uvicorn[standard] is added explicitly in case it's absent from requirements.txt
COPY backend/requirements.txt ./backend/
RUN pip install --no-cache-dir uvicorn[standard] -r ./backend/requirements.txt

# Copy backend source
COPY backend/ ./backend/

# Mock CSV data required by mock_systems.py at runtime
COPY Mockdata/ ./Mockdata/

# Live CDID + fee-schedule pipeline used by the MAS7012 flow. cdid_live.py imports these sandbox
# packages and scans them for the CDID workbook (cdid_sandbox/cdids/) and the CMS DMEPOS release
# (dme26b/). They sit at the project root next to backend/, so they land at /app/... to match the
# __file__-relative paths the code now resolves.
COPY cdid_sandbox/ ./cdid_sandbox/
COPY feeschedule_sandbox/ ./feeschedule_sandbox/
COPY dme26b/ ./dme26b/
# CMS Physician Fee Schedule / RVU release — hierarchy-5 lookup in the CDID pricing chain
# (h4 CMS DME [dme26b] → h5 CMS PFS [rvu26b] → h6 default 65%).
COPY rvu26b/ ./rvu26b/

# Copy compiled frontend (served as static files by FastAPI)
COPY --from=frontend-builder /build/dist ./frontend/dist/

# Persistent upload directory (overridden at runtime by Azure Files mount)
RUN mkdir -p /app/backend/uploads

# main.py does `from agent import ...` and `from agents import ...`
# which are packages under backend/. Add backend/ to the Python path
# so those imports resolve correctly when uvicorn loads backend.api.main.
ENV PYTHONPATH=/app/backend

EXPOSE 8000

CMD ["uvicorn", "backend.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
