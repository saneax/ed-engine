"""
Verification module — Fact-check claims in the article against sources.
Produces a confidence score that determines publish vs. escalate.
"""

import logging
from typing import Optional

logger = logging.getLogger("ed.verify")


class Verifier:
    """Checks article claims against sources and computes confidence score."""

    def __init__(self, config: dict):
        self.ollama_url = config["ollama"]["base_url"]
        self.model = config["ollama"]["draft_model"]  # Use quality model

    def check(
        self,
        article_body: str,
        sources: list[dict],
        transcript: str,
    ) -> dict:
        """
        Verify the article and compute confidence.

        Returns:
            {
                "confidence": float (0.0–1.0),
                "claims": [
                    {
                        "claim_text": str,
                        "source_url": str,
                        "confidence": float,
                        "verified": bool
                    }, ...
                ],
                "issues": [str, ...],
                "summary": str
            }
        """
        logger.info("Verifying article claims...")

        # Step 1: Extract claims from the article
        claims_text = self._extract_claims(article_body, sources, transcript)

        # Step 2: Parse claims and compute aggregate confidence
        parsed = self._parse_verification_result(claims_text)

        logger.info(f"Verification: confidence={parsed['confidence']:.2f}, "
            f"{len(parsed['claims'])} claims, {len(parsed['issues'])} issues")

        return parsed

    def _extract_claims(
        self,
        article_body: str,
        sources: list[dict],
        transcript: str,
    ) -> str:
        """Use LLM to extract and verify factual claims."""
        # Build source context
        sources_text = ""
        for i, src in enumerate(sources[:10], 1):
            sources_text += (
                f"[{i}] {src.get('title', 'Untitled')}\n"
                f"    URL: {src.get('url', '')}\n"
                f"    Type: {src.get('source_type', '')}\n"
                f"    Excerpt: {src.get('excerpt', '')[:300]}\n\n"
            )

        prompt = f"""Analyze the article below and verify its factual claims against the provided sources and transcript.

## Article
{article_body[:6000]}

## Sources
{sources_text}

## Seed Transcript
{transcript[:3000]}

## Instructions
1. Extract each factual claim from the article.
2. For each claim, determine if it's supported by a source, the transcript, or neither.
3. Assign a confidence score (0.0-1.0) per claim.
4. Compute an overall confidence score for the article.
5. Flag any claims that are unsupported or contradict sources.
6. Return your analysis as JSON:

```json
{{
  "overall_confidence": 0.0,
  "claims": [
    {{
      "claim_text": "...",
      "source_url": "matching_source_url_or_empty",
      "confidence": 0.0,
      "verified": true_or_false
    }}
  ],
  "issues": ["issue description"],
  "summary": "brief verification summary"
}}
```

Only return the JSON object, no other text."""

        try:
            import httpx
            response = httpx.post(
                f"{self.ollama_url}/api/generate",
                json={
                    "model": self.model,
                    "prompt": prompt,
                    "stream": False,
                    "options": {"num_predict": 2048, "temperature": 0.1},
                },
                timeout=120.0,
            )
            if response.status_code == 200:
                return response.json().get("response", "{}")
            else:
                logger.error(f"Verification LLM call failed: {response.status_code}")
                return "{}"
        except Exception as e:
            logger.error(f"Verification failed: {e}")
            return "{}"

    def _parse_verification_result(self, llm_output: str) -> dict:
        """Parse the LLM's JSON output, with robust fallback."""
        import json
        import re

        # Try to extract JSON from the output
        json_match = re.search(r'\{[\s\S]*\}', llm_output)
        if json_match:
            try:
                data = json.loads(json_match.group())
                return {
                    "confidence": float(data.get("overall_confidence", 0.5)),
                    "claims": data.get("claims", []),
                    "issues": data.get("issues", []),
                    "summary": data.get("summary", ""),
                }
            except json.JSONDecodeError:
                pass

        # Fallback: return a conservative score
        logger.warning("Could not parse verification JSON — using fallback.")
        return {
            "confidence": 0.5,
            "claims": [],
            "issues": ["Automated verification parsing failed."],
            "summary": "Verification fallback — manual review recommended.",
        }
