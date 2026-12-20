# AutoEDA MVP Demo (Local)

Implementations following [plans/AutoEDA-MVP.md](plans/AutoEDA-MVP.md) (P0 → P6).

## Quick start (Windows PowerShell)

```powershell
# 1. Start Docker Desktop, then bring up Postgres, Redis, Doris FE+BE, LiteLLM
.\scripts\task.ps1 up
# Optional: enable Langfuse observability stack
.\scripts\task.ps1 up-obs

# 2. Generate 5 synthetic datasets (small|medium|large) and load Doris when up
.\scripts\task.ps1 seed -Scale small

# 3. Run unit & integration tests
.\scripts\task.ps1 test

# 4. Run 5-tier eval gate
.\scripts\task.ps1 eval -Scale small
# With local Qwen LLM (Ollama default: http://localhost:11434/v1)
.\.venv\Scripts\python.exe -m eval.runner --scale small --use-llm
```

## Quick start (Linux / WSL / macOS)

```bash
make up && make seed && make demo && make eval
```

## Start API + UI

```powershell
# Terminal 1: FastAPI (http://localhost:8000/docs)
.\.venv\Scripts\uvicorn.exe api.main:app --reload --port 8000

# Terminal 2: React + Vite + Highcharts UI (http://localhost:5173)
cd ui; npm run dev
```

## Architecture boundary

`engine/` never imports `agent/` or LLM clients (verified by `tests/test_architecture_boundaries.py`).
All contracts live in `contracts/*.schema.json` and generate Pydantic v2 models via `scripts/codegen_models.py`.
