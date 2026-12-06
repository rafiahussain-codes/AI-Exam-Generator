"""Reusable Token Budget Manager and actual LLM Token Usage tracking & persistence."""

from __future__ import annotations

import logging
import math
import sqlite3
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from app.services.llm_service import LLMGenerationResponse, LLMUsage

logger = logging.getLogger(__name__)

_DEFAULT_CHARS_PER_TOKEN: float = 4.0
_JSON_ENVELOPE_OVERHEAD_TOKENS: int = 180
_PER_QUESTION_OUTPUT_TOKENS: dict[str, int] = {
    "mcq": 125,
    "short": 165,
    "long": 270,
    "numerical": 195,
    "definition": 115,
    "fill_in_blank": 110,
}
_PER_QUESTION_ATTRIBUTION_AND_KEY_TOKENS: int = 20

VALID_GENERATION_STAGES: frozenset[str] = frozenset(
    {
        "initial_generation",
        "json_repair",
        "validation_retry",
        "blueprint_repair",
        "other",
    }
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def estimate_text_tokens(text: str | None, *, chars_per_token: float = _DEFAULT_CHARS_PER_TOKEN) -> int:
    """Deterministically estimate tokens from text length (never treated as actual provider usage)."""
    if not isinstance(text, str) or not text:
        return 0
    ratio = float(chars_per_token) if chars_per_token and chars_per_token > 0 else _DEFAULT_CHARS_PER_TOKEN
    return max(1, int(math.ceil(len(text) / ratio)))


def _optional_non_negative_int(val: Any) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, int) and val >= 0:
        return val
    return None


@dataclass(frozen=True)
class TokenBudgetConfig:
    """Configurable token limits and estimation parameters derived from app config."""

    model_input_limit: int = 1_048_576
    model_output_limit: int = 65_536
    configured_max_input_tokens: int | None = None
    configured_max_output_tokens: int = 8192
    min_output_tokens: int = 512
    context_token_budget: int = 2500
    max_input_chars: int = 24_000
    chars_per_token: float = _DEFAULT_CHARS_PER_TOKEN
    output_safety_multiplier: float = 1.35

    @classmethod
    def from_app_config(
        cls,
        app_config: Mapping[str, Any] | None = None,
        *,
        provider_max_input_chars: int | None = None,
        provider_max_output_tokens: int | None = None,
    ) -> TokenBudgetConfig:
        cfg = app_config or {}
        chars_per_token = float(cfg.get("LLM_ESTIMATED_CHARS_PER_TOKEN") or _DEFAULT_CHARS_PER_TOKEN)
        if not math.isfinite(chars_per_token) or chars_per_token <= 0:
            chars_per_token = _DEFAULT_CHARS_PER_TOKEN

        max_in_chars = int(
            provider_max_input_chars
            if provider_max_input_chars is not None
            else (cfg.get("LLM_MAX_INPUT_CHARS") or 24_000)
        )
        max_out_tokens = int(
            provider_max_output_tokens
            if provider_max_output_tokens is not None
            else (cfg.get("LLM_MAX_OUTPUT_TOKENS") or 8192)
        )
        raw_max_in_tokens = cfg.get("LLM_MAX_INPUT_TOKENS")
        configured_max_in_tokens = (
            int(raw_max_in_tokens)
            if isinstance(raw_max_in_tokens, int) and not isinstance(raw_max_in_tokens, bool) and raw_max_in_tokens > 0
            else None
        )
        return cls(
            model_input_limit=max(1, int(cfg.get("LLM_MODEL_INPUT_LIMIT") or 1_048_576)),
            model_output_limit=max(1, int(cfg.get("LLM_MODEL_OUTPUT_LIMIT") or 65_536)),
            configured_max_input_tokens=configured_max_in_tokens,
            configured_max_output_tokens=max(1, max_out_tokens),
            min_output_tokens=max(64, int(cfg.get("LLM_MIN_OUTPUT_TOKENS") or 512)),
            context_token_budget=max(200, int(cfg.get("LLM_CONTEXT_TOKEN_BUDGET") or 2500)),
            max_input_chars=max(1, max_in_chars),
            chars_per_token=chars_per_token,
        )


@dataclass(frozen=True)
class TokenBudgetAssessment:
    """Pre-flight token budget assessment before invoking an LLM provider."""

    estimated_input_tokens: int
    estimated_output_tokens: int
    available_input_tokens: int
    effective_output_limit: int
    allocated_output_tokens: int
    input_within_budget: bool
    output_within_budget: bool
    within_budget: bool
    recommended_strategy: str | None = None
    reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "estimated_input_tokens": self.estimated_input_tokens,
            "estimated_output_tokens": self.estimated_output_tokens,
            "available_input_tokens": self.available_input_tokens,
            "effective_output_limit": self.effective_output_limit,
            "allocated_output_tokens": self.allocated_output_tokens,
            "input_within_budget": self.input_within_budget,
            "output_within_budget": self.output_within_budget,
            "within_budget": self.within_budget,
            "recommended_strategy": self.recommended_strategy,
            "reason": self.reason,
        }


class TokenBudgetManager:
    """Estimates input/output token budgets from blueprints and guards provider limits."""

    def __init__(self, config: TokenBudgetConfig | None = None) -> None:
        self.config = config or TokenBudgetConfig()

    def estimate_input_tokens(self, user_prompt: str, system_prompt: str = "") -> int:
        combined_len = len(system_prompt or "") + len(user_prompt or "")
        if combined_len == 0:
            return 0
        return max(1, int(math.ceil(combined_len / self.config.chars_per_token)))

    def compute_context_char_budget(self, remaining_prompt_chars: int) -> int:
        """Compute effective character budget for RAG reference context respecting context_token_budget."""
        token_cap_chars = int(self.config.context_token_budget * self.config.chars_per_token)
        if remaining_prompt_chars <= 0:
            return 1
        return max(1, min(int(remaining_prompt_chars), max(200, token_cap_chars)))

    def _extract_question_counts_and_sections(
        self,
        blueprint_or_spec: Any,
    ) -> tuple[dict[str, int], list[dict[str, Any]]]:
        counts: dict[str, int] = {
            "mcq": 0,
            "short": 0,
            "long": 0,
            "numerical": 0,
            "definition": 0,
            "fill_in_blank": 0,
        }
        sections_info: list[dict[str, Any]] = []

        sections = getattr(blueprint_or_spec, "sections", None)
        if sections is None and isinstance(blueprint_or_spec, Mapping):
            sections = blueprint_or_spec.get("section_blueprints") or blueprint_or_spec.get("sections")

        if isinstance(sections, Sequence) and not isinstance(sections, (str, bytes)) and len(sections) > 0:
            for sec in sections:
                sec_dict = sec.to_prompt_dict() if hasattr(sec, "to_prompt_dict") else (dict(sec) if isinstance(sec, Mapping) else {})
                sec_id = str(sec_dict.get("section_id") or "SEC")
                type_specs = sec_dict.get("question_type_specs") or []
                sec_q_total = 0
                for ts in type_specs:
                    qtype = str(ts.get("question_type") or "short").lower()
                    qcount = int(ts.get("question_count") or 0)
                    counts[qtype] = counts.get(qtype, 0) + max(0, qcount)
                    sec_q_total += max(0, qcount)
                sections_info.append(
                    {
                        "section_id": sec_id,
                        "section_title": str(sec_dict.get("section_title") or sec_id),
                        "question_count": sec_q_total,
                    }
                )
            return counts, sections_info

        # Fallback to flat spec counts
        if isinstance(blueprint_or_spec, Mapping):
            getter = blueprint_or_spec.get
        else:
            getter = lambda k, d=0: getattr(blueprint_or_spec, k, d)

        counts["mcq"] = int(getter("mcq_count", 0) or 0)
        counts["short"] = int(getter("short_question_count", 0) or 0)
        counts["long"] = int(getter("long_question_count", 0) or 0)
        counts["numerical"] = int(getter("numerical_count", 0) or 0)
        return counts, sections_info

    def estimate_output_requirement(self, blueprint_or_spec: Any) -> int:
        """Estimate required output tokens from question types, answer keys, and JSON contract."""
        counts, _ = self._extract_question_counts_and_sections(blueprint_or_spec)
        total_questions = sum(max(0, v) for v in counts.values())
        if total_questions <= 0:
            return self.config.min_output_tokens

        raw_est = _JSON_ENVELOPE_OVERHEAD_TOKENS
        for qtype, qcount in counts.items():
            if qcount <= 0:
                continue
            per_q = _PER_QUESTION_OUTPUT_TOKENS.get(qtype, 150) + _PER_QUESTION_ATTRIBUTION_AND_KEY_TOKENS
            raw_est += qcount * per_q
        return max(self.config.min_output_tokens, int(math.ceil(raw_est)))

    def recommend_section_generation_strategy(
        self,
        blueprint_or_spec: Any,
        *,
        effective_output_limit: int,
        estimated_output_tokens: int,
    ) -> str:
        """Suggest a safe blueprint-preserving strategy when a single call cannot fit token limits."""
        _, sections_info = self._extract_question_counts_and_sections(blueprint_or_spec)
        if len(sections_info) > 1:
            sec_labels = ", ".join(
                f"{s['section_id']} ({s['question_count']} Qs)" for s in sections_info
            )
            return (
                f"Estimated output (~{estimated_output_tokens} tokens) exceeds single-request limit ({effective_output_limit}). "
                f"Generate independent blueprint sections separately ({sec_labels}) or raise max_output_tokens "
                f"(up to model limit {self.config.model_output_limit}) without reducing required questions or answer keys."
            )
        return (
            f"Estimated output (~{estimated_output_tokens} tokens) exceeds single-request limit ({effective_output_limit}). "
            f"Split the examination into multiple independent sections or raise max_output_tokens "
            f"(up to model limit {self.config.model_output_limit}) while preserving all blueprint requirements."
        )

    def assess_budget(
        self,
        blueprint_or_spec: Any,
        *,
        user_prompt: str = "",
        system_prompt: str = "",
        requested_max_output_tokens: int | None = None,
    ) -> TokenBudgetAssessment:
        """Evaluate pre-flight input & output budgets and compute dynamic output token reservation."""
        est_input = self.estimate_input_tokens(user_prompt, system_prompt)
        est_output = self.estimate_output_requirement(blueprint_or_spec)

        char_derived_input_limit = max(
            1, int(self.config.max_input_chars / self.config.chars_per_token)
        )
        available_input = min(self.config.model_input_limit, char_derived_input_limit)
        if self.config.configured_max_input_tokens is not None:
            available_input = min(available_input, self.config.configured_max_input_tokens)

        eff_output_limit = min(self.config.configured_max_output_tokens, self.config.model_output_limit)
        if requested_max_output_tokens is not None:
            eff_output_limit = min(eff_output_limit, max(1, int(requested_max_output_tokens)))

        input_ok = est_input <= available_input
        output_ok = est_output <= eff_output_limit
        within_budget = input_ok and output_ok

        buffered_output = int(math.ceil(est_output * self.config.output_safety_multiplier)) + 256
        min_floor = min(eff_output_limit, self.config.min_output_tokens)
        allocated_output = min(eff_output_limit, max(min_floor, buffered_output))

        recommendation: str | None = None
        reason: str | None = None
        if not input_ok and not output_ok:
            reason = (
                f"Estimated input ({est_input} tokens > {available_input}) and output "
                f"({est_output} tokens > {eff_output_limit}) exceed configured token budgets."
            )
            recommendation = self.recommend_section_generation_strategy(
                blueprint_or_spec,
                effective_output_limit=eff_output_limit,
                estimated_output_tokens=est_output,
            )
        elif not input_ok:
            reason = (
                f"Estimated prompt input (~{est_input} tokens) exceeds available input budget ({available_input} tokens)."
            )
            recommendation = (
                "Reduce optional chapter breadth or supplementary chunk count, or increase "
                "LLM_CONTEXT_TOKEN_BUDGET / LLM_MAX_INPUT_CHARS while keeping mandatory syllabus rules."
            )
        elif not output_ok:
            reason = (
                f"Estimated output (~{est_output} tokens) exceeds effective output token limit ({eff_output_limit} tokens)."
            )
            recommendation = self.recommend_section_generation_strategy(
                blueprint_or_spec,
                effective_output_limit=eff_output_limit,
                estimated_output_tokens=est_output,
            )

        return TokenBudgetAssessment(
            estimated_input_tokens=est_input,
            estimated_output_tokens=est_output,
            available_input_tokens=available_input,
            effective_output_limit=eff_output_limit,
            allocated_output_tokens=allocated_output,
            input_within_budget=input_ok,
            output_within_budget=output_ok,
            within_budget=within_budget,
            recommended_strategy=recommendation,
            reason=reason,
        )


class TokenUsageLedger:
    """Stage-aware, deduplicated actual token usage collector for one generation_id."""

    def __init__(
        self,
        *,
        generation_id: str | None = None,
        config_id: int | None = None,
        provider: str = "",
        model: str = "",
        estimated_input_tokens: int | None = None,
        estimated_output_tokens: int | None = None,
        allocated_output_tokens: int | None = None,
        strategy_recommendation: str | None = None,
    ) -> None:
        self.generation_id: str = generation_id or uuid.uuid4().hex
        self.config_id = config_id
        self.provider = provider
        self.model = model
        self.estimated_input_tokens = estimated_input_tokens
        self.estimated_output_tokens = estimated_output_tokens
        self.allocated_output_tokens = allocated_output_tokens
        self.strategy_recommendation = strategy_recommendation
        self.created_at: str = _utc_now_iso()
        self.completed_at: str = self.created_at
        self.final_status: str = "in_progress"
        self.syllabus_status: str | None = None
        self.error_summary: str | None = None
        self.records: list[dict[str, Any]] = []
        self._seen_response_ids: set[int] = set()
        self._seen_record_keys: set[tuple[Any, ...]] = set()
        self._call_sequence: int = 0

    def _append_record(self, stage: str, raw_rec: Mapping[str, Any], estimated_input_tokens: int | None) -> bool:
        norm_stage = stage if stage in VALID_GENERATION_STAGES else "other"
        attempt_no = int(raw_rec.get("attempt_number") or 1)
        provider = str(raw_rec.get("provider") or self.provider or "unknown")
        model = str(raw_rec.get("model") or self.model or "unknown")
        req_id = raw_rec.get("provider_request_id")
        recorded_at = str(raw_rec.get("recorded_at") or _utc_now_iso())

        dedup_key = (
            norm_stage,
            attempt_no,
            provider,
            model,
            req_id,
            raw_rec.get("request_status"),
            raw_rec.get("http_status"),
            raw_rec.get("finish_reason"),
            raw_rec.get("prompt_tokens"),
            raw_rec.get("candidates_tokens"),
            raw_rec.get("thoughts_tokens"),
            raw_rec.get("total_tokens"),
            recorded_at,
        )
        if req_id and (norm_stage, req_id) in self._seen_record_keys:
            return False
        if dedup_key in self._seen_record_keys:
            return False
        if req_id:
            self._seen_record_keys.add((norm_stage, req_id))
        self._seen_record_keys.add(dedup_key)

        self._call_sequence += 1
        self.records.append(
            {
                "generation_id": self.generation_id,
                "call_sequence": self._call_sequence,
                "stage": norm_stage,
                "attempt_number": max(1, attempt_no),
                "provider": provider,
                "model": model,
                "provider_request_id": str(req_id) if req_id is not None else None,
                "http_status": raw_rec.get("http_status"),
                "finish_reason": raw_rec.get("finish_reason"),
                "request_status": str(raw_rec.get("request_status") or "unknown"),
                "estimated_input_tokens": (
                    estimated_input_tokens
                    if estimated_input_tokens is not None
                    else self.estimated_input_tokens
                ),
                "prompt_tokens": _optional_non_negative_int(raw_rec.get("prompt_tokens")),
                "candidates_tokens": _optional_non_negative_int(raw_rec.get("candidates_tokens")),
                "thoughts_tokens": _optional_non_negative_int(raw_rec.get("thoughts_tokens")),
                "total_tokens": _optional_non_negative_int(raw_rec.get("total_tokens")),
                "raw_output_chars": int(raw_rec.get("raw_output_chars") or 0),
                "error_code": raw_rec.get("error_code"),
                "recorded_at": recorded_at,
            }
        )
        return True

    def record_provider_response(
        self,
        stage: str,
        response: LLMGenerationResponse,
        *,
        estimated_input_tokens: int | None = None,
    ) -> int:
        """Record actual usage for an LLMGenerationResponse once; never double-counts."""
        obj_id = id(response)
        if obj_id in self._seen_response_ids:
            return 0
        self._seen_response_ids.add(obj_id)

        if self.provider != response.provider and response.provider:
            self.provider = response.provider
        if self.model != response.model and response.model:
            self.model = response.model

        added = 0
        if getattr(response, "attempt_records", None):
            for rec in response.attempt_records:
                if self._append_record(stage, rec, estimated_input_tokens):
                    added += 1
            return added

        # Single synthesized attempt record for simplified/stub BaseLLMProvider doubles
        u = response.usage or LLMUsage()
        synthetic = {
            "attempt_number": max(1, int(getattr(response, "attempts", 1) or 1)),
            "provider": response.provider,
            "model": response.model,
            "provider_request_id": getattr(response, "request_id", None),
            "http_status": getattr(response, "http_status", None),
            "finish_reason": response.finish_reason,
            "request_status": "success",
            "prompt_tokens": u.prompt_tokens,
            "candidates_tokens": u.completion_tokens,
            "thoughts_tokens": getattr(u, "thoughts_tokens", None),
            "total_tokens": u.total_tokens,
            "raw_output_chars": len(response.text or ""),
            "error_code": None,
            "recorded_at": getattr(response, "timestamp", None) or _utc_now_iso(),
        }
        if self._append_record(stage, synthetic, estimated_input_tokens):
            added += 1
        return added

    def record_provider_error(
        self,
        stage: str,
        exc: Exception,
        *,
        provider: str,
        model: str,
        estimated_input_tokens: int | None = None,
    ) -> int:
        """Record actual attempt telemetry attached to an LLMError without inventing missing counts."""
        obj_id = id(exc)
        if obj_id in self._seen_response_ids:
            return 0
        self._seen_response_ids.add(obj_id)

        details = getattr(exc, "details", None)
        details_map = details if isinstance(details, Mapping) else {}
        attempt_recs = details_map.get("attempt_records")
        added = 0
        if isinstance(attempt_recs, Sequence) and not isinstance(attempt_recs, (str, bytes)) and len(attempt_recs) > 0:
            for rec in attempt_recs:
                if isinstance(rec, Mapping) and self._append_record(stage, rec, estimated_input_tokens):
                    added += 1
            return added

        usage_raw = details_map.get("usage")
        usage_map = usage_raw if isinstance(usage_raw, Mapping) else {}
        fallback = {
            "attempt_number": int(details_map.get("attempts") or 1),
            "provider": str(details_map.get("provider") or provider),
            "model": str(details_map.get("model") or model),
            "provider_request_id": details_map.get("request_id"),
            "http_status": details_map.get("status_code"),
            "finish_reason": details_map.get("finish_reason"),
            "request_status": "truncated" if details_map.get("is_truncated") else "error",
            "prompt_tokens": usage_map.get("prompt_tokens"),
            "candidates_tokens": usage_map.get("completion_tokens"),
            "thoughts_tokens": usage_map.get("thoughts_tokens"),
            "total_tokens": usage_map.get("total_tokens"),
            "raw_output_chars": int(details_map.get("raw_length") or 0),
            "error_code": details_map.get("error_code") or getattr(exc, "error", None),
            "recorded_at": details_map.get("timestamp") or _utc_now_iso(),
        }
        if self._append_record(stage, fallback, estimated_input_tokens):
            added += 1
        return added

    def mark_last_record_validation_failed(self, error_code: str | None = None) -> None:
        """Annotate the most recent API call record when parsing passed but schema/blueprint failed."""
        if not self.records:
            return
        self.records[-1]["request_status"] = "validation_failed"
        if error_code:
            self.records[-1]["error_code"] = error_code

    def finalize(
        self,
        *,
        final_status: str,
        syllabus_status: str | None = None,
        error_summary: str | None = None,
    ) -> dict[str, Any]:
        self.final_status = final_status
        self.syllabus_status = syllabus_status
        self.error_summary = error_summary
        self.completed_at = _utc_now_iso()
        return self.summarize()

    def _sum_actual_field(self, field_name: str) -> int | None:
        vals = [rec[field_name] for rec in self.records if rec.get(field_name) is not None]
        return sum(vals) if vals else None

    def summarize(self) -> dict[str, Any]:
        """Return a clean summary separating estimated vs actual provider-reported usage."""
        actual_in = self._sum_actual_field("prompt_tokens")
        actual_out = self._sum_actual_field("candidates_tokens")
        actual_think = self._sum_actual_field("thoughts_tokens")
        actual_total = self._sum_actual_field("total_tokens")
        usage_available = any(
            val is not None for val in (actual_in, actual_out, actual_think, actual_total)
        )
        repair_stages = {"json_repair", "validation_retry", "blueprint_repair"}
        repair_attempts = sum(1 for rec in self.records if rec.get("stage") in repair_stages)

        by_stage: dict[str, dict[str, Any]] = {}
        for rec in self.records:
            st = rec["stage"]
            bucket = by_stage.setdefault(
                st,
                {
                    "api_calls": 0,
                    "actual_input_tokens": None,
                    "actual_output_tokens": None,
                    "thinking_tokens": None,
                    "total_tokens": None,
                },
            )
            bucket["api_calls"] += 1
            for src_key, dst_key in (
                ("prompt_tokens", "actual_input_tokens"),
                ("candidates_tokens", "actual_output_tokens"),
                ("thoughts_tokens", "thinking_tokens"),
                ("total_tokens", "total_tokens"),
            ):
                val = rec.get(src_key)
                if val is not None:
                    bucket[dst_key] = (bucket[dst_key] or 0) + val

        return {
            "generation_id": self.generation_id,
            "config_id": self.config_id,
            "provider": self.provider or None,
            "model": self.model or None,
            "final_status": self.final_status,
            "syllabus_status": self.syllabus_status,
            "total_api_calls": len(self.records),
            "repair_attempts": repair_attempts,
            "estimated": {
                "input_tokens": self.estimated_input_tokens,
                "output_tokens": self.estimated_output_tokens,
                "allocated_output_tokens": self.allocated_output_tokens,
            },
            "actual": {
                "input_tokens": actual_in,
                "output_tokens": actual_out,
                "thinking_tokens": actual_think,
                "total_tokens": actual_total,
                "usage_available": usage_available,
                "status": "available" if usage_available else "unavailable",
            },
            "strategy_recommendation": self.strategy_recommendation,
            "error_summary": self.error_summary,
            "by_stage": by_stage,
            "requests": [dict(rec) for rec in self.records],
            "created_at": self.created_at,
            "completed_at": self.completed_at,
        }


def save_usage_summary(conn: sqlite3.Connection, summary: Mapping[str, Any]) -> dict[str, Any]:
    """Persist a finalized generation token-usage summary and its request rows into SQLite."""
    out = dict(summary)
    if not out or not out.get("generation_id"):
        return out
    has_tables = bool(
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='exam_generations';"
        ).fetchone()
    )
    if not has_tables:
        logger.warning("Skipping token usage persistence: exam_generations table not found.")
        return out

    actual = out.get("actual") or {}
    estimated = out.get("estimated") or {}
    requests_list = out.get("requests") or []
    try:
        conn.execute(
            """
            INSERT INTO exam_generations (
                generation_id, config_id, provider, model, final_status, syllabus_status,
                estimated_input_tokens, estimated_output_tokens, allocated_output_tokens,
                total_api_calls, repair_attempts,
                actual_input_tokens, actual_output_tokens, thinking_tokens, provider_total_tokens,
                usage_available, strategy_recommendation, error_summary, created_at, completed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(generation_id) DO UPDATE SET
                provider = excluded.provider,
                model = excluded.model,
                final_status = excluded.final_status,
                syllabus_status = excluded.syllabus_status,
                estimated_input_tokens = excluded.estimated_input_tokens,
                estimated_output_tokens = excluded.estimated_output_tokens,
                allocated_output_tokens = excluded.allocated_output_tokens,
                total_api_calls = excluded.total_api_calls,
                repair_attempts = excluded.repair_attempts,
                actual_input_tokens = excluded.actual_input_tokens,
                actual_output_tokens = excluded.actual_output_tokens,
                thinking_tokens = excluded.thinking_tokens,
                provider_total_tokens = excluded.provider_total_tokens,
                usage_available = excluded.usage_available,
                strategy_recommendation = excluded.strategy_recommendation,
                error_summary = excluded.error_summary,
                completed_at = excluded.completed_at;
            """,
            (
                out["generation_id"],
                out.get("config_id"),
                out.get("provider"),
                out.get("model"),
                out.get("final_status") or "unknown",
                out.get("syllabus_status"),
                estimated.get("input_tokens"),
                estimated.get("output_tokens"),
                estimated.get("allocated_output_tokens"),
                int(out.get("total_api_calls") or 0),
                int(out.get("repair_attempts") or 0),
                actual.get("input_tokens"),
                actual.get("output_tokens"),
                actual.get("thinking_tokens"),
                actual.get("total_tokens"),
                1 if actual.get("usage_available") else 0,
                out.get("strategy_recommendation"),
                out.get("error_summary"),
                out.get("created_at") or _utc_now_iso(),
                out.get("completed_at") or _utc_now_iso(),
            ),
        )

        for rec in requests_list:
            conn.execute(
                """
                INSERT OR IGNORE INTO llm_usage_records (
                    generation_id, call_sequence, stage, attempt_number,
                    provider, model, provider_request_id, http_status, finish_reason,
                    request_status, estimated_input_tokens,
                    prompt_tokens, candidates_tokens, thoughts_tokens, total_tokens,
                    raw_output_chars, error_code, recorded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    rec["generation_id"],
                    rec["call_sequence"],
                    rec["stage"],
                    rec["attempt_number"],
                    rec["provider"],
                    rec["model"],
                    rec.get("provider_request_id"),
                    rec.get("http_status"),
                    rec.get("finish_reason"),
                    rec["request_status"],
                    rec.get("estimated_input_tokens"),
                    rec.get("prompt_tokens"),
                    rec.get("candidates_tokens"),
                    rec.get("thoughts_tokens"),
                    rec.get("total_tokens"),
                    int(rec.get("raw_output_chars") or 0),
                    rec.get("error_code"),
                    rec["recorded_at"],
                ),
            )
        conn.commit()
    except sqlite3.Error as exc:
        logger.warning("Failed to persist token usage record generation_id=%s: %s", out.get("generation_id"), exc)
    return out


def save_generation_usage(conn: sqlite3.Connection, ledger: TokenUsageLedger) -> dict[str, Any]:
    """Persist generation summary and per-request token usage logs into SQLite idempotently."""
    return save_usage_summary(conn, ledger.summarize())


def get_generation_usage(conn: sqlite3.Connection, generation_id: str) -> dict[str, Any] | None:
    """Fetch a stored generation usage summary and its individual API request records."""
    row = conn.execute(
        "SELECT * FROM exam_generations WHERE generation_id = ?;",
        (str(generation_id),),
    ).fetchone()
    if row is None:
        return None
    item = dict(row)
    req_rows = conn.execute(
        "SELECT * FROM llm_usage_records WHERE generation_id = ? ORDER BY call_sequence ASC;",
        (str(generation_id),),
    ).fetchall()
    return {
        "generation_id": item["generation_id"],
        "config_id": item["config_id"],
        "provider": item["provider"],
        "model": item["model"],
        "final_status": item["final_status"],
        "syllabus_status": item["syllabus_status"],
        "total_api_calls": item["total_api_calls"],
        "repair_attempts": item["repair_attempts"],
        "estimated": {
            "input_tokens": item["estimated_input_tokens"],
            "output_tokens": item["estimated_output_tokens"],
            "allocated_output_tokens": item["allocated_output_tokens"],
        },
        "actual": {
            "input_tokens": item["actual_input_tokens"],
            "output_tokens": item["actual_output_tokens"],
            "thinking_tokens": item["thinking_tokens"],
            "total_tokens": item["provider_total_tokens"],
            "usage_available": bool(item["usage_available"]),
            "status": "available" if item["usage_available"] else "unavailable",
        },
        "strategy_recommendation": item["strategy_recommendation"],
        "error_summary": item["error_summary"],
        "created_at": item["created_at"],
        "completed_at": item["completed_at"],
        "requests": [dict(r) for r in req_rows],
    }


def list_generation_usages(conn: sqlite3.Connection, *, limit: int = 25) -> list[dict[str, Any]]:
    """Return recent generation token-usage summaries ordered newest first."""
    safe_limit = max(1, min(100, int(limit)))
    rows = conn.execute(
        """
        SELECT generation_id, config_id, provider, model, final_status, syllabus_status,
               estimated_input_tokens, estimated_output_tokens, allocated_output_tokens,
               total_api_calls, repair_attempts,
               actual_input_tokens, actual_output_tokens, thinking_tokens, provider_total_tokens,
               usage_available, created_at, completed_at
        FROM exam_generations
        ORDER BY created_at DESC, rowid DESC
        LIMIT ?;
        """,
        (safe_limit,),
    ).fetchall()
    return [dict(r) for r in rows]
