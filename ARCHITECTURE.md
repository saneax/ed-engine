# ED — Technical Architecture

## Repository
`git@github.com:saneax/ed-engine.git` (to be created)

## Directory Structure
```
ed-engine/
├── ed.py                  # Main agent loop
├── ed_config.yaml         # Configuration (Supabase keys, Ollama URL, etc.)
├── requirements.txt       # Python deps
├── modules/
│   ├── __init__.py
│   ├── transcribe.py      # yt-dlp + faster-whisper
│   ├── research.py        # Multi-source search & scrape
│   ├── draft.py           # LLM article generation
│   ├── verify.py          # Claim verification + confidence scoring
│   ├── publish.py         # Git push to site repo → Cloudflare deploy
│   └── store.py           # SQLite + Supabase abstraction
├── prompts/
│   ├── ed_system.md       # ED's SOUL (loaded from SOUL.md)
│   ├── research_query.md  # Prompt: generate research queries
│   ├── draft_article.md   # Prompt: draft the article
│   ├── verify_claims.md   # Prompt: verify claims against sources
│   └── humanize.md        # Prompt: final humanization pass
├── data/
│   ├── ed.db              # SQLite (local state, drafts, logs)
│   └── transcripts/       # Cached transcripts
├── site/                  # Submodule: news.saneax.in (Astro site)
│   └── (Astro project)
└── tests/
    └── ...
```

## Data Flow

```
User (Telegram → Sanbot → sessions_spawn ED)
  │
  │  { youtube_url: "...", angle: "..." }
  ▼
┌─────────────────────────────────────────────────┐
│  ed.py (Main Loop)                               │
│                                                  │
│  1. transcribe.download(url)                     │
│     └─→ data/transcripts/{video_id}.md           │
│                                                  │
│  2. transcribe.transcribe(video_id)              │
│     └─→ transcript text + timestamps             │
│                                                  │
│  3. research.generate_queries(transcript, angle) │
│     └─→ LLM: "What should I search for?"         │
│                                                  │
│  4. research.search(queries) [parallel]          │
│     ├─→ YouTube: yt-dlp search + transcript      │
│     ├─→ X/Twitter: LogosLinter scraper           │
│     └─→ Web: Brave Search API                    │
│                                                  │
│  5. draft.generate(transcript, research, angle)  │
│     └─→ LLM: Draft article in ED's voice         │
│                                                  │
│  6. verify.check(draft, sources)                 │
│     └─→ LLM: Score each claim, flag issues       │
│                                                  │
│  7. decide(confidence)                           │
│     ├─→ ≥ 0.85: publish()                       │
│     ├─→ 0.60-0.84: publish() + notify           │
│     └─→ < 0.60: escalate()                      │
│                                                  │
│  8. publish.push(article)                        │
│     └─→ Write MD to site repo → git push         │
│     └─→ Cloudflare Pages auto-deploys            │
└─────────────────────────────────────────────────┘
```

## Database Schema

### SQLite (Local State)
```sql
-- Article lifecycle tracking
CREATE TABLE articles (
    id TEXT PRIMARY KEY,              -- UUID
    seed_video_id TEXT NOT NULL,      -- YouTube video ID
    seed_video_url TEXT NOT NULL,
    angle TEXT,                       -- User's angle/instruction
    title TEXT,
    slug TEXT UNIQUE,
    body_md TEXT,                     -- Final article markdown
    transcript_text TEXT,             -- Seed video transcript
    status TEXT DEFAULT 'draft',      -- draft|review|published|rejected
    confidence REAL,                  -- 0.0 to 1.0
    review_required INTEGER DEFAULT 0,
    published_at TEXT,
    created_at TEXT DEFAULT (datetime('now')),
    updated_at TEXT DEFAULT (datetime('now'))
);

-- Research sources gathered
CREATE TABLE sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    article_id TEXT NOT NULL,
    url TEXT NOT NULL,
    source_type TEXT,                 -- youtube|twitter|web|blog
    title TEXT,
    excerpt TEXT,
    credibility_score REAL,
    used_in_article INTEGER DEFAULT 0,
    created_at TEXT DEFAULT (datetime('now')),
    FOREIGN KEY (article_id) REFERENCES articles(id)
);

-- Individual claims extracted and verified
CREATE TABLE claims (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    article_id TEXT NOT NULL,
    claim_text TEXT NOT NULL,
    source_url TEXT,
    confidence REAL,
    verified INTEGER DEFAULT 0,
    created_at TEXT DEFAULT (datetime('now')),
    FOREIGN KEY (article_id) REFERENCES articles(id)
);

-- ED's activity log
CREATE TABLE activity_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    article_id TEXT,
    action TEXT NOT NULL,              -- transcribe|research|draft|verify|publish|escalate
    detail TEXT,
    duration_ms INTEGER,
    created_at TEXT DEFAULT (datetime('now'))
);
```

### Supabase (Public — for comments + auth)
```sql
-- Users (via Supabase Auth — Google OAuth)
-- Managed by Supabase, we just use the auth.uid()

-- Comments on articles
CREATE TABLE comments (
    id BIGSERIAL PRIMARY KEY,
    article_slug TEXT NOT NULL,
    user_id UUID NOT NULL REFERENCES auth.users(id),
    body TEXT NOT NULL,
    created_at TIMESTAMPTZ DEFAULT now()
);

-- Enable RLS
ALTER TABLE comments ENABLE ROW LEVEL SECURITY;

-- Anyone can read comments
CREATE POLICY "comments_read" ON comments
    FOR SELECT USING (true);

-- Authenticated users can create comments
CREATE POLICY "comments_insert" ON comments
    FOR INSERT WITH CHECK (auth.role() = 'authenticated');

-- Users can delete their own comments
CREATE POLICY "comments_delete" ON comments
    FOR DELETE USING (auth.uid() = user_id);
```

## LLM Calls

All LLM calls go to Ollama running on the jumphost:
- Default model: `nemotron-3-super` (already available)
- Fallback: `llama3.2:3b` (for faster, smaller tasks)
- ED's SOUL.md is prepended as system prompt to every call

### LLM Call Map

| Call | Model | Purpose |
|------|-------|---------|
| Generate research queries | llama3.2:3b | Fast, cheap |
| Draft article | nemotron-3-super | Quality matters |
| Verify claims | nemotron-3-super | Accuracy matters |
| Humanize pass | nemotron-3-super | Voice matters |

## Integration with OpenClaw

```
Telegram → Sanbot (main agent)
  │
  │  Parse: "ED, look at [url] and [angle]"
  │
  ├─→ sessions_spawn(
  │     runtime: "subagent",
  │     cwd: "/home/vagrant/.openclaw/workspace/agents/ed",
  │     context: "isolated",
  │     task: "Process seed video: {url}, angle: {angle}"
  │   )
  │
  └─→ ED runs → publishes or escalates → reports back
```

## Dependencies (requirements.txt)

```
yt-dlp>=2024.0.0
faster-whisper>=1.0.0
httpx>=0.27.0
pyyaml>=6.0
supabase>=2.0.0
python-frontmatter>=1.0.0
```

## Configuration (ed_config.yaml)

```yaml
ollama:
  base_url: "http://192.168.2.156:11434"  # Jumphost Ollama
  draft_model: "nemotron-3-super"
  fast_model: "llama3.2:3b"

supabase:
  url: "${SUPABASE_URL}"
  anon_key: "${SUPABASE_ANON_KEY}"

publishing:
  site_repo: "git@github.com:saneax/news.saneax.in.git"
  site_branch: "main"
  content_dir: "src/content/articles"
  auto_publish_threshold: 0.85
  notify_threshold: 0.60

paths:
  data_dir: "./data"
  transcripts_dir: "./data/transcripts"
  db_path: "./data/ed.db"

research:
  brave_api_key: "${BRAVE_API_KEY}"
  logos_linter_endpoint: "http://localhost:..."  # TBD
  max_research_videos: 5
  max_web_sources: 10
```
