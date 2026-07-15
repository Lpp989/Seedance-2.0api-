"""Microflow 任务 Token 与计费金额估算。"""

from app.config import settings


# Microflow 控制台截图所示的每 1M token 单价（美元）。
# 有视频输入时价格较低；最终账单仍以上游 usage 为准。
_RATES_PER_MILLION = {
    "standard": {"normal": 6.571428, "video_input": 4.0},
    "fast": {"normal": 5.285714, "video_input": 3.142857},
}

# 由三组真实 usage 校准：
# Standard 720p/4s/音频 = 87,300；Standard 720p/15s/音频 = 326,486；
# Fast 480p/10s/音频 = 100,858。
_TOKENS_PER_SECOND_720P = {
    "standard": 18_950,
    "fast": 17_550,
}


def _model_tier(model: str) -> str:
    return "fast" if model == settings.SEEDANCE20_MODEL_ID else "standard"


def rate_per_million(model: str, has_video_input: bool = False) -> float:
    tier = _model_tier(model)
    return _RATES_PER_MILLION[tier]["video_input" if has_video_input else "normal"]


def estimate_task_cost(
    model: str,
    duration: int,
    resolution: str,
    generate_audio: bool,
    has_video_input: bool = False,
    has_references: bool = False,
) -> dict:
    """估算模型 usage，并按每百万 Token 单价换算金额。"""
    tier = _model_tier(model)
    resolution_factor = {"480p": 0.50, "720p": 1.0, "1080p": 2.25}.get(resolution, 1.0)
    tokens = _TOKENS_PER_SECOND_720P[tier] * max(1, int(duration)) * resolution_factor
    if generate_audio:
        tokens *= 1.15
    # 参考素材影响输入方式/单价，但真实 completion_tokens 样本未显示固定 10% 增量。
    estimated_tokens = int(round(tokens))
    minimum_billable_tokens = max(0, int(settings.MICROFLOW_MIN_BILLABLE_TOKENS))
    billable_tokens = max(minimum_billable_tokens, estimated_tokens)
    rate = rate_per_million(model, has_video_input)
    estimated_usd = round(billable_tokens / 1_000_000 * rate, 4)
    return {
        "estimated_tokens": estimated_tokens,
        "billable_tokens": billable_tokens,
        "minimum_billable_tokens": minimum_billable_tokens,
        "rate_per_million_usd": rate,
        "estimated_cost_usd": estimated_usd,
        "currency": "USD",
        "is_estimate": True,
        "billing_note": (
            f"当前配置了最低 {minimum_billable_tokens:,} Token 计费；最终金额以控制台账单为准。"
            if minimum_billable_tokens > 0
            else "金额按预计 Token × 每百万 Token 单价计算；最终金额以控制台账单为准。"
        ),
    }


def actual_cost_from_usage(model: str, usage: dict, has_video_input: bool = False) -> float:
    total_tokens = int((usage or {}).get("total_tokens") or (usage or {}).get("completion_tokens") or 0)
    if total_tokens <= 0:
        return 0.0
    billable_tokens = max(max(0, int(settings.MICROFLOW_MIN_BILLABLE_TOKENS)), total_tokens)
    return round(billable_tokens / 1_000_000 * rate_per_million(model, has_video_input), 4)
