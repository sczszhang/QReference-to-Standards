# Marker PDF-to-Markdown 集成方案

## 背景

当前 OCR 管线基于 PaddlePaddle：LayoutDetection(GPU) + PaddleOCR(CPU) + TableRecognition(GPU) + FormulaRecognition(GPU)，通过子进程逐页通信。主要问题：OCR 跑在 CPU 端导致速度慢（100 页 ~5-8 分钟），子进程 IPC 有额外开销，且需每 200 页重启释放显存。

目标：用 Marker (datalab-to/marker) 完全替代 PaddlePaddle 管线，提升速度和识别质量。

## 环境

- GPU: RTX 2060 6GB
- OS: Windows 10
- Python: 3.10+
- 输入：中文测绘规范 PDF（文字型/扫描件/混合型）

## 方案

### 架构变化

**当前：**
```
PDF → 渲染JPEG(200dpi) → Paddle子进程(逐页) → assemble_page_markdown() → content_md
```

**目标：**
```
PDF → Marker converter(全文档) → post-process → content_md
```

### 处理模式

全文档模式：Marker 一次加载模型，处理整个 PDF，输出完整 Markdown。

Marker 输出若包含分页标记（form-feed / page break）则按页拆分为 `<!-- page=N -->` 格式；若无分页标记则不拆分，content_md 为连续 markdown。两种情况下前端审核均可用章节面板正常操作。

### 保留的功能

| 功能 | 说明 |
|------|------|
| PDF 页面渲染为 JPEG | 前端逐页对照预览用。位置：`data/page_images/{doc_id}/{page_num}.jpg` |
| figures 表 + 图片裁剪 | 删除。Marker 从 PDF 提取嵌图（而非按布局区域裁切），输出 markdown 含 `![caption](image://xx)` 引用。图片数据随 markdown 返回后按 doc_id 保存到 `data/page_images/{doc_id}/marker_images/`，由前端 `/api/documents/{doc_id}/marker-image/{name}` 静态服务 |
| 实体页码捕获 | 不保留 |
| 干扰项自动去除 | 不保留 — 审核阶段人工处理 |
| DeepSeek 结构化 | 不受影响，content_md 格式不变 |

### 文件变更

| 文件 | 操作 |
|------|------|
| `app/services/marker_service.py` | **新增** — Marker 转换封装 |
| `app/services/paddle_worker.py` | **删除** |
| `app/services/ocr_service.py` | **精简** — 只保留 `pdf_to_images`；其余删除 |
| `app/routers/documents.py` | **修改** — `process_document()` 调用 Marker |
| `requirements.txt` | **修改** — 替换依赖 |
| `run.py` | **修改** — 去掉 Paddle 环境变量 |
| `app/config.py` | **修改** — 去掉 Paddle 相关配置 |

### 依赖

移除：
- `paddlepaddle-gpu==3.2.2`
- `paddleocr>=2.9.0`

新增：
- `marker-pdf[full]`（含 Surya OCR + layout + Texify）

保留：
- `PyMuPDF>=1.24.0`（PDF 页面渲染用）

### GPU 显存控制

Marker+Surya 峰值约 5GB。6GB 卡上运行措施：
- 处理前设置 `TORCH_CUDA_SYNC=0` 减少同步显存占用
- 全文档模式无需逐页卸载，但处理完成后调用 `torch.cuda.empty_cache()`
- 可选：降低 `MARKER_OCR_DPI` 或跳过 Texify 模型

### 质量预期

| 维度 | 当前 | Marker | 备注 |
|------|------|--------|------|
| OCR 中文准确率 | PP-OCRv5 mobile | Surya | 后者更好，尤其对汉字 |
| 段落拼接 | 有 bug（单行成段）| 原生 MD | 提升明显 |
| 表格 | HTML → pipe table（有损）| 原生 MD | Marker 重建更好 |
| 公式 | `$$ LaTeX $$` | `$$ LaTeX $$` | 一致 |
| 版面分析 | LayoutDetection | Surya Layout | 接近 |
| 干扰去除 | 自动（不完善）| 人工审核 | 质量由用户把控 |

### 速度预期

当前：~3-5s/页（CPU OCR），100 页 ~5-8 分钟。
Marker 全文档模式（2060 6GB）：预估 ~1.5-3s/页，100 页 ~2.5-5 分钟。

## 不包含的范围

- 不修改 DeepSeek 结构化逻辑
- 不修改前端审核界面（章节卡片、合并拆分、保存进度的功能已就位）
- 不修改搜索/向量索引逻辑
- 不修改用户/权限系统

## 实施顺序

1. 安装 marker-pdf[full] 并验证基础转换功能
2. 创建 `marker_service.py` — 模型加载 + 转换封装
3. 修改 `process_document()` — 替换 Paddle 调用
4. 清理废弃文件（paddle_worker.py、精简 ocr_service.py）
5. 清理依赖和环境变量
6. 在 doc 18（现有测试文档）上做端到端测试
