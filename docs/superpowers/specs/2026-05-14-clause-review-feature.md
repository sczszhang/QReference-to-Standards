# 条款审核功能

## 背景

OCR 识别 + 规则引擎产出的条款存在错误（编号误判、正文断句不准、关键词缺失）。
管理员需要一个逐条审核界面，对照原图修正错误，并将修正结果积累为样本库
（术语库扩充 + 错误模式反馈）。

## 整体流程

```
上传 PDF → OCR → 规则引擎 → 条款入库 (is_corrected=0)
                                    │
                                    ▼
                        管理员打开「条款审核」页
                                    │
                                    ▼
                            选择文档，逐条审核
                          左侧：原页面图片（可缩放）
                          右侧：条款编辑表单
                          保存 → is_corrected=1
                                    │
                              ┌─────┴─────┐
                              ▼             ▼
                         术语提取      错误模式记录
                      (→term_library)  (→规则引擎反馈)
```

## API 端点

所有端点 require_admin。

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/documents/{doc_id}/clauses?page=&status=&limit=&offset=` | 分页列出条款 |
| GET | `/api/documents/clauses/{clause_id}` | 单条条款详情 |
| PUT | `/api/documents/clauses/{clause_id}` | 更新条款 + 标记已审 |
| GET | `/api/documents/{doc_id}/clauses/stats` | 审核统计（总数/已审/未审） |

### PUT 请求体 (ClauseUpdateRequest)

```json
{
  "clause_number": "5.3.2",
  "clause_title": "平面控制",
  "content": "修正后的正文...",
  "clause_type": "normal",
  "page_number": 10,
  "keywords": "控制测量,平面",
  "chapter_title": "5 测量要求",
  "is_corrected": true
}
```

所有字段可选，只更新传入的字段。

### 审核后处理

保存时：
- 比对 content 修改前后的差异，提取疑似新术语（修改新增的专有名词）
- 去重追加到 `term_library.json`

## 前端界面

在 admin.html 增加「条款审核」标签页。

### 布局：左右分栏

- 顶部工具栏：文档选择下拉、页码筛选、审核状态筛选
- 左侧：原页面图片（可点击放大、滚轮缩放）
- 右侧：条款编辑表单（所有可编辑字段）
- 底部：条款列表快速跳转条

### 交互

- 切换条款时左侧图片自动更新为当前页
- Ctrl+S 或点击保存按钮提交，自动跳到下一条
- ← → 键盘翻条款
- 保存成功后显示进度更新

### 字段编辑范围

| 字段 | 编辑方式 |
|---|---|
| clause_number | text input |
| clause_title | text input |
| content | textarea (6 rows) |
| clause_type | select (normal/meta/appendix) |
| page_number | number input |
| keywords | text input (逗号分隔) |
| chapter_title | text input |
| is_corrected | 保存时自动设为 true |

## 数据模型变更

无新增表。`clauses` 表已有 `is_corrected` 字段 (tinyint(1), default 0)。

## 文件变更

| 文件 | 变更 |
|---|---|
| `app/routers/documents.py` | 新增 4 个 admin 端点 |
| `app/schemas/schemas.py` | 新增 ClauseUpdateRequest |
| `app/static/admin.html` | 新增「条款审核」标签页 |
| `app/static/js/app.js` | 新增审核模块 JS |
| `app/static/css/style.css` | 新增审核布局 CSS |
| `data/term_library/term_library.json` | 审核时可能追加术语 |

## 验证

1. 启动服务，登录 admin
2. 上传一个 PDF 或使用现有 doc 9
3. 进入「条款审核」标签页
4. 选择文档，逐条审核
5. 修改某条内容，保存
6. 验证 `is_corrected=1`，统计数更新
7. 验证术语库有新术语（如有修改）
