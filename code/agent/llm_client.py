import hashlib
import json
import random
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from pydantic import BaseModel, Field

import config
from agent.usage_tracker import UsageTracker


class ScopeRef(BaseModel):
    scope_id: str


class AllocationItem(BaseModel):
    ad_variant_id: str
    scope: ScopeRef
    allocation_usd: float


class CreativeRecItem(BaseModel):
    ad_variant_id: Optional[str] = None
    element: str = "creative"
    proposed_change: str = ""
    reference: Optional[str] = None
    source_id: Optional[str] = None
    reason: Optional[str] = None


class ComparisonItem(BaseModel):
    status: str = "proposed"
    comparison_id: Optional[str] = None
    arms: List[str] = Field(default_factory=list)
    varied: List[str] = Field(default_factory=list)
    held_fixed: List[str] = Field(default_factory=list)
    finding: Optional[str] = None
    decision_rule: Optional[str] = None
    estimated_cost_usd: Optional[float] = None
    available_for_test_usd: Optional[float] = None
    fits_budget: Optional[bool] = None
    fits_deadline: Optional[bool] = None


class EvidenceRefItem(BaseModel):
    source_id: str
    detail: str = ""


class AgentDecisionOutput(BaseModel):
    allocations: List[AllocationItem] = Field(default_factory=list)
    unallocated_budget_usd: float
    creative_recommendations: List[CreativeRecItem] = Field(default_factory=list)
    comparisons: List[ComparisonItem] = Field(default_factory=list)
    uncertainties: List[str] = Field(default_factory=list)
    evidence_refs: List[EvidenceRefItem] = Field(default_factory=list)
    rationale: str


class GeminiLLMClient:
    """Multi-turn Google Gen AI SDK client with real function calling, structured JSON, cache, and explicit fallback."""

    PROMPT_VERSION = "v3_batched"

    def __init__(
        self,
        api_key: str = config.GEMINI_API_KEY,
        model: str = config.GEMINI_MODEL,
        fallback_model: str = config.GEMINI_FALLBACK_MODEL,
        timeout_seconds: float = config.LLM_TIMEOUT_SECONDS,
        max_retries: int = config.LLM_MAX_RETRIES,
        cache_file: Path = config.LLM_CACHE_FILE,
        usage_tracker: Optional[UsageTracker] = None,
    ):
        self.api_key = api_key
        self.model = model
        self.fallback_model = fallback_model
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.cache_file = cache_file
        self.usage_tracker = usage_tracker
        self._prompt_template = (
            Path(__file__).resolve().parent / "prompts" / "campaign_reasoning.txt"
        ).read_text(encoding="utf-8")
        self._cache: Dict[str, Dict[str, Any]] = {}
        self._cache_lock = threading.Lock()
        self._primary_consecutive_failures = 0
        self._primary_cooldown_remaining = 0
        self._load_cache()
        self._client = None

    def _get_client(self):
        if self._client is None:
            from google import genai
            from google.genai import types

            self._client = genai.Client(
                api_key=self.api_key,
                http_options=types.HttpOptions(timeout=int(self.timeout_seconds * 1000)),
            )
        return self._client

    def _load_cache(self) -> None:
        if not self.cache_file.exists():
            return
        for line in self.cache_file.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
                self._cache[rec["key"]] = rec["payload"]
            except Exception:
                continue

    def _save_cache_entry(self, key: str, payload: Dict[str, Any]) -> None:
        with self._cache_lock:
            self.cache_file.parent.mkdir(parents=True, exist_ok=True)
            with open(self.cache_file, "a", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps({"key": key, "payload": payload}, ensure_ascii=False) + "\n")

    def _make_cache_key(self, request_summary: Dict[str, Any]) -> str:
        payload = json.dumps(
            {"model": self.model, "prompt_version": self.PROMPT_VERSION, "req": request_summary},
            sort_keys=True,
            ensure_ascii=False,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def _extract_http_code(self, exc: Exception) -> str:
        s = str(exc)
        m = re.search(r"\b(429|500|502|503|504|400|401|403|404)\b", s)
        return m.group(1) if m else "unknown"

    def _extract_retry_after(self, exc: Exception) -> Optional[float]:
        s = str(exc)
        m = re.search(r"retry[- ]?(?:in|after)[:\s]+(\d+(?:\.\d+)?)\s*s", s, re.I)
        return float(m.group(1)) if m else None

    def _is_retryable_capacity_error(self, exc: Exception) -> bool:
        s = str(exc).lower()
        return any(k in s for k in ("429", "503", "504", "unavailable", "deadline", "resource_exhausted", "quota"))

    def _call_with_retry(self, model_name: str, contents: Any, gen_config: Any) -> Tuple[Any, str]:
        client = self._get_client()
        last_err = None
        # Primary model: 1 attempt (fast failover on 503/504); Fallback model: up to 5 attempts with 429 backoff
        effective_retries = 1 if model_name == self.model else max(5, self.max_retries)
        for attempt in range(effective_retries):
            try:
                time.sleep(0.25)
                resp = client.models.generate_content(
                    model=model_name, contents=contents, config=gen_config
                )
                um = getattr(resp, "usage_metadata", None)
                in_tok = int(getattr(um, "prompt_token_count", 0) or 0)
                out_tok = int(getattr(um, "candidates_token_count", 0) or 0)
                if self.usage_tracker:
                    self.usage_tracker.record_llm_call(model_name, in_tok, out_tok, success=True)
                return resp, model_name
            except Exception as exc:
                last_err = exc
                if self.usage_tracker:
                    self.usage_tracker.record_llm_call(model_name, 0, 0, success=False)
                if attempt + 1 < effective_retries and self._is_retryable_capacity_error(exc):
                    if self.usage_tracker:
                        self.usage_tracker.record_retry()
                    retry_after = self._extract_retry_after(exc)
                    if retry_after is not None:
                        delay = min(retry_after + random.uniform(0.5, 1.5), 35.0)
                    else:
                        base = 3.0 if "429" in str(exc) else 1.5
                        delay = min((base * (2 ** attempt)) * random.uniform(0.75, 1.25), 30.0)
                    time.sleep(delay)
                elif attempt + 1 >= effective_retries:
                    break
        raise last_err

    def _call_with_model_fallback(
        self, contents: Any, gen_config: Any, active_model: Optional[str] = None, trajectory: Optional[List[Dict[str, Any]]] = None
    ) -> Tuple[Any, str]:
        target = active_model or self.model
        if target == self.model and self._primary_cooldown_remaining > 0 and self.fallback_model:
            self._primary_cooldown_remaining -= 1
            if trajectory is not None:
                trajectory.append({
                    "turn": "model_fallback",
                    "from_model": self.model,
                    "to_model": self.fallback_model,
                    "reason": "primary_capacity_cooldown",
                })
            return self._call_with_retry(self.fallback_model, contents, gen_config)
        try:
            res = self._call_with_retry(target, contents, gen_config)
            if target == self.model:
                self._primary_consecutive_failures = 0
            return res
        except Exception as primary_exc:
            if target == self.model and self.fallback_model and self.fallback_model != self.model:
                if self._is_retryable_capacity_error(primary_exc):
                    self._primary_consecutive_failures += 1
                    if self._primary_consecutive_failures >= 3:
                        self._primary_cooldown_remaining = 10
                    if trajectory is not None:
                        trajectory.append({
                            "turn": "model_fallback",
                            "from_model": self.model,
                            "to_model": self.fallback_model,
                            "reason": f"{type(primary_exc).__name__}:{self._extract_http_code(primary_exc)}",
                        })
                    return self._call_with_retry(self.fallback_model, contents, gen_config)
            raise primary_exc

    def run_agent_loop(
        self,
        request_summary: Dict[str, Any],
        callable_map: Dict[str, Callable],
        validator_fn: Optional[Callable[[Dict[str, Any]], List[str]]] = None,
        max_tool_turns: int = 8,
    ) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], str, str]:
        """
        Execute multi-turn Gemini function-calling loop, then structured JSON decision + optional 1-turn constraint correction.
        Returns (decision_dict_or_None, trajectory, status_tag, model_used).
        """
        if not self.api_key:
            return None, [], "no_api_key", "none"

        cache_key = self._make_cache_key(request_summary)
        if cache_key in self._cache:
            if self.usage_tracker:
                self.usage_tracker.record_cache_hit()
            c = self._cache[cache_key]
            return c["decision"], c["trajectory"], "cache_hit", c["model_used"]

        from google.genai import types

        tool_fns = list(callable_map.values())
        tool_config = types.GenerateContentConfig(
            tools=tool_fns,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            temperature=0.1,
        )

        initial_prompt = (
            self._prompt_template
            + "\n\nCLIENT REQUEST (JSON):\n"
            + json.dumps(request_summary, ensure_ascii=False, separators=(",", ":"))
            + "\n\nStart by calling the tools needed to investigate this request."
        )

        contents: List[Any] = [types.Content(role="user", parts=[types.Part.from_text(text=initial_prompt)])]
        trajectory: List[Dict[str, Any]] = []
        model_used = self.model
        direct_decision = None
        final_resp_text = ""
        seen_tool_calls: Dict[str, str] = {}

        try:
            for turn in range(1, max_tool_turns + 1):
                resp, model_used = self._call_with_model_fallback(contents, tool_config, active_model=model_used, trajectory=trajectory)
                fcs = getattr(resp, "function_calls", None) or []
                if not fcs:
                    if resp.candidates:
                        contents.append(resp.candidates[0].content)
                    txt = (getattr(resp, "text", None) or "").strip()
                    if txt.startswith("```"):
                        txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.S).strip()
                    if txt.startswith("{"):
                        try:
                            direct_decision = AgentDecisionOutput.model_validate_json(txt).model_dump()
                            final_resp_text = txt
                        except Exception:
                            direct_decision = None
                    break

                contents.append(resp.candidates[0].content)
                fn_response_parts = []
                for fc in fcs:
                    fn_name = fc.name
                    fn_args = dict(fc.args or {})
                    if self.usage_tracker:
                        self.usage_tracker.record_tool_call()
                    fn = callable_map.get(fn_name)
                    dedup_key = f"{fn_name}:{json.dumps(fn_args, sort_keys=True)}"
                    if fn is None:
                        res_str = json.dumps({"error": f"Unknown tool {fn_name}"})
                    elif dedup_key in seen_tool_calls:
                        res_str = seen_tool_calls[dedup_key]
                    else:
                        try:
                            res_str = fn(**fn_args)
                            seen_tool_calls[dedup_key] = res_str
                        except Exception as tex:
                            res_str = json.dumps({"error": f"{type(tex).__name__}: {tex}"})
                    trajectory.append({
                        "turn": turn,
                        "tool": fn_name,
                        "args": fn_args,
                        "result_preview": res_str[:240],
                    })
                    fn_response_parts.append(
                        types.Part.from_function_response(name=fn_name, response={"result": res_str})
                    )
                contents.append(types.Content(role="user", parts=fn_response_parts))

            json_cfg = types.GenerateContentConfig(
                temperature=0.0,
                response_mime_type="application/json",
                response_schema=AgentDecisionOutput,
            )
            if direct_decision is not None:
                decision = direct_decision
            else:
                contents.append(types.Content(
                    role="user",
                    parts=[types.Part.from_text(
                        text="Now output the final decision strictly matching the AgentDecisionOutput JSON schema."
                    )],
                ))
                final_resp, model_used = self._call_with_model_fallback(contents, json_cfg, active_model=model_used, trajectory=trajectory)
                final_resp_text = final_resp.text
                decision = json.loads(final_resp_text)

            # Hard-constraint validation & up to 2 correction turns
            if validator_fn is not None:
                for corr_idx in range(2):
                    errs = validator_fn(decision)
                    if not errs:
                        break
                    trajectory.append({"turn": f"validation_reject_{corr_idx + 1}", "errors": errs})
                    contents.append(types.Content(role="model", parts=[types.Part.from_text(text=final_resp_text)]))
                    contents.append(types.Content(
                        role="user",
                        parts=[types.Part.from_text(
                            text="Your decision violated hard constraints: "
                            + "; ".join(errs)
                            + ". Fix ALL violations (do not exceed any scope max_spend_usd or ad_limit) and return valid AgentDecisionOutput JSON."
                        )],
                    ))
                    final_resp, model_used = self._call_with_model_fallback(contents, json_cfg, active_model=model_used, trajectory=trajectory)
                    decision = json.loads(final_resp.text)
                else:
                    errs_final = validator_fn(decision)
                    if errs_final:
                        trajectory.append({"turn": "correction_failed", "errors": errs_final})
                        return None, trajectory, f"constraint_fallback:{';'.join(errs_final[:2])}", model_used

            self._cache[cache_key] = {"decision": decision, "trajectory": trajectory, "model_used": model_used}
            self._save_cache_entry(cache_key, self._cache[cache_key])
            return decision, trajectory, "llm_ok", model_used

        except Exception as exc:
            code = self._extract_http_code(exc)
            return None, trajectory, f"llm_error:{type(exc).__name__}:{code}:{str(exc)[:120]}", model_used
