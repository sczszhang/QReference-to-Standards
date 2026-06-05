# 企业信息管理深化设计

## 概述

企业信息管理页需要从单条目管理升级为**多公司 + 多分类 + 结构化字段 + 扫描件上传**体系，使标书编写时能精准引用各公司的人员、资质、获奖和业绩信息。

## 数据库结构

### `companies` 表（新增）

| 字段 | 类型 | 说明 |
|------|------|------|
| id | INTEGER PK AUTOINCREMENT | |
| name | VARCHAR(255) NOT NULL | 公司名称 |
| created_at | DATETIME DEFAULT NOW | |
| updated_at | DATETIME DEFAULT NOW | |

### `company_info` 表（现有改造）

| 字段 | 类型 | 说明 |
|------|------|------|
| id | INTEGER PK AUTOINCREMENT | |
| company_id | INTEGER FK → companies.id | 新增，归属公司 |
| category | VARCHAR(50) NOT NULL | 分类标识 |
| title | VARCHAR(255) NOT NULL | 名称 / 标题 |
| content | TEXT | JSON 结构化字段 |
| file_paths | TEXT DEFAULT "{}" | JSON 对象，key=字段名, value=文件路径 |
| sort_order | INTEGER DEFAULT 0 | |
| created_at | DATETIME | |
| updated_at | DATETIME | |

category 取值范围：
- `basic_info` — 单位概况
- `personnel` — 人员信息
- `qualification` — 资质证书
- `award` — 获奖情况
- `performance` — 过往业绩
- `other` — 其他

## 各分类 content 与 file_paths 结构

### basic_info：单位概况

```json
// content: 纯文本（不做限制）
// file_paths: {} 无附件
```

### personnel：人员信息

```json
// content: 无额外字段（姓名用 title）
// file_paths: {
//   "id_card_front": "data/company_docs/1/3/id_card_front.pdf",
//   "id_card_back": "data/company_docs/1/3/id_card_back.pdf",
//   "title_cert": "data/company_docs/1/3/title_cert.jpg",
//   "practice_cert": "data/company_docs/1/3/practice_cert.pdf",
//   "degree_cert": "data/company_docs/1/3/degree_cert.pdf"
// }
```

固定证件字段：身份证正反面、职称证书、执业资格证书、学历学位证书。

### qualification：资质证书

```json
// content: {
//   "grade": "甲级",
//   "description": "工程测量甲级资质"
// }
// file_paths: { "cert_file": "data/company_docs/1/5/cert.pdf" }
```

### award：获奖情况

```json
// content: {
//   "project": "XX市测绘项目",
//   "award_name": "优秀工程奖",
//   "issuer": "中国测绘学会"
// }
// file_paths: { "cert_file": "data/company_docs/1/7/cert.pdf" }
```

### performance：过往业绩

```json
// content: {
//   "contract_name": "XX项目测绘服务合同",
//   "contract_type": "承揽",       // 承揽 | 委托
//   "amount": "500000",
//   "sign_date": "2025-03-15",
//   "client_name": "XX市自然资源局"  // 承揽合同→甲方名称
//   // 委托合同时使用 delegate_name 替代 client_name
// }
// file_paths: { "contract_file": "data/company_docs/1/9/contract.pdf" }
```

合同类型的联动逻辑：
- 承揽：显示"甲方名称"→存 `client_name`
- 委托：显示"乙方名称"→存 `delegate_name`

## 文件存储规则

```
data/company_docs/{company_id}/{entry_id}/{field_key}{ext}
```

- 每类附件在 `file_paths` 中用固定 key 标识
- 上传新文件会覆盖该 key 对应的旧文件（物理删除旧文件后写新文件）
- 前端预览：图片直接 `<img>`，PDF 显示文件名并提供下载

## 管理页面 UI 交互

### 布局

```
┌───────────────────────────────────────────┐
│ 当前公司: [XX测绘有限公司 ▼]   [+新增公司]   │
├───────────────────────────────────────────┤
│ [概况] [人员] [资质] [获奖] [业绩] [其他]   │
├───────┬───────────────────────────────────┤
│       │ 表单区域（按分类渲染不同字段）        │
│ 条目  │ 标题: [________________]           │
│ 列表  │ 字段1: [________________]          │
│       │ 字段2: [________________]          │
│ ←点选 │ 扫描件: [选择文件]  ██ 已上传       │
│ 编辑  │         [保存]   [取消]            │
│       ├───────────────────────────────────┤
│       │ 已保存条目列表                      │
│       │ ┌──────────────────────────────┐  │
│       │ │ 张三                          │  │
│       │ │ ▸ 身份证正面 ✓ 反面 ✓ 职称 ✓  │  │
│       │ │ [编辑] [删除]                 │  │
│       │ ├──────────────────────────────┤  │
│       │ │ 李四 ...                      │  │
│       └ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ┘  │
└───────────────────────────────────────────┘
```

### 核心交互

1. **公司选择器**：顶部下拉切换 → 下方所有内容联动刷新
2. **分类 Tab**：切换后表单和条目列表同步更新
3. **动态表单**：根据分类渲染不同字段 + 文件上传控件
4. **文件上传**：每个附件 key 独立上传按钮，上传后显示缩略图/文件名
5. **条目列表**：显示名称 + 附件状态摘要（✓ 已上传 / ○ 未上传）

## 标书引用机制

### AI 自动注入

写标书时，系统自动将当前选中公司的完整企业信息注入到 LLM 上下文中，格式为按分类分组的 Markdown 文本块，包含文字信息和扫描件路径提示。

### 手动引用（后续扩展）

在写作页面提供 "企业信息面板"，用户可浏览和搜索各公司的：
- 人员列表（按姓名搜索）
- 资质列表
- 获奖列表
- 业绩列表（按合同名/金额搜索）

选中后插入引用标记 `{{company:personnel:张三}}`，最终导出时替换为实际内容。

## 实施步骤

### Step 1: 新增 companies 表 + company_info 加 company_id
- 数据库迁移脚本
- SQLAlchemy 表定义更新
- 后端 CRUD: `GET/POST/PUT/DELETE /api/bid/companies`
- 后端迁移: 现有 company_info 数据归入默认公司

### Step 2: 改造 company_info API
- content/file_paths 放宽为支持新的结构化 JSON
- 文件上传端点改为按 field_key 上传/覆盖
- `get_company_info()` 加入 company_id 筛选

### Step 3: 管理页 UI 改造
- 顶部公司选择器 + 新增公司功能
- 各分类独立表单（按 category 渲染不同字段）
- 结构化文件上传控件（每个 key 独立上传 + 预览）
- 条目列表展示附件状态

### Step 4: 标书集成
- `get_company_info()` 在公司选择后注入 LLM 上下文
- 标书 prompt 模板更新，使用结构化数据

### Step 5: 数据迁移
- 现有 `file_paths`（JSON 数组）迁移为 JSON 对象格式
- 物理文件迁移至 `data/company_docs/{company_id}/{entry_id}/` 目录
