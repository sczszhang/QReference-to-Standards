# 借鉴 writing-helper 项目改进写作工作台

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 从 [GeekyWizKid/writing-helper](https://github.com/GeekyWizKid/writing-helper) (Next.js + TypeScript AI 写作助手) 中提取可复用的核心资产（prompt 模板、数据结构、流式输出思路），整合到现有 FastAPI + vanilla JS 写作工作台中。

**Tech Stack:** FastAPI, Python, DeepSeek API, vanilla JS frontend, SSE streaming

**Priority:** P0 = 去AI化润色 + 流式输出；P1 = 风格预设系统；P2 = 字数控制 + Markdown 导出

---

## 前置说明：哪些能直接复用，哪些不能

| 资产类型 | 能否直接复用 | 说明 |
|---------|------------|------|
| Prompt 模板（去AI化） | ✅ 直接翻译为 Python 字符串 | `ai-rewrite/page.tsx` 中的 4 个 prompt 可直接复用 |
| PromptStyle 数据结构 | ✅ 翻译为 Pydantic 模型 | `types.ts` 中的接口定义 |
| 流式输出（SSE）逻辑 | ⚠️ 参考思路，需重写 | 我们是 FastAPI + Python，需用 ` StreamingResponse` |
| React/Next.js 组件 | ❌ 不能复用 | 前端是纯 HTML/CSS/JS |
| Tailwind CSS 样式 | ❌ 不能复用 | 已重写为瑞士风格 |
| API 代理/多 LLM 支持 | ⚠️ 参考思路 | 我们的 `llm_service.py` 已有 DeepSeek，可扩展 |

---

## Task 1: 提取去AI化 Prompt 模板（价值最高，工作量最小）

**Files:**
- Create: `app/services/prompts/humanize_prompts.py`
- Modify: `app/services/llm_service.py`
- Modify: `app/routers/writing.py`

从 `writing-helper/src/app/features/ai-rewrite/page.tsx` 中提取 4 个核心 prompt 模板，翻译成 Python 常量：

### Step 1: 创建 prompt 模板文件

```python
# app/services/prompts/humanize_prompts.py

ROLEPLAY_NARRATIVE = """忘掉你是AI。

从现在开始，你叫林浩，今年38岁，在一家互联网公司做产品经理。...
（完整 prompt 见 writing-helper ai-rewrite/page.tsx 第14-91行）
"""

AI_FEATURE_ANALYSIS = """你是一位AI文本检测专家。请详细分析以下文本的AI特征...
（完整 prompt 见 writing-helper ai-rewrite/page.tsx 第97-124行）
"""

ACADEMIC_HUMANIZE = """请根据以下学术文本人类化优化框架（2025增强版）...
（完整 prompt 见 writing-helper ai-rewrite/page.tsx 第130-237行）
"""

LITERARY_PROSE = """你是一位资深的散文作家和编辑。请优化以下文学散文...
（完整 prompt 见 writing-helper ai-rewrite/page.tsx 第243-294行）
"""

HYBRID_MODE = """请按以下步骤处理输入文本：
1. 分析AI特征（困惑度/突发度/标志短语）
2. 识别原文独特风格（必须保留）
3. 生成针对性优化策略（5-8条）
4. 根据策略进行改写
...
（完整 prompt 见 writing-helper ai-rewrite/page.tsx 第298行起）
"""
```

### Step 2: 在 LLMService 中新增 humanize 方法

```python
# app/services/llm_service.py

async def humanize_text(
    self,
    text: str,
    mode: str = "roleplay",  # roleplay | analysis | academic | literary | hybrid
    polish_type: str = "standard",  # standard | academic | business | creative
) -> dict:
    """Humanize AI-generated text to reduce AI detection scores."""
    
    prompts = {
        "roleplay": ROLEPLAY_NARRATIVE,
        "analysis": AI_FEATURE_ANALYSIS,
        "academic": ACADEMIC_HUMANIZE,
        "literary": LITERARY_PROSE,
        "hybrid": HYBRID_MODE,
    }
    
    prompt = prompts.get(mode, ROLEPLAY_NARRATIVE)
    # Append the text to be processed
    full_prompt = f"{prompt}\n\n---\n\n[待处理文本]:\n{text}\n\n---\n\n请直接输出处理后的文本，不要添加任何说明。"
    
    response = await self._call_llm(full_prompt, temperature=0.7)
    return {"humanized_text": response, "mode": mode}
```

### Step 3: 新增 API 端点

```python
# app/routers/writing.py

class HumanizeRequest(BaseModel):
    text: str
    mode: str = "roleplay"  # roleplay | analysis | academic | literary | hybrid

class HumanizeResponse(BaseModel):
    humanized_text: str
    mode: str

@router.post("/humanize", response_model=HumanizeResponse)
async def humanize_text(req: HumanizeRequest):
    result = await llm_service.humanize_text(req.text, req.mode)
    return HumanizeResponse(**result)
```

### Step 4: 前端新增"去AI化"面板

在写作工作台的右侧 AI 面板中新增一个"去AI化"标签页：
- 文本输入区（粘贴 AI 生成的草稿）
- 模式选择下拉框（角色化叙事 / AI特征分析 / 学术论文 / 文学散文 / 混合模式）
- 处理按钮
- 结果展示（左右对比：原文 vs 去AI化后）

---

## Task 2: 借鉴 PromptStyle 数据结构，构建风格预设系统

**Files:**
- Create: `app/schemas/prompt_style.py`
- Modify: `app/services/writing_assistant.py`
- Modify: `app/routers/writing.py`
- Modify: `app/static/index.html`
- Modify: `app/static/css/style.css`

### Step 1: 将 TypeScript PromptStyle 翻译为 Pydantic 模型

```python
# app/schemas/prompt_style.py

from typing import List
from pydantic import BaseModel, Field


class WordChoice(BaseModel):
    formality_level: int = Field(default=5, ge=1, le=10)
    preferred_words: List[str] = []
    avoided_words: List[str] = []


class LanguageStyle(BaseModel):
    sentence_pattern: List[str] = []
    word_choice: WordChoice = WordChoice()
    rhetoric: List[str] = []


class StructureStyle(BaseModel):
    paragraph_length: str = "中等偏长，200-300字"
    transition_style: str = "自然过渡"
    hierarchy_pattern: str = "总分总"


class NarrativeStyle(BaseModel):
    perspective: str = "第三人称"
    time_sequence: str = "顺叙"
    narrator_attitude: str = "客观中立"


class EmotionStyle(BaseModel):
    intensity: int = Field(default=5, ge=1, le=10)
    expression_style: str = "含蓄内敛"
    tone: str = "正式"


class ThinkingStyle(BaseModel):
    logic_pattern: str = "演绎推理"
    depth: int = Field(default=5, ge=1, le=10)
    rhythm: str = "平稳"


class UniquenessStyle(BaseModel):
    signature_phrases: List[str] = []
    imagery_system: List[str] = []


class CulturalStyle(BaseModel):
    allusions: List[str] = []
    knowledge_domains: List[str] = []


class RhythmStyle(BaseModel):
    syllable_pattern: str = "自然流畅"
    pause_pattern: str = "长短句结合"
    tempo: str = "从容不迫"


class PromptStyle(BaseModel):
    """Multi-dimensional writing style configuration."""
    style_summary: str = ""
    language: LanguageStyle = LanguageStyle()
    structure: StructureStyle = StructureStyle()
    narrative: NarrativeStyle = NarrativeStyle()
    emotion: EmotionStyle = EmotionStyle()
    thinking: ThinkingStyle = ThinkingStyle()
    uniqueness: UniquenessStyle = UniquenessStyle()
    cultural: CulturalStyle = CulturalStyle()
    rhythm: RhythmStyle = RhythmStyle()
```

### Step 2: 创建预设风格模板

```python
# app/services/prompts/style_presets.py

OFFICIAL_DOCUMENT_PRESET = PromptStyle(
    style_summary="正式的党政机关公文风格，语言严谨、结构规范、逻辑清晰",
    language=LanguageStyle(
        sentence_pattern=["陈述句为主", "祈使句用于要求事项", "判断句用于定性"],
        word_choice=WordChoice(
            formality_level=9,
            preferred_words=["根据", "按照", "要求", "规定", "通知"],
            avoided_words=["我觉得", "可能", "大概", "也许"],
        ),
        rhetoric=["排比", "对偶"],
    ),
    structure=StructureStyle(
        paragraph_length="中等，150-250字",
        transition_style="使用过渡词连接段落",
        hierarchy_pattern="总-分-总",
    ),
    narrative=NarrativeStyle(
        perspective="第三人称客观视角",
        time_sequence="顺叙",
        narrator_attitude="权威、严谨",
    ),
    emotion=EmotionStyle(
        intensity=3,
        expression_style="克制、客观",
        tone="正式、权威",
    ),
    thinking=ThinkingStyle(
        logic_pattern="演绎推理",
        depth=8,
        rhythm="稳重",
    ),
)

TECHNICAL_REPORT_PRESET = PromptStyle(
    style_summary="技术报告风格，数据驱动、专业术语、逻辑严密",
    ...
)
```

### Step 3: 在写作工作台前端新增风格预设面板

在"大纲"视图中，在表单上方新增"写作风格"折叠面板：
- 预设选择下拉框（公文 / 技术报告 / 通知 / 请示 / 自定义）
- 展开后显示各维度滑块和输入框（formality_level, intensity, depth 等）
- 自定义预设可保存到 localStorage

### Step 4: 修改 WritingAssistant 的 prompt 构建逻辑

在 `_build_outline_prompt` 和 `_build_section_prompt` 中注入 `PromptStyle` 配置：

```python
def _apply_style_to_prompt(self, style: PromptStyle, base_prompt: str) -> str:
    style_desc = f"""
【写作风格要求】
- 语言正式度: {style.language.word_choice.formality_level}/10
- 情感强度: {style.emotion.intensity}/10
- 思维深度: {style.thinking.depth}/10
- 句式偏好: {', '.join(style.language.sentence_pattern)}
- 修辞手法: {', '.join(style.language.rhetoric)}
- 段落长度: {style.structure.paragraph_length}
- 叙述视角: {style.narrative.perspective}
- 情感基调: {style.emotion.tone}
- 标志性用语: {', '.join(style.uniqueness.signature_phrases)}
"""
    return f"{style_desc}\n\n{base_prompt}"
```

---

## Task 3: 实现 SSE 流式输出（打字机效果）

**Files:**
- Modify: `app/routers/writing.py`
- Modify: `app/services/llm_service.py`
- Modify: `app/static/index.html`
- Modify: `app/static/js/app.js`

### Step 1: 后端新增流式生成端点

```python
# app/routers/writing.py

from fastapi.responses import StreamingResponse

@router.post("/generate-draft-stream")
async def generate_draft_stream(req: DraftRequest):
    """Stream draft generation using SSE."""
    session = session_manager.get_session(req.session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    
    async def event_generator():
        # Call LLM with streaming enabled
        async for chunk in llm_service.generate_stream(
            prompt=build_section_prompt(...),
            model=config.DEEPSEEK_MODEL,
        ):
            yield f"data: {json.dumps({'chunk': chunk, 'done': False})}\n\n"
        
        yield f"data: {json.dumps({'chunk': '', 'done': True})}\n\n"
    
    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )
```

### Step 2: LLMService 新增流式调用方法

```python
# app/services/llm_service.py

import httpx

async def generate_stream(self, prompt: str, model: str = None):
    """Generate text with streaming, yield chunks."""
    async with httpx.AsyncClient(timeout=300.0) as client:
        async with client.stream(
            "POST",
            f"{config.DEEPSEEK_BASE_URL}/chat/completions",
            headers={
                "Authorization": f"Bearer {config.DEEPSEEK_API_KEY}",
                "Content-Type": "application/json",
            },
            json={
                "model": model or config.DEEPSEEK_MODEL,
                "messages": [
                    {"role": "system", "content": "你是一个党政机关公文写作专家。"},
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.3,
                "stream": True,
            },
        ) as response:
            async for line in response.aiter_lines():
                if line.startswith("data: "):
                    data = line[6:]
                    if data == "[DONE]":
                        break
                    try:
                        parsed = json.loads(data)
                        chunk = parsed["choices"][0]["delta"].get("content", "")
                        if chunk:
                            yield chunk
                    except (json.JSONDecodeError, KeyError):
                        continue
```

### Step 3: 前端实现打字机效果

```javascript
// app/static/js/app.js

async function generateDraftStream(sessionId, outline) {
    const editor = document.getElementById('draft-editor');
    editor.innerHTML = '';  // Clear previous content
    
    const response = await fetch('/api/writing/generate-draft-stream', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_id: sessionId, outline: outline }),
    });
    
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    
    while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split('\n');
        buffer = lines.pop() || '';
        
        for (const line of lines) {
            if (line.startsWith('data: ')) {
                const data = JSON.parse(line.slice(6));
                if (data.done) {
                    showToast('生成完成', 'success');
                    return;
                }
                // Append chunk with typing effect
                appendChunkWithTypingEffect(editor, data.chunk);
            }
        }
    }
}

function appendChunkWithTypingEffect(editor, chunk) {
    // Simple append - for true typing effect, use setTimeout per character
    // But for SSE chunks (which are already small), direct append is fine
    const textNode = document.createTextNode(chunk);
    editor.appendChild(textNode);
    editor.scrollTop = editor.scrollHeight;
}
```

---

## Task 4: 字数控制

**Files:**
- Modify: `app/schemas/schemas.py`
- Modify: `app/services/writing_assistant.py`
- Modify: `app/static/index.html`

### Step 1: 在 OutlineRequest 中新增字数字段

```python
class OutlineRequest(BaseModel):
    ...
    word_count: int = Field(default=1500, ge=100, le=10000)
```

### Step 2: 修改 prompt 构建逻辑注入字数要求

```python
def _build_section_prompt(..., word_count: int = 1500):
    return f"""...
要求：本章节约 {word_count // len(outline)} 字，全文共约 {word_count} 字。
..."""
```

### Step 3: 前端新增字数输入框

在"大纲"表单中新增：
```html
<div class="outline-form-group">
  <label>目标字数</label>
  <input type="number" id="wb-word-count" value="1500" min="100" max="10000" step="100">
</div>
```

---

## Task 5: Markdown 导出

**Files:**
- Modify: `app/routers/writing.py`
- Modify: `app/static/js/app.js`

### Step 1: 后端新增 Markdown 导出端点

```python
@router.get("/{session_id}/download-md")
async def download_markdown(session_id: str):
    session = session_manager.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    
    text = session.get("final_text", "")
    # Convert HTML to plain text if needed
    
    return Response(
        content=text,
        media_type="text/markdown",
        headers={"Content-Disposition": f'attachment; filename="{session["title"]}.md"'},
    )
```

### Step 2: 前端新增导出按钮

在草稿编辑器工具栏中新增"导出 Markdown"按钮：
```javascript
function exportWorkbenchMarkdown() {
    if (!wbCurrentSessionId) {
        showToast('请先生成文稿', 'error');
        return;
    }
    window.location.href = `/api/writing/${wbCurrentSessionId}/download-md`;
}
```

---

## 实施顺序建议

| 顺序 | 任务 | 优先级 | 预估工作量 | 价值 |
|------|------|--------|-----------|------|
| 1 | Task 1: 去AI化 Prompt 模板 | P0 | 2h | 极高 |
| 2 | Task 3: SSE 流式输出 | P0 | 4h | 高 |
| 3 | Task 4: 字数控制 | P1 | 1h | 中 |
| 4 | Task 2: 风格预设系统 | P1 | 6h | 高 |
| 5 | Task 5: Markdown 导出 | P2 | 1h | 低 |

---

## 参考文件位置（writing-helper 项目）

| 功能 | 源文件 | 说明 |
|------|--------|------|
| 去AI化 Prompt | `src/app/features/ai-rewrite/page.tsx` | 4 个完整 prompt 模板 |
| PromptStyle 类型 | `src/app/lib/types.ts` | TypeScript 接口定义 |
| 流式输出 API | `src/app/api/stream-proxy/route.ts` | Next.js SSE 代理 |
| 流式输出组件 | `src/app/components/StreamingContent.tsx` | React 打字机效果 |
| API 调用逻辑 | `src/app/lib/api.ts` | 多 LLM 支持、响应解析 |
| 润色 API | `src/app/lib/api.ts:polishContent` | 润色 prompt 构建 |
