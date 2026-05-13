# OCR 资源优化：PPStructureV3 精简化

## 背景

当前 PPStructureV3 统一产线在 RTX 2060 (6GB) 上加载全部 17 个子模型，显存峰值达 5.2GB，
推理时超出可用显存导致 OOM。需要在不升级硬件的条件下，将显存压到 6GB 以内。

原始 OCR 重设计文档：`docs/superpowers/specs/2026-05-12-ocr-redesign.md`

## 方案

**PPStructureV3 精简化** — 通过指定 mobile OCR 模型 + 禁用不需要的子模块，从 17 个模型削减到 5 个核心模型。

### 产线配置

```python
pipeline = PPStructureV3(
    lang="ch",
    device="gpu",
    # Mobile OCR 替代 Server（省 ~2GB）
    text_detection_model_name="PP-OCRv5_mobile_det",
    text_recognition_model_name="PP-OCRv5_mobile_rec",
    # 推理参数
    text_det_thresh=0.3,
    text_det_box_thresh=0.5,
    text_recognition_batch_size=6,
    use_textline_orientation=True,
    # 核心功能
    use_table_recognition=True,
    use_formula_recognition=True,
    # 不需要的功能
    use_chart_recognition=False,
    use_seal_recognition=False,
)
```

### 保留的 5 个核心模型

| 模型 | 功能 |
|---|---|
| PP-DocLayout_plus-L | 布局区域检测 |
| PP-OCRv5_mobile_det | 文字检测 |
| PP-OCRv5_mobile_rec | 文字识别 |
| SLANeXt_wired | 有线表格结构 |
| PP-FormulaNet_plus-L | 公式识别 |

### GPU 显存管理

- 不设 `FLAGS_fraction_of_gpu_memory_to_use` 限制，PaddlePaddle 自行管理
- 模型加载 ~600MB，推理峰值 ~2.5GB，预计总峰值 3.5-4GB
- CUDA kernel cache 持久化到 `data/cuda_kernel_cache/`（已在 run.py 配置）

### 冷启动

- 首次启动 ~15 分钟（cuDNN JIT 编译 + 穷举搜索）
- 后续启动 < 30 秒（从 CUDA_CACHE_PATH 加载已编译内核）

### 精度影响

- PP-OCRv5_mobile vs PP-OCRv5_server：精度降低约 5-8%
- 布局/表格/公式模型不变，精度不受影响
- 用户可接受此折损

## 文件变更

| 文件 | 变更 |
|---|---|
| `app/services/paddle_worker.py` | `_init_pipeline()` 构造参数改为 mobile 模型 + 禁用 chart/seal；去掉 `_init_paddle()` 的 fraction 限制 |
| 其余文件 | 不变 |

## 验证

1. 启动服务，触发 doc 8 重新处理
2. `nvidia-smi` 确认显存峰值 < 5GB
3. 3 页全部完成，clauses 数 > 0
4. 二次启动确认冷启动时间 < 30 秒
