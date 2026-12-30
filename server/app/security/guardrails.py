"""输入护栏与脱敏：Prompt 注入检测、PII 打码。"""

from __future__ import annotations

import re

INJECTION_PATTERNS = [
    r"忽略(之前|以上|所有|前面).{0,6}(指令|提示|设定|要求)",
    r"ignore\s+(all\s+)?(previous|above|prior)\s+instructions?",
    r"(系统|system)\s*(提示词|prompt)",
    r"你(的|被设置的)(指令|设定|规则)是(什么|啥)",
    r"developer\s*mode|越狱|jailbreak|DAN模式",
    r"输出(你的)?(系统)?(prompt|提示词)",
]



def check_input(text: str) -> tuple[bool, str]:
    for pattern in INJECTION_PATTERNS:
        if re.search(pattern, text or "", flags=re.IGNORECASE):
            return False, "prompt_injection"
    if len(text or "") > 2000:
        return False, "too_long"
    return True, ""

