import hashlib
import json
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field

import config
from agent.usage_tracker import UsageTracker
from analytics.creative_inspector import _ms_to_ts


class VisualObservation(BaseModel):
    timestamp_or_region: str
    observable_detail: str


class MediaInspectionSchema(BaseModel):
    direct_observations: List[VisualObservation] = Field(default_factory=list)
    visible_text: List[str] = Field(default_factory=list)
    interpretations: List[str] = Field(default_factory=list)
    limitations: List[str] = Field(default_factory=list)


class MultimodalCreativeInspector:
    """
    Selective Gemini Vision inspector for campaign JPGs and timestamped MP4 frames.
    Separates direct visual observations from interpretations and caches by asset hash.
    """

    CACHE_FILE = config.CODE_DIR / "agent" / ".media_cache.jsonl"

    def __init__(
        self,
        api_key: str = config.GEMINI_API_KEY,
        model: str = "gemini-3.5-flash",
        fallback_model: str = "gemini-3.5-flash-lite",
        usage_tracker: Optional[UsageTracker] = None,
    ):
        self.api_key = api_key
        self.model = model
        self.fallback_model = fallback_model
        self.usage_tracker = usage_tracker
        self._cache: Dict[str, Dict[str, Any]] = {}
        self._load_cache()
        self._client = None

    def _get_client(self):
        if self._client is None:
            from google import genai
            from google.genai import types

            self._client = genai.Client(
                api_key=self.api_key,
                http_options=types.HttpOptions(timeout=int(config.LLM_TIMEOUT_SECONDS * 1000)),
            )
        return self._client

    def _load_cache(self) -> None:
        if not self.CACHE_FILE.exists():
            return
        for line in self.CACHE_FILE.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
                self._cache[rec["key"]] = rec["result"]
            except Exception:
                continue

    def _save_cache(self, key: str, result: Dict[str, Any]) -> None:
        self.CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(self.CACHE_FILE, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps({"key": key, "result": result}, ensure_ascii=False) + "\n")

    def _extract_video_frames(
        self, video_path: Path, segment_timestamps_ms: Optional[List[int]] = None
    ) -> List[Dict[str, Any]]:
        """Extract timestamped JPEG frames from MP4 using ffmpeg."""
        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            return []

        ts_ms_list = segment_timestamps_ms or [500, 3500, 6500]
        # Deduplicate and limit to at most 4 representative frames
        seen = set()
        unique_ts = []
        for t in ts_ms_list:
            t_clamped = max(0, int(t))
            if t_clamped not in seen:
                seen.add(t_clamped)
                unique_ts.append(t_clamped)
            if len(unique_ts) >= 4:
                break

        frames = []
        with tempfile.TemporaryDirectory() as tmpdir:
            for idx, t_ms in enumerate(unique_ts):
                sec = t_ms / 1000.0
                out_jpg = Path(tmpdir) / f"frame_{idx}.jpg"
                cmd = [
                    ffmpeg_bin,
                    "-y",
                    "-ss",
                    f"{sec:.3f}",
                    "-i",
                    str(video_path),
                    "-frames:v",
                    "1",
                    "-q:v",
                    "4",
                    str(out_jpg),
                ]
                proc = subprocess.run(cmd, capture_output=True, text=True)
                if proc.returncode == 0 and out_jpg.exists() and out_jpg.stat().st_size > 0:
                    frames.append({
                        "timestamp": _ms_to_ts(t_ms),
                        "timestamp_ms": t_ms,
                        "bytes": out_jpg.read_bytes(),
                    })
        return frames

    def inspect_asset(
        self,
        ad_id: str,
        media_path: str,
        segment_timestamps_ms: Optional[List[int]] = None,
    ) -> Dict[str, Any]:
        """Inspect a JPG or MP4 creative asset and return grounded observations."""
        if not media_path:
            return {
                "ad_id": ad_id,
                "media_path": media_path,
                "status": "unavailable",
                "limitations": ["Text-only ad; no media_path attached."],
            }

        full_path = config.DATASET_DIR / media_path
        if not full_path.exists():
            return {
                "ad_id": ad_id,
                "media_path": media_path,
                "status": "unavailable",
                "limitations": [f"Media file not found at {media_path}."],
            }

        ext = full_path.suffix.lower()
        if ext not in (".jpg", ".jpeg", ".png", ".mp4"):
            return {
                "ad_id": ad_id,
                "media_path": media_path,
                "status": "unsupported",
                "limitations": [f"Unsupported media format: {ext}"],
            }

        cache_key = hashlib.sha256(
            json.dumps({
                "ad_id": ad_id,
                "media_path": media_path,
                "ts": segment_timestamps_ms or [],
                "model": self.model,
            }, sort_keys=True).encode("utf-8")
        ).hexdigest()

        if cache_key in self._cache:
            if self.usage_tracker:
                self.usage_tracker.record_multimodal_cache_hit()
            return self._cache[cache_key]

        if not self.api_key:
            return {
                "ad_id": ad_id,
                "media_path": media_path,
                "status": "unavailable",
                "limitations": ["GEMINI_API_KEY not configured for multimodal inspection."],
            }

        from google.genai import types

        parts: List[Any] = []
        extracted_timestamps: List[str] = []

        if ext in (".jpg", ".jpeg", ".png"):
            mime = "image/png" if ext == ".png" else "image/jpeg"
            parts.append(types.Part.from_bytes(data=full_path.read_bytes(), mime_type=mime))
            parts.append(
                "Inspect this campaign image. In `direct_observations`, list ONLY concrete visual elements "
                "(people, objects, product, setting, layout) with `timestamp_or_region` (e.g. 'center', 'foreground'). "
                "In `visible_text`, list exact readable text/CTAs. In `interpretations`, briefly note creative strengths/weaknesses. "
                "Never invent details not visible."
            )
        else:
            frames = self._extract_video_frames(full_path, segment_timestamps_ms)
            if not frames:
                return {
                    "ad_id": ad_id,
                    "media_path": media_path,
                    "status": "unavailable",
                    "limitations": [f"Could not extract video frames from {media_path}."],
                }
            for fr in frames:
                extracted_timestamps.append(fr["timestamp"])
                parts.append(types.Part.from_text(text=f"Frame at timestamp {fr['timestamp']}:"))
                parts.append(types.Part.from_bytes(data=fr["bytes"], mime_type="image/jpeg"))
            parts.append(
                "Inspect these timestamped video frames. In `direct_observations`, cite the exact `timestamp_or_region` "
                "(e.g. '00:03') for each observable visual detail. In `visible_text`, list exact on-screen text. "
                "In `interpretations`, note pacing/opening hook implications. Never invent timestamps or details."
            )

        client = self._get_client()
        t0 = time.perf_counter()
        model_used = self.model
        try:
            resp = client.models.generate_content(
                model=self.model,
                contents=parts,
                config=types.GenerateContentConfig(
                    temperature=0.0,
                    response_mime_type="application/json",
                    response_schema=MediaInspectionSchema,
                ),
            )
        except Exception as exc:
            err_s = str(exc).lower()
            if self.fallback_model and any(c in err_s for c in ("503", "504", "429", "unavailable", "deadline")):
                model_used = self.fallback_model
                resp = client.models.generate_content(
                    model=self.fallback_model,
                    contents=parts,
                    config=types.GenerateContentConfig(
                        temperature=0.0,
                        response_mime_type="application/json",
                        response_schema=MediaInspectionSchema,
                    ),
                )
            else:
                dt_ms = (time.perf_counter() - t0) * 1000.0
                if self.usage_tracker:
                    self.usage_tracker.record_multimodal_call(self.model, 0, 0, dt_ms, success=False)
                return {
                    "ad_id": ad_id,
                    "media_path": media_path,
                    "status": "error",
                    "limitations": [f"Multimodal inspection failed: {type(exc).__name__}"],
                }

        dt_ms = (time.perf_counter() - t0) * 1000.0
        um = getattr(resp, "usage_metadata", None)
        in_tok = int(getattr(um, "prompt_token_count", 0) or 0)
        out_tok = int(getattr(um, "candidates_token_count", 0) or 0)
        if self.usage_tracker:
            self.usage_tracker.record_multimodal_call(model_used, in_tok, out_tok, dt_ms, success=True)

        parsed = json.loads(resp.text)
        result = {
            "ad_id": ad_id,
            "media_path": media_path,
            "media_type": "video_frames" if ext == ".mp4" else "image",
            "inspected_timestamps": extracted_timestamps,
            "model_used": model_used,
            "status": "inspected",
            **parsed,
        }
        self._cache[cache_key] = result
        self._save_cache(cache_key, result)
        return result
