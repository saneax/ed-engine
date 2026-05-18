"""
Draft module — Generate the article from transcript + research using Ollama LLM.

ED's voice is injected via the SOUL.md profile as the system prompt.
"""

import logging
from pathlib import Path
from typing import Optional

logger = logging.getLogger("ed.draft")


class Drafter:
    """Generates article drafts using Ollama with ED's persona."""

    def __init__(self, config: dict):
        self.ollama_url = config["ollama"]["base_url"]
        self.model = config["ollama"]["draft_model"]
        self.ed_soul = self._load_soul()

    def _load_soul(self) -> str:
        """Load ED's SOUL.md as the system prompt."""
        soul_path = Path(__file__).parent.parent / "SOUL.md"
        if soul_path.exists():
            return soul_path.read_text()
        logger.warning("SOUL.md not found — ED will run without personality.")
        return "You are an AI news editor. Write analytical, opinionated articles."

    def generate(
        self,
        transcript: str,
        seed_url: str,
        research: dict,
        angle: Optional[str] = None,
    ) -> dict:
        """
        Generate an article draft.

        Returns:
            {
                "title": str,
                "slug": str,
                "body_md": str,
                "summary": str
            }
        """
        logger.info("Generating article draft...")

        # Build context
        context = self._build_context(transcript, seed_url, research, angle)

        # Generate article
        body_md = self._call_llm(context)

        # Extract title and slug
        title = self._extract_title(body_md, seed_url, angle)
        slug = self._generate_slug(title)

        return {
            "title": title,
            "slug": slug,
            "body_md": body_md,
            "summary": body_md[:300] + "..." if len(body_md) > 300 else body_md,
        }

    def _build_context(
        self,
        transcript: str,
        seed_url: str,
        research: dict,
        angle: Optional[str] = None,
    ) -> str:
        """Build the full context prompt for article generation."""
        # Truncate transcript for context window
        transcript_snippet = transcript[:8000] if len(transcript) > 8000 else transcript

        # Format sources
        sources_text = ""
        for i, src in enumerate(research.get("sources", [])[:10], 1):
            sources_text += (
                f"Source {i}: {src.get('title', 'Untitled')}\n"
                f"  URL: {src.get('url', '')}\n"
                f"  Type: {src.get('source_type', '')}\n"
                f"  Excerpt: {src.get('excerpt', '')[:300]}\n\n"
            )

        angle_line = f"\nArticle direction from saneax: {angle}\n" if angle else ""
        research_summary = research.get("summary", "No additional sources found.")

        return f"""## Seed Video Transcript
Source: {seed_url}

{transcript_snippet}

## Research Summary
{research_summary}

## Additional Sources
{sources_text}
{angle_line}
## Task
Write a full news article based on the seed video above. Your article must be:

1. **Analytical and opinionated** — take a clear position. Don't just report.
2. **Written in ED's voice** — see your system prompt for your persona.
3. **Well-sourced** — cite the seed video and any relevant research sources.
4. **Structured** — use a clear headline, sections, and a strong conclusion.
5. **Ready to publish** — include a title (as H1), all sections, and a "Sources" section at the end.

Format the article in Markdown. Do NOT include YAML frontmatter.

Begin now:"""

    def _call_llm(self, prompt: str) -> str:
        """Call Ollama with ED's system prompt."""
        import httpx

        try:
            response = httpx.post(
                f"{self.ollama_url}/api/generate",
                json={
                    "model": self.model,
                    "system": self.ed_soul,
                    "prompt": prompt,
                    "stream": False,
                    "options": {
                        "num_predict": 4096,
                        "temperature": 0.7,
                        "top_p": 0.9,
                    },
                },
                timeout=180.0,  # 3 min for long articles
            )
            if response.status_code == 200:
                text = response.json().get("response", "")
                logger.info(f"Article generated: {len(text)} chars")
                return text
            else:
                logger.error(f"LLM call failed: {response.status_code} {response.text[:200]}")
        except Exception as e:
            logger.error(f"LLM call exception: {e}")
            raise RuntimeError(f"Failed to generate article: {e}")

    def _extract_title(self, body: str, seed_url: str, angle: Optional[str] = None) -> str:
        """Extract or generate the article title."""
        # Try to find the first H1
        for line in body.split("\n"):
            if line.startswith("# "):
                return line[2:].strip()

        # Fallback: use angle or generate from first line
        if angle:
            return angle[:120]
        first_line = body.strip().split("\n")[0]
        return first_line[:120] if first_line else "Untitled Article"

    def _generate_slug(self, title: str) -> str:
        """Generate a URL-friendly slug from the title."""
        import re
        slug = title.lower()
        slug = re.sub(r'[^a-z0-9\s-]', '', slug)
        slug = re.sub(r'[\s_]+', '-', slug)
        slug = re.sub(r'-+', '-', slug)
        return slug.strip('-')[:100]
