from typing import List
from pydantic import BaseModel, Field


class WordChoice(BaseModel):
    formality_level: int = Field(default=5, ge=1, le=10)
    preferred_words: List[str] = []
    avoided_words: List[str] = []


class LanguageStyle(BaseModel):
    sentence_pattern: List[str] = []
    word_choice: WordChoice = Field(default_factory=WordChoice)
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
    name: str = "自定义"
    language: LanguageStyle = Field(default_factory=LanguageStyle)
    structure: StructureStyle = Field(default_factory=StructureStyle)
    narrative: NarrativeStyle = Field(default_factory=NarrativeStyle)
    emotion: EmotionStyle = Field(default_factory=EmotionStyle)
    thinking: ThinkingStyle = Field(default_factory=ThinkingStyle)
    uniqueness: UniquenessStyle = Field(default_factory=UniquenessStyle)
    cultural: CulturalStyle = Field(default_factory=CulturalStyle)
    rhythm: RhythmStyle = Field(default_factory=RhythmStyle)

    def to_style_instruction(self) -> str:
        """Convert this style configuration to a natural language instruction block."""
        parts = [f"【写作风格：{self.name}】"]
        if self.style_summary:
            parts.append(f"风格概述：{self.style_summary}")

        parts.append(f"- 语言正式度: {self.language.word_choice.formality_level}/10")
        parts.append(f"- 情感强度: {self.emotion.intensity}/10")
        parts.append(f"- 思维深度: {self.thinking.depth}/10")

        if self.language.sentence_pattern:
            parts.append(f"- 句式偏好: {'，'.join(self.language.sentence_pattern)}")
        if self.language.rhetoric:
            parts.append(f"- 修辞手法: {'，'.join(self.language.rhetoric)}")
        if self.language.word_choice.preferred_words:
            parts.append(f"- 偏好用语: {'、'.join(self.language.word_choice.preferred_words)}")
        if self.language.word_choice.avoided_words:
            parts.append(f"- 避免用语: {'、'.join(self.language.word_choice.avoided_words)}")

        parts.append(f"- 段落长度: {self.structure.paragraph_length}")
        parts.append(f"- 过渡风格: {self.structure.transition_style}")
        parts.append(f"- 结构层次: {self.structure.hierarchy_pattern}")

        parts.append(f"- 叙述视角: {self.narrative.perspective}")
        parts.append(f"- 时序: {self.narrative.time_sequence}")
        parts.append(f"- 叙述态度: {self.narrative.narrator_attitude}")

        parts.append(f"- 情感基调: {self.emotion.tone}")
        parts.append(f"- 情感表达: {self.emotion.expression_style}")

        if self.thinking.logic_pattern:
            parts.append(f"- 逻辑模式: {self.thinking.logic_pattern}")
        if self.uniqueness.signature_phrases:
            parts.append(f"- 标志性用语: {'、'.join(self.uniqueness.signature_phrases)}")
        if self.cultural.allusions:
            parts.append(f"- 常用典故: {'、'.join(self.cultural.allusions)}")

        return "\n".join(parts)
