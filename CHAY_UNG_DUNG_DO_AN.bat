@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================================================
echo   ABT BIOTECH R^&D INTERNAL SERVICE DESK AGENT - DE 03 (CAPSTONE GENAI)
echo ============================================================================
if not exist ".env" (
    echo [INFO] Chua co file .env, he thong se doc cau hinh mac dinh hoac chay che do mock[SIMULATED_MODE].
    echo        De kich hoat Claude API that, hay sao chep .env.example thanh .env va dien ANTHROPIC_API_KEY!
)
echo [1/2] Kiem tra khoi tao co so du lieu SQLite...
python scripts\seed_db.py
echo [2/2] Khoi dong FastAPI Server tai http://127.0.0.1:8000 ...
start "" http://127.0.0.1:8000
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
pause
