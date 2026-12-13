import re
from pathlib import Path
from typing import Dict, Optional
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config


class BriefRetriever:
    """Loads and caches campaign briefs keyed by campaign_id."""

    def __init__(self, briefs_dir: Path = config.CAMPAIGN_BRIEFS_DIR):
        self.briefs_dir = briefs_dir
        self._briefs: Dict[str, Dict] = {}
        self._load_all()

    def _load_all(self) -> None:
        if not self.briefs_dir.exists():
            return
        for path in sorted(self.briefs_dir.glob("*.md")):
            text = path.read_text(encoding="utf-8")
            m = re.search(r"`(campaign_\d+)`", text)
            if not m:
                continue
            cid = m.group(1)
            title_m = re.match(r"^#\s+(.+)$", text, re.MULTILINE)
            title = title_m.group(1).strip() if title_m else path.stem
            self._briefs[cid] = {
                "campaign_id": cid,
                "source_id": cid,
                "file_path": str(path),
                "title": title,
                "raw_text": text,
            }

    def get_brief(self, campaign_id: str) -> Optional[Dict]:
        return self._briefs.get(campaign_id)
