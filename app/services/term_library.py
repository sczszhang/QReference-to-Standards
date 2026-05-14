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
        protected = lib.protect_terms("大地水准面测量")
    """

    def __init__(self, json_path: str):
        self._terms: List[dict] = []
        self._term_map: Dict[str, dict] = {}
        self._wrong_map: Dict[str, str] = {}
        self._load(json_path)

    def _load(self, json_path: str):
        path = Path(json_path)
        if not path.exists():
            raise FileNotFoundError(f"术语库文件不存在: {json_path}")
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        self._version = data.get("version", "unknown")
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
        return self._version

    def correct_ocr(self, text: str) -> str:
        """替换文本中已知的 OCR 误识别形式为标准术语。
        优先匹配长词，避免短词误替换。
        """
        if not text or not self._wrong_map:
            return text

        wrong_forms = sorted(self._wrong_map.keys(), key=len, reverse=True)

        result = text
        for wrong in wrong_forms:
            correct = self._wrong_map[wrong]
            result = re.sub(re.escape(wrong), correct, result, flags=re.IGNORECASE)

        return result

    def detect_terms(self, text: str) -> List[str]:
        """检测文本中包含的术语列表。"""
        found = []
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
