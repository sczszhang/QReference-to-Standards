# OCR 识别流水线重新设计方案

## 背景

当前测绘规范知识库的 OCR 流水线存在以下问题：

- **双框架冲突**：EasyOCR（PyTorch）+ PPStructure（PaddlePaddle）共存的 DLL 冲突，被迫拆成多个隔离子进程
- **CPU 模式**：两者均运行在 CPU 模式，处理大文档速度慢
- **识别精度不足**：EasyOCR 对中文技术文档（含大量数字、字母、符号混排）识别率有限
- **无干扰去除**：页眉、页脚、页码等直接进入文本，污染搜索结果
- **字段缺失**：入仓数据仅含条款编号和正文，缺少强制性类别、关键词等结构化字段，搜索无法精准加权
- **未区分文档类型**：文字型 PDF 和扫描件 PDF 走相同 OCR 流程，造成不必要的计算损耗

## 目标

1. **PDF 类型分流**：文字型 PDF 直接提取文本，扫描件 PDF 走 OCR，混合型逐页分流
2. **GPU 加速**：PaddlePaddle 全线 GPU 模式，PP-OCRv4 + PPStructure 合并到同一子进程
3. **页面干扰去除**：页眉、页脚、水印、公章等区域通过 AI 布局分析 + 规则判定过滤
4. **高精度断句还原**：多维特征（句号+换行、垂直间距、字体变化、缩进）判定段落边界
5. **条款结构化**：规范编号、章节标题、条目编号、正文、强制性类别、关键词标签
6. **专业术语库**：测绘地理信息行业术语强制整体识别与存储
7. **分阶段切换**：不中断现有服务，逐步替换

## 整体架构

```
上传PDF
  │
  ▼
┌──────────────────┐
│ PDF 类型检测器    │ ← PyMuPDF 检测是否包含文本层
└──────┬───────────┘
       │
  ┌────┴────┐
  ▼         ▼
文字型   扫描件
PDF      PDF
  │         │
  ▼         ▼
文本提取  页面预处理
(PyMuPDF) (干扰去除)
  │         │
  │         ▼
  │      OCR 识别
  │      (PP-OCRv4 GPU)
  │         │
  └────┬────┘
       │
       ▼
  ┌──────────┐
  │ 布局分析   │ ← PPStructureV3 (GPU)
  │ 图表/表格  │
  └─────┬─────┘
        │
        ▼
  ┌──────────────┐
  │ 统一后处理    │
  │ 规则引擎      │
  │ (无框架依赖)  │
  └──────┬───────┘
         │
         ▼
   入库 + 向量化
```

## 详细设计

### 1. PDF 类型检测器

用 PyMuPDF 检测每一页：
- `page.get_text().strip()` 获取文本内容
- `page.get_images()` 检测是否有图片

判定逻辑：

| 条件 | 判定 |
|------|------|
| 所有页 text > 100 字符 | 文字型 PDF |
| 所有页 text < 10 字符，但有图片 | 扫描件 PDF |
| 混合型 | 逐页分流 |

文字型页面用 PyMuPDF `page.get_text("dict")` 提取文本（含字体大小、bbox 等排版信息），同时运行 PPStructure 布局分析检测图表。扫描件页面转图后走完整 OCR 流水线。

### 2. Paddle 隔离子进程 (`paddle_worker.py`)

**架构：** 将所有 PaddlePaddle 代码合并到一个独立子进程中，通过 stdin/stdout JSON 行协议与主进程通信。彻底消除与主进程或其他框架的 DLL 冲突。

**输入协议：**
```json
{"page_path": "data/page_images/5/1.jpg"}
```

**输出协议：**
```json
{
  "page_number": 1,
  "text_blocks": [
    {"text": "高程控制网", "bbox": [100, 200, 300, 220], "confidence": 0.98}
  ],
  "layout_regions": [
    {"type": "text", "bbox": [100, 200, 700, 220], "content": "高程控制网"},
    {"type": "figure", "bbox": [100, 250, 700, 500], "content": ""},
    {"type": "table", "bbox": [100, 550, 700, 700], "content": "<table>..."}
  ],
  "error": null
}
```

**加载模型序列：**
1. PP-OCRv4 检测模型（~10MB）
2. PP-OCRv4 识别模型（~15MB）
3. PP-OCRv4 分类模型（~2MB）
4. PPStructureV3 布局模型（~30MB）

总计 ~60MB 模型 + 中间显存，预计占用 **1-1.5GB**（RTX 2060 6GB 可用）。通过 `FLAGS_fraction_of_gpu_memory_to_use` 控制显存上限。

**文字型页面的处理：**
- 不运行 PP-OCRv4，只运行 PPStructureV3
- 文本直接用 PyMuPDF 提取，与布局区域融合
- 两者通过 bbox y 坐标排序对齐

### 3. 页面预处理（干扰项去除）

PPStructureV3 布局分析后，对每个区域进行干扰判定：

| 干扰类型 | 判定依据 |
|---------|---------|
| 页眉/页脚 | bbox 在页面顶部/底部 8% 区域；内容匹配"第X页""GB/T XXXX" |
| 页码 | bbox 底部固定区域；内容纯数字或"— X —" |
| 水印 | 内容重复模式；PPStructure 检测结果 |

去除方式：标记该区域为 `ignored`，不在后续处理中包含。标记信息可追溯查看。

### 4. 规则引擎 (`rule_engine.py`)

纯 Python 实现，无任何框架依赖。五个处理阶段：

#### 阶段 1: 全局归一化
- Unicode NFKC 规范化
- 全半角统一（字母、数字 → 半角，中文标点保留全角）
- 空白符归一化（多个空格→一个，全角空格→半角）
- OCR 常见错误修正（如"1：500"→"1:500"）
- 固定前缀去除："本规范"、"注："等

#### 阶段 2: 换行断句 & 自然段还原

逐行扫描，综合多维特征判断段落边界：

| 特征 | 数据来源 |
|------|---------|
| A: 句号/问号/感叹号结尾 | 文本内容 |
| B: 两行间垂直间距 | bbox y 坐标差值 |
| C: 字体大小变化 | PyMuPDF/OCR 字体属性 |
| D: 行首缩进/对齐 | bbox x 坐标 |
| E: 行末右对齐 | 行末字符位置 |

判定规则：
- 句号+换行 + 间距大 → 段落结束
- 句号+换行 + 间距正常 → 同段落续行
- 非句号结尾 + 同行续接 → 合并行
- 字体变大/加粗 → 标题开始
- 空行 → 段落分隔

#### 阶段 3: 条款拆分

支持以下编号格式：

| 格式 | 示例 | 类型 |
|------|------|------|
| `X(.X)+` | `4.2.3`, `4.2.3.1` | 层级条款 |
| `第X条` | `第4.2.3条`, `第五条` | 中文条款 |
| `第X章` | `第四章` | 章节 |
| `A.X` | `A.1`, `附录A` | 附录 |
| 无编号段落 | 自然段 | 归入前一条款 |

特殊段落处理：
- "前言"、"范围"、"规范性引用文件" → `clause_type: "meta"`
- 附录 → `clause_type: "appendix"`

#### 阶段 4: 专业术语库校验 (`term_library.py`)

```json
{
  "version": "1.0",
  "terms": [
    {
      "term": "大地水准面",
      "category": "基础术语",
      "source": "GB/T 14911-2008",
      "wrong_forms": []
    },
    {
      "term": "伸缩尺",
      "wrong_forms": ["仲缩尺", "申缩尺"],
      "category": "测量工具"
    }
  ]
}
```

处理流程：
- OCR 后修正：`wrong_forms` 模糊匹配替换
- 分词保护：传递给向量化模型时整体处理
- 术语命中自动加入 `auto_keywords`
- 自动扩充：新规范中检测到未收录术语时输出警告

#### 阶段 5: 字段结构化

最终输出数据结构：

| 字段 | 来源 | 说明 |
|------|------|------|
| `standard_code` | 文档元数据 | "GB/T 7929-2017" |
| `chapter_title` | 条款拆分阶段 | "4 精度要求" |
| `clause_number` | 条款拆分阶段 | "4.2.3" |
| `clause_title` | 条款拆分阶段 | "高程精度" |
| `content` | 条款拆分阶段 | 条目正文（Markdown） |
| `mandatory_type` | 编号派生 | GB→mandatory, GB/T→recommended |
| `keywords` | 规则提取 | ["高程", "精度"] |
| `page_number` | 原始位置 | 12 |
| `section_path` | 编号派生 | "4/4.2" |
| `clause_type` | 条款拆分 | normal/appendix/meta |

### 5. 数据模型

```sql
CREATE TABLE clauses (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id          INTEGER NOT NULL REFERENCES documents(id),
    standard_code   VARCHAR(50),
    chapter_title   VARCHAR(200),
    clause_number   VARCHAR(50),
    clause_title    VARCHAR(200),
    content         TEXT,
    clause_type     VARCHAR(20) DEFAULT 'normal',
    mandatory_type  VARCHAR(15),
    section_path    VARCHAR(200),
    keywords        TEXT,
    auto_keywords   TEXT,
    page_number     INTEGER,
    is_corrected    INTEGER DEFAULT 0,
    created_at      DATETIME DEFAULT CURRENT_TIMESTAMP
);
```

### 6. 集成计划

**第一阶段 — 基础设施：**
- 安装 PaddlePaddle GPU 版本（cu12.x，兼容当前 CUDA 13.0 驱动）
- 创建 `paddle_worker.py`（PP-OCRv4 + PPStructure 合并子进程）
- 验证 GPU 子进程通信
- 现有接口兼容性测试

**第二阶段 — 规则引擎：**
- 实现 `rule_engine.py`（归一化 + 断句 + 条款拆分）
- 实现 `term_library.py` + `term_library.json`
- 数据库迁移：`clauses` 表添加新字段
- 编写迁移脚本（现有数据兼容填充）
- 单元测试覆盖每个规则模块

**第三阶段 — 流水线集成：**
- 重构 `documents.py` 中 `process_document()` 函数
- 集成 PDF 类型检测 + 分流
- 集成页面预处理（干扰去除）
- 集成条款拆分 + 字段结构化
- 集成测试（对比新旧流水线输出）

**第四阶段 — 清理：**
- 删除 `ocr_worker.py`、`layout_worker.py`、`layout_subprocess.py`
- 移除 EasyOCR / PyTorch 依赖（纯化环境，仅保留 PaddlePaddle）
- 更新 `requirements.txt`
- 移除 `OCR_DPI` 等不再需要的配置项

### 7. 数据兼容性

迁移脚本处理逻辑：
- `standard_code`：从 `documents.code` 关联获取
- `mandatory_type`：从 `standard_code` 前缀派生（GB→mandatory，GB/T→recommended），无编号的设为 NULL
- `clause_type`：所有现有数据默认 `normal`
- `keywords` / `auto_keywords`：现有数据设为空字符串

### 8. 测试策略

| 测试类型 | 范围 |
|---------|------|
| 单元测试 | `rule_engine.py` 各阶段 |
| 单元测试 | `term_library.py` 加载与匹配 |
| 集成测试 | PDF 类型检测（文字型/扫描件/混合） |
| 集成测试 | 干扰项去除 |
| 集成测试 | GPU 子进程 JSON 通信 |
| 回归测试 | 同一批 PDF 新旧流水线输出对比 |

## 不涉及的范围

- 不改动前端搜索展示逻辑（只影响结果数据的结构和精度）
- 不改动用户认证 / 权限模型
- 不改动向量搜索算法（hybrid search 不变，仅输入数据更精准）
- 不新增前端框架
- 不修改 DeepSeek AI 总结功能

## 受影响的文件

| 文件 | 变更 |
|------|------|
| `app/services/ocr_service.py` | 重写 (移除 EasyOCR，改为 paddle_worker 调用) |
| `app/services/text_processor.py` | 重构 (扩展为规则引擎) |
| `app/services/paddle_worker.py` | **新增** - Paddle 统一隔离子进程 |
| `app/services/rule_engine.py` | **新增** - 规则引擎主入口 |
| `app/services/term_library.py` | **新增** - 术语库加载与匹配 |
| `data/term_library/term_library.json` | **新增** - 术语库数据文件 |
| `app/routers/documents.py` | 修改 (整合新流水线) |
| `app/services/vector_service.py` | 小幅修改 (术语分词保护) |
| `app/config.py` | OCR 配置调整 |
| `app/models.py` | Clause 模型新字段 |
| `app/database.py` | 数据库迁移 |
| `app/services/ocr_worker.py` | **删除** |
| `app/services/layout_worker.py` | **删除** |
| `app/services/layout_subprocess.py` | **删除** |
| `requirements.txt` | 移除 EasyOCR/PyTorch，更新 Paddle 版本 |
