"""
Research module — Multi-source search: YouTube, Twitter/X, web, blogs.

Uses: yt-dlp (YouTube search), LogosLinter (X/Twitter), Brave Search (web).
Falls back gracefully when any source is unavailable.
"""

import logging
import asyncio
from typing import Optional

logger = logging.getLogger("ed.research")


class Researcher:
    """Gathers supporting sources from multiple platforms."""

    def __init__(self, config: dict):
        self.config = config
        self.ollama_url = config["ollama"]["base_url"]
        self.fast_model = config["ollama"]["fast_model"]
        self.max_videos = config.get("research", {}).get("max_research_videos", 5)
        self.max_web = config.get("research", {}).get("max_web_sources", 10)

    def gather(
        self,
        transcript: str,
        seed_video_id: str,
        angle: Optional[str] = None,
        seed_url: str = "",
    ) -> dict:
        """
        Gather research from all available sources.

        Returns:
            {
                "sources": [ {url, source_type, title, excerpt, credibility_score}, ... ],
                "queries_used": [...],
                "summary": "research summary text"
            }
        """
        # Step 1: Generate research queries from transcript
        queries = self._generate_queries(transcript, angle)
        logger.info(f"Research queries: {queries}")

        sources = []

        # Step 2: Search YouTube for related videos
        yt_sources = self._search_youtube(queries, exclude_id=seed_video_id)
        sources.extend(yt_sources)
        logger.info(f"YouTube: {len(yt_sources)} related videos found")

        # Step 3: Search web
        web_sources = self._search_web(queries)
        sources.extend(web_sources)
        logger.info(f"Web: {len(web_sources)} sources found")

        # Step 4: Search X/Twitter (if LogosLinter available)
        # twitter_sources = self._search_twitter(queries)
        # sources.extend(twitter_sources)

        return {
            "sources": sources,
            "queries_used": queries,
            "summary": self._summarize_research(sources),
        }

    def _generate_queries(self, transcript: str, angle: Optional[str] = None) -> list[str]:
        """
        Use a fast LLM call to generate targeted search queries from the transcript.
        Falls back to keyword extraction if LLM is unavailable.
        """
        prompt = self._build_query_prompt(transcript, angle)

        try:
            import httpx
            response = httpx.post(
                f"{self.ollama_url}/api/generate",
                json={
                    "model": self.fast_model,
                    "prompt": prompt,
                    "stream": False,
                    "options": {"num_predict": 200, "temperature": 0.3},
                },
                timeout=30.0,
            )
            if response.status_code == 200:
                text = response.json().get("response", "")
                queries = [q.strip() for q in text.strip().split("\n") if q.strip()]
                return queries[:5]  # Max 5 queries
            else:
                logger.warning(f"LLM query generation failed: {response.status_code}")
        except Exception as e:
            logger.warning(f"LLM unavailable for query generation: {e}")

        # Fallback: keyword-based queries
        return self._fallback_queries(transcript, angle)

    def _build_query_prompt(self, transcript: str, angle: Optional[str]) -> str:
        """Build the prompt for research query generation."""
        # Truncate transcript if too long
        snippet = transcript[:4000] if len(transcript) > 4000 else transcript
        angle_line = f"\nArticle angle: {angle}" if angle else ""

        return f"""You are a research assistant for a news editor. From the transcript below, generate 3-5 search queries to find supporting or contrasting sources. Each query on its own line. Be specific.

Transcript:
{snippet}
{angle_line}

Search queries:"""

    def _fallback_queries(self, transcript: str, angle: Optional[str] = None) -> list[str]:
        """Extract keyword-based queries without LLM."""
        import re
        words = re.findall(r'\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,3}\b', transcript[:2000])
        # De-duplicate, keep unique phrases
        seen = set()
        unique = []
        for w in words:
            if w.lower() not in seen and len(w) > 5:
                seen.add(w.lower())
                unique.append(w)
        queries = unique[:5]
        if angle:
            queries.insert(0, angle)
        return queries if queries else ["latest news"]

    def _search_youtube(self, queries: list[str], exclude_id: str = "") -> list[dict]:
        """Search YouTube for related videos using yt-dlp."""
        sources = []
        # Use the first 2 queries to avoid flooding
        for query in queries[:2]:
            try:
                results = self._yt_search(query, max_results=3, exclude_id=exclude_id)
                sources.extend(results)
            except Exception as e:
                logger.warning(f"YouTube search failed for '{query}': {e}")
        return sources

    def _yt_search(self, query: str, max_results: int = 3, exclude_id: str = "") -> list[dict]:
        """Perform a yt-dlp search and extract video metadata."""
        import yt_dlp

        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "extract_flat": True,
            "force_generic_extractor": False,
        }

        search_query = f"ytsearch{max_results + 1}:{query}"
        sources = []

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(search_query, download=False)
                entries = info.get("entries", [])
                for entry in entries:
                    if not entry:
                        continue
                    vid = entry.get("id", "")
                    if vid == exclude_id:
                        continue
                    sources.append({
                        "url": f"https://youtube.com/watch?v={vid}",
                        "source_type": "youtube",
                        "title": entry.get("title", "")[:200],
                        "excerpt": (entry.get("description", "") or "")[:500],
                        "credibility_score": 0.6,  # YouTube videos: moderate
                    })
                    if len(sources) >= max_results:
                        break
        except Exception as e:
            logger.warning(f"yt-dlp search error: {e}")

        return sources

    def _search_web(self, queries: list[str]) -> list[dict]:
        """
        Search the web using Brave Search API.
        Falls back to a placeholder if no API key configured.
        """
        import os

        api_key = os.getenv("BRAVE_API_KEY", "")
        if not api_key:
            logger.info("Brave API key not configured — skipping web search.")
            return []

        sources = []
        for query in queries[:2]:
            try:
                import httpx
                response = httpx.get(
                    "https://api.search.brave.com/res/v1/web/search",
                    params={"q": query, "count": 5},
                    headers={
                        "Accept": "application/json",
                        "Accept-Encoding": "gzip",
                        "X-Subscription-Token": api_key,
                    },
                    timeout=15.0,
                )
                if response.status_code == 200:
                    data = response.json()
                    for result in (data.get("web", {}).get("results", []) or [])[:5]:
                        sources.append({
                            "url": result.get("url", ""),
                            "source_type": "web",
                            "title": result.get("title", "")[:200],
                            "excerpt": result.get("description", "")[:500],
                            "credibility_score": 0.7,  # Web sources: moderate-high
                        })
            except Exception as e:
                logger.warning(f"Web search failed for '{query}': {e}")

        return sources[:self.max_web]

    def _search_twitter(self, queries: list[str]) -> list[dict]:
        """
        Search X/Twitter using LogosLinter scraper.
        Placeholder — integrate with your existing scraper.
        """
        # TODO: Integrate with LogosLinter
        # For now, return empty — add LogosLinter integration later
        logger.debug("Twitter search: LogosLinter integration TBD")
        return []

    def _summarize_research(self, sources: list[dict]) -> str:
        """Create a brief summary of gathered research."""
        if not sources:
            return "No additional sources found."

        by_type = {}
        for s in sources:
            t = s.get("source_type", "unknown")
            by_type.setdefault(t, []).append(s)

        lines = []
        for stype, items in by_type.items():
            lines.append(f"- {stype}: {len(items)} source(s)")
            for item in items[:3]:
                title = item.get("title", "Untitled")[:80]
                lines.append(f"  - {title}")

        return "\n".join(lines)
