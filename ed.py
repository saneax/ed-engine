"""
ED — Editorial Director
Main agent loop. Receives a seed video + angle, orchestrates the full pipeline.

Usage:
    python ed.py https://youtube.com/watch?v=VIDEO_ID --angle "article angle"

Or as module:
    from ed import ED
    ed = ED()
    result = ed.process("https://youtube.com/watch?v=...", angle="...")
"""

import argparse
import logging
import sys
import time
from pathlib import Path
from datetime import datetime, timezone

from modules.store import Store
from modules.transcribe import Transcriber
from modules.research import Researcher
from modules.draft import Drafter
from modules.verify import Verifier
from modules.publish import Publisher

logger = logging.getLogger("ed")


class ED:
    """Editorial Director — the main agent."""

    def __init__(self, config_path: str | None = None):
        self.config = self._load_config(config_path)
        self._setup_logging()

        # Initialize modules
        self.store = Store(self.config)
        self.transcriber = Transcriber(self.config)
        self.researcher = Researcher(self.config)
        self.drafter = Drafter(self.config)
        self.verifier = Verifier(self.config)
        self.publisher = Publisher(self.config)

        logger.info("🦅 ED initialized and ready.")

    def _load_config(self, config_path: str | None) -> dict:
        """Load config from YAML, merging env vars."""
        import yaml
        import os

        default_path = Path(__file__).parent / "ed_config.yaml"
        path = Path(config_path) if config_path else default_path

        if not path.exists():
            logger.warning(f"Config not found at {path}, using defaults.")
            config = {}
        else:
            with open(path) as f:
                config = yaml.safe_load(f)

        # Merge environment variables
        config.setdefault("ollama", {})
        config["ollama"].setdefault("base_url",
            os.getenv("OLLAMA_URL", "http://localhost:11434"))
        config["ollama"].setdefault("draft_model",
            os.getenv("ED_DRAFT_MODEL", "nemotron-3-super"))
        config["ollama"].setdefault("fast_model",
            os.getenv("ED_FAST_MODEL", "llama3.2:3b"))

        config.setdefault("supabase", {})
        config["supabase"].setdefault("url", os.getenv("SUPABASE_URL", ""))
        config["supabase"].setdefault("anon_key", os.getenv("SUPABASE_ANON_KEY", ""))

        config.setdefault("publishing", {})
        config["publishing"].setdefault("auto_publish_threshold", 0.85)
        config["publishing"].setdefault("notify_threshold", 0.60)

        config.setdefault("paths", {})
        base = Path(__file__).parent
        config["paths"].setdefault("data_dir", str(base / "data"))
        config["paths"].setdefault("transcripts_dir", str(base / "data" / "transcripts"))
        config["paths"].setdefault("db_path", str(base / "data" / "ed.db"))

        return config

    def _setup_logging(self):
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )

    def process(
        self,
        youtube_url: str,
        angle: str | None = None,
        force_publish: bool = False,
    ) -> dict:
        """
        Run the full ED pipeline on a seed video.

        Args:
            youtube_url: YouTube video URL to use as seed.
            angle: Optional direction/angle for the article.
            force_publish: Bypass confidence checks and publish immediately.

        Returns:
            dict with keys: article_id, title, slug, status, confidence, url
        """
        started_at = time.time()
        video_id = self._extract_video_id(youtube_url)

        # Create article record
        article = self.store.create_article(
            seed_video_id=video_id,
            seed_video_url=youtube_url,
            angle=angle or "",
        )
        article_id = article["id"]
        logger.info(f"📄 Article {article_id} created — seed: {video_id}")

        # ── Stage 1: Transcribe ──────────────────────────────────
        self._log_activity(article_id, "transcribe_start", f"Video: {video_id}")
        transcript = self.transcriber.transcribe(youtube_url)
        self.store.update_article(article_id, transcript_text=transcript)
        self._log_activity(article_id, "transcribe_done",
            f"{len(transcript)} chars transcribed")

        # ── Stage 2: Research ─────────────────────────────────────
        self._log_activity(article_id, "research_start")
        research_data = self.researcher.gather(
            transcript=transcript,
            seed_video_id=video_id,
            angle=angle,
            seed_url=youtube_url,
        )
        for src in research_data.get("sources", []):
            self.store.add_source(article_id, src)
        self._log_activity(article_id, "research_done",
            f"{len(research_data.get('sources', []))} sources gathered")

        # ── Stage 3: Draft ────────────────────────────────────────
        self._log_activity(article_id, "draft_start")
        draft = self.drafter.generate(
            transcript=transcript,
            seed_url=youtube_url,
            research=research_data,
            angle=angle,
        )
        title = draft.get("title", "Untitled")
        slug = draft.get("slug", "")
        body = draft.get("body_md", "")
        self.store.update_article(article_id, title=title, slug=slug, body_md=body)
        self._log_activity(article_id, "draft_done",
            f"Title: {title} ({len(body)} chars)")

        # ── Stage 4: Verify ───────────────────────────────────────
        self._log_activity(article_id, "verify_start")
        verification = self.verifier.check(
            article_body=body,
            sources=research_data.get("sources", []),
            transcript=transcript,
        )
        confidence = verification.get("confidence", 0.5)
        claims = verification.get("claims", [])
        for claim in claims:
            self.store.add_claim(article_id, claim)
        self.store.update_article(article_id, confidence=confidence)
        self._log_activity(article_id, "verify_done",
            f"Confidence: {confidence:.2f}, {len(claims)} claims checked")

        # ── Stage 5: Decide ───────────────────────────────────────
        threshold_auto = self.config["publishing"]["auto_publish_threshold"]
        threshold_notify = self.config["publishing"]["notify_threshold"]

        if force_publish or confidence >= threshold_auto:
            decision = "publish"
        elif confidence >= threshold_notify:
            decision = "publish_notify"
        else:
            decision = "escalate"

        self._log_activity(article_id, "decision", decision)

        # ── Stage 6: Publish (or Escalate) ────────────────────────
        result = {
            "article_id": article_id,
            "title": title,
            "slug": slug,
            "confidence": confidence,
            "decision": decision,
            "url": None,
        }

        if decision in ("publish", "publish_notify"):
            self._log_activity(article_id, "publish_start")
            url = self.publisher.push(
                slug=slug,
                title=title,
                body_md=body,
                sources=research_data.get("sources", []),
                confidence=confidence,
                seed_url=youtube_url,
            )
            self.store.update_article(article_id,
                status="published",
                published_at=datetime.now(timezone.utc).isoformat(),
            )
            result["status"] = "published"
            result["url"] = url
            self._log_activity(article_id, "publish_done", f"URL: {url}")
        else:
            self.store.update_article(article_id,
                status="review",
                review_required=1,
            )
            result["status"] = "review"
            self._log_activity(article_id, "escalate",
                f"Confidence {confidence:.2f} below threshold {threshold_notify}")

        elapsed = time.time() - started_at
        logger.info(f"✅ ED pipeline complete for {article_id} "
            f"— decision: {decision}, elapsed: {elapsed:.1f}s")

        return result

    def _extract_video_id(self, url: str) -> str:
        """Extract YouTube video ID from various URL formats."""
        import re
        patterns = [
            r"(?:v=|/v/|youtu\.be/)([a-zA-Z0-9_-]{11})",
            r"(?:embed/)([a-zA-Z0-9_-]{11})",
        ]
        for pat in patterns:
            m = re.search(pat, url)
            if m:
                return m.group(1)
        # If it's already just an ID
        if re.match(r"^[a-zA-Z0-9_-]{11}$", url):
            return url
        raise ValueError(f"Cannot extract video ID from URL: {url}")

    def _log_activity(self, article_id: str, action: str, detail: str = ""):
        self.store.log_activity(article_id, action, detail)


def main():
    parser = argparse.ArgumentParser(
        description="ED — Editorial Director. Turn YouTube seeds into news articles."
    )
    parser.add_argument("url", help="YouTube video URL (seed)")
    parser.add_argument("--angle", "-a", help="Article angle/direction")
    parser.add_argument("--force", "-f", action="store_true",
        help="Force publish, bypass confidence check")
    parser.add_argument("--config", "-c", help="Config file path")
    parser.add_argument("--verbose", "-v", action="store_true",
        help="Verbose output")

    args = parser.parse_args()

    if args.verbose:
        logging.getLogger("ed").setLevel(logging.DEBUG)

    ed = ED(config_path=args.config)
    result = ed.process(args.url, angle=args.angle, force_publish=args.force)

    # Print result summary
    print(f"\n{'='*60}")
    print(f"  Article ID:  {result['article_id']}")
    print(f"  Title:       {result['title']}")
    print(f"  Confidence:  {result['confidence']:.2f}")
    print(f"  Decision:    {result['decision']}")
    print(f"  Status:      {result['status']}")
    if result['url']:
        print(f"  URL:         {result['url']}")
    print(f"{'='*60}")

    if result["decision"] == "escalate":
        print("\n⚠️  This article needs your review before publishing.")
        sys.exit(2)
    elif result["decision"] == "publish_notify":
        print("\n📢 Published with notification — confidence moderate.")
        sys.exit(0)
    else:
        print(f"\n✅ Published: {result['url']}")
        sys.exit(0)


if __name__ == "__main__":
    main()
