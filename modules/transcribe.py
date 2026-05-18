"""
Transcription module — download YouTube audio, transcribe with faster-whisper.

Dependencies: yt-dlp, faster-whisper
"""

import logging
import os
from pathlib import Path
from typing import Optional

logger = logging.getLogger("ed.transcribe")


class Transcriber:
    """Downloads YouTube audio and transcribes using faster-whisper."""

    def __init__(self, config: dict):
        self.config = config
        self.transcripts_dir = Path(config["paths"]["transcripts_dir"])
        self.transcripts_dir.mkdir(parents=True, exist_ok=True)

        # Model will be lazy-loaded on first use
        self._model = None
        self._model_size = os.getenv("WHISPER_MODEL", "base")

    def _get_model(self):
        """Lazy-load the whisper model (downloads on first use)."""
        if self._model is None:
            from faster_whisper import WhisperModel
            logger.info(f"Loading whisper model: {self._model_size}...")
            self._model = WhisperModel(
                self._model_size,
                device="cpu",
                compute_type="int8",
            )
            logger.info("Whisper model loaded.")
        return self._model

    def download_audio(self, youtube_url: str) -> tuple[str, str]:
        """
        Download audio from YouTube video.

        Returns:
            (video_id, audio_path)
        """
        import yt_dlp

        # Extract video ID
        video_id = self._extract_id(youtube_url)
        output_template = str(self.transcripts_dir / f"{video_id}.%(ext)s")
        audio_path = str(self.transcripts_dir / f"{video_id}.mp3")

        # Skip if already downloaded
        if os.path.exists(audio_path):
            logger.info(f"Audio already downloaded: {audio_path}")
            return video_id, audio_path

        ydl_opts = {
            "format": "bestaudio/best",
            "outtmpl": output_template,
            "postprocessors": [{
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "128",
            }],
            "quiet": True,
            "no_warnings": True,
        }

        logger.info(f"Downloading audio for: {youtube_url}")
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([youtube_url])

        if not os.path.exists(audio_path):
            raise FileNotFoundError(f"Audio not found after download: {audio_path}")

        return video_id, audio_path

    def transcribe(
        self,
        youtube_url: str,
        language: Optional[str] = None,
    ) -> str:
        """
        Download and transcribe a YouTube video.

        Args:
            youtube_url: YouTube video URL.
            language: Optional language code (auto-detected if None).

        Returns:
            Full transcript text with timestamps as markdown.
        """
        # Check cache first
        video_id = self._extract_id(youtube_url)
        cached = self.transcripts_dir / f"{video_id}.md"
        if cached.exists():
            logger.info(f"Using cached transcript: {cached}")
            return cached.read_text()

        # Download audio
        video_id, audio_path = self.download_audio(youtube_url)

        # Transcribe
        logger.info(f"Transcribing {video_id}...")
        model = self._get_model()
        segments, info = model.transcribe(
            audio_path,
            language=language,
            beam_size=5,
            vad_filter=True,
        )

        detected_lang = info.language
        logger.info(f"Detected language: {detected_lang} "
            f"(probability: {info.language_probability:.2f})")

        # Build transcript with timestamps
        lines = [
            f"# Transcript: {video_id}",
            f"",
            f"- **Source:** {youtube_url}",
            f"- **Language:** {detected_lang} (confidence: {info.language_probability:.2f})",
            f"- **Duration:** {info.duration:.0f}s",
            f"",
            f"---",
            f"",
        ]

        for segment in segments:
            timestamp = self._format_timestamp(segment.start)
            lines.append(f"**[{timestamp}]** {segment.text.strip()}")

        transcript = "\n".join(lines)

        # Cache
        cached.write_text(transcript)
        logger.info(f"Transcription saved: {cached} ({len(transcript)} chars)")

        return transcript

    def _extract_id(self, url: str) -> str:
        """Extract YouTube video ID."""
        import re
        patterns = [
            r"(?:v=|/v/|youtu\.be/)([a-zA-Z0-9_-]{11})",
            r"(?:embed/)([a-zA-Z0-9_-]{11})",
        ]
        for pat in patterns:
            m = re.search(pat, url)
            if m:
                return m.group(1)
        if re.match(r"^[a-zA-Z0-9_-]{11}$", url):
            return url
        raise ValueError(f"Cannot extract video ID: {url}")

    def _format_timestamp(self, seconds: float) -> str:
        """Convert seconds to HH:MM:SS or MM:SS format."""
        h = int(seconds // 3600)
        m = int((seconds % 3600) // 60)
        s = int(seconds % 60)
        if h > 0:
            return f"{h:02d}:{m:02d}:{s:02d}"
        return f"{m:02d}:{s:02d}"
