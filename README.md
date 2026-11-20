# AI-Powered B2B E-Commerce & Supplier Marketplace

Full-stack multi-vendor B2B wholesale marketplace connecting wholesale buyers, suppliers, distributors, and manufacturers.

> **Current Milestone:** Stage 1 — Foundation, Database & Authentication

## Technology Stack

- **Frontend:** React 19, Vite, TypeScript, Tailwind CSS
- **Backend:** Python 3.12, FastAPI, SQLAlchemy 2.0, Alembic, Pydantic v2
- **Database:** PostgreSQL
- **Authentication & Security:** JWT (`HS256` with server-side `jti` revocation on logout), `Argon2id` password hashing (with safe legacy `bcrypt` verification and transparent rehash), strict RBAC (`BUYER`, `SUPPLIER`, `ADMIN`)
- **Testing:** Pytest (backend), Vitest + Testing Library (frontend), Playwright (end-to-end browser tests)

## Project Structure

```text
b2b-ai-marketplace/
├── backend/       # FastAPI application, SQLAlchemy models, Alembic migrations, Pytest suite
├── frontend/      # React + Vite + TypeScript + Tailwind SPA, Vitest suite
├── tests/         # Playwright end-to-end browser tests
├── docs/          # Stage completion reports & architecture documentation
├── .env.example   # Environment variable template
├── .gitignore
└── README.md
```

## Quick Start (Local Development)

### 1. Environment Setup
Copy `.env.example` to `.env` and fill in your PostgreSQL credentials and a strong `JWT_SECRET_KEY`.

### 2. Backend Setup
```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

### 3. Bootstrap Initial Admin (Development Only)
```powershell
cd backend
$env:BOOTSTRAP_ADMIN_EMAIL="admin@nexusb2b.com"
$env:BOOTSTRAP_ADMIN_PASSWORD="YourStrongPassword123!"
$env:BOOTSTRAP_ADMIN_FULL_NAME="Platform Administrator"
.\.venv\Scripts\python.exe scripts/bootstrap_admin.py
```

### 4. Frontend Setup
```powershell
cd frontend
npm install
npm run dev
```

Frontend runs at `http://localhost:5173` and connects to the FastAPI backend at `http://localhost:8000/api/v1`.

## Running Tests

- **Backend (Pytest):**
  ```powershell
  cd backend
  .\.venv\Scripts\pytest -v
  ```
- **Frontend (Vitest & Production Build):**
  ```powershell
  cd frontend
  npm test
  npm run build
  ```
- **End-to-End (Playwright):**
  ```powershell
  cd tests/e2e
  npx playwright test
  ```
