#!/usr/bin/env python3
# ==============================================================================
# AGY Memory Engine — Curated Documentation Ingestion Pipeline
# ==============================================================================
# Author: Antigravity AI
# Purpose:
#   Ingests structured workspace catalogs (SUBFOLDERS.md) and repository memory
#   documents (*/MEMORY.md) directly into agy-memory-engine facts and vector
#   embeddings. Eliminates blind exploratory filesystem scans (find, grep, ls)
#   by ensuring all registered subfolders, tools, utilities, and architectural
#   chronicles are indexed in SQLite and searchable via MCP `search_memory`.
#
# Usage:
#   python scripts/ingest_curated_docs.py [--all] [--subfolders-only] [--memory-only]
#                                         [--path <custom_path>] [--dry-run]
#                                         [--no-reindex] [--db-path <db_path>]
# ==============================================================================

import argparse
import datetime
import os
import re
import sys
from pathlib import Path

# Add project root to sys.path
BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from config import DB_PATH, VECTOR_SEARCH_ENABLED
from schema import HAS_SQLITE_VEC, db_session
from agy_memory import upsert_fact
from taxonomy import CANONICAL_FACT_CATEGORIES, validate_category
from vector_index import reconcile_vector_index, drain_vector_jobs

# Global defaults
DEFAULT_WORKSPACE_ROOT = Path("/Volumes/Extern2TB/GitHub")
DEFAULT_SUBFOLDERS_PATH = DEFAULT_WORKSPACE_ROOT / "SUBFOLDERS.md"

LOG_DIR = Path.home() / "Library" / "Logs"
LOG_FILE = LOG_DIR / "agy_memory_ingest_docs.log"


def _trim_log_file(log_path: Path, max_lines: int = 1000):
    """Enforces the mandatory 1,000-line startup log trimming policy."""
    try:
        if not log_path.exists():
            return
        lines = log_path.read_text(encoding="utf-8", errors="ignore").splitlines()
        if len(lines) > max_lines:
            trimmed = lines[-max_lines:]
            log_path.write_text("\n".join(trimmed) + "\n", encoding="utf-8")
    except Exception as e:
        sys.stderr.write(f"[WARN] Failed to trim log file {log_path}: {e}\n")


def log_message(msg: str, echo: bool = True):
    """Logs message with timestamp and manages log file."""
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    entry = f"[{timestamp}] {msg}"
    if echo:
        print(entry)
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(entry + "\n")
    except Exception:
        pass


def extract_keywords_from_text(*texts: str) -> str:
    """Extracts high-signal keywords, tool names, and backticked identifiers."""
    combined = " ".join(texts)
    # Extract backtick identifiers (e.g. `mount_extern2tb.sh`, `cron_audit.py`)
    backticked = re.findall(r"`([^`]+)`", combined)
    
    # Extract IP addresses (e.g. 192.168.2.1)
    ips = re.findall(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", combined)

    # Extract script filenames and extensions
    scripts = re.findall(r"\b[\w-]+\.(?:py|sh|plist|json|csv|db|md)\b", combined)
    
    # Extract alpha-numeric words > 3 chars
    words = re.findall(r"\b[A-Za-z0-9_-]{3,30}\b", combined.lower())
    
    # Stopwords filter
    stopwords = {
        "this", "that", "with", "from", "have", "been", "were", "what", "which",
        "their", "there", "about", "using", "into", "when", "where", "only", "also",
        "each", "under", "across", "after", "before", "while", "during", "contains"
    }
    
    unique_tokens = []
    seen = set()
    for token in backticked + ips + scripts + words:
        clean = token.strip("`'\",:;()[]{}").lower()
        if clean and len(clean) >= 3 and clean not in stopwords and clean not in seen:
            seen.add(clean)
            unique_tokens.append(clean)
            if len(unique_tokens) >= 30:
                break
                
    return " ".join(unique_tokens)


def determine_category_for_content(title: str, body: str) -> str:
    """Classifies content into the canonical agy-memory taxonomy using word boundaries."""
    text = f"{title} {body}".lower()
    if re.search(r"\b(?:network|smb|ssh|bridge|tailscale|ip|mount|port|ports|lan|wan|router|vfs|netauthsysagent)\b", text):
        return "infra"
    if re.search(r"\b(?:cron|crontab|launchagent|launchagents|launchd|automount|daemon|watchdog|supervisor)\b", text):
        return "infra"
    if re.search(r"\b(?:cli|tui|gui|utility|utilities|script|scripts|tool|tools|finder|diff|app)\b", text):
        return "software"
    if re.search(r"\b(?:hardware|m4|ssd|sata|nvme|seagate|thunderbolt|spindle|head)\b", text):
        return "hardware"
    if re.search(r"\b(?:security|auth|credential|credentials|tcc|sandbox|token|keychain)\b", text):
        return "security"
    if re.search(r"\b(?:preference|preferences|mandate|standard|standards|rule|rules|guideline)\b", text):
        return "preferences"
    
    return "architecture"


def parse_subfolders_markdown(subfolders_path: Path) -> list[dict]:
    """Parses markdown tables in SUBFOLDERS.md into structured fact payloads."""
    if not subfolders_path.is_file():
        return []
    
    lines = subfolders_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    entries = []
    
    for line in lines:
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cols = [c.strip() for c in stripped.split("|")[1:-1]]
        if len(cols) < 4:
            continue
            
        header_check = cols[0].lower()
        if header_check.startswith("---") or header_check.startswith(":---") or header_check == "subfolder":
            continue
            
        # Parse subfolder name: e.g. **[`home-assistant-config`](...)** or [`maclocate`](...)
        name_match = re.search(r"\[`?([^`\]]+)`?\]", cols[0])
        name = name_match.group(1) if name_match else cols[0].replace("*", "").strip()
        
        description = cols[1]
        created_date = cols[2]
        updated_date = cols[3]
        
        if not name or not description or description.startswith("---"):
            continue
            
        slug = re.sub(r"[^a-zA-Z0-9_]+", "_", name.lower()).strip()
        while slug.endswith("_"):
            slug = slug[:-1]
        fact_id = f"catalog.subfolder.{slug}"
        
        fact_content = (
            f"Workspace subfolder '{name}' at /Volumes/Extern2TB/GitHub/{name} "
            f"(Created: {created_date}, Last Updated: {updated_date}): {description}"
        )
        
        category = determine_category_for_content(name, description)
        norm_cat = validate_category(category, CANONICAL_FACT_CATEGORIES)
        keywords = extract_keywords_from_text(name, description)
        
        entries.append({
            "id": fact_id,
            "category": norm_cat,
            "fact": fact_content,
            "keywords": keywords,
            "source_file": str(subfolders_path),
            "source_type": "SUBFOLDERS.md",
        })
        
    return entries


def parse_memory_markdown(memory_path: Path) -> list[dict]:
    """Parses section headers and architectural narratives in MEMORY.md."""
    if not memory_path.is_file():
        return []
        
    text = memory_path.read_text(encoding="utf-8", errors="ignore")
    # Split by level 2 or level 3 markdown headers
    sections = re.split(r"\n(?=#{2,3}\s+)", text)
    entries = []
    
    # Identify repository name context
    repo_name = memory_path.parent.name
    if repo_name.startswith("."):
        repo_name = memory_path.parent.parent.name
        
    repo_slug = re.sub(r"[^a-zA-Z0-9]+", "_", repo_name.lower()).strip("_")
    
    for section in sections:
        sec_stripped = section.strip()
        if not sec_stripped.startswith("#"):
            continue
            
        lines = sec_stripped.split("\n")
        header_line = lines[0].strip()
        body = "\n".join(lines[1:]).strip()
        
        if not body or len(body) < 20:
            continue
            
        # Clean title: strip markdown hashes, bolding, backticks, emojis
        clean_title = re.sub(r"^#{2,3}\s+", "", header_line)
        title_no_emoji = re.sub(r"[\U00010000-\U0010ffff]|[\u2600-\u27bf]", "", clean_title).strip()
        title_clean = re.sub(r"[*`]", "", title_no_emoji).strip()
        
        if not title_clean:
            continue
            
        # Create deterministic slug (limit length to prevent overflow)
        title_slug = re.sub(r"[^a-zA-Z0-9]+", "_", title_clean.lower()).strip("_")[:45]
        if not title_slug:
            continue
            
        fact_id = f"doc.{repo_slug}.{title_slug}"
        
        # Keep body focused (up to 2,000 characters for high-density cognitive storage)
        body_snippet = body[:2000].strip()
        fact_content = f"[{repo_name}] {title_clean}: {body_snippet}"
        
        category = determine_category_for_content(title_clean, body)
        norm_cat = validate_category(category, CANONICAL_FACT_CATEGORIES)
        keywords = extract_keywords_from_text(repo_name, title_clean, body[:500])
        
        entries.append({
            "id": fact_id,
            "category": norm_cat,
            "fact": fact_content,
            "keywords": keywords,
            "source_file": str(memory_path),
            "source_type": "MEMORY.md",
        })
        
    return entries


def discover_memory_files(root_dir: Path) -> list[Path]:
    """Finds all MEMORY.md files across active repositories (excluding venvs, git, cache)."""
    found = []
    if not root_dir.exists():
        return found
        
    # Check top-level repository MEMORY.md files
    for item in sorted(root_dir.iterdir()):
        if item.is_dir() and not item.name.startswith((".", "_Archive")):
            mem = item / "MEMORY.md"
            if mem.is_file():
                found.append(mem)
                
            # Check secondary nested utility directories (e.g., _Utilities/website-health, _Utilities/goto)
            for sub_item in item.iterdir():
                if sub_item.is_dir() and not sub_item.name.startswith((".", "__")):
                    sub_mem = sub_item / "MEMORY.md"
                    if sub_mem.is_file() and sub_mem not in found:
                        found.append(sub_mem)
                        
    # Also include root MEMORY.md if present
    root_mem = root_dir / "MEMORY.md"
    if root_mem.is_file() and root_mem not in found:
        found.append(root_mem)
        
    return sorted(found)


def ingest_documentation(
    subfolders_file: Path = DEFAULT_SUBFOLDERS_PATH,
    memory_files: list[Path] = None,
    dry_run: bool = False,
    reindex: bool = True,
    target_db: str = None
) -> dict:
    """Core ingestion routine parsing and persisting facts into memory.db."""
    _trim_log_file(LOG_FILE)
    db_file = target_db or DB_PATH
    log_message(f"Starting curated documentation ingestion into {db_file} (dry_run={dry_run})")
    
    all_facts = []
    
    # 1. Parse SUBFOLDERS.md
    if subfolders_file and subfolders_file.is_file():
        subfolder_facts = parse_subfolders_markdown(subfolders_file)
        log_message(f"Parsed {len(subfolder_facts)} workspace entries from {subfolders_file.name}")
        all_facts.extend(subfolder_facts)
    elif subfolders_file:
        log_message(f"[WARN] SUBFOLDERS file not found at {subfolders_file}")
        
    # 2. Parse all MEMORY.md files
    memory_files = memory_files or []
    total_memory_sections = 0
    for mem_path in memory_files:
        mem_facts = parse_memory_markdown(mem_path)
        total_memory_sections += len(mem_facts)
        all_facts.extend(mem_facts)
        
    log_message(f"Parsed {total_memory_sections} architectural sections across {len(memory_files)} MEMORY.md files")
    log_message(f"Total curated documentation facts to ingest: {len(all_facts)}")
    
    if dry_run:
        log_message("[DRY RUN] Bypassing database upserts and vector reconciliation.")
        return {
            "status": "dry_run",
            "total_facts": len(all_facts),
            "subfolder_facts": len(subfolder_facts) if subfolders_file else 0,
            "memory_facts": total_memory_sections,
            "files_scanned": len(memory_files) + (1 if subfolders_file and subfolders_file.is_file() else 0),
        }
        
    # 3. Upsert into database
    upserted_count = 0
    with db_session(db_file) as conn:
        for item in all_facts:
            upsert_fact(
                fact_id=item["id"],
                category=item["category"],
                fact=item["fact"],
                keywords=item["keywords"],
                connection=conn
            )
            upserted_count += 1
        conn.commit()
            
    log_message(f"Successfully upserted {upserted_count} facts into {db_file}")
    
    # 4. Vector store reconciliation
    vector_jobs_processed = 0
    if reindex and HAS_SQLITE_VEC and VECTOR_SEARCH_ENABLED:
        log_message("Reconciling and draining vector index jobs...")
        try:
            reconcile_vector_index(db_path=db_file, apply=True)
            while True:
                processed = drain_vector_jobs(db_path=db_file, batch_size=64, max_batches=1)
                if processed == 0:
                    break
                vector_jobs_processed += processed
            log_message(f"Successfully drained {vector_jobs_processed} vector outbox jobs.")
        except Exception as e:
            log_message(f"[ERROR] Vector reconciliation error: {e}")
            
    log_message("Curated documentation ingestion completed successfully.")
    return {
        "status": "success",
        "total_upserted": upserted_count,
        "vector_jobs_processed": vector_jobs_processed,
        "subfolder_facts": len(subfolder_facts) if subfolders_file and subfolders_file.is_file() else 0,
        "memory_facts": total_memory_sections,
        "files_scanned": len(memory_files) + (1 if subfolders_file and subfolders_file.is_file() else 0),
    }


def main():
    parser = argparse.ArgumentParser(
        description="Ingest SUBFOLDERS.md and repository MEMORY.md files into agy-memory-engine."
    )
    parser.add_argument("--all", action="store_true", default=True, help="Ingest all curated files (default)")
    parser.add_argument("--subfolders-only", action="store_true", help="Ingest SUBFOLDERS.md only")
    parser.add_argument("--memory-only", action="store_true", help="Ingest repository MEMORY.md files only")
    parser.add_argument("--path", type=str, help="Ingest a specific file or directory path")
    parser.add_argument("--subfolders-path", type=str, default=str(DEFAULT_SUBFOLDERS_PATH), help="Custom path to SUBFOLDERS.md")
    parser.add_argument("--workspace-root", type=str, default=str(DEFAULT_WORKSPACE_ROOT), help="Workspace root to scan")
    parser.add_argument("--db-path", type=str, default=None, help="Target SQLite memory database path")
    parser.add_argument("--dry-run", action="store_true", help="Inspect what would be ingested without saving")
    parser.add_argument("--no-reindex", action="store_true", help="Skip vector index reconciliation")
    
    args = parser.parse_args()
    
    subfolders_file = None
    memory_files = []
    
    if args.path:
        target_path = Path(args.path)
        if target_path.is_file():
            if target_path.name == "SUBFOLDERS.md":
                subfolders_file = target_path
            else:
                memory_files = [target_path]
        elif target_path.is_dir():
            subfolders_file = target_path / "SUBFOLDERS.md"
            memory_files = discover_memory_files(target_path)
    elif args.subfolders_only:
        subfolders_file = Path(args.subfolders_path)
    elif args.memory_only:
        memory_files = discover_memory_files(Path(args.workspace_root))
    else:  # Default / --all
        subfolders_file = Path(args.subfolders_path)
        memory_files = discover_memory_files(Path(args.workspace_root))
        
    result = ingest_documentation(
        subfolders_file=subfolders_file,
        memory_files=memory_files,
        dry_run=args.dry_run,
        reindex=not args.no_reindex,
        target_db=args.db_path
    )
    
    print("\n=== Ingestion Summary ===")
    for k, v in result.items():
        print(f"  {k}: {v}")


if __name__ == "__main__":
    main()
