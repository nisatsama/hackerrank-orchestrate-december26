import hashlib
import inspect
import json
import random
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
import requests

import config
from agent.llm_client import AgentDecisionOutput
from agent.usage_tracker import UsageTracker


def _fn_to_openai_tool(name: str, fn: Callable) -> Dict[str, Any]:
    sig = inspect.signature(fn)
    props = {}
    req = []
    type_map = {str: "string", int: "integer", float: "number", bool: "boolean"}
    for pname, param in sig.parameters.items():
        ann = param.annotation
        jtype = type_map.get(ann, "string")
        props[pname] = {"type": jtype}
        if param.default is inspect.Parameter.empty:
            req.append(pname)
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": (inspect.getdoc(fn) or name).splitlines()[0][:70],
            "parameters": {"type": "object", "properties": props, "required": req},
        },
    }


def _parse_reset_seconds(val: str) -> Optional[float]:
    if not val:
        return None
    total = 0.0
    m_min = re.search(r"(\d+(?:\.\d+)?)m", val)
    m_sec = re.search(r"(\d+(?:\.\d+)?)s", val)
    if m_min:
        total += float(m_min.group(1)) * 60.0
    if m_sec:
        total += float(m_sec.group(1))
    return total if total > 0 else None


class GroqLLMClient:
    """OpenAI-compatible Groq Free Tier client with tool calling, JSON mode, TPM pacing, and cache."""

    PROVIDER_NAME = "groq"
    PROMPT_VERSION = "v6_compact"
    API_URL = "https://api.groq.com/openai/v1/chat/completions"

    def __init__(
        self,
        api_key: str = config.GROQ_API_KEY,
        model: str = config.GROQ_MODEL,
        timeout_seconds: float = config.LLM_TIMEOUT_SECONDS,
        max_retries: int = 5,
        cache_file: Path = config.LLM_CACHE_FILE,
        usage_tracker: Optional[UsageTracker] = None,
    ):
        self.api_key = api_key
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.cache_file = cache_file
        self.usage_tracker = usage_tracker
        self._prompt_template = (
            Path(__file__).resolve().parent / "prompts" / "campaign_reasoning.txt"
        ).read_text(encoding="utf-8")
        self._cache: Dict[str, Dict[str, Any]] = {}
        self._cache_lock = threading.Lock()
        self._load_cache()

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
            {
                "provider": self.PROVIDER_NAME,
                "model": self.model,
                "prompt_version": self.PROMPT_VERSION,
                "req": request_summary,
            },
            sort_keys=True,
            ensure_ascii=False,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def _post_chat(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        last_err = None
        for attempt in range(self.max_retries):
            try:
                resp = requests.post(
                    self.API_URL, headers=headers, json=payload, timeout=self.timeout_seconds
                )
                if resp.status_code == 200:
                    data = resp.json()
                    u = data.get("usage") or {}
                    in_tok = int(u.get("prompt_tokens") or 0)
                    out_tok = int(u.get("completion_tokens") or 0)
                    if self.usage_tracker:
                        self.usage_tracker.record_llm_call(
                            self.model, in_tok, out_tok, success=True, provider=self.PROVIDER_NAME
                        )
                    # Gentle TPM pacing if remaining tokens are low (<2500 on 8000 TPM free tier)
                    rem_tok = resp.headers.get("x-ratelimit-remaining-tokens")
                    reset_tok = _parse_reset_seconds(resp.headers.get("x-ratelimit-reset-tokens", ""))
                    if rem_tok is not None and int(rem_tok) < 2500 and reset_tok:
                        time.sleep(min(reset_tok + 0.5, 25.0))
                    return data

                if self.usage_tracker:
                    self.usage_tracker.record_llm_call(
                        self.model, 0, 0, success=False, provider=self.PROVIDER_NAME
                    )
                last_err = RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
                if resp.status_code in (429, 500, 502, 503, 504) and attempt + 1 < self.max_retries:
                    if self.usage_tracker:
                        self.usage_tracker.record_retry()
                    ra = resp.headers.get("retry-after")
                    reset_t = _parse_reset_seconds(resp.headers.get("x-ratelimit-reset-tokens", ""))
                    if ra:
                        delay = min(float(ra) + random.uniform(0.5, 1.5), 45.0)
                    elif reset_t and resp.status_code == 429:
                        delay = min(reset_t + random.uniform(0.5, 1.5), 45.0)
                    else:
                        delay = min((2.5 * (2 ** attempt)) * random.uniform(0.75, 1.25), 30.0)
                    time.sleep(delay)
                    continue
                raise last_err
            except requests.RequestException as exc:
                last_err = exc
                if self.usage_tracker:
                    self.usage_tracker.record_llm_call(
                        self.model, 0, 0, success=False, provider=self.PROVIDER_NAME
                    )
                if attempt + 1 < self.max_retries:
                    if self.usage_tracker:
                        self.usage_tracker.record_retry()
                    time.sleep(min(2.0 * (2 ** attempt), 20.0))
        raise last_err

    def run_agent_loop(
        self,
        request_summary: Dict[str, Any],
        callable_map: Dict[str, Callable],
        validator_fn: Optional[Callable[[Dict[str, Any]], List[str]]] = None,
        max_tool_turns: int = 5,
    ) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], str, str]:
        if not self.api_key:
            return None, [], "no_api_key", "none"

        cache_key = self._make_cache_key(request_summary)
        if cache_key in self._cache:
            if self.usage_tracker:
                self.usage_tracker.record_cache_hit()
            c = self._cache[cache_key]
            return c["decision"], c["trajectory"], "cache_hit", c["model_used"]

        openai_tools = [_fn_to_openai_tool(name, fn) for name, fn in callable_map.items()]
        system_msg = (
            self._prompt_template
            + "\nJSON keys: allocations ([{ad_variant_id,scope:{scope_id},allocation_usd}]), "
            + "unallocated_budget_usd, creative_recommendations ([{ad_variant_id,element,proposed_change,reference,source_id,reason}]), "
            + "comparisons ([{status,comparison_id,arms,varied,held_fixed,finding,decision_rule,estimated_cost_usd,available_for_test_usd,fits_budget,fits_deadline}]), "
            + "uncertainties, evidence_refs ([{source_id,detail}]), rationale. Do not call any JSON schema name as a tool."
        )
        messages: List[Dict[str, Any]] = [
            {"role": "system", "content": system_msg},
            {
                "role": "user",
                "content": "CLIENT REQUEST (JSON):\n"
                + json.dumps(request_summary, ensure_ascii=False, separators=(",", ":"))
                + "\n\nCall `get_case_evidence_bundle` first (and any additional tools needed), then return final JSON.",
            },
        ]

        trajectory: List[Dict[str, Any]] = []
        seen_tool_calls: Dict[str, str] = {}
        direct_decision = None
        final_text = ""

        try:
            for turn in range(1, max_tool_turns + 1):
                req_payload = {
                    "model": self.model,
                    "messages": messages,
                    "tools": openai_tools,
                    "tool_choice": "auto",
                    "temperature": 0.1,
                }
                if "gpt-oss" in self.model:
                    req_payload["reasoning_effort"] = "low"
                try:
                    data = self._post_chat(req_payload)
                except Exception as tex:
                    # If model tried to call a non-tool like AgentDecisionOutput, break to JSON mode
                    if "Tool call validation failed" in str(tex) and turn > 1:
                        break
                    raise tex
                msg = data["choices"][0]["message"]
                tcs = msg.get("tool_calls") or []
                if not tcs:
                    txt = (msg.get("content") or "").strip()
                    if txt.startswith("```"):
                        txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.S).strip()
                    elif "{" in txt and "}" in txt:
                        txt = txt[txt.find("{"):txt.rfind("}") + 1]
                    if txt.startswith("{"):
                        try:
                            direct_decision = AgentDecisionOutput.model_validate_json(txt).model_dump()
                            final_text = txt
                        except Exception:
                            direct_decision = None
                    messages.append({"role": "assistant", "content": msg.get("content") or ""})
                    break

                messages.append({
                    "role": "assistant",
                    "content": msg.get("content"),
                    "tool_calls": tcs,
                })
                for tc in tcs:
                    fn_name = tc["function"]["name"]
                    try:
                        fn_args = json.loads(tc["function"].get("arguments") or "{}")
                    except Exception:
                        fn_args = {}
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
                    messages.append({
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "content": res_str,
                    })

            if direct_decision is not None:
                decision = direct_decision
            else:
                messages.append({
                    "role": "user",
                    "content": "Output ONLY valid JSON matching AgentDecisionOutput schema.",
                })
                j_payload = {
                    "model": self.model,
                    "messages": messages,
                    "response_format": {"type": "json_object"},
                    "temperature": 0.0,
                }
                if "gpt-oss" in self.model:
                    j_payload["reasoning_effort"] = "low"
                jdata = self._post_chat(j_payload)
                final_text = jdata["choices"][0]["message"]["content"]
                decision = AgentDecisionOutput.model_validate_json(final_text).model_dump()

            if validator_fn is not None:
                for corr_idx in range(2):
                    errs = validator_fn(decision)
                    if not errs:
                        break
                    trajectory.append({"turn": f"validation_reject_{corr_idx + 1}", "errors": errs})
                    messages.append({"role": "assistant", "content": final_text})
                    messages.append({
                        "role": "user",
                        "content": "Your decision violated hard constraints: "
                        + "; ".join(errs)
                        + ". Fix ALL violations and return valid AgentDecisionOutput JSON.",
                    })
                    c_payload = {
                        "model": self.model,
                        "messages": messages,
                        "response_format": {"type": "json_object"},
                        "temperature": 0.0,
                    }
                    if "gpt-oss" in self.model:
                        c_payload["reasoning_effort"] = "low"
                    cdata = self._post_chat(c_payload)
                    final_text = cdata["choices"][0]["message"]["content"]
                    decision = AgentDecisionOutput.model_validate_json(final_text).model_dump()
                else:
                    errs_final = validator_fn(decision)
                    if errs_final:
                        trajectory.append({"turn": "correction_failed", "errors": errs_final})
                        return None, trajectory, f"constraint_fallback:{';'.join(errs_final[:2])}", self.model

            self._cache[cache_key] = {
                "decision": decision,
                "trajectory": trajectory,
                "model_used": self.model,
                "provider_used": self.PROVIDER_NAME,
            }
            self._save_cache_entry(cache_key, self._cache[cache_key])
            return decision, trajectory, "llm_ok", self.model

        except Exception as exc:
            m = re.search(r"HTTP (\d{3})", str(exc))
            code = m.group(1) if m else "unknown"
            return None, trajectory, f"llm_error:{type(exc).__name__}:{code}:{str(exc)[:120]}", self.model
