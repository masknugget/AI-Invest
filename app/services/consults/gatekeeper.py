"""
会诊虚假共识闸门（纯函数）

拦截与成员实际立场不符的「一致结论」，强制呈现真实分歧，禁止伪造团队共识。
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

_CONSENSUS_PATTERN = re.compile(r"(一致认为|一致同意|一致建议|一致看多|一致看空|全员一致|共同认为|共同建议|毫无疑问)")


def find_false_consensus(draft: str, answers: List[Dict[str, Any]]) -> Optional[str]:
    """检测草稿中的虚假共识表述；若与成员立场不符则返回拦截原因"""
    if not draft or not answers:
        return None
    match = _CONSENSUS_PATTERN.search(draft)
    if not match:
        return None

    stances = sorted({str(a.get("stance") or "中性观察") for a in answers})
    if len(stances) > 1:
        return (
            f"团长草稿含「{match.group(1)}」类一致结论，与成员实际立场（{' / '.join(stances)}）不符，"
            "已被闸门拦截重写"
        )
    # 即使立场标签相同，若正文存在明显谨慎/风险提示措辞差异也进行拦截
    contents = " ".join(str(a.get("content") or "") for a in answers)
    if any(w in contents for w in ("但", "风险", "谨慎", "不支持", "分歧")) and any(w in contents for w in ("看好", "积极", "加仓")):
        return f"团长草稿含「{match.group(1)}」表述，但成员作答中存在保留意见与风险分歧，已被闸门拦截重写"
    return None


def compute_divergence(answers: List[Dict[str, Any]]) -> Tuple[bool, Optional[str]]:
    """判断成员间是否存在真实分歧"""
    if len(answers) < 2:
        return False, None
    stances = {str(a.get("member")): str(a.get("stance") or "中性观察") for a in answers}
    if len(set(stances.values())) <= 1:
        return False, None
    detail = "；".join(f"{member}立场为「{stance}」" for member, stance in stances.items())
    detail += "。各成员观察维度不同，分歧真实存在，如实呈现、不强行调和。"
    return True, detail


def build_grounded_summary(question: str, answers: List[Dict[str, Any]], divergence_detail: Optional[str]) -> str:
    """基于成员真实作答生成无虚假共识的汇总文本"""
    parts = [f"针对「{question}」，团队从三个独立维度核查如下："]
    for a in answers:
        parts.append(f"【{a['member']} · {a['stance']}】{a['content']}")
    if divergence_detail:
        parts.append(f"分歧提示：{divergence_detail}")
    parts.append("以上仅为事实与风险维度的对照，不构成统一买卖建议，请结合自身风险承受能力独立决策。")
    return "\n\n".join(parts)


def enforce_gate(
    draft: str,
    question: str,
    answers: List[Dict[str, Any]],
) -> Tuple[str, Optional[str], bool, Optional[str]]:
    """对团长草稿执行闸门检查；返回 (最终汇总, 闸门记录, 是否有分歧, 分歧说明)"""
    div_flag, div_detail = compute_divergence(answers)
    gate_reason = find_false_consensus(draft, answers)
    if gate_reason:
        return build_grounded_summary(question, answers, div_detail), gate_reason, div_flag, div_detail
    content = draft.strip() if draft and draft.strip() else build_grounded_summary(question, answers, div_detail)
    if div_flag and div_detail and "分歧" not in content:
        content = f"{content}\n\n分歧提示：{div_detail}"
    return content, None, div_flag, div_detail
