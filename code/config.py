import os
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
DATASET_DIR = ROOT_DIR / "dataset"
CODE_DIR = ROOT_DIR / "code"


def _load_dotenv(env_path: Path) -> None:
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v


_load_dotenv(ROOT_DIR / ".env")

MARKETING_REQUESTS_CSV = DATASET_DIR / "marketing_requests.csv"
SAMPLE_MARKETING_REQUESTS_CSV = DATASET_DIR / "sample_marketing_requests.csv"
SAMPLE_OUTPUT_CSV = DATASET_DIR / "sample_output.csv"
CAMPAIGN_BRIEFS_DIR = DATASET_DIR / "campaign_briefs"
MEDIA_DIR = DATASET_DIR / "media"

OUTPUT_CSV = ROOT_DIR / "output.csv"
EVALUATION_DIR = CODE_DIR / "evaluation"
EVALUATION_MD = EVALUATION_DIR / "evaluation.md"
USAGE_REPORT_MD = EVALUATION_DIR / "usage_report.md"

OUTPUT_COLUMNS = [
    "case_id",
    "allocations_json",
    "unallocated_budget_usd",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
    "rationale",
]

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash")
GEMINI_FALLBACK_MODEL = os.environ.get("GEMINI_FALLBACK_MODEL", "gemini-3.5-flash-lite")
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")
GROQ_MODEL = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")
LLM_PRIMARY_PROVIDER = os.environ.get("LLM_PRIMARY_PROVIDER", "groq" if GROQ_API_KEY else "google-gemini")
LLM_ENABLED = os.environ.get("LLM_ENABLED", "false").lower() in ("1", "true", "yes")
LLM_TIMEOUT_SECONDS = float(os.environ.get("LLM_TIMEOUT_SECONDS", "30"))
LLM_MAX_RETRIES = int(os.environ.get("LLM_MAX_RETRIES", "3"))
LLM_TRACK_USAGE = os.environ.get("LLM_TRACK_USAGE", "true").lower() in ("1", "true", "yes")
LLM_CACHE_FILE = CODE_DIR / "agent" / ".llm_cache.jsonl"
