"""Token, latency, observability, and cost tracking for AI and MCP calls."""
from dataclasses import dataclass, field


@dataclass
class UsageRecord:
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    model_calls: int = 0
    tool_calls: int = 0
    tool_names: list[str] = field(default_factory=list)
    model_rounds: int = 0
    round_latencies_ms: list[float] = field(default_factory=list)
    duplicate_call_count: int = 0
    empty_result_count: int = 0
    loop_termination_reason: str | None = None
    timeout_stage: str | None = None
    cart_mutated: bool = False
    preview_generated: bool = False
    provider_latency_ms: float = 0.0
    fallback_used: bool = False
    provider_error: str | None = None
    execution_mode: str = "gemini_live"  # rule_based | gemini_live | gemini_fallback | mocked | quota_blocked | provider_error
    usage_status: str = "free_tier"  # "free_tier" | "unavailable" | "unknown" | "rule_based" | "fallback"
    model: str = ""
    actual_cost_inr: float = 0.0

    def add_gemini_usage(self, usage_metadata, latency_ms: float) -> None:
        self.model_calls += 1
        self.model_rounds += 1
        self.round_latencies_ms.append(round(latency_ms, 1))
        self.provider_latency_ms += latency_ms
        if usage_metadata is None:
            if self.total_tokens == 0:
                self.usage_status = "unknown"
            return
        in_tok = getattr(usage_metadata, "prompt_token_count", None) or 0
        out_tok = getattr(usage_metadata, "candidates_token_count", None) or 0
        tot_tok = getattr(usage_metadata, "total_token_count", None) or (in_tok + out_tok)
        self.input_tokens += int(in_tok)
        self.output_tokens += int(out_tok)
        self.total_tokens += int(tot_tok)
        self.usage_status = "free_tier"

    def to_dict(self) -> dict:
        unknown = self.usage_status == "unknown" and self.total_tokens == 0
        return {
            "input_tokens": None if unknown else self.input_tokens,
            "output_tokens": None if unknown else self.output_tokens,
            "total_tokens": None if unknown else self.total_tokens,
            "model_calls": self.model_calls,
            "model_rounds": self.model_rounds,
            "tool_calls": self.tool_calls,
            "tool_names": list(self.tool_names),
            "round_latencies_ms": list(self.round_latencies_ms),
            "duplicate_call_count": self.duplicate_call_count,
            "empty_result_count": self.empty_result_count,
            "loop_termination_reason": self.loop_termination_reason,
            "timeout_stage": self.timeout_stage,
            "cart_mutated": self.cart_mutated,
            "preview_generated": self.preview_generated,
            "provider_latency_ms": round(self.provider_latency_ms, 1),
            "fallback_used": self.fallback_used,
            "provider_error": self.provider_error,
            "execution_mode": self.execution_mode,
            "usage_status": self.usage_status,
            "model": self.model,
            "actual_cost_inr": None if unknown else self.actual_cost_inr,
        }
