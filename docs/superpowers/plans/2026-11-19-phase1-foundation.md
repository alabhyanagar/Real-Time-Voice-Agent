# Phase 1 Foundation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Establish production-ready foundation: working virtual environment, preloaded VAD model, real JWT authentication, and wired external service connections (Redis, PostgreSQL, ChromaDB).

**Architecture:** Four independent but related infrastructure tasks that prepare the codebase for Phase 2 (durability) and Phase 3 (reliability). Each task modifies core infrastructure files with minimal cross-dependencies.

**Tech Stack:** Python 3.10+, FastAPI, PyJWT, redis.asyncio, sqlalchemy[asyncio], asyncpg, chromadb, torch/silero-vad

**Spec:** AGENTS.md (project standards), docs/step0_baseline.md through step4_protocol_pipeline.md

## Global Constraints

- Python 3.10+ required (project uses 3.10)
- All credentials via environment variables (python-dotenv), never hardcoded
- Pydantic v2 for all settings/validation
- asyncio throughout; no blocking calls in async context
- Production safety validation in config.py must pass
- Modular services in backend/services/ with strict separation
- Comprehensive type hints and docstrings (PEP 8)
- Tests must pass: `venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v`

## Review Focus

1. **Missing JWT_SECRET in production** → authenticate_websocket must reject connections, not fall back to anonymous
2. **VAD model download blocking first request** → model must be preloaded during startup, not lazy-loaded
3. **External service connection failures** → startup must fail fast with clear error, not silently degrade
4. **Requirements divergence** → root and backend requirements.txt must stay aligned; install from backend/
5. **Virtual environment corruption** → venv must be recreatable from backend/requirements.txt cleanly

---

### Task 1: Fix Virtual Environment and Align Requirements

**Files:**
- Delete: `venv/` (corrupted)
- Delete: `venv_broken_20261104/` (old broken)
- Modify: `requirements.txt` (root) → mark as historical snapshot only
- Reference: `backend/requirements.txt` (source of truth)
- Test: `tests/test_configuration.py` (validates settings load)

**Interfaces:**
- Consumes: `backend/requirements.txt` (authoritative dependency list)
- Produces: Working `venv/` with all dependencies installed; root `requirements.txt` updated with notice

- [ ] **Step 1: Remove corrupted virtual environments**

```bash
rm -rf venv venv_broken_20261104
```

- [ ] **Step 2: Create fresh virtual environment from backend requirements**

```bash
python -m venv venv
venv\Scripts\pip install -r backend/requirements.txt
```

- [ ] **Step 3: Verify installation and run baseline tests**

```bash
venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v
```
Expected: All tests pass (at minimum test_health.py, test_configuration.py)

- [ ] **Step 4: Update root requirements.txt with clear notice**

Modify root `requirements.txt` header to explicitly state it's a historical snapshot and new installs should use `backend/requirements.txt`.

- [ ] **Step 5: Commit**

```bash
git add requirements.txt
git commit -m "chore: fix virtual environment and align requirements.txt"
```

---

### Task 2: Preload VAD Model at Startup

**Files:**
- Modify: `backend/core/lifecycle.py` (add VAD preload to startup)
- Modify: `backend/services/vad_service.py` (add classmethod for preload)
- Test: `tests/test_vad_preload.py` (new test)

**Interfaces:**
- Consumes: `settings` (for sample rate, threshold), `VADService._load_model()` logic
- Produces: `VADService.preload_model()` classmethod; `RuntimeResources.startup()` calls it

- [ ] **Step 1: Write failing test for VAD preload**

```python
# tests/test_vad_preload.py
import unittest
from backend.services.vad_service import VADService

class VADPreloadTests(unittest.TestCase):
    def test_preload_model_populates_cache(self):
        VADService.preload_model(sampling_rate=16000, threshold=0.5)
        self.assertIsNotNone(VADService._model_cache)
        self.assertIsNotNone(VADService._utils_cache)
```

Run: `venv\Scripts\python.exe -m unittest tests.test_vad_preload -v`
Expected: FAIL (AttributeError: preload_model not defined)

- [ ] **Step 2: Add `preload_model` classmethod to VADService**

In `backend/services/vad_service.py`:
- Add `@classmethod def preload_model(cls, sampling_rate=16000, threshold=0.5):` that calls the existing `_load_model` logic but at class level
- Ensure it's idempotent and thread-safe (uses existing `_model_lock`)
- Log success/failure appropriately

- [ ] **Step 3: Call preload in RuntimeResources.startup()**

In `backend/core/lifecycle.py:startup()`:
- After `self.dependencies = {...}`, add `VADService.preload_model(sampling_rate=settings.AUDIO_SAMPLE_RATE, threshold=0.5)`
- Add `"vad_model": "ready"` or `"vad_model": "failed"` to dependencies
- Wrap in try/except to not block startup if model fails (graceful degradation per existing pattern)

- [ ] **Step 4: Run test to verify it passes**

Run: `venv\Scripts\python.exe -m unittest tests.test_vad_preload -v`
Expected: PASS

- [ ] **Step 5: Run full test suite**

Run: `venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v`
Expected: All tests pass

- [ ] **Step 6: Commit**

```bash
git add backend/services/vad_service.py backend/core/lifecycle.py tests/test_vad_preload.py
git commit -m "feat: preload Silero VAD model at application startup"
```

---

### Task 3: Implement Real JWT Authentication

**Files:**
- Modify: `backend/core/security.py` (strengthen authenticate_websocket/authenticate_http)
- Modify: `backend/core/config.py` (ensure JWT_SECRET validation in production)
- Test: `tests/test_auth.py` (new test file)

**Interfaces:**
- Consumes: `settings.JWT_SECRET`, `settings.JWT_ALGORITHM`, `settings.JWT_ISSUER`, `settings.JWT_AUDIENCE`, `settings.ENVIRONMENT`
- Produces: `authenticate_websocket(websocket) -> dict | None` with strict validation; no anonymous fallback in production

- [ ] **Step 1: Write failing tests for JWT authentication**

```python
# tests/test_auth.py
import unittest
from unittest.mock import MagicMock
from backend.core.security import authenticate_websocket, authenticate_http
from backend.core.config import Settings

class AuthTests(unittest.TestCase):
    def setUp(self):
        self.settings = Settings(JWT_SECRET="test-secret", JWT_ALGORITHM="HS256", ENVIRONMENT="test")
    
    def test_authenticate_websocket_rejects_missing_token_in_production(self):
        # Use a mock that simulates production environment
        pass  # Will implement with proper mocking
    
    def test_authenticate_websocket_validates_jwt_signature(self):
        pass
    
    def test_authenticate_websocket_validates_issuer_audience(self):
        pass
    
    def test_authenticate_http_same_behavior(self):
        pass
```

Run: `venv\Scripts\python.exe -m unittest tests.test_auth -v`
Expected: FAIL (tests not fully implemented)

- [ ] **Step 2: Strengthen authenticate_websocket in security.py**

Changes to `backend/core/security.py:authenticate_websocket`:
1. **Remove anonymous fallback in production** - if `settings.ENVIRONMENT == "production"` and no valid token, return `None` (not anonymous)
2. **Validate `sub` claim strictly** - already done, keep
3. **Add `exp` claim validation** - PyJWT does this by default with `options={"verify_exp": True}`
4. **Add proper error logging** - log validation failures (not tokens) for debugging
5. **Ensure `jwt.decode` uses all configured options** - algorithms, issuer, audience, verify_exp

- [ ] **Step 3: Strengthen authenticate_http similarly**

Apply same production-strict logic to `authenticate_http`.

- [ ] **Step 4: Add JWT_SECRET production validation in config.py**

In `backend/core/config.py` validator `validate_deployment_safety`:
- Already has: `if self.ENVIRONMENT == "production" and not self.JWT_SECRET: raise ValueError`
- Ensure this runs before app startup (it does via Settings instantiation)

- [ ] **Step 5: Implement test mocks and run tests**

Use `unittest.mock.patch` to temporarily override `settings` in tests, create valid/invalid JWT tokens with `PyJWT`.

Run: `venv\Scripts\python.exe -m unittest tests.test_auth -v`
Expected: PASS

- [ ] **Step 6: Run full test suite**

Run: `venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v`
Expected: All tests pass

- [ ] **Step 7: Commit**

```bash
git add backend/core/security.py backend/core/config.py tests/test_auth.py
git commit -m "feat: implement production-strict JWT authentication for WebSocket and HTTP"
```

---

### Task 4: Wire Redis/PostgreSQL/ChromaDB Connections

**Files:**
- Modify: `backend/core/lifecycle.py` (complete startup/shutdown logic)
- Modify: `backend/memory/redis_window.py` (use runtime_resources.redis)
- Modify: `backend/memory/rag/retriever.py` (use runtime_resources.chroma)
- Test: `tests/test_external_services.py` (new test file)

**Interfaces:**
- Consumes: `settings.REDIS_URL`, `settings.POSTGRES_DSN`, `settings.CHROMA_PATH`, `settings.MEMORY_REDIS_REQUIRED`, `settings.REQUIRE_EXTERNAL_SERVICES`
- Produces: `runtime_resources.redis`, `.postgres`, `.chroma` initialized and verified; `dependencies` dict populated

- [ ] **Step 1: Write failing tests for external service connections**

```python
# tests/test_external_services.py
import unittest
from backend.core.lifecycle import runtime_resources

class ExternalServicesTests(unittest.TestCase):
    def test_redis_connection_when_required(self):
        pass
    
    def test_postgres_connection_when_required(self):
        pass
    
    def test_chroma_connection_when_required(self):
        pass
    
    def test_startup_fails_fast_on_connection_failure(self):
        pass
```

Run: `venv\Scripts\python.exe -m unittest tests.test_external_services -v`
Expected: FAIL (services not wired)

- [ ] **Step 2: Complete RuntimeResources.startup() for all services**

In `backend/core/lifecycle.py:startup()`:
1. **Redis**: Connect when `MEMORY_REDIS_REQUIRED` or `REQUIRE_EXTERNAL_SERVICES`; ping to verify
2. **PostgreSQL**: Connect when `REQUIRE_EXTERNAL_SERVICES`; execute `SELECT 1` to verify
3. **ChromaDB**: Connect when `REQUIRE_EXTERNAL_SERVICES`; call `heartbeat()` to verify
4. **Fail fast**: If any required service fails, call `shutdown()` and raise `RuntimeError`
5. **Dependencies dict**: Populate with `"redis"`, `"postgres"`, `"chroma"` status
6. **Set `self.ready = True` only after all required services verified**

- [ ] **Step 3: Complete RuntimeResources.shutdown() for all services**

Ensure proper cleanup:
- Redis: `await redis.aclose()` (or `close()`)
- PostgreSQL: `await engine.dispose()`
- ChromaDB: No explicit close needed, but set to None

- [ ] **Step 4: Update RedisMemoryWindow to use runtime_resources.redis**

In `backend/memory/redis_window.py:__init__`:
- Default `redis_client` to `runtime_resources.redis` when available
- Keep fallback for tests/development

- [ ] **Step 5: Update RAGRetriever/RAGStore to use runtime_resources.chroma**

In `backend/memory/rag/retriever.py`:
- Modify `RAGStore.__init__` to accept chroma client from runtime_resources
- Use persistent client when available, fallback to local JSON when not

- [ ] **Step 6: Run tests**

Run: `venv\Scripts\python.exe -m unittest tests.test_external_services -v`
Expected: PASS (with services running) or controlled failure (without services)

Run: `venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v`
Expected: All tests pass (in test mode without external services)

- [ ] **Step 7: Commit**

```bash
git add backend/core/lifecycle.py backend/memory/redis_window.py backend/memory/rag/retriever.py tests/test_external_services.py
git commit -m "feat: wire Redis, PostgreSQL, and ChromaDB connections in application lifecycle"
```

---

## Execution Order

Tasks 1-4 are **independent** and can be executed in parallel or any order. Recommended sequence:

1. **Task 1** (venv/requirements) - prerequisite for all others
2. **Task 2** (VAD preload) - standalone, quick win
3. **Task 3** (JWT auth) - standalone, security-critical
4. **Task 4** (external services) - requires running services for full verification

## Verification Checklist

After all tasks complete:

- [ ] `venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v` → All tests pass
- [ ] Application starts without errors: `venv\Scripts\python.exe -m uvicorn backend.main:app --reload`
- [ ] `/health`, `/livez`, `/readyz` endpoints return expected responses
- [ ] WebSocket connection with valid JWT works; without JWT fails in production mode
- [ ] VAD model loads at startup (check logs for "Silero VAD model loaded successfully")
- [ ] Redis/PostgreSQL/ChromaDB connections established when `REQUIRE_EXTERNAL_SERVICES=true`