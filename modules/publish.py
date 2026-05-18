"""
Publish module — Push article to the static site repo.

Two modes:
  1. Git mode (default): clones repo, writes article, commits, pushes
  2. Local mode: writes directly to a local directory (when ED runs on the same host)

Publishes:
  1. Article markdown → {content_dir}/{slug}.md
  2. Updates {content_dir}/index.json with the new article entry
"""

import json
import logging
import tempfile
import subprocess
import os
from pathlib import Path

logger = logging.getLogger("ed.publish")


class Publisher:
    """Publishes articles to the news portal."""

    def __init__(self, config: dict):
        self.site_repo = config.get("publishing", {}).get(
            "site_repo",
            "git@github.com:saneax/news.saneax.in.git",
        )
        self.site_branch = config.get("publishing", {}).get("site_branch", "main")
        self.content_dir = config.get("publishing", {}).get(
            "content_dir", "src/content"
        )
        # Local path mode: if set, write directly to this directory instead of git
        self.local_path = config.get("publishing", {}).get("local_path", "")

    def push(
        self,
        slug: str,
        title: str,
        body_md: str,
        sources: list[dict],
        confidence: float,
        seed_url: str,
    ) -> str:
        """Publish the article. Returns the public URL."""
        if self.local_path:
            return self._push_local(slug, title, body_md, sources, confidence, seed_url)
        return self._push_git(slug, title, body_md, sources, confidence, seed_url)

    def _push_local(
        self,
        slug: str,
        title: str,
        body_md: str,
        sources: list[dict],
        confidence: float,
        seed_url: str,
    ) -> str:
        """Write directly to a local directory."""
        base = Path(self.local_path)
        content_dir = base / self.content_dir
        content_dir.mkdir(parents=True, exist_ok=True)

        # Write article body
        article_path = content_dir / f"{slug}.md"
        article_path.write_text(body_md)
        logger.info(f"Article body written: {article_path}")

        # Update index
        self._update_index(content_dir, slug, title, sources, confidence, seed_url)

        # Rebuild Docker image
        logger.info("Rebuilding Docker image...")
        self._run(["podman-compose", "up", "-d", "--build"], cwd=str(base))

        domain = "news.saneax.in"
        url = f"https://{domain}/#{slug}"
        logger.info(f"✅ Published (local): {url}")
        return url

    def _push_git(
        self,
        slug: str,
        title: str,
        body_md: str,
        sources: list[dict],
        confidence: float,
        seed_url: str,
    ) -> str:
        """Clone, write, commit, push via git."""
        with tempfile.TemporaryDirectory(prefix="ed-publish-") as tmp:
            repo_dir = Path(tmp) / "site"

            # Clone
            logger.info(f"Cloning site repo: {self.site_repo}")
            self._run(["git", "clone", "--depth", "1",
                "--branch", self.site_branch,
                self.site_repo, str(repo_dir)], cwd=tmp)

            content_dir = repo_dir / self.content_dir
            content_dir.mkdir(parents=True, exist_ok=True)

            # Write article body
            article_path = content_dir / f"{slug}.md"
            article_path.write_text(body_md)
            logger.info(f"Article body written: {article_path}")

            # Update index
            self._update_index(content_dir, slug, title, sources, confidence, seed_url)

            # Git add, commit, push
            relative_md = f"{self.content_dir}/{slug}.md"
            relative_index = f"{self.content_dir}/index.json"
            self._run(["git", "add", relative_md, relative_index],
                cwd=str(repo_dir))
            self._run(["git", "-c", "user.name=ED",
                "-c", "user.email=ed@news.saneax.in",
                "commit", "-m",
                f"Publish: {title[:72]}"],
                cwd=str(repo_dir))
            self._run(["git", "push", "origin", self.site_branch],
                cwd=str(repo_dir))

        domain = "news.saneax.in"
        url = f"https://{domain}/#{slug}"
        logger.info(f"✅ Published (git): {url}")
        return url

    def _update_index(self, content_dir: Path, slug: str, title: str,
                       sources: list[dict], confidence: float, seed_url: str):
        """Update the article index JSON."""
        index_path = content_dir / "index.json"
        index = []
        if index_path.exists():
            try:
                index = json.loads(index_path.read_text())
            except json.JSONDecodeError:
                index = []

        source_urls = [s.get("url", "") for s in sources]
        entry = {
            "slug": slug,
            "title": title,
            "publishedAt": self._now_iso(),
            "confidence": round(confidence, 2),
            "seedVideo": seed_url,
            "sources": source_urls,
        }

        existing_idx = next((i for i, a in enumerate(index) if a.get("slug") == slug), None)
        if existing_idx is not None:
            index[existing_idx] = entry
            logger.info(f"Updated existing entry in index: {slug}")
        else:
            index.append(entry)
            logger.info(f"Added new entry to index: {slug}")

        index_path.write_text(json.dumps(index, indent=2) + "\n")

    def _run(self, cmd: list[str], cwd: str = ".") -> str:
        """Run a shell command, raise on failure."""
        result = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
        if result.returncode != 0:
            logger.error(f"Command failed: {' '.join(cmd)}\n{result.stderr}")
            raise RuntimeError(f"Command failed: {' '.join(cmd)}")
        return result.stdout.strip()

    def _now_iso(self) -> str:
        from datetime import datetime, timezone
        return datetime.now(timezone.utc).isoformat()
