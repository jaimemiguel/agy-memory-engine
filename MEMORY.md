# AGY Memory Engine — Architecture & System Memory (`MEMORY.md`)

## 🧠 System Overview & Technical Purpose
`agy-memory-engine` is a standalone, lightweight, local-first dynamic cognitive memory layer and Model Context Protocol (MCP) server for Google Antigravity (`agy`). It bridges the gap between static prompt rules and dynamic multi-session continuity, allowing the AI agent to retain atomic configuration parameters, experiential heuristics, project narrative episodes, and directional knowledge graph relations across disjoint terminal, IDE, and subagent sessions.

---

## 🏛️ 4-Layer Cognitive Data Model
The persistent store (`memory.db`) is structured into four distinct cognitive tiers:
1. **Layer 1: Semantic Fact-Store (`memories`)**:
   - Atomic configuration parameters, hardware specs, host IPs, ports, and master data.
   - Indexed via SQLite FTS5 virtual tables with multilingual compound word splitting and BM25 ranking.
2. **Layer 2: Narrative & Episodic Store (`episodes`)**:
   - Thematic project dossiers, ongoing task chronicles, and relationship dynamics.
   - Lifecycle state decay: `active` -> `cooling` -> `historic` (weighted during retrieval).
3. **Layer 3: Experiential Learnings (`learnings`)**:
   - Tested heuristics, operational rules of thumb, and debugging stances.
   - Quality-first extraction filters prevent transient bug fixes or UI nitpicks from polluting permanent memory.
4. **Layer 4: Relational Knowledge Graph (`entity_links`)**:
   - Directional entity relationships (`hosted_on`, `monitors`, `owns`, `attached_to`, etc.) with canonical link taxonomies and orphan pruning.

---

## 🔍 In-Process Hybrid Search Architecture
To avoid the bloat of external vector databases (Qdrant, Milvus, Chroma) and large PyTorch runtimes, the engine uses:
* **`sqlite-vec`**: An in-process C-extension running vector search directly inside the SQLite engine via SIMD instructions.
* **`fastembed`**: Lightweight ONNX Runtime inference using `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` (384 dimensions). Model cache is redirected to `/Volumes/Extern2TB/agy-memory/cache/`.
* **Reciprocal Rank Fusion (RRF)**: Merges lexical BM25 exact precision (for IPs, IDs, paths) with dense vector distance (for conceptual synonyms).
* **Tiered Latency Guarantee**:
  - Synchronous turn-time prefetch (`agy_memory.py prefetch`) is locked to pure FTS5 to guarantee `< 2ms` prompt latency.
  - Deep agentic lookups (`search_memory` tool) execute full hybrid RRF on demand.

---

## ⚙️ Asynchronous Autonomous Pipeline & Debouncing
* **Zero-Latency Turn Ingestion**:
  - Registered as an AGY `Stop` hook in `~/.gemini/config/hooks.json`.
  - On every turn completion, `scripts/auto_sync_hook.py` reads `transcript.jsonl` and enqueues the turn in `< 1ms` to `turn_queue.db`.
* **Calm-Memory Debouncer**:
  - `memory_worker.py` runs via crontab (`scripts/cron_runner.sh`) every 5 minutes.
  - Extraction triggers only when a conversation has been idle for 5 minutes (`AGY_MEMORY_INACTIVITY_SECONDS=300`) or hits a 15-minute ceiling (`AGY_MEMORY_MAX_WAIT_SECONDS=900`).
  - Conversation turns are batched into a single tool-free LLM extraction pass using `Gemini 4 Hydrogen (Low)` (configurable via `AGY_MEMORY_MODEL`).
  - Execution runs under `AGY_INTERNAL_INVOCATION=1` with prompt marker guards to prevent recursive agent loops.
* **Log Management**:
  - `scripts/cron_runner.sh` trims `/Volumes/Extern2TB/GitHub/_Logs/agy-memory-engine/memory_worker_cron.log` to the last 1,000 lines on every invocation.

---

## 📁 Storage Topography & Extern2TB Relocation
All dynamic databases, logs, and caches are isolated from the Git repository and stored on `/Volumes/Extern2TB/`:
```
/Volumes/Extern2TB/
├── GitHub/
│   └── agy-memory-engine/             <-- Git Repository (.venv, code, tools, hooks)
│
└── agy-memory/                        <-- Isolated Persistent Storage (Zero SSD wear)
    ├── data/
    │   ├── memory.db                  <-- 4-Layer SQLite DB + Vector Tables
    │   ├── memory.maintenance.lock    <-- Concurrency lock
    │   └── turn_queue.db              <-- Staging buffer for pending debounced turns
    ├── archive/                       <-- Schema migration snapshots
    ├── logs/                          <-- Engine logs
    └── cache/
        ├── model_cache.txt            <-- Model selection cache
        └── fastembed/                 <-- ONNX vector model weights (~120MB)
```

Configuration is driven by `/Volumes/Extern2TB/GitHub/agy-memory-engine/.env` with global fallback at `~/.gemini/memory.env`.

---

## 🔌 Integration Touchpoints
1. **MCP Tool Registration**:
   - Server name: `memory`
   - Command: `/Volumes/Extern2TB/GitHub/agy-memory-engine/.venv/bin/python /Volumes/Extern2TB/GitHub/agy-memory-engine/agy_memory_mcp.py`
   - Managed via: `agy mcp add ...` (registered in `~/.gemini/antigravity-cli/settings.json`).
   - Tools provided: `search_memory`, `store_memory`, `record_episode`, `record_learning`, `link_entities_mcp`, `list_memories`, `optimize_memory`, `migrate_memory`.
2. **Global Lifecycle Hook**:
   - `~/.gemini/config/hooks.json` registers `scripts/auto_sync_hook.py` on `Stop`.
3. **Crontab Synchronization**:
   - Configured on `jims-mac-pro` with active entry synchronized to `/Volumes/Extern2TB/GitHub/config/jims-mac-pro/crontab.txt`.
4. **Pre-Commit Enforcement & Symlink Setup**:
   - `scripts/hooks/pre-commit` enforces executable permissions on all runners and utilities.
   - Symlink registered at `~/bin/agy-memory -> agy_memory.py`.
5. **Historical Sessions Backfill Utility**:
   - `scripts/backfill_recent.py` scans `~/.gemini/antigravity-cli/brain/` for the most recent completed conversation sessions, extracts non-trivial user prompt and assistant response turns, enqueues them into `turn_queue.db`, and executes batched calm-memory LLM extraction into `memory.db`.
6. **CLI Inference Sandbox Isolation & Robust Parsing**:
   - In `memory_inference.py`, Antigravity CLI invocations are isolated with `cwd="/tmp"` and `HOME="${HOME:-/Users/jmb}"` to prevent the CLI from treating background extraction as an active git workspace session.
   - `_extract_json_payload` uses progressive extraction (exact JSON -> markdown fenced blocks -> `json.JSONDecoder().raw_decode` stream parsing -> balanced brace fallback) to eliminate parse failures when conversational preamble or markdown code blocks accompany the payload.
   - `scripts/cron_runner.sh` guarantees `HOME="${HOME:-/Users/jmb}"` so macOS cron invocations cleanly resolve user bins and settings.
7. **Jev Relevance Gate for Retrieval Filtering**:
   - Integrates upstream Jev relevance gating (`jev_gate.py`) to prune off-topic, stale, or extraneous memory candidates before presenting them to the agent context.
   - Evaluates all candidates in a single multi-question boolean request keyed `m1..mN` with configurable threshold floor (`AGY_MEMORY_JEV_GATE_FLOOR=0.75`), wall-clock deadline (`AGY_MEMORY_JEV_GATE_TIMEOUT=6.0`), and candidate count/size bounds.
   - Fail-open resilience: if the API key (`AGY_JEV_API_KEY` or `JEV_API_KEY` in `.env` or `~/.config/agy/sage.env`) is absent, invalid, or encounters network/formatting exceptions, the gate immediately fails-open, preserving all candidate memories without degradation.
   - Covers both agentic MCP `search_memory` retrieval and CLI `prefetch`.
8. **Harness Hook Scripts Tracking**:
   - `scripts/harness/memory-enqueue.py` and `scripts/harness/memory-prefetch.py` provide isolated, trackable turn hooks surviving working-tree cleanup routines.
   - Registered in `scripts/hooks/pre-commit` to guarantee executable permissions and environment integrity.
9. **Taxonomy & Knowledge Graph Relation Normalization**:
   - `taxonomy.py` enforces canonical relation standards across Knowledge Graph Layer 4.
   - `RELATION_MAPPINGS` provides directional inversion and semantic mapping for common LLM extraction variants, including `'stored_on' -> ('stores', True)` (`Item stored_on Host` -> `Host stores Item`), `'stored_at' -> ('stores', True)`, and `'used_by' -> ('uses', True)` (`Component used_by System` -> `System uses Component`), preventing queue transaction aborts on knowledge graph validation.
10. **v2.5.0 Upstream Synchronization & Hardening**:
    - **Expressive Knowledge Graph Relations**: Broadened canonical relations from 26 to 32 (`documents`, `configures`, `applies_to`, `resolves`, `targets`, `supports`) and inverse mappings, reducing generic `related_to` over-linking. Expanded learning domains with `ux`, `dev`, `infra`, and `media`.
    - **Decoupled Search Graph Expansion**: Prefetch and retrieval now decouple static rule/preference injections from 1-hop entity graph expansion (`bc753c4`), ensuring prompt context only expands around query-matched facts.
    - **Adaptive Batched Semantic Memory Consolidation**: `consolidate_memories` chunks facts into adaptive batches of ≤25 items per inference pass (`0ece354`), preventing CLI subprocess timeouts on growing databases, and separates proposal generation from atomic application (`0c08e93`).
    - **Turn Queue Requeue CLI**: Added `scripts/queue_cli.py requeue` to safely return turns marked `failed` back to `pending` with attempt counts reset, ensuring failed turns from transient API blips can be cleanly retried.
    - **FTS5 & Trigram Index Integrity**: `memories_trigram` is synchronized via triggers and rebuilt during routine `rebuild_fts` in `optimize_db`.
    - **Calendar Hygiene**: Past one-off calendar appointments and reservations are auto-pruned during `optimize_db`.
    - **Antigravity Hook Unwrapping**: `memory-enqueue.py` unwraps `<USER_REQUEST>` tags and joins multi-turn planner responses cleanly.
11. **Aqua Session LaunchAgent Migration & macOS Keychain Architecture**:
    - **Root Cause of Degraded Queue Outages**: In macOS Sequoia, background tasks executed via system `/usr/sbin/cron` operate inside a detached, headless Mach bootstrap namespace lacking WindowServer/Aqua GUI session credentials. When Antigravity CLI's temporary token expires after 1 hour, `_infer_cli` triggers silent OAuth token renewal via `keyringAuth` against `/Users/jmb/Library/Keychains/login.keychain-db`. Under headless cron, macOS Security framework blocks access to the user login keychain, causing `Error: authentication required. Run 'agy' to log in, then retry` and dead-lettering turns into `status='failed'` after 10 retries.
    - **LaunchAgent Architecture**: The 5-minute debounced background worker was migrated from crontab to a native user LaunchAgent `~/Library/LaunchAgents/com.antigravity.memory-worker.plist` (canonical source tracked at `launchd/com.antigravity.memory-worker.plist`, StartInterval 300s, RunAtLoad true). Because user LaunchAgents run directly inside the Aqua GUI domain (`gui/<uid>`), the worker has uninterrupted access to the login keychain for background token refresh.
    - **Standard User Log Path Isolation**: Redirected `StandardOutPath` and `StandardErrorPath` in the LaunchAgent definition to standard macOS user logs (`~/Library/Logs/antigravity_memory_worker_out.log` and `antigravity_memory_worker_err.log`), preventing boot-time write failures if external volumes (`/Volumes/Extern2TB`) mount slightly after LaunchAgent load.
    - **Context-Aware Aqua Bridging & Redundant Wrapper Bypass**: Refined `scripts/cron_runner.sh` to check `[ -z "${XPC_SERVICE_NAME:-}" ] && [ "$(launchctl managername 2>/dev/null)" != "Aqua" ]`. When running under headless crontab or detached scripts, it bridges into the Aqua GUI session via `launchctl asuser "${CURRENT_UID}"`; when already running inside Aqua (such as from the LaunchAgent or interactive terminal), it executes Python directly to prevent redundant nesting or permission rejections.
    - **Comprehensive Startup Log Management**: Expanded startup log trimming loop in `scripts/cron_runner.sh` to enforce the 1,000-line ceiling across both legacy external paths and active `~/Library/Logs/` files.
    - **Queue Recovery**: Drained all backlogged turns via `queue_cli.py requeue` and verified that DailyRecon memory engine pulse recovers to `healthy` with 0 failed turns.
12. **MacBook Installer & Workspace Standards Alignment**:
    - **Retirement of `scripts/install_macbook.sh`**:
      - Retired `scripts/install_macbook.sh` and decoupled installer synchronization checks from `scripts/hooks/pre-commit`.
      - **Architectural Policy Rationale**: Strict compliance with the workspace-wide *MacBook Installer & Script Synchronization Mandate*, which designates MacBook installers exclusively for client application deployments (`superchargers` and `maclocate`). Background services, daemons, and system CLI utilities (`agy-memory-engine`) avoid maintaining standalone `install_macbook.sh` scripts, relying instead on LaunchAgent definitions (`launchd/com.antigravity.memory-worker.plist`), standard symlinks (`~/bin/agy-memory`), and `uv` virtual environment synchronization.


13. **Upstream Synchronization (v2.5.1 — Learning Quality & Dashboard Performance)**:
    - **Tightened Experiential Learning Extraction Criteria**: Updated LLM extraction prompt in `agy_memory.py` to default to empty arrays and require at least one of 4 specific event triggers: (a) user correction & directive, (b) explicit rule/heuristic (e.g. `/learn`), (c) enduring personal preference, or (d) verified architectural dead-end/discovery. Strictly excludes routine coding, syntax fixes, assistant reflections, and one-time bug fixes from permanent `learnings`.
    - **Learnings Consolidation Engine**: Added `consolidate_learnings()` in `agy_memory.py` mirroring fact consolidation, supporting proposal export, dry-run previews, automated merges, purges, and entity link rewiring.
    - **Dashboard Local Static Assets & Gzip Compression**: Replaced external `cdnjs` delivery of `vis-network.min.js` with local bundled static asset (`static/vis-network.min.js`), added gzip HTTP compression, preserved security headers and `Set-Cookie` on authenticated responses, and introduced lazy tab rendering to eliminate unnecessary client-side DOM re-renders.

14. **Upstream Synchronization (v2.6.0 — Continuous Automated Consolidation & Ephemeral Fact Pruning)**:
    - **Continuous Automated Learnings Consolidation**: Integrated `consolidate_learnings()` directly into `optimize_db()`, ensuring that routine automated optimization cycles (nightly cron at `04:30` and background workers) automatically consolidate experiential learnings alongside atomic facts, deduplicating overlapping heuristics and purging transient bugfix notes.
    - **Extended Ephemeral Fact Lifecycle & Pruning**: Upgraded `prune_stale_calendar_facts()` into a unified ephemeral fact engine with a 14-day grace window. Identifies and cleans up transient booking, travel, and shopping facts (`%hotel_%`, `%flug_%`, `%hammam_%`, `%rueckreise_%`, `shopping.%order_%`) while strictly retaining permanent long-term dates (medical, contracts, future bookings).
    - **Extraction Prompt Hardening**: Tightened LLM learning extraction criteria down to 3 core triggers (user corrections, explicit rules/heuristics, and stable personal preferences), eliminating routine technical debugging noise.
    - **Environment Config Precedence**: Ensured `~/.gemini/memory.env` user configurations cleanly override project-level `.env` defaults in `config.py`.

15. **Curated Documentation Ingestion Pipeline & Tiered Retrieval Hierarchy (`scripts/ingest_curated_docs.py`) (October 2026)**:
    - **Architectural Motivation**:
      - While `agy-memory-engine` effectively extracts conversational turns via background workers, older tools, shell utilities, and architectural decisions written outside active interactive chat sessions remained unindexed in `memory.db`.
      - This led AI agents to reflexively fall back to slow, token-heavy filesystem scans (`find .`, `grep -rn`, `ls -la | grep`), generating noise and ignoring curated catalogs already maintained on disk.
    - **Implementation**:
      - Created `scripts/ingest_curated_docs.py` with 1,000-line startup log trimming (`~/Library/Logs/agy_memory_ingest_docs.log`), parsing workspace catalogs (`SUBFOLDERS.md`) and all repository memory documents (`*/MEMORY.md`).
      - Ingests 28 subfolder catalog entries (`catalog.subfolder.<name>`) and 550+ architectural narratives (`doc.<repo>.<title_slug>`) directly into the SQLite `memories` table with extracted IP addresses, script filenames, CLI tools, and canonical taxonomy categories (`infra`, `software`, `hardware`, `architecture`, `security`, `preferences`).
      - Integrates with `reconcile_vector_index()` and `drain_vector_jobs()` to immediately index all ingested facts into `vec_memories` via `sqlite-vec` ONNX embeddings and FTS5 BM25 search tables.
      - Aligned with the global *Tiered Information Retrieval Hierarchy* in `~/.gemini/GEMINI.md` mandating index-first lookups before executing any raw filesystem searches.

## 📝 Maintenance
* **2026-10-27**: Added Curated Documentation Ingestion Pipeline (`scripts/ingest_curated_docs.py`), ingested 578 workspace and architectural facts into `memory.db`, synchronized vector store with 439 vector outbox jobs, and established the Tiered Information Retrieval Hierarchy in `~/.gemini/GEMINI.md`.
* **2026-10-23**: Merged `upstream/main` (2 upstream commits: v2.6.0 continuous automated learnings consolidation into `optimize_db()`, extended ephemeral fact pruning with 14-day grace window, and config precedence hardening).
* **2026-10-12**: Merged `upstream/main` (4 upstream commits: tightened learning extraction criteria, learnings consolidation, dashboard gzip compression, and local static assets).
* **2026-10-03**: Merged `upstream/main` (1 upstream commits) via DailyRecon Safe Sync Upstream.


## 📝 Maintenance
* **2026-11-03**: Merged `upstream/main` (1 upstream commits) via DailyRecon Safe Sync Upstream.


## 📝 Maintenance
* **2026-11-05**: Merged `upstream/main` (2 upstream commits) via DailyRecon Safe Sync Upstream.


## 📝 Maintenance
* **2026-11-28**: Merged `upstream/main` (2 upstream commits) via DailyRecon Safe Sync Upstream.
* **2026-12-02**: Restored `~/.gemini/config/mcp_config.json` (`agy_memory_mcp.py`) and `~/.gemini/config/hooks.json` (`Stop` hook -> `scripts/auto_sync_hook.py`) after the 2026-11-19 CLI config migration cleared them; unloaded `com.antigravity.memory-worker` LaunchAgent (blocked by macOS TCC `Operation not permitted` on `/Volumes/Extern2TB`) and moved the 5-minute `scripts/cron_runner.sh` job back to `crontab` (`*/5 * * * *`, running `memory_worker.py` directly without `launchctl asuser`, which fails with `EPERM` from non-root cron).
