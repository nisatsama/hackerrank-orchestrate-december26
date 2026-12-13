from typing import Any, Callable, Dict, List, Optional, Tuple


class MultiProviderLLMClient:
    """
    Explicit multi-provider router (e.g. Groq -> Gemini or Gemini -> Groq).
    Records exact provider_used and model_used; never mislabels providers or silently succeeds.
    """

    def __init__(
        self,
        primary_client: Any,
        fallback_client: Optional[Any] = None,
        primary_provider: str = "groq",
        fallback_provider: str = "google-gemini",
    ):
        self.primary_client = primary_client
        self.fallback_client = fallback_client
        self.primary_provider = primary_provider
        self.fallback_provider = fallback_provider

    def run_agent_loop(
        self,
        request_summary: Dict[str, Any],
        callable_map: Dict[str, Callable],
        validator_fn: Optional[Callable[[Dict[str, Any]], List[str]]] = None,
        max_tool_turns: int = 5,
    ) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], str, str, str]:
        """Returns (decision, trajectory, status_tag, model_used, provider_used)."""
        dec, traj, st, mu = self.primary_client.run_agent_loop(
            request_summary, callable_map, validator_fn=validator_fn, max_tool_turns=max_tool_turns
        )
        if dec is not None:
            return dec, traj, st, mu, self.primary_provider

        # Explicit provider fallback only when primary failed on API/quota/availability
        if self.fallback_client is not None and (st.startswith("llm_error") or st == "no_api_key"):
            traj.append({
                "turn": "provider_fallback",
                "from_provider": self.primary_provider,
                "to_provider": self.fallback_provider,
                "reason": st[:120],
            })
            dec2, traj2, st2, mu2 = self.fallback_client.run_agent_loop(
                request_summary, callable_map, validator_fn=validator_fn, max_tool_turns=max_tool_turns
            )
            full_traj = traj + traj2
            return dec2, full_traj, st2, mu2, self.fallback_provider

        return dec, traj, st, mu, self.primary_provider
