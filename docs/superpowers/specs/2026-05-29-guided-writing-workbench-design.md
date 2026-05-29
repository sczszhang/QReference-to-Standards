# 写作工作台 — 引导式对话设计文档

## 概述

将写作工作台的入口从"表单填写"改为"对话引导"。用户通过与 AI 对话描述写作需求，AI 动态提问收集信息，生成提纲供用户确认，确认后检索系统内范文和写作要求并联网搜索，最终形成初稿。

## 整体流程

三阶段流程：

```
阶段1: 对话引导 ──→ 阶段2: 提纲确认 ──→ 阶段3: 草稿编辑
(沉浸式聊天)        (对话中嵌入提纲卡片)   (全宽编辑器+AI润色)
```

### 阶段1 — 对话引导

- 用户点击"写作工作台"tab，内容区变为居中聊天界面（最大宽度 720px）
- AI 发送开场白："你好，我是你的公文写作助手。今天想写什么材料？简单描述一下就好。"
- 用户逐轮输入，AI 动态决定下一个问题
- 每轮后端调用 DeepSeek API，返回自然语言回复 + 结构化信息更新

### 阶段2 — 提纲确认

- AI 判断信息足够后，在对话流末尾展示**提纲卡片**（区别于普通消息，有边框背景）
- 卡片内为可编辑列表，支持增删改条目
- 底部有"确认提纲，开始起草"和"重新生成"按钮
- 用户可继续发消息调整需求

### 阶段3 — 草稿编辑

- 确认提纲后显示生成进度条
- 生成完成切换为**全宽草稿编辑器**
- 顶部格式工具栏（加粗、标题层级、列表、缩进）
- 底部操作栏：导出 Word、保存
- **AI 润色**：选中文本后弹出"AI 润色"按钮，以 diff 形式展示修改建议

## 对话机制详细规则

### 信息收集优先级

| 优先级 | 信息项 | 说明 |
|--------|--------|------|
| P0 | 文种 | 通知/报告/请示/函/纪要/通报/批复/意见/工作总结/工作方案/其他 |
| P0 | 主题/标题 | 核心主题，可接受初步描述后续优化 |
| P1 | 写作目的 | 为什么要写？发给谁看？解决什么问题？ |
| P1 | 核心内容要点 | 必须包含的事项、关键信息 |
| P2 | 格式信息 | 仅当文种属于正式公文时收集：发文单位、主送机关、抄送机关、日期、附件说明 |
| P3 | 语气/字数/特殊要求 | 可选 |

**规则**：P0 必须收集；P1 尽量收集；P2 根据文种动态决定；P3 可选。

### 各文种特定追问

- **请示/报告**：追问"需要上级批复/知晓的具体事项"
- **通知**：追问"通知对象是谁，需要他们做什么"
- **函**：追问"发函与收函单位关系，商洽/询问/答复事项"
- **纪要**：追问"会议时间、地点、参会人员、主要议题"（如有）
- **工作总结/方案**：追问"时间范围、涉及部门、主要成果或计划"

### 判断对话完成

`is_ready = true` 的**必要条件**：
1. `doc_type` 已明确（或用户说"你推荐一个"）
2. `topic` 已明确
3. `purpose` 至少有一句描述
4. `key_points` 至少有一个要点

`is_ready = true` 的**充分条件**（满足必要条件 + 以下之一）：
- 用户主动说"就这些了/开始生成吧"
- 连续 2 轮无新增有效信息且满足必要条件
- P0/P1/P2 全部收集完整

### 异常处理

| 场景 | AI 行为 |
|------|---------|
| 答非所问 | 先简短回应，再"回到正题，关于刚才的问题…" |
| 说"跳过/不知道" | 标记为 `null`，不再追问，继续下一个优先级 |
| 中途改文种 | 更新 `doc_type`，重新评估 P2 需求，礼貌确认 |
| 一次回答涵盖多个问题 | 一次性更新多个字段，感谢并继续 |
| 要求直接生成 | 检查必要条件，满足则直接 ready；不满足则礼貌说明还缺什么 |

### 系统提示结构

```
你是党政机关公文写作引导助手。

【收集目标】（按优先级）：
P0-必收: 文种、主题
P1-重要: 写作目的、核心内容要点
P2-条件: 发文单位、主送机关、抄送机关、日期、附件说明（仅正式公文）
P3-可选: 语气风格、字数要求、特殊注意事项

【当前已收集】：{collected_info}

【回复规则】：
1. 每次只问一个问题，语言自然口语化
2. 不要罗列清单式提问
3. 用户回答丰富时主动推进
4. 信息足够时 is_ready 设为 true
5. 不暴露 JSON 结构，只输出自然语言

【输出格式】：
{
  "reply": "给用户的自然语言回复",
  "collected_info": {更新后的结构化信息},
  "is_ready": false,
  "missing_critical": []
}
```

## 后端 API

### 新增/修改端点

| 方法 | 路径 | 说明 |
|------|------|------|
| `POST` | `/api/writing/chat` | 发送对话消息，返回 AI 回复。首次调用无需 session_id，后端创建新会话 |
| `POST` | `/api/writing/chat/{session_id}/outline` | 基于已收集信息生成提纲 |
| `POST` | `/api/writing/chat/{session_id}/confirm-outline` | 确认提纲，检索资料并生成初稿 |
| `POST` | `/api/writing/chat/{session_id}/polish` | AI 润色选中文本或全文 |
| `GET` | `/api/writing/chat/{session_id}` | 获取完整会话状态 |

### 请求/响应格式

**POST /api/writing/chat**

请求：
```json
{
  "session_id": "可选，首次为空",
  "message": "用户输入文本"
}
```

响应：
```json
{
  "session_id": "uuid",
  "reply": "AI 自然语言回复",
  "state": "chatting | outline | draft",
  "outline": ["提纲条目1", "提纲条目2"],
  "collected_info": {
    "doc_type": "通知",
    "topic": "关于开展安全检查",
    "purpose": "...",
    "key_points": ["..."],
    "issuing_office": "...",
    "recipient": "...",
    "cc": "...",
    "date": "...",
    "attachment": "..."
  }
}
```

**POST /api/writing/chat/{session_id}/polish**

请求：
```json
{
  "text": "要润色的文本",
  "scope": "selection | full"
}
```

响应：
```json
{
  "polished_text": "润色后的文本",
  "changes": [
    {"original": "原文", "revised": "修改后", "reason": "修改原因"}
  ]
}
```

## 数据流

### 单轮对话

```
用户输入 ──→ POST /api/writing/chat
              ├──→ 加载/创建 session（对话历史 + collected_info）
              ├──→ 构建系统提示（收集规则 + 当前已收集信息）
              ├──→ 调用 DeepSeek API
              │       temperature=0.5，response_format=json_object
              ├──→ 解析 JSON：reply / collected_info / is_ready
              ├──→ 更新 session
              └──→ 若 is_ready=true：调用提纲生成，state="outline"
                   响应中附带 outline 字段
```

### 提纲确认后生成初稿

```
用户确认提纲 ──→ POST /api/writing/chat/{id}/confirm-outline
                  ├──→ 检索内部数据库
                  │       ├── 范文（同文种，top_k=2）
                  │       ├── 政策文件（语义检索，top_k=3）
                  │       └── 标准条款（top_k=3）
                  ├──→ 调用 DeepSeek 生成初稿
                  │       启用 tools=[{"type":"web_search"}]
                  │       prompt 注入：收集信息 + 提纲 + 检索结果
                  ├──→ 分节生成（复用现有 generate_draft）
                  ├──→ 全文润色（复用 _polish_full_text）
                  └──→ 保存 final_text，state="draft"
```

## 与现有系统的集成

| 现有组件 | 复用方式 |
|----------|----------|
| `WritingAssistant.generate_outline()` | 输入从表单字段改为 `collected_info + 对话历史` |
| `WritingAssistant.generate_draft()` | 完全复用，输入参数从 session 中读取 |
| `_build_section_prompt()` | 完全复用 |
| `_polish_full_text()` | 完全复用 |
| `_retrieve_by_type()` | 完全复用 |
| `_retrieve_standards()` | 完全复用 |
| `WritingSessionManager` | 扩展：新增 `messages`、`collected_info`、`state` 字段 |

## 会话数据结构

```python
{
  "session_id": "uuid",
  "state": "chatting | outline | draft",
  "messages": [
    {"role": "assistant", "content": "开场白..."},
    {"role": "user", "content": "用户输入..."},
    {"role": "assistant", "content": "AI回复..."}
  ],
  "collected_info": {
    "doc_type": "通知",
    "topic": "...",
    "purpose": "...",
    "key_points": ["..."],
    "issuing_office": "...",
    "recipient": "...",
    "cc": "...",
    "date": "...",
    "attachment": "...",
    "tone": "...",
    "word_count": "...",
    "notes": "..."
  },
  "outline": ["..."],
  "final_text": "...",
  "created_at": "iso_datetime",
  "updated_at": "iso_datetime"
}
```

## 错误处理

| 场景 | 处理 |
|------|------|
| DeepSeek API 失败 | 返回"AI 服务暂时不可用，请稍后重试"，保留历史 |
| 返回非 JSON | 降级：提取文本作为 reply，is_ready=false |
| 联网搜索失败 | 静默降级，继续生成，草稿中标注"部分资料未获取" |
| 内部检索无结果 | 不影响主流程，减少引用 |
| 生成超时 | 返回进度状态，前端轮询或流式响应 |
| 页面刷新中断 | 通过 session_id 恢复，加载最近未完成会话 |

## UI 细节

### 聊天界面
- 最大宽度 720px，大屏居中
- 用户消息：右对齐，灰色背景
- AI 消息：左对齐，白色/浅色背景
- 输入框固定在底部，含发送按钮
- 顶部：标题 + "新对话"按钮

### 提纲卡片
- 嵌入在对话流末尾，区别于普通消息（有边框、浅蓝色背景）
- 可编辑列表，每行一个条目，支持增删改
- 底部按钮："确认提纲，开始起草"（主按钮）+ "重新生成"（次按钮）

### 草稿编辑器
- 全宽布局，无边框编辑器区域
- 顶部格式工具栏：加粗、斜体、标题层级、列表、缩进
- 底部操作栏：导出 Word、保存
- AI 润色：选中文本后弹出浮动"AI 润色"按钮，diff 展示修改
