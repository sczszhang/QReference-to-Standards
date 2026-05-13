# OCR Resource Optimization Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Reduce PPStructureV3 GPU memory from 5.2GB to 3.5-4GB by switching to mobile OCR models and disabling unused sub-modules.

**Architecture:** Single-file change in `paddle_worker.py` — modify `_init_pipeline()` constructor params and simplify `_init_paddle()`.

**Tech Stack:** PaddlePaddle 3.2.2, PaddleOCR 3.5.0, PPStructureV3 pipeline

---

### Task 1: Apply lightweight PPStructureV3 config

**Files:**
- Modify: `app/services/paddle_worker.py` — `_init_paddle()` and `_init_pipeline()`

- [ ] **Step 1: Remove GPU fraction limit in `_init_paddle()`**

Replace:
```python
def _init_paddle(gpu_memory_fraction: float = 0.5):
    """Configure PaddlePaddle GPU memory before any model loading."""
    import paddle
    try:
        paddle.set_device("gpu")
        if paddle.device.cuda.device_count() < 1:
            raise RuntimeError("No CUDA device available")
        paddle.set_flags({
            "FLAGS_fraction_of_gpu_memory_to_use": max(gpu_memory_fraction, 0.9),
            "FLAGS_initial_gpu_memory_in_mb": 0,
            "FLAGS_reallocate_gpu_memory_in_mb": 0,
        })
    except Exception:
        paddle.set_device("cpu")
```

With:
```python
def _init_paddle(gpu_memory_fraction: float = 0.5):
    """Configure PaddlePaddle GPU memory before any model loading."""
    import paddle
    try:
        paddle.set_device("gpu")
        if paddle.device.cuda.device_count() < 1:
            raise RuntimeError("No CUDA device available")
    except Exception:
        paddle.set_device("cpu")
```

- [ ] **Step 2: Switch to mobile OCR + disable chart/seal in `_init_pipeline()`**

Replace:
```python
def _init_pipeline():
    """Load PPStructureV3 unified pipeline (OCR + layout in one model)."""
    import paddle
    from paddleocr import PPStructureV3
    device = "gpu" if paddle.device.get_device().startswith("gpu") else "cpu"
    pipeline = PPStructureV3(
        lang="ch",
        device=device,
        use_textline_orientation=True,
        text_det_thresh=0.3,
        text_det_box_thresh=0.5,
        text_recognition_batch_size=6,
    )
    # Warm-up on blank ndarray to trigger all GPU kernels
    blank = np.zeros((100, 100, 3), dtype=np.uint8)
    pipeline.predict(blank)
    return pipeline
```

With:
```python
def _init_pipeline():
    """Load PPStructureV3 unified pipeline (OCR + layout in one model)."""
    import paddle
    from paddleocr import PPStructureV3
    device = "gpu" if paddle.device.get_device().startswith("gpu") else "cpu"
    pipeline = PPStructureV3(
        lang="ch",
        device=device,
        # Mobile OCR models (save ~2GB vs server)
        text_detection_model_name="PP-OCRv5_mobile_det",
        text_recognition_model_name="PP-OCRv5_mobile_rec",
        # Inference params
        text_det_thresh=0.3,
        text_det_box_thresh=0.5,
        text_recognition_batch_size=6,
        use_textline_orientation=True,
        # Core features
        use_table_recognition=True,
        use_formula_recognition=True,
        # Disabled (not needed for standards documents)
        use_chart_recognition=False,
        use_seal_recognition=False,
    )
    # Warm-up on blank ndarray to trigger all GPU kernels
    blank = np.zeros((100, 100, 3), dtype=np.uint8)
    pipeline.predict(blank)
    return pipeline
```

- [ ] **Step 3: Verify syntax**

Run: `"E:/ProgramData/envs/knowledge-base/python.exe" -c "import py_compile; py_compile.compile('app/services/paddle_worker.py', doraise=True); print('OK')"`
Expected: `OK`

- [ ] **Step 4: Test end-to-end**

```bash
# Kill old processes
taskkill //F //FI "IMAGENAME eq python.exe" 2>/dev/null

# Reset doc 8
"E:/ProgramData/envs/knowledge-base/python.exe" -c "
import os; os.environ['DB_USER']='root'; os.environ['DB_PASSWORD']='qwer1234'; os.environ['DB_HOST']='localhost'; os.environ['DB_PORT']='3306'; os.environ['DB_NAME']='knowledge_base'
from app.database import get_connection
from sqlalchemy import text
conn = get_connection()
conn.execute(text('UPDATE documents SET status=\"pending\", pages_processed=0 WHERE id=8'))
conn.execute(text('DELETE FROM clauses WHERE doc_id=8'))
conn.commit()
conn.close()
print('Reset ok')
"

# Start server
DB_USER=root DB_PASSWORD=qwer1234 DB_HOST=localhost DB_PORT=3306 DB_NAME=knowledge_base \
  "E:/ProgramData/envs/knowledge-base/python.exe" run.py 8000 > /tmp/server.log 2>&1 &
sleep 10

# Trigger reprocess
TOKEN=$(curl -s -X POST http://localhost:8000/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username":"admin","password":"admin123"}' | python -c "import sys,json; print(json.load(sys.stdin)['access_token'])")
curl -s -X POST "http://localhost:8000/api/documents/8/reprocess" \
  -H "Authorization: Bearer $TOKEN"
```

- [ ] **Step 5: Monitor GPU memory and results**

Watch `nvidia-smi` during cold start — peak should stay under 5GB. After processing completes:
```sql
SELECT status, pages_total, pages_processed FROM documents WHERE id=8;
SELECT COUNT(*) FROM clauses WHERE doc_id=8;
```

Expected: `status=done, 3/3 pages, clauses > 0`

- [ ] **Step 6: Commit**

```bash
git add app/services/paddle_worker.py
git commit -m "perf: switch PPStructureV3 to mobile OCR models, disable chart/seal

Reduces GPU memory from ~5.2GB to ~3.5-4GB on RTX 2060 (6GB).
Swaps PP-OCRv5_server for PP-OCRv5_mobile, disables chart/seal sub-models."
```
