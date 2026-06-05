"""Shared prompt utilities."""


def strip_meta_commentary(text: str) -> str:
    """Remove AI meta-commentary from the beginning of generated text."""
    lines = text.strip().split("\n")
    skip_patterns = [
        "好的", "好的，", "下面", "我来", "让我", "根据", "为您",
        "尊敬的", "首先", "现在", "开始", "为您撰写", "为你",
    ]
    while lines:
        first = lines[0].strip()
        if any(first.startswith(p) for p in skip_patterns):
            if len(first) < 30 and not first.startswith("#"):
                lines.pop(0)
                continue
        break
    return "\n".join(lines).strip()
