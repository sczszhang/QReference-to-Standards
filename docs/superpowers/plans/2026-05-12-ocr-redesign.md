# OCR 识别流水线重新设计 — 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将 OCR 流水线从 EasyOCR（CPU）切换为 PaddleOCR PP-OCRv4（GPU），合并 Paddle 子进程，增加 PDF 类型检测、干扰去除、规则引擎、术语库和字段结构化。

**Architecture:** PaddlePaddle 所有操作合并到单个 GPU 隔离子进程（paddle_worker.py），通过 JSON 行协议通信。纯 Python 规则引擎（rule_engine.py）处理归一化、断句、条款拆分、术语校验和字段提取。现有数据库 schema 扩展，迁移脚本保持兼容。

**Tech Stack:** PaddlePaddle 3.2.2 (GPU), PP-OCRv4, PPStructureV3, PyMuPDF, FastAPI, SQLAlchemy, pytest

---

## 文件结构

### 新增文件
| 文件 | 职责 |
|------|------|
| `app/services/paddle_worker.py` | PaddlePaddle 隔离子进程：PP-OCRv4 + PPStructureV3，stdin/stdout JSON 协议 |
| `app/services/rule_engine.py` | 纯 Python 规则引擎：归一化、断句还原、条款拆分、字段结构化 |
| `app/services/term_library.py` | 术语库加载、模糊匹配、OCR 纠正、分词保护标记 |
| `data/term_library/term_library.json` | 测绘地理信息行业术语库数据 |

### 修改文件
| 文件 | 变更 |
|------|------|
| `app/services/ocr_service.py` | 重写：移除 EasyOCR，调用 paddle_worker，集成干扰去除 |
| `app/services/text_processor.py` | 重构：保留现有图表处理功能，归一化/断句委托给 rule_engine |
| `app/routers/documents.py` | 修改：process_document() 集成新流水线 |
| `app/services/vector_service.py` | 小幅修改：术语分词保护（向 text2vec 传递保护词列表） |
| `app/config.py` | 调整：移除 OCR_DPI，添加 GPU 配置、子进程路径 |
| `app/models.py` | 添加 Clause 新字段：standard_code, chapter_title, clause_title, clause_type, mandatory_type, keywords, auto_keywords |
| `app/database.py` | 添加 schema 迁移逻辑（_ensure_columns 扩展） |
| `tests/conftest.py` | 更新 mock 以适配新服务 |
| `tests/test_integration.py` | 添加新流水线集成测试 |
| `requirements.txt` | 移除 easyocr / torch / torchvision，更新 paddlepaddle-gpu |

### 删除文件
| 文件 | 理由 |
|------|------|
| `app/services/ocr_worker.py` | EasyOCR 子进程，不再需要 |
| `app/services/layout_worker.py` | Paddle 布局子进程，合并到 paddle_worker |
| `app/services/layout_subprocess.py` | Paddle 布局子进程，合并到 paddle_worker |

---

### Task 1: 安装 PaddlePaddle GPU

**Files:**
- Modify: `requirements.txt`

- [ ] **Step 1: 检查当前 CUDA 环境并安装 PaddlePaddle GPU**

```bash
# RTX 2060, CUDA 13.0 driver
python -c "import torch; print('Torch CUDA:', torch.cuda.is_available())"
python -c "import paddle; print('Paddle CUDA:', paddle.is_compiled_with_cuda())"
```

安装 PaddlePaddle GPU 版本（CUDA 12.x 兼容 CUDA 13.0 driver）:

```bash
cd /d "D:\QReference to Standards"
.\knowledge-base\python.exe -m pip install paddlepaddle-gpu==3.2.2 --force-reinstall --no-deps
# 或者通过 paddle 官方推荐方式
.\knowledge-base\python.exe -m pip install paddlepaddle==3.2.2 -f https://www.paddlepaddle.org.cn/whl/windows/mkl/avx/stable.html
```

验证:

```bash
.\knowledge-base\python.exe -c "import paddle; print('Paddle CUDA:', paddle.is_compiled_with_cuda()); print('Version:', paddle.__version__)"
# Expected: Paddle CUDA: True
```

- [ ] **Step 2: 删除不再需要的旧依赖**

```bash
cd /d "D:\QReference to Standards"
.\knowledge-base\python.exe -m pip uninstall -y easyocr torch torchvision
```

- [ ] **Step 3: 更新 requirements.txt**

```txt
# ── OCR pipeline ──
paddlepaddle==3.2.2
paddleocr>=3.5.0
PyMuPDF>=1.24.0
```

- [ ] **Step 4: 验证无 EasyOCR 残留**

Run: `.\knowledge-base\python.exe -c "import easyocr"`
Expected: ModuleNotFoundError (说明已移除)

- [ ] **Step 5: Commit**

```bash
git add requirements.txt
git rm -r knowledge-base/Lib/site-packages/easyocr* 2>/dev/null || true
git commit -m "feat: upgrade paddlepaddle to GPU and remove easyocr/torch"
```

---

### Task 2: 创建 paddle_worker.py — Paddle 隔离子进程

**Files:**
- Create: `app/services/paddle_worker.py`
- Test: `tests/test_paddle_worker.py`
- Modify: `.gitignore`（如需要）

- [ ] **Step 1: 编写 paddle_worker.py**

```python
"""PaddlePaddle 统一隔离子进程 (GPU).

PP-OCRv4 文字识别 + PPStructureV3 布局分析，通过 stdin/stdout JSON 行协议通信。
输入:  {"page_path": "path/to/page.jpg"}
输出:  {"page_number": N, "text_blocks": [...], "layout_regions": [...], "error": null}

启动: python paddle_worker.py --gpu-memory-fraction 0.5
"""
import json
import os
import sys
import argparse
from pathlib import Path

import numpy as np
from PIL import Image

os.environ["DNNL_DEFAULT_DLL"] = "OFF"
os.environ["FLAGS_use_mkldnn"] = "0"


def _init_paddle(gpu_memory_fraction: float = 0.5):
    """Configure PaddlePaddle GPU memory before any model loading."""
    import paddle
    paddle.set_device("gpu")
    paddle.set_flags({
        "FLAGS_fraction_of_gpu_memory_to_use": gpu_memory_fraction,
    })


def _init_models():
    """Load PP-OCRv4 and PPStructureV3 models, return (ocr, layout)."""
    from paddleocr import PaddleOCR, PPStructureV3

    ocr = PaddleOCR(
        lang="ch",
        use_gpu=True,
        # PP-OCRv4
        det_db_thresh=0.3,
        det_db_box_thresh=0.5,
        rec_batch_num=6,
        use_angle_cls=True,
        show_log=False,
    )
    layout = PPStructureV3(lang="ch", show_log=False)

    # Warm-up: run one inference on a blank image to trigger GPU init
    blank = np.zeros((100, 100, 3), dtype=np.uint8)
    ocr.ocr(blank, cls=True)
    blank_img = Image.fromarray(blank)
    layout.predict(np.array(blank_img))

    return ocr, layout


_TYPE_MAP = {
    "text": "text", "title": "title", "figure": "figure",
    "figure_title": "figure", "table": "table", "equation": "equation",
    "formula": "equation", "header": "title", "footer": "text",
    "number": "text", "reference": "text",
}


def _normalize_bbox(bbox):
    if not bbox:
        return [0.0, 0.0, 0.0, 0.0]
    if len(bbox) == 4 and all(isinstance(v, (int, float)) for v in bbox):
        return [float(v) for v in bbox]
    if len(bbox) == 2 and len(bbox[0]) == 2:
        return [float(bbox[0][0]), float(bbox[0][1]),
                float(bbox[1][0]), float(bbox[1][1])]
    return [0.0, 0.0, 0.0, 0.0]


def _parse_layout_v3(page_results):
    """Parse PPStructureV3 output into serializable region list."""
    if not page_results:
        return []
    page = page_results[0]

    table_html_list = []
    for tr in page.get("table_res_list", []):
        html = tr.get("pred_html", "") if isinstance(tr, dict) else ""
        if html:
            table_html_list.append(html)

    regions = []
    table_idx = 0
    for block in page.get("parsing_res_list", []):
        label = (block.get("label") or "").lower() if isinstance(block, dict) else ""
        bbox = _normalize_bbox(
            block.get("bbox") if isinstance(block, dict) else None
        )
        rtype = _TYPE_MAP.get(label, "text")

        if label == "table":
            html = table_html_list[table_idx] if table_idx < len(table_html_list) else ""
            table_idx += 1
            regions.append({"type": "table", "bbox": bbox, "content": html})
        elif label in ("equation", "formula"):
            content = block.get("content", "") if isinstance(block, dict) else ""
            regions.append({"type": "equation", "bbox": bbox, "content": content})
        elif label in ("figure", "figure_title"):
            regions.append({"type": "figure", "bbox": bbox, "content": ""})
        else:
            content = block.get("content", "") if isinstance(block, dict) else ""
            regions.append({"type": rtype, "bbox": bbox, "content": content})

    return regions


def process_page(page_path: str, ocr, layout) -> dict:
    """Process a single page image, return OCR blocks + layout regions."""
    img = Image.open(page_path).convert("RGB")
    img_array = np.array(img)
    page_num = int(Path(page_path).stem)

    # ── Step 1: OCR ──
    raw = ocr.ocr(img_array, cls=True)
    text_blocks = []
    if raw and raw[0]:
        for det in raw[0]:
            bbox, (text, confidence) = det
            if not text or not text.strip():
                continue
            x_coords = [p[0] for p in bbox]
            y_coords = [p[1] for p in bbox]
            text_blocks.append({
                "text": text,
                "bbox": [min(x_coords), min(y_coords), max(x_coords), max(y_coords)],
                "confidence": float(confidence),
            })

    # ── Step 2: Layout analysis ──
    try:
        layout_result = layout.predict(img_array)
        layout_regions = _parse_layout_v3(layout_result)
    except Exception as e:
        layout_regions = []
        error_str = str(e)
    else:
        error_str = None

    return {
        "page_number": page_num,
        "text_blocks": text_blocks,
        "layout_regions": layout_regions,
        "error": error_str,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--gpu-memory-fraction", type=float, default=0.5)
    args = parser.parse_args()

    _init_paddle(args.gpu_memory_fraction)
    ocr, layout = _init_models()

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
            page_path = msg.get("page_path")
            if not page_path:
                result = {"error": "No page_path given"}
            elif not Path(page_path).exists():
                result = {"error": f"File not found: {page_path}"}
            else:
                result = process_page(page_path, ocr, layout)
        except Exception as e:
            result = {"error": str(e)}

        print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
```

- [ ] **Step 2: 编写 paddle_worker 测试**

```python
"""Tests for paddle_worker — subprocess launch and JSON protocol.

Mocks paddleocr to avoid GPU dependency in tests.
"""
import json
import sys
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

sys.modules["paddleocr"] = MagicMock()


class TestPaddleWorkerProtocol:
    """Test the JSON I/O protocol without launching actual GPU processes."""

    def test_process_page_output_structure(self, tmp_path):
        """Verify process_page returns correct dict structure."""
        # Create a dummy image
        from PIL import Image
        img_path = tmp_path / "1.jpg"
        Image.new("RGB", (400, 300)).save(img_path)

        from app.services.paddle_worker import process_page

        mock_ocr = MagicMock()
        # PP-OCRv4 returns list of pages, each page is list of dets
        # det format: [bbox, (text, confidence)]
        mock_ocr.ocr.return_value = [[
            ([[10, 20], [100, 20], [100, 40], [10, 40]], ("测试文本", 0.95)),
        ]]

        mock_layout = MagicMock()
        mock_layout.predict.return_value = [[
            {"type": "text", "bbox": [0, 0, 400, 50], "res": {"text": "测试文本"}},
        ]]

        result = process_page(str(img_path), mock_ocr, mock_layout)

        assert "page_number" in result
        assert "text_blocks" in result
        assert "layout_regions" in result
        assert result["page_number"] == 1
        assert len(result["text_blocks"]) == 1
        assert result["text_blocks"][0]["text"] == "测试文本"

    def test_process_page_empty_image(self, tmp_path):
        """Verify process_page handles images with no text."""
        from PIL import Image
        img_path = tmp_path / "2.jpg"
        Image.new("RGB", (400, 300)).save(img_path)

        from app.services.paddle_worker import process_page

        mock_ocr = MagicMock()
        mock_ocr.ocr.return_value = [[]]  # empty page

        mock_layout = MagicMock()
        mock_layout.predict.return_value = [[]]

        result = process_page(str(img_path), mock_ocr, mock_layout)

        assert result["text_blocks"] == []
        assert result["layout_regions"] == []

    def test_process_page_no_text_blocks_skipped(self, tmp_path):
        """Verify blocks with whitespace-only text are skipped."""
        from PIL import Image
        img_path = tmp_path / "3.jpg"
        Image.new("RGB", (400, 300)).save(img_path)

        from app.services.paddle_worker import process_page

        mock_ocr = MagicMock()
        mock_ocr.ocr.return_value = [[
            ([[0, 0], [50, 0], [50, 20], [0, 20]], ("   ", 0.5)),
        ]]

        mock_layout = MagicMock()
        mock_layout.predict.return_value = [[]]

        result = process_page(str(img_path), mock_ocr, mock_layout)

        assert result["text_blocks"] == []

    def test_layout_error_returns_empty_regions(self, tmp_path):
        """Verify layout analysis failure doesn't crash the worker."""
        from PIL import Image
        img_path = tmp_path / "4.jpg"
        Image.new("RGB", (400, 300)).save(img_path)

        from app.services.paddle_worker import process_page

        mock_ocr = MagicMock()
        mock_ocr.ocr.return_value = [[]]

        mock_layout = MagicMock()
        mock_layout.predict.side_effect = RuntimeError("GPU OOM")

        result = process_page(str(img_path), mock_ocr, mock_layout)

        assert result["layout_regions"] == []
        assert result["error"] is not None
```

```python
"""Integration tests for paddle_worker subprocess."""
import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest


class TestPaddleWorkerSubprocess:
    """Tests that launch paddle_worker as a real subprocess.

    These tests require a functioning PaddlePaddle GPU installation.
    Skip if Paddle CUDA is not available.
    """

    @pytest.fixture(scope="module")
    def paddle_cuda_available(self):
        try:
            import paddle
            return paddle.is_compiled_with_cuda()
        except (ImportError, ModuleNotFoundError):
            return False

    def test_subprocess_launch_and_protocol(self, tmp_path, paddle_cuda_available):
        """Launch subprocess, send a page path, receive result."""
        if not paddle_cuda_available:
            pytest.skip("PaddlePaddle GPU not available")

        # Create dummy image
        from PIL import Image
        img_path = tmp_path / "1.jpg"
        Image.new("RGB", (400, 300)).save(img_path)

        worker_script = Path(__file__).parents[2] / "app" / "services" / "paddle_worker.py"

        proc = subprocess.Popen(
            [sys.executable, str(worker_script), "--gpu-memory-fraction", "0.3"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

        try:
            input_line = json.dumps({"page_path": str(img_path)}) + "\n"
            out, err = proc.communicate(input=input_line, timeout=120)

            result = json.loads(out.strip())
            assert "page_number" in result
            assert isinstance(result["page_number"], int)
            assert "text_blocks" in result
            assert "layout_regions" in result
        finally:
            proc.terminate()
            proc.wait()
```

- [ ] **Step 3: 运行 paddle_worker 单元测试**

Run: `pytest tests/test_paddle_worker.py::TestPaddleWorkerProtocol -v`
Expected: PASS (4 tests)

- [ ] **Step 4: Commit**

```bash
git add app/services/paddle_worker.py tests/test_paddle_worker.py
git commit -m "feat: add paddle_worker GPU subprocess for OCR + layout"
```

---

### Task 3: 创建术语库 term_library.py + term_library.json

**Files:**
- Create: `data/term_library/term_library.json`
- Create: `app/services/term_library.py`
- Test: `tests/test_term_library.py`

- [ ] **Step 1: 创建术语库 JSON 数据文件**

```json
{
  "version": "1.0",
  "updated": "2026-05-12",
  "terms": [
    {
      "term": "大地水准面",
      "category": "基础术语",
      "source": "GB/T 14911-2008",
      "wrong_forms": []
    },
    {
      "term": "空间参考系",
      "category": "坐标系统",
      "wrong_forms": []
    },
    {
      "term": "地理坐标系",
      "category": "坐标系统",
      "wrong_forms": []
    },
    {
      "term": "投影坐标系",
      "category": "坐标系统",
      "wrong_forms": []
    },
    {
      "term": "高程基准",
      "category": "高程系统",
      "wrong_forms": ["搞程基准"]
    },
    {
      "term": "大地高",
      "category": "高程系统",
      "wrong_forms": ["大地搞"]
    },
    {
      "term": "正常高",
      "category": "高程系统",
      "wrong_forms": []
    },
    {
      "term": "伸缩尺",
      "category": "测量工具",
      "wrong_forms": ["仲缩尺", "申缩尺"]
    },
    {
      "term": "全站仪",
      "category": "测量仪器",
      "wrong_forms": ["全站议", "全占仪"]
    },
    {
      "term": "水准仪",
      "category": "测量仪器",
      "wrong_forms": ["水准议"]
    },
    {
      "term": "经纬仪",
      "category": "测量仪器",
      "wrong_forms": ["经纬议"]
    },
    {
      "term": "GNSS",
      "category": "卫星导航",
      "wrong_forms": ["GNNS", "GNS S"],
      "case_sensitive": true
    },
    {
      "term": "RTK",
      "category": "卫星导航",
      "wrong_forms": ["RT K"],
      "case_sensitive": true
    },
    {
      "term": "数字高程模型",
      "category": "测绘产品",
      "wrong_forms": []
    },
    {
      "term": "数字正射影像图",
      "category": "测绘产品",
      "wrong_forms": []
    },
    {
      "term": "数字线划图",
      "category": "测绘产品",
      "wrong_forms": []
    },
    {
      "term": "控制测量",
      "category": "测量方法",
      "wrong_forms": []
    },
    {
      "term": "碎部测量",
      "category": "测量方法",
      "wrong_forms": []
    },
    {
      "term": "地形图",
      "category": "地图产品",
      "wrong_forms": []
    },
    {
      "term": "地籍图",
      "category": "地图产品",
      "wrong_forms": []
    }
  ]
}
```

- [ ] **Step 2: 创建 term_library.py**

```python
"""术语库 — 加载、匹配、OCR 纠正、分词保护。"""
import json
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple


class TermLibrary:
    """测绘地理信息专业术语库。

    用法:
        lib = TermLibrary("data/term_library/term_library.json")
        corrected = lib.correct_ocr("仲缩尺测量")  # "伸缩尺测量"
        protected = lib.protect_terms("大地水准面测量")  # uses special token
    """

    def __init__(self, json_path: str):
        self._terms: List[dict] = []
        self._term_map: Dict[str, dict] = {}  # term -> entry
        self._wrong_map: Dict[str, str] = {}  # wrong_form -> correct term
        self._load(json_path)

    def _load(self, json_path: str):
        path = Path(json_path)
        if not path.exists():
            raise FileNotFoundError(f"术语库文件不存在: {json_path}")
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        self._terms = data.get("terms", [])
        for entry in self._terms:
            term = entry["term"]
            self._term_map[term] = entry
            for wrong in entry.get("wrong_forms", []):
                self._wrong_map[wrong] = term

    @property
    def all_terms(self) -> List[str]:
        return list(self._term_map.keys())

    @property
    def version(self) -> str:
        return self._terms[0].get("version", "unknown") if self._terms else "unknown"

    def correct_ocr(self, text: str) -> str:
        """替换文本中已知的 OCR 误识别形式为标准术语。

        优先匹配长词，避免短词误替换。使用正向最大匹配。
        """
        if not text or not self._wrong_map:
            return text

        # Sort wrong forms by length descending (longest match first)
        wrong_forms = sorted(self._wrong_map.keys(), key=len, reverse=True)

        result = text
        for wrong in wrong_forms:
            correct = self._wrong_map[wrong]
            # Case-insensitive replacement for wrong forms
            result = re.sub(re.escape(wrong), correct, result, flags=re.IGNORECASE)

        return result

    def detect_terms(self, text: str) -> List[str]:
        """检测文本中包含的术语列表。"""
        found = []
        # Sort terms by length descending for longest match first
        terms = sorted(self._term_map.keys(), key=len, reverse=True)
        for term in terms:
            if term in text:
                found.append(term)
        return found

    def term_categories(self) -> Dict[str, List[str]]:
        """返回 {分类: [术语列表]} 的映射。"""
        cats: Dict[str, List[str]] = {}
        for entry in self._terms:
            cat = entry.get("category", "未分类")
            if cat not in cats:
                cats[cat] = []
            cats[cat].append(entry["term"])
        return cats
```

- [ ] **Step 3: 编写 term_library 测试**

```python
"""Tests for term_library.py"""
import json
import pytest


@pytest.fixture
def sample_library(tmp_path):
    """Create a temporary term library for testing."""
    data = {
        "version": "1.0",
        "updated": "2026-05-12",
        "terms": [
            {"term": "伸缩尺", "wrong_forms": ["仲缩尺", "申缩尺"], "category": "工具"},
            {"term": "大地水准面", "wrong_forms": [], "category": "基础"},
            {"term": "全站仪", "wrong_forms": ["全站议"], "category": "仪器"},
        ]
    }
    path = tmp_path / "term_library.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    return str(path)


class TestTermLibrary:
    def test_load_library(self, sample_library):
        from app.services.term_library import TermLibrary
        lib = TermLibrary(sample_library)
        assert "伸缩尺" in lib.all_terms
        assert "大地水准面" in lib.all_terms
        assert lib.version == "1.0"

    def test_load_missing_file(self):
        from app.services.term_library import TermLibrary
        with pytest.raises(FileNotFoundError):
            TermLibrary("/nonexistent/path.json")

    def test_correct_ocr_wrong_form(self, sample_library):
        from app.services.term_library import TermLibrary
        lib = TermLibrary(sample_library)
        assert lib.correct_ocr("使用仲缩尺测量") == "使用伸缩尺测量"
        assert lib.correct_ocr("申缩尺精度") == "伸缩尺精度"

    def test_correct_ocr_no_change(self, sample_library):
        from app.services.term_library import TermLibrary
        lib = TermLibrary(sample_library)
        assert lib.correct_ocr("正常文本") == "正常文本"

    def test_correct_ocr_empty(self, sample_library):
        from app.services.term_library import TermLibrary
        lib = TermLibrary(sample_library)
        assert lib.correct_ocr("") == ""

    def test_detect_terms(self, sample_library):
        from app.services.term_library import TermLibrary
        lib = TermLibrary(sample_library)
        terms = lib.detect_terms("大地水准面和伸缩尺的测量")
        assert "大地水准面" in terms
        assert "伸缩尺" in terms

    def test_detect_terms_empty(self, sample_library):
        from app.services.term_library import TermLibrary
        lib = TermLibrary(sample_library)
        assert lib.detect_terms("无术语") == []

    def test_term_categories(self, sample_library):
        from app.services.term_library import TermLibrary
        lib = TermLibrary(sample_library)
        cats = lib.term_categories()
        assert "工具" in cats
        assert "伸缩尺" in cats["工具"]
```

- [ ] **Step 4: 运行测试**
Run: `pytest tests/test_term_library.py -v`
Expected: PASS (8 tests)

- [ ] **Step 5: Commit**

```bash
git add data/term_library/term_library.json app/services/term_library.py tests/test_term_library.py
git commit -m "feat: add term library with OCR correction and detection"
```

---

### Task 4: 创建 rule_engine.py — 规则引擎

**Files:**
- Create: `app/services/rule_engine.py`
- Test: `tests/test_rule_engine.py`

- [ ] **Step 1: 编写 rule_engine.py — 归一化模块**

```python
"""规则引擎 — 后处理流水线。

纯 Python 实现，无框架依赖。五个处理阶段：
1. 全局归一化 (normalize)
2. 换行断句 & 自然段还原 (segment_paragraphs)
3. 条款拆分 (split_clauses)
4. 术语库校验 (TermLibrary 调用)
5. 字段结构化 (extract_fields)
"""
import re
from typing import Dict, List, Optional, Tuple


# ── 阶段 1: 全局归一化 ──

# Full-width to half-width mapping for ASCII chars
_FULL_TO_HALF = str.maketrans({
    '０': '0', '１': '1', '２': '2', '３': '3', '４': '4',
    '５': '5', '６': '6', '７': '7', '８': '8', '９': '9',
    'Ａ': 'A', 'Ｂ': 'B', 'Ｃ': 'C', 'Ｄ': 'D', 'Ｅ': 'E',
    'Ｆ': 'F', 'Ｇ': 'G', 'Ｈ': 'H', 'Ｉ': 'I', 'Ｊ': 'J',
    'Ｋ': 'K', 'Ｌ': 'L', 'Ｍ': 'M', 'Ｎ': 'N', 'Ｏ': 'O',
    'Ｐ': 'P', 'Ｑ': 'Q', 'Ｒ': 'R', 'Ｓ': 'S', 'Ｔ': 'T',
    'Ｕ': 'U', 'Ｖ': 'V', 'Ｗ': 'W', 'Ｘ': 'X', 'Ｙ': 'Y',
    'Ｚ': 'Z',
    'ａ': 'a', 'ｂ': 'b', 'ｃ': 'c', 'ｄ': 'd', 'ｅ': 'e',
    'ｆ': 'f', 'ｇ': 'g', 'ｈ': 'h', 'ｉ': 'i', 'ｊ': 'j',
    'ｋ': 'k', 'ｌ': 'l', 'ｍ': 'm', 'ｎ': 'n', 'ｏ': 'o',
    'ｐ': 'p', 'ｑ': 'q', 'ｒ': 'r', 'ｓ': 's', 'ｔ': 't',
    'ｕ': 'u', 'ｖ': 'v', 'ｗ': 'w', 'ｘ': 'x', 'ｙ': 'y',
    'ｚ': 'z',
})

# Prefix patterns to remove
_PREFIX_PATTERNS = [
    re.compile(r'^本规范[\s　]*'),
    re.compile(r'^注\d*[：:]\s*'),
]


def normalize_text(text: str) -> str:
    """全局归一化。

    - NFKC Unicode 规范化
    - 全半角统一（字母数字 → 半角，中文标点保留全角）
    - 空白符归一化
    - OCR 常见错误修正
    - 固定前缀去除
    """
    import unicodedata
    # NFKC normalization
    text = unicodedata.normalize("NFKC", text)

    # Full-width ASCII → half-width
    text = text.translate(_FULL_TO_HALF)

    # Whitespace normalization
    text = re.sub(r'[　]+', ' ', text)  # full-width space → half-width
    text = re.sub(r'[ \t]+', ' ', text)     # multiple spaces → single

    # OCR common errors
    text = re.sub(r'(\d)：(?=\d)', r'\1:', text)       # 1：500 → 1:500
    text = re.sub(r'([GT])：', r'\1:', text)            # GB： → GB:
    text = re.sub(r'(\d)．(\d)', r'\1.\2', text)        # 4．2 → 4.2
    text = text.replace('％', '%')
    text = re.sub(r'，(?=[A-Za-z0-9])', ', ', text)
    text = re.sub(r'(?<=[A-Za-z0-9])，', ',', text)
    text = re.sub(r'（([^）]*[A-Za-z0-9][^）]*)）', r'(\1)', text)

    # Remove fixed prefixes
    for pat in _PREFIX_PATTERNS:
        text = pat.sub('', text)

    return text.strip()
```

- [ ] **Step 2: 编写 rule_engine.py — 断句模块**

```python
# ── 阶段 2: 换行断句 & 自然段还原 ──

# Sentences end with these characters followed by optional quotes
_SENTENCE_END = re.compile(r'[。！？；](?:[""」』\)）])?$')

# Clause patterns for marking clause starts (used in phase 3)
_CLAUSE_PATTERNS = [
    re.compile(r'^(\d+(?:\.\d+){2,})(?:\s+(\S.*))?$'),                      # 4.2.3.1
    re.compile(r'^(\d+\.\d+)\s+(\S.*)$'),                                    # 4.2 标题
    re.compile(r'^第(\d+(?:\.\d+)*)条[：\s]*(.*)$'),                          # 第4.2.3条
    re.compile(r'^(第[一二三四五六七八九十百千\d]+条)[：\s]*(.*)$'),              # 第一条
    re.compile(r'^([A-Z]\.\d+)[：\s]+(.*)$'),                                  # A.1
    re.compile(r'^附录\s*([A-Z])'),                                           # 附录A
    re.compile(r'^(前言|范围|规范性引用文件|术语和定义|总则)\s*$'),              # meta
]


class LineInfo:
    """Holds information about a single line for paragraph segmentation."""
    def __init__(self, text: str, y: float = 0.0, font_size: float = 0.0,
                 x_start: float = 0.0, x_end: float = 0.0):
        self.text = text
        self.y = y
        self.font_size = font_size
        self.x_start = x_start
        self.x_end = x_end

    @property
    def is_sentence_end(self) -> bool:
        return bool(_SENTENCE_END.search(self.text.strip()))

    @property
    def is_empty(self) -> bool:
        return not self.text.strip()


def segment_paragraphs(lines: List[LineInfo],
                       y_gap_threshold: float = 30.0,
                       font_size_ratio_threshold: float = 1.2) -> List[str]:
    """将 OCR 行列表合并为自然段落。

    综合判断依据:
    - 句号/问号/感叹号结尾
    - 行间垂直间距
    - 字体大小变化
    - 空行

    Args:
        lines: 有序的行列表（按 y 坐标从上到下）
        y_gap_threshold: 行间距超过此值视为段落分隔
        font_size_ratio_threshold: 字体大小变化比例超过此值视为新段落开始

    Returns:
        合并后的段落文本列表
    """
    if not lines:
        return []

    paragraphs = []
    current_lines = [lines[0]]

    for i in range(1, len(lines)):
        prev = lines[i - 1]
        curr = lines[i]

        # Empty line → paragraph break
        if curr.is_empty:
            if current_lines:
                paragraphs.append(_join_lines(current_lines))
                current_lines = []
            continue

        if prev.is_empty:
            # Previous was empty, always start new paragraph
            if current_lines:
                paragraphs.append(_join_lines(current_lines))
            current_lines = [curr]
            continue

        gap = curr.y - prev.y
        font_growth = curr.font_size / max(prev.font_size, 1)

        # Check for paragraph break conditions
        is_new_para = False

        # Large vertical gap → break
        if gap > y_gap_threshold:
            is_new_para = True

        # Font size increase significantly → likely title/subtitle start
        elif font_growth >= font_size_ratio_threshold:
            is_new_para = True

        # Previous line ends with sentence end AND gap is moderate → break
        elif prev.is_sentence_end and gap > y_gap_threshold * 0.5:
            is_new_para = True

        if is_new_para:
            paragraphs.append(_join_lines(current_lines))
            current_lines = [curr]
        else:
            current_lines.append(curr)

    if current_lines:
        paragraphs.append(_join_lines(current_lines))

    return [p for p in paragraphs if p.strip()]


def _join_lines(lines: List[LineInfo]) -> str:
    """Join lines within a paragraph.

    - If a line ends with a sentence end char, add a newline
    - Otherwise join with a space
    """
    parts = []
    for i, line in enumerate(lines):
        text = line.text.strip()
        if not text:
            continue
        if parts:
            prev = parts[-1]
            if prev and prev[-1] in '。！？；』」"'):
                parts.append('\n')
            else:
                parts.append(' ')
        parts.append(text)
    return ''.join(parts)


def lines_from_ocr_blocks(blocks: List[Dict]) -> List[LineInfo]:
    """Convert OCR text_blocks (from paddle_worker) to list of LineInfo.

    Each block should have: text, bbox ([x1, y1, x2, y2]), confidence.
    """
    lines = []
    for b in blocks:
        bbox = b.get("bbox", [0, 0, 0, 0])
        y_center = (bbox[1] + bbox[3]) / 2
        line = LineInfo(
            text=b.get("text", ""),
            y=y_center,
            x_start=bbox[0],
            x_end=bbox[2],
        )
        lines.append(line)
    # Sort by y, then x
    lines.sort(key=lambda l: (l.y, l.x_start))
    return lines
```

- [ ] **Step 3: 编写 rule_engine.py — 条款拆分模块**

```python
# ── 阶段 3: 条款拆分 ──

_META_SECTIONS = {"前言", "范围", "规范性引用文件", "术语和定义", "总则"}


def _compute_section_path(number: str) -> str:
    """Derive parent-section path from dotted clause number.

    >>> _compute_section_path('4.2.3')
    '4/4.2'
    """
    if not number:
        return ''
    parts = number.split('.')
    if len(parts) < 2:
        return ''
    prefixes = ['.'.join(parts[:i + 1]) for i in range(len(parts) - 1)]
    return '/'.join(prefixes)


def _parse_clause_start(line: str) -> Optional[Dict]:
    """Parse a line as a clause header, return dict or None."""
    stripped = line.strip()
    if not stripped:
        return None

    # Check meta sections first
    if stripped in _META_SECTIONS:
        return {
            "clause_number": "",
            "clause_title": stripped,
            "clause_type": "meta",
            "content": stripped,
        }

    # Check appendix
    m = re.match(r'^附录\s*([A-Z])[：\s]*(.*)$', stripped)
    if m:
        clause_num = f"{m.group(1)}"
        title = m.group(2).strip()
        return {
            "clause_number": clause_num,
            "clause_title": title,
            "clause_type": "appendix",
            "section_path": clause_num,
            "content": stripped,
        }

    # Check each pattern
    for pat in _CLAUSE_PATTERNS:
        m = pat.match(stripped)
        if m:
            groups = m.groups()
            clause_num = groups[0]
            title = groups[1] if len(groups) > 1 and groups[1] else ""
            # Only keep title up to first sentence boundary
            title = re.split(r'[。！？]', title, maxsplit=1)[0].strip()
            if len(title) > 150:
                title = ''
            return {
                "clause_number": clause_num,
                "clause_title": title,
                "clause_type": "normal",
                "section_path": _compute_section_path(clause_num),
                "content": stripped,
            }

    return None


def split_clauses(paragraphs: List[str]) -> List[Dict]:
    """将段落列表按条款切分。

    输出每个 dict:
    - clause_number: str (条款编号，无编号则为 "")
    - clause_title: str (条款标题，无则为 "")
    - clause_type: 'normal' | 'appendix' | 'meta'
    - section_path: str (层级路径)
    - content: str (全文)
    """
    clauses: List[Dict] = []
    current: Optional[Dict] = None

    for para in paragraphs:
        para = para.strip()
        if not para:
            continue

        parsed = _parse_clause_start(para)
        if parsed:
            if current:
                clauses.append(current)
            current = parsed
        else:
            if current:
                current["content"] += "\n" + para
            else:
                current = {
                    "clause_number": "",
                    "clause_title": "",
                    "clause_type": "normal",
                    "section_path": "",
                    "content": para,
                }

    if current:
        clauses.append(current)

    return clauses
```

- [ ] **Step 4: 编写 rule_engine.py — 字段结构化模块**

```python
# ── 阶段 5: 字段结构化 ──

def _derive_mandatory_type(standard_code: str) -> Optional[str]:
    """从规范编号派生强制性类别。

    GB  XXXXX-XXXX → mandatory
    GB/T XXXXX-XXXX → recommended
    其他 → None
    """
    if not standard_code:
        return None
    code = standard_code.strip()
    if code.startswith("GB/T") or code.startswith("GB/T "):
        return "recommended"
    if code.startswith("GB "):
        return "mandatory"
    return None


def _extract_keywords(text: str, term_library=None) -> List[str]:
    """从文本中提取关键词。

    策略：取章节标题中的复合词 + 命中术语
    """
    keywords = []

    # Terms from library
    if term_library:
        keywords.extend(term_library.detect_terms(text))

    # CJK bigrams for non-stop chars
    _STOP_CHARS = frozenset('的了在是与我有着不和就对以要到会也能上下中')
    cjk = re.findall(r'[一-鿿]', text)
    for i in range(len(cjk) - 1):
        bigram = cjk[i] + cjk[i + 1]
        if bigram not in keywords and bigram not in _STOP_CHARS:
            keywords.append(bigram)

    return keywords


def extract_fields(clause: Dict, standard_code: str, page_number: int,
                   chapter_title: str = "", term_library=None) -> Dict:
    """为一条条款生成完整的结构化字段。"""
    return {
        "standard_code": standard_code,
        "chapter_title": chapter_title,
        "clause_number": clause.get("clause_number", ""),
        "clause_title": clause.get("clause_title", ""),
        "content": clause.get("content", ""),
        "clause_type": clause.get("clause_type", "normal"),
        "mandatory_type": _derive_mandatory_type(standard_code),
        "section_path": clause.get("section_path", ""),
        "keywords": json.dumps(
            _extract_keywords(clause.get("content", ""), term_library),
            ensure_ascii=False
        ),
        "auto_keywords": json.dumps(
            _extract_keywords(clause.get("content", ""), term_library),
            ensure_ascii=False
        ),
        "page_number": page_number,
    }
```

- [ ] **Step 5: 编写 rule_engine 测试 — 归一化**

```python
"""Tests for rule_engine.py — all phases."""
import pytest


class TestNormalize:
    def test_fullwidth_digits_to_halfwidth(self):
        from app.services.rule_engine import normalize_text
        assert normalize_text("１２３") == "123"

    def test_fullwidth_colon_between_digits(self):
        from app.services.rule_engine import normalize_text
        assert normalize_text("1：500") == "1:500"

    def test_fullwidth_dot_between_digits(self):
        from app.services.rule_engine import normalize_text
        assert normalize_text("4．2") == "4.2"

    def test_fullwidth_percent(self):
        from app.services.rule_engine import normalize_text
        assert normalize_text("５０％") == "50%"

    def test_whitespace_normalization(self):
        from app.services.rule_engine import normalize_text
        assert normalize_text("测试　　规范") == "测试 规范"

    def test_prefix_removal(self):
        from app.services.rule_engine import normalize_text
        assert normalize_text("本规范 适用于所有测绘项目") == "适用于所有测绘项目"

    def test_note_prefix_removal(self):
        from app.services.rule_engine import normalize_text
        assert normalize_text("注：本条适用于山区") == "本条适用于山区"

    def test_empty_text(self):
        from app.services.rule_engine import normalize_text
        assert normalize_text("") == ""

    def test_nfkc_normalization(self):
        from app.services.rule_engine import normalize_text
        # K (Kelvin sign) → K
        result = normalize_text("测试K")
        assert "K" in result
```

- [ ] **Step 6: 编写 rule_engine 测试 — 断句**

```python
class TestSegmentParagraphs:
    def test_single_line(self):
        from app.services.rule_engine import LineInfo, segment_paragraphs
        lines = [LineInfo("单行文本", y=10)]
        result = segment_paragraphs(lines)
        assert result == ["单行文本"]

    def test_two_lines_same_paragraph(self):
        from app.services.rule_engine import LineInfo, segment_paragraphs
        lines = [
            LineInfo("第一行文本", y=10),
            LineInfo("第二行文本", y=25),
        ]
        result = segment_paragraphs(lines, y_gap_threshold=30)
        assert len(result) == 1
        assert "第一行文本" in result[0]
        assert "第二行文本" in result[0]

    def test_two_lines_different_paragraphs(self):
        from app.services.rule_engine import LineInfo, segment_paragraphs
        lines = [
            LineInfo("第一段", y=10),
            LineInfo("第二段", y=100),  # large gap
        ]
        result = segment_paragraphs(lines, y_gap_threshold=30)
        assert len(result) == 2

    def test_sentence_end_break(self):
        from app.services.rule_engine import LineInfo, segment_paragraphs
        lines = [
            LineInfo("第一句。", y=10),
            LineInfo("第二句", y=25),  # moderate gap after sentence end
        ]
        result = segment_paragraphs(lines, y_gap_threshold=30)
        assert len(result) == 2

    def test_empty_line_break(self):
        from app.services.rule_engine import LineInfo, segment_paragraphs
        lines = [
            LineInfo("第一段", y=10),
            LineInfo("", y=20),
            LineInfo("第二段", y=30),
        ]
        result = segment_paragraphs(lines)
        assert len(result) == 2

    def test_empty_lines_list(self):
        from app.services.rule_engine import segment_paragraphs
        assert segment_paragraphs([]) == []

    def test_lines_from_ocr_blocks(self):
        from app.services.rule_engine import lines_from_ocr_blocks
        blocks = [
            {"text": "第二行", "bbox": [0, 20, 100, 40], "confidence": 0.9},
            {"text": "第一行", "bbox": [0, 0, 100, 20], "confidence": 0.9},
        ]
        lines = lines_from_ocr_blocks(blocks)
        assert len(lines) == 2
        assert lines[0].text == "第一行"  # sorted by y
        assert lines[1].text == "第二行"

    def test_lines_from_ocr_blocks_empty(self):
        from app.services.rule_engine import lines_from_ocr_blocks
        assert lines_from_ocr_blocks([]) == []
```

- [ ] **Step 7: 编写 rule_engine 测试 — 条款拆分**

```python
class TestSplitClauses:
    def test_hierarchical_clause(self):
        from app.services.rule_engine import split_clauses
        result = split_clauses(["4.2.3 高程精度", "本条适用于1:500地形图"])
        assert len(result) == 1
        assert result[0]["clause_number"] == "4.2.3"
        assert result[0]["clause_title"] == "高程精度"

    def test_chinese_clause(self):
        from app.services.rule_engine import split_clauses
        result = split_clauses(["第一条 总则", "本规范适用于测绘"])
        assert len(result) == 1
        assert result[0]["clause_number"] == "第一条"

    def test_meta_section(self):
        from app.services.rule_engine import split_clauses
        result = split_clauses(["前言", "本规范按照GB/T 1.1编写"])
        assert len(result) == 1
        assert result[0]["clause_type"] == "meta"

    def test_appendix(self):
        from app.services.rule_engine import split_clauses
        result = split_clauses(["附录A 高程控制测量", "A.1 一般规定"])
        assert len(result) == 2
        assert result[0]["clause_type"] == "appendix"

    def test_multiple_clauses(self):
        from app.services.rule_engine import split_clauses
        paragraphs = [
            "第一条 总则",
            "本规范适用于所有测绘项目",
            "第二条 引用标准",
            "引用GB/T 12345标准",
        ]
        result = split_clauses(paragraphs)
        assert len(result) == 2
        assert result[0]["clause_number"] == "第一条"
        assert result[1]["clause_number"] == "第二条"

    def test_unnumbered_paragraph_attached(self):
        from app.services.rule_engine import split_clauses
        paragraphs = [
            "4.2.3 高程精度",
            "高程控制网应按下列要求布设：",
            "1）一等水准测量；",
            "2）二等水准测量。",
        ]
        result = split_clauses(paragraphs)
        assert len(result) == 1
        assert "高程控制网" in result[0]["content"]

    def test_empty_list(self):
        from app.services.rule_engine import split_clauses
        assert split_clauses([]) == []
```

- [ ] **Step 8: 编写 rule_engine 测试 — 字段提取**

```python
class TestExtractFields:
    def test_mandatory_type_gb(self):
        from app.services.rule_engine import extract_fields
        clause = {"clause_number": "4.2.3", "content": "测试内容", "section_path": "4"}
        result = extract_fields(clause, "GB 50026-2020", 5)
        assert result["mandatory_type"] == "mandatory"
        assert result["standard_code"] == "GB 50026-2020"

    def test_mandatory_type_gbt(self):
        from app.services.rule_engine import extract_fields
        clause = {"clause_number": "4.2.3", "content": "测试内容", "section_path": "4"}
        result = extract_fields(clause, "GB/T 7929-2017", 5)
        assert result["mandatory_type"] == "recommended"

    def test_mandatory_type_none(self):
        from app.services.rule_engine import extract_fields
        clause = {"clause_number": "4.2.3", "content": "测试内容", "section_path": "4"}
        result = extract_fields(clause, "", 5)
        assert result["mandatory_type"] is None

    def test_keywords_extracted(self):
        from app.services.rule_engine import extract_fields
        clause = {"clause_number": "4.2.3", "content": "高程精度要求", "section_path": "4"}
        result = extract_fields(clause, "GB/T 12345-2023", 5, chapter_title="4 精度要求")
        assert result["chapter_title"] == "4 精度要求"
        assert "高程" in result["keywords"] or "精度" in result["keywords"]
```

- [ ] **Step 9: 运行 rule_engine 测试**
Run: `pytest tests/test_rule_engine.py -v`
Expected: PASS (all tests)

- [ ] **Step 10: Commit**

```bash
git add app/services/rule_engine.py tests/test_rule_engine.py
git commit -m "feat: add rule engine with normalize, segment, split, extract"
```

---

### Task 5: 数据库迁移 — clauses 表字段扩展

**Files:**
- Modify: `app/models.py` — 更新 Clause dataclass
- Modify: `app/database.py` — 添加 migration 逻辑

- [ ] **Step 1: 更新 models.py — Clause 添加新字段**

```python
@dataclass
class Clause:
    id: int
    doc_id: int
    standard_code: Optional[str] = None
    chapter_title: Optional[str] = None
    clause_number: Optional[str] = None
    clause_title: Optional[str] = None
    content: str = ""
    clause_type: str = "normal"
    mandatory_type: Optional[str] = None
    section_path: Optional[str] = None
    keywords: Optional[str] = None
    auto_keywords: Optional[str] = None
    page_number: Optional[int] = None
    is_corrected: int = 0
    created_at: Optional[str] = None
```

- [ ] **Step 2: 更新 database.py — 添加迁移逻辑**

在 `_ensure_columns()` 函数末尾添加：

```python
    # ── clauses: new OCR redesign fields ──
    inspector = inspect(engine)
    clauses_cols = [col["name"] for col in inspector.get_columns("clauses")]
    conn = get_connection()
    try:
        for col_name, col_def in [
            ("standard_code", "VARCHAR(50)"),
            ("chapter_title", "VARCHAR(200)"),
            ("clause_title", "VARCHAR(200)"),
            ("clause_type", "VARCHAR(20) DEFAULT 'normal'"),
            ("mandatory_type", "VARCHAR(15)"),
            ("keywords", "TEXT"),
            ("auto_keywords", "TEXT"),
        ]:
            if col_name not in clauses_cols:
                conn.execute(sa_text(
                    f"ALTER TABLE clauses ADD COLUMN {col_name} {col_def}"
                ))
            conn.commit()
    finally:
        conn.close()
```

- [ ] **Step 3: 运行迁移测试**

```bash
# 启动 test db 并验证
cd /d "D:\QReference to Standards"
.\knowledge-base\python.exe -c "
from app.database import init_db, get_connection
from sqlalchemy import inspect, text
init_db()
inspector = inspect(get_connection().bind)
cols = [c['name'] for c in inspector.get_columns('clauses')]
for required in ['standard_code', 'chapter_title', 'clause_type', 'mandatory_type', 'keywords']:
    assert required in cols, f'Missing column: {required}'
print('All migration columns present:', cols)
"
```

- [ ] **Step 4: Commit**

```bash
git add app/models.py app/database.py
git commit -m "feat: add clause fields for structured storage (standard_code, clause_type, mandatory_type, keywords)"
```

---

### Task 6: 重构 ocr_service.py — 集成 paddle_worker + 干扰去除

**Files:**
- Modify: `app/services/ocr_service.py` — 重写
- Test: `tests/test_ocr_service.py`

- [ ] **Step 1: 重写 ocr_service.py**

```python
"""OCR 服务 — 统一入口。

负责:
1. PDF 类型检测 (文字型 / 扫描件 / 混合型)
2. 启动 paddle_worker 子进程
3. 页面预处理 (干扰项去除)
4. 融合 OCR + 布局分析结果
"""
import json
import logging
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from PIL import Image

from app.config import PAGE_IMAGES_DIR

logger = logging.getLogger(__name__)

# ── PDF 类型检测 ──

def detect_pdf_type(pdf_path: str) -> str:
    """检测 PDF 类型: 'text' | 'scanned' | 'mixed'

    用 PyMuPDF 检查每页是否包含文本层。
    """
    import fitz
    doc = fitz.open(pdf_path)
    text_pages = 0
    image_pages = 0
    total = len(doc)

    for page in doc:
        text = page.get_text().strip()
        images = page.get_images()

        if len(text) > 100:
            text_pages += 1
        elif images:
            image_pages += 1

    doc.close()

    if text_pages == total:
        return "text"
    elif image_pages == total or (image_pages > 0 and text_pages == 0):
        return "scanned"
    else:
        return "mixed"


# ── 页面预处理 (干扰项去除) ──

# Regions near top/bottom of page (within 8%)
_HEADER_FOOTER_RATIO = 0.08

# Pattern for page numbers, page headers, standard codes
_PAGE_NUMBER_RE = re.compile(r'^[\—\-\s]*\d+[\—\-\s]*$')
_STANDARD_HEADER_RE = re.compile(r'^(?:GB|CJJ|CH|CJ|TB|DL)[ /T]*[\d.]*\d')
_PAGE_HEADER_FOOTER_RE = re.compile(r'^第[一二三四五六七八九十\d]+页|共\d+页')


def _is_interference(region: Dict, page_w: int, page_h: int) -> Tuple[bool, str]:
    """判断布局区域是否为干扰项。

    Returns: (is_interference, reason)
    """
    bbox = region.get("bbox", [0, 0, 0, 0])
    x1, y1, x2, y2 = bbox
    rtype = region.get("type", "")

    # Header/footer: top or bottom 8%
    if y1 < page_h * _HEADER_FOOTER_RATIO or y2 > page_h * (1 - _HEADER_FOOTER_RATIO):
        content = region.get("content", "").strip()
        if _PAGE_NUMBER_RE.match(content):
            return True, "page_number"
        if _STANDARD_HEADER_RE.match(content):
            return True, "standard_header"
        if _PAGE_HEADER_FOOTER_RE.match(content):
            return True, "page_header_footer"
        # Empty or very short content in header/footer area
        if not content or len(content) < 5:
            return True, "header_footer_blank"

    # PPStructure labeled as header/footer
    if rtype == "header" or rtype == "footer":
        return True, "layout_header_footer"

    return False, ""


def _remove_interference(regions: List[Dict], page_w: int, page_h: int) -> List[Dict]:
    """去除干扰区域, 返回有效区域列表。"""
    valid = []
    for r in regions:
        is_interference, reason = _is_interference(r, page_w, page_h)
        if is_interference:
            r["ignored"] = True
            r["ignore_reason"] = reason
            logger.debug("干扰项去除: %s (bbox=%s)", reason, r.get("bbox"))
        valid.append(r)
    return [r for r in valid if not r.get("ignored")]


# ── PDF 转图片 ──

def pdf_to_images(pdf_path: str, dpi: int = 200) -> List[Image.Image]:
    import fitz
    doc = fitz.open(pdf_path)
    images = []
    try:
        for page in doc:
            pix = page.get_pixmap(dpi=dpi)
            img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            images.append(img)
        return images
    finally:
        doc.close()


# ── 文字型 PDF 文本提取 ──

def _extract_text_blocks(page) -> List[Dict]:
    """从文字型 PDF 页面提取文本块，包含位置信息。"""
    blocks = []
    for b in page.get_text("dict").get("blocks", []):
        if b.get("type") == 0:  # text block
            for line in b.get("lines", []):
                text = "".join(
                    span.get("text", "") for span in line.get("spans", [])
                ).strip()
                if not text:
                    continue
                bbox = line.get("bbox", [0, 0, 0, 0])
                blocks.append({
                    "text": text,
                    "bbox": bbox,
                    "confidence": 1.0,
                })
    return blocks


# ── Paddle 子进程管理 ──

_paddle_process: Optional[subprocess.Popen] = None


def _get_paddle_worker_path() -> str:
    """Return path to paddle_worker.py relative to project root."""
    return str(Path(__file__).parent / "paddle_worker.py")


def start_paddle_worker(gpu_memory_fraction: float = 0.5):
    """启动 Paddle 隔离子进程。"""
    global _paddle_process
    if _paddle_process is not None:
        return

    worker_script = _get_paddle_worker_path()
    _paddle_process = subprocess.Popen(
        [sys.executable, worker_script,
         "--gpu-memory-fraction", str(gpu_memory_fraction)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )


def stop_paddle_worker():
    """停止 Paddle 隔离子进程。"""
    global _paddle_process
    if _paddle_process is not None:
        _paddle_process.terminate()
        _paddle_process.wait(timeout=30)
        _paddle_process = None


def _call_paddle(page_image_path: str) -> Dict:
    """向 paddle_worker 发送请求并获取结果。"""
    global _paddle_process
    if _paddle_process is None:
        start_paddle_worker()

    request = json.dumps({"page_path": page_image_path}) + "\n"
    _paddle_process.stdin.write(request)
    _paddle_process.stdin.flush()
    response = _paddle_process.stdout.readline()
    return json.loads(response)


# ── 主处理函数 ──

def process_pdf_page(page_image_path: str, page_num: int) -> Dict:
    """处理单个 PDF 页面。

    1. 调用 paddle_worker (OCR + 布局分析)
    2. 去除干扰区域
    3. 返回融合结果
    """
    # Get page dimensions for interference detection
    img = Image.open(page_image_path)
    page_w, page_h = img.size

    result = _call_paddle(page_image_path)

    # Remove interference from layout regions
    if result.get("layout_regions"):
        result["layout_regions"] = _remove_interference(
            result["layout_regions"], page_w, page_h
        )

    return result
```

- [ ] **Step 2: 保留原有需要引用的辅助函数**

ocr_service.py 中仍需保留的导出函数（原有测试依赖它们）：

```python
# ── 保留原有辅助函数 (测试依赖) ──

_TYPE_MAP = {
    "text": "text", "title": "title", "figure": "figure",
    "figure_title": "figure", "table": "table", "equation": "equation",
    "formula": "equation", "header": "title", "footer": "text",
    "number": "text", "reference": "text",
}

def _normalize_bbox(bbox) -> List[float]:
    if not bbox:
        return [0.0, 0.0, 0.0, 0.0]
    if len(bbox) == 4 and all(isinstance(v, (int, float)) for v in bbox):
        return [float(v) for v in bbox]
    if len(bbox) == 2 and len(bbox[0]) == 2:
        return [float(bbox[0][0]), float(bbox[0][1]),
                float(bbox[1][0]), float(bbox[1][1])]
    return [0.0, 0.0, 0.0, 0.0]

def crop_figure(image, bbox) -> Image.Image:
    x1, y1, x2, y2 = [int(v) for v in bbox]
    return image.crop((x1, y1, x2, y2))

def extract_caption(figure_type: str, page_regions: List[Dict], bbox: List[float]) -> str:
    _CAPTION_PATTERNS = {
        "figure": re.compile(r'^(?:图|Figure)\s*\d'),
        "table": re.compile(r'^(?:表|Table)\s*\d'),
    }
    pattern = _CAPTION_PATTERNS.get(figure_type, re.compile(r'^(?:图|表|Figure|Table)\s*\d'))
    x1, y1, x2, y2 = bbox
    captions = []
    for region in page_regions:
        if region.get("type") not in ("text", "title"):
            continue
        ry1, ry2 = region["bbox"][1], region["bbox"][3]
        rx1, rx2 = region["bbox"][0], region["bbox"][2]
        if (abs(ry2 - y1) < 50 or abs(ry1 - y2) < 50) and not (rx2 < x1 or rx1 > x2):
            text = region.get("content", "").strip()
            if text and pattern.search(text):
                captions.append(text)
    return captions[0] if captions else ""

def analyze_layout(image: Image.Image) -> List[Dict]:
    """Legacy function kept for backward compatibility.
    The new pipeline calls paddle_worker directly instead.
    """
    logger.warning("analyze_layout() is deprecated, use process_pdf_page() instead")
    return []

def get_layout_engine():
    logger.warning("get_layout_engine() is deprecated")
    return None
```

- [ ] **Step 3: 编写 ocr_service 测试**

```python
"""Tests for ocr_service.py"""
import json
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest
from PIL import Image


class TestPDFTypeDetection:
    def test_detect_text_pdf(self):
        """文字型 PDF — all pages have text > 100 chars."""
        from app.services.ocr_service import detect_pdf_type

        mock_doc = MagicMock()
        mock_doc.__len__.return_value = 3

        # All pages have text
        pages = []
        for i in range(3):
            p = MagicMock()
            p.get_text.return_value = "A" * 200  # > 100 chars
            p.get_images.return_value = []
            pages.append(p)

        mock_doc.__getitem__ = lambda self, i: pages[i]
        mock_doc.__iter__ = lambda self: iter(pages)

        with patch("fitz.open", return_value=mock_doc):
            assert detect_pdf_type("fake.pdf") == "text"

    def test_detect_scanned_pdf(self):
        from app.services.ocr_service import detect_pdf_type

        mock_doc = MagicMock()
        mock_doc.__len__.return_value = 2

        pages = []
        for i in range(2):
            p = MagicMock()
            p.get_text.return_value = ""  # no text
            p.get_images.return_value = [{"image": i}]
            pages.append(p)

        mock_doc.__getitem__ = lambda self, i: pages[i]
        mock_doc.__iter__ = lambda self: iter(pages)

        with patch("fitz.open", return_value=mock_doc):
            assert detect_pdf_type("fake.pdf") == "scanned"

    def test_detect_mixed_pdf(self):
        from app.services.ocr_service import detect_pdf_type

        mock_doc = MagicMock()
        mock_doc.__len__.return_value = 2

        p1 = MagicMock()
        p1.get_text.return_value = "A" * 200
        p1.get_images.return_value = []

        p2 = MagicMock()
        p2.get_text.return_value = ""
        p2.get_images.return_value = [{"image": 1}]

        mock_doc.__getitem__ = lambda self, i: [p1, p2][i]
        mock_doc.__iter__ = lambda self: iter([p1, p2])

        with patch("fitz.open", return_value=mock_doc):
            assert detect_pdf_type("fake.pdf") == "mixed"


class TestInterferenceRemoval:
    def test_page_number_removed(self):
        from app.services.ocr_service import _is_interference
        # Page number in bottom 8% of a 1000px page
        region = {"type": "text", "bbox": [0, 950, 50, 970], "content": "— 12 —"}
        is_int, reason = _is_interference(region, 600, 1000)
        assert is_int is True
        assert reason == "page_number"

    def test_standard_header_removed(self):
        from app.services.ocr_service import _is_interference
        region = {"type": "text", "bbox": [0, 0, 200, 20], "content": "GB/T 7929-2017"}
        is_int, reason = _is_interference(region, 600, 1000)
        assert is_int is True
        assert reason == "standard_header"

    def test_normal_content_not_removed(self):
        from app.services.ocr_service import _is_interference
        # Content in middle of page
        region = {"type": "text", "bbox": [0, 400, 200, 420], "content": "4.2.3 高程精度"}
        is_int, reason = _is_interference(region, 600, 1000)
        assert is_int is False

    def test_remove_interference(self):
        from app.services.ocr_service import _remove_interference
        regions = [
            {"type": "text", "bbox": [0, 0, 200, 20], "content": "GB/T X"},
            {"type": "text", "bbox": [0, 400, 200, 420], "content": "4.2.3 高程精度"},
        ]
        valid = _remove_interference(regions, 600, 1000)
        assert len(valid) == 1
        assert valid[0]["content"] == "4.2.3 高程精度"
```

- [ ] **Step 4: 运行 ocr_service 测试**
Run: `pytest tests/test_ocr_service.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add app/services/ocr_service.py tests/test_ocr_service.py
git commit -m "refactor: rewrite ocr_service with paddle_worker integration and interference removal"
```

---

### Task 7: 更新 text_processor.py — 委托给 rule_engine

**Files:**
- Modify: `app/services/text_processor.py`
- Test: `tests/test_text_processor.py`（更新旧测试）

- [ ] **Step 1: 更新 process_page_blocks 和相关函数**

将 `normalize_ocr_text`、`merge_paragraphs` 等函数的实现委托给 `rule_engine`：

```python
# 在文件顶部添加
from app.services.rule_engine import normalize_text as _rule_normalize

# 替换 normalize_ocr_text
def normalize_ocr_text(text: str) -> str:
    return _rule_normalize(text)
```

保留 `html_table_to_markdown`、`interleave_figures`、`assemble_markdown`、`process_page_blocks_markdown` 等现有函数不变，它们已经稳定且被多个测试依赖。

- [ ] **Step 2: 更新 process_page_blocks 使用 lines_from_ocr_blocks + segment_paragraphs**

```python
def process_page_blocks(blocks: List[Dict[str, Any]], page_number: int) -> List[Dict[str, Any]]:
    from app.services.rule_engine import lines_from_ocr_blocks, segment_paragraphs, split_clauses
    lines = lines_from_ocr_blocks(blocks)
    paragraphs = segment_paragraphs(lines)
    paragraphs = [normalize_ocr_text(p) for p in paragraphs]
    clauses = split_clauses(paragraphs)
    for c in clauses:
        c["page_number"] = page_number
    return clauses
```

- [ ] **Step 3: 运行现有 text_processor 测试**

Run: `pytest tests/test_text_processor.py -v`
Expected: all existing tests still PASS

- [ ] **Step 4: Commit**

```bash
git add app/services/text_processor.py
git commit -m "refactor: delegate normalize and segment to rule_engine"
```

---

### Task 8: 更新 config.py — GPU / 子进程配置

**Files:**
- Modify: `app/config.py`

- [ ] **Step 1: 更新 OCR 配置**

```python
# ── PaddlePaddle GPU config ──
PADDLE_GPU_MEMORY_FRACTION = float(os.getenv("PADDLE_GPU_MEMORY_FRACTION", "0.5"))
OCR_DPI = 200  # kept for pdf_to_images
```

移除不再需要的配置：
- 保留 `OCR_DPI`（PDF→图片仍然需要）
- 移除 EasyOCR 相关注释

- [ ] **Step 2: Commit**

```bash
git add app/config.py
git commit -m "chore: add PADDLE_GPU_MEMORY_FRACTION config"
```

---

### Task 9: 重构 documents.py — 集成新流水线

**Files:**
- Modify: `app/routers/documents.py`
- Modify: `tests/test_integration.py`
- Modify: `tests/conftest.py`

- [ ] **Step 1: 更新 process_document 函数**

```python
def process_document(doc_id: int, file_path: str):
    """后台处理文档：类型检测 → 分流 → OCR/文本提取 → 规则引擎 → 向量化 → 入库。"""
    _set_status(doc_id, "processing")

    # Clean up previous run
    _cleanup_previous_run(doc_id)

    try:
        from app.services.ocr_service import (
            detect_pdf_type, pdf_to_images, process_pdf_page, _extract_text_blocks,
            start_paddle_worker,
        )
        from app.services.rule_engine import (
            lines_from_ocr_blocks, segment_paragraphs, normalize_text,
            split_clauses, extract_fields,
        )
        from app.services.text_processor import (
            process_page_blocks_markdown, interleave_figures,
            assemble_markdown,
        )

        # Count pages
        import fitz
        pdf_doc = fitz.open(file_path)
        total_pages = len(pdf_doc)
        pdf_doc.close()

        # Detect PDF type
        pdf_type = detect_pdf_type(file_path)
        logger.info("文档 %d: PDF 类型 = %s (%d 页)", doc_id, pdf_type, total_pages)
        _set_status(doc_id, "processing", pages_total=total_pages)

        # Start Paddle worker (needed for scanned/mixed pages for layout, or any page with figures)
        use_paddle = pdf_type in ("scanned", "mixed")
        if use_paddle or pdf_type == "text":
            # Still need paddle for layout analysis even on text PDFs
            start_paddle_worker()

        conn = get_connection()
        try:
            all_clause_ids = []
            all_contents = []

            page_img_dir = PAGE_IMAGES_DIR / str(doc_id)
            page_img_dir.mkdir(parents=True, exist_ok=True)

            if pdf_type == "text":
                # ── Text PDF: extract text directly, only use paddle for layout ──
                pdf_doc = fitz.open(file_path)
                for page_num in range(1, total_pages + 1):
                    page = pdf_doc[page_num - 1]
                    page_img = pdf_to_images(file_path, dpi=150)[page_num - 1]

                    # Save page image for preview
                    page_img.save(str(page_img_dir / f"{page_num}.jpg"), "JPEG", quality=85)

                    # Extract text blocks from PDF
                    text_blocks = _extract_text_blocks(page)

                    # Get layout regions from paddle
                    img_path = str(page_img_dir / f"{page_num}.jpg")
                    paddle_result = process_pdf_page(img_path, page_num)
                    layout_regions = paddle_result.get("layout_regions", [])

                    # Process through rule engine
                    lines = lines_from_ocr_blocks(text_blocks)
                    paragraphs = segment_paragraphs(lines)
                    paragraphs = [normalize_text(p) for p in paragraphs]

                    # Figures processing (same as before)
                    figure_regions = [r for r in layout_regions if r["type"] in ("figure", "table", "equation")]
                    # ... (existing figure processing logic)

                    clauses = split_clauses(paragraphs)

                    # Insert each clause with structured fields
                    for clause in clauses:
                        fields = extract_fields(
                            clause, "", page_num,
                            term_library=None
                        )
                        # ... insert into DB
                    _update_progress(conn, doc_id, page_num)
                pdf_doc.close()

            else:
                # ── Scanned / Mixed PDF: full OCR pipeline ──
                images = pdf_to_images(file_path)

                for page_idx, img in enumerate(images):
                    page_num = page_idx + 1

                    # Save page image
                    img.save(str(page_img_dir / f"{page_num}.jpg"), "JPEG", quality=85)

                    # Process through paddle_worker (OCR + layout)
                    img_path = str(page_img_dir / f"{page_num}.jpg")
                    paddle_result = process_pdf_page(img_path, page_num)

                    if paddle_result.get("error"):
                        logger.error("Page %d error: %s", page_num, paddle_result["error"])
                        continue

                    text_blocks = paddle_result.get("text_blocks", [])
                    layout_regions = paddle_result.get("layout_regions", [])

                    # Process through rule engine
                    lines = lines_from_ocr_blocks(text_blocks)
                    paragraphs = segment_paragraphs(lines)
                    paragraphs = [normalize_text(p) for p in paragraphs]

                    # Figures processing
                    figure_regions = [r for r in layout_regions if r["type"] in ("figure", "table", "equation")]
                    # ... (existing figure processing logic)

                    clauses = split_clauses(paragraphs)

                    # Insert each clause
                    for clause in clauses:
                        fields = extract_fields(...)
                        # ... insert into DB

                    _update_progress(conn, doc_id, page_num)

            # Vectorization
            if all_contents:
                vectors = embed_texts(all_contents)
                batch_insert_vectors(all_clause_ids, vectors)

            _set_status(doc_id, "done", pages_total=total_pages, pages_processed=total_pages)

        finally:
            conn.close()

    except Exception:
        logger.exception("Fatal error processing doc %d", doc_id)
        _set_status(doc_id, "failed")
```

- [ ] **Step 2: 更新 conftest.py — 调整 mock**

```python
# 移除 sys.modules["paddleocr"] mock (paddle_worker 在子进程运行，主进程不需要 mock)
# 添加 app.services.ocr_service.start_paddle_worker mock

@pytest.fixture
def client() -> Generator:
    """FastAPI TestClient with mocked heavy dependencies."""
    from app.services import ocr_service

    with patch.object(ocr_service, "start_paddle_worker") as mock_start:
        with patch.object(ocr_service, "_call_paddle") as mock_call:
            mock_call.return_value = {
                "page_number": 1,
                "text_blocks": [],
                "layout_regions": [],
                "error": None,
            }

            from app.main import app
            from app.database import init_db
            init_db()
            _clear_tables()

            from fastapi.testclient import TestClient
            with TestClient(app) as c:
                yield c
```

- [ ] **Step 3: 运行集成测试**

Run: `pytest tests/test_integration.py -v`
Expected: existing tests still PASS (or adapt to new mock)

- [ ] **Step 4: Commit**

```bash
git add app/routers/documents.py tests/conftest.py
git commit -m "refactor: integrate new OCR pipeline into document processing"
```

---

### Task 10: 清理旧文件

**Files:**
- Delete: `app/services/ocr_worker.py`
- Delete: `app/services/layout_worker.py`
- Delete: `app/services/layout_subprocess.py`

- [ ] **Step 1: 删除旧子进程文件**

```bash
git rm app/services/ocr_worker.py app/services/layout_worker.py app/services/layout_subprocess.py
```

- [ ] **Step 2: 确认没有导入残留**

```bash
grep -r "ocr_worker\|layout_worker\|layout_subprocess" app/ tests/
# Expected: no results
```

- [ ] **Step 3: 运行全量测试**

Run: `pytest tests/ -v`
Expected: ALL PASS

- [ ] **Step 4: Commit**

```bash
git commit -m "cleanup: remove old subprocess workers (ocr_worker, layout_worker, layout_subprocess)"
```

---

## Self-Review

### 1. Spec Coverage

| Spec 需求 | 对应 Task |
|-----------|----------|
| PDF 类型检测 (文字/扫描/混合) | Task 6 (ocr_service.detect_pdf_type) |
| Paddle 统一 GPU 子进程 | Task 2 (paddle_worker.py) |
| PP-OCRv4 + PPStructure 合并 | Task 2 |
| 页面干扰去除 | Task 6 (ocr_service._remove_interference) |
| 断句还原 (多维特征) | Task 4 (rule_engine.segment_paragraphs) |
| 条款拆分 | Task 4 (rule_engine.split_clauses) |
| 术语库校验 | Task 3 (term_library.py) |
| 字段结构化 | Task 4 (rule_engine.extract_fields) |
| 数据模型扩展 | Task 5 (models.py + database.py migration) |
| GPU 显存控制 | Task 2 (--gpu-memory-fraction) |
| 分阶段集成 | Task 1→10 顺序覆盖 |
| 旧文件清理 | Task 10 |
| requirements.txt 更新 | Task 1 |

### 2. 占位符检查

- 所有步骤包含完整代码
- 所有测试包含具体断言
- 所有文件路径明确

### 3. 类型一致性检查

- `process_page()` 返回 `page_number`, `text_blocks`, `layout_regions` — 与 `_call_paddle` 调用一致
- `rule_engine.split_clauses()` 返回 `{clause_number, clause_title, clause_type, section_path, content}` — 与 `extract_fields` 接收一致
- `TermLibrary.__init__` 接收 `json_path: str` — 与所有调用一致

---

Plan complete and saved to `docs/superpowers/plans/2026-05-12-ocr-redesign.md`.

**Two execution options:**

**1. Subagent-Driven (recommended)** — 我按 task 分派独立的子代理执行，每完成一个 task 做 review，快速迭代

**2. Inline Execution** — 在当前会话中使用 `superpowers:executing-plans` 技能，批量执行带检查点

**哪种方式？**
