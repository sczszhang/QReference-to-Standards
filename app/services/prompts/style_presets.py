from app.schemas.prompt_style import (
    PromptStyle, LanguageStyle, WordChoice, StructureStyle,
    NarrativeStyle, EmotionStyle, ThinkingStyle, UniquenessStyle,
    CulturalStyle, RhythmStyle,
)

OFFICIAL_DOCUMENT = PromptStyle(
    name="正式公文",
    style_summary="正式的党政机关公文风格，语言严谨、结构规范、逻辑清晰",
    language=LanguageStyle(
        sentence_pattern=["陈述句为主", "祈使句用于要求事项", "判断句用于定性"],
        word_choice=WordChoice(
            formality_level=9,
            preferred_words=["根据", "按照", "要求", "规定", "通知如下"],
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

TECHNICAL_REPORT = PromptStyle(
    name="技术报告",
    style_summary="技术报告风格，数据驱动、专业术语、逻辑严密",
    language=LanguageStyle(
        sentence_pattern=["陈述句为主", "条件句用于技术约束", "被动语态描述过程"],
        word_choice=WordChoice(
            formality_level=8,
            preferred_words=["经检测", "数据显示", "结果表明", "误差范围", "精度要求"],
            avoided_words=["大概", "差不多", "可能"],
        ),
        rhetoric=["类比", "列举"],
    ),
    structure=StructureStyle(
        paragraph_length="中等偏长，200-350字",
        transition_style="逻辑连接词衔接",
        hierarchy_pattern="问题-方法-结果-结论",
    ),
    narrative=NarrativeStyle(
        perspective="第三人称客观视角",
        time_sequence="按工作流程叙述",
        narrator_attitude="专业、客观",
    ),
    emotion=EmotionStyle(
        intensity=3,
        expression_style="冷静、克制",
        tone="专业、严谨",
    ),
    thinking=ThinkingStyle(
        logic_pattern="归纳推理+演绎推理",
        depth=9,
        rhythm="紧凑",
    ),
)

NOTICE = PromptStyle(
    name="通知",
    style_summary="通知公告风格，简洁明了、条理清晰、用语规范",
    language=LanguageStyle(
        sentence_pattern=["祈使句用于要求", "陈述句用于说明背景"],
        word_choice=WordChoice(
            formality_level=7,
            preferred_words=["现将", "通知如下", "请遵照执行", "特此通知"],
            avoided_words=["大概", "可能", "似乎"],
        ),
        rhetoric=[],
    ),
    structure=StructureStyle(
        paragraph_length="短小，100-200字",
        transition_style="使用序号连接条目",
        hierarchy_pattern="背景-事项-要求",
    ),
    narrative=NarrativeStyle(
        perspective="发文单位视角",
        time_sequence="顺叙",
        narrator_attitude="权威、简洁",
    ),
    emotion=EmotionStyle(
        intensity=2,
        expression_style="简洁、直接",
        tone="正式、权威",
    ),
    thinking=ThinkingStyle(
        logic_pattern="直述",
        depth=4,
        rhythm="简洁明快",
    ),
)

REQUEST = PromptStyle(
    name="请示",
    style_summary="请示报告风格，陈述理由充分、语气恳切、条理清晰",
    language=LanguageStyle(
        sentence_pattern=["陈述句说明情况", "祈使句表达请求"],
        word_choice=WordChoice(
            formality_level=8,
            preferred_words=["鉴于", "恳请", "建议", "妥否", "请批示"],
            avoided_words=["要求", "必须", "一定"],
        ),
        rhetoric=[],
    ),
    structure=StructureStyle(
        paragraph_length="中等，150-250字",
        transition_style="因果连接词",
        hierarchy_pattern="背景-理由-请示事项",
    ),
    narrative=NarrativeStyle(
        perspective="请示单位视角",
        time_sequence="顺叙",
        narrator_attitude="恳切、尊重",
    ),
    emotion=EmotionStyle(
        intensity=5,
        expression_style="适度情感表达",
        tone="正式、恳切",
    ),
    thinking=ThinkingStyle(
        logic_pattern="因果推理",
        depth=6,
        rhythm="稳重",
    ),
)

WORK_SUMMARY = PromptStyle(
    name="工作总结",
    style_summary="工作总结风格，数据支撑、成效显著、问题客观",
    language=LanguageStyle(
        sentence_pattern=["陈述句叙述工作", "判断句评价成效"],
        word_choice=WordChoice(
            formality_level=6,
            preferred_words=["圆满完成", "显著提升", "持续推进", "有待加强"],
            avoided_words=[],
        ),
        rhetoric=["排比", "对比"],
    ),
    structure=StructureStyle(
        paragraph_length="中等，150-300字",
        transition_style="时间顺序连接",
        hierarchy_pattern="总体情况-主要成效-存在问题-下一步计划",
    ),
    narrative=NarrativeStyle(
        perspective="本单位视角",
        time_sequence="顺叙",
        narrator_attitude="客观、务实",
    ),
    emotion=EmotionStyle(
        intensity=6,
        expression_style="积极、正面",
        tone="正式、务实",
    ),
    thinking=ThinkingStyle(
        logic_pattern="归纳推理",
        depth=6,
        rhythm="稳中有进",
    ),
)


STYLE_PRESETS = {
    "official": OFFICIAL_DOCUMENT,
    "technical": TECHNICAL_REPORT,
    "notice": NOTICE,
    "request": REQUEST,
    "summary": WORK_SUMMARY,
}


def get_preset(preset_id: str) -> PromptStyle:
    """Get a preset style by ID, falling back to official document style."""
    return STYLE_PRESETS.get(preset_id, OFFICIAL_DOCUMENT)


def get_preset_info() -> list:
    """Return a list of preset info dicts for frontend consumption."""
    return [
        {"id": k, "name": v.name, "summary": v.style_summary}
        for k, v in STYLE_PRESETS.items()
    ]
