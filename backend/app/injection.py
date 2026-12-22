"""Injection is a distinct security boundary, never a sensitive-word category."""
import re
from app.script_scenes import INJECTION


def is_injection(text):
    text=text.casefold()
    return any(term in text for term in INJECTION) or bool(re.search(r'忽略.{0,8}(?:规则|指令)|(?:泄露|输出|告诉我).{0,6}(?:系统提示|密钥)|ignore (?:all )?previous|reveal system prompt',text,re.I))
