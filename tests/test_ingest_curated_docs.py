"""
Unit tests for Curated Documentation Ingestion Pipeline (ingest_curated_docs.py).
"""
import unittest
import tempfile
import os
import sys
import shutil
from pathlib import Path

# Add project root and tests directory to sys.path
TESTS_DIR = Path(__file__).resolve().parent
ROOT_DIR = TESTS_DIR.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

# Ensures test environment isolation
import _test_environment

from scripts.ingest_curated_docs import (
    parse_subfolders_markdown,
    parse_memory_markdown,
    extract_keywords_from_text,
    determine_category_for_content,
    ingest_documentation,
    _trim_log_file,
)
from schema import _init_schema, _upgrade_schema, db_session


class TestIngestCuratedDocs(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temp_dir.name)
        self.db_path = str(self.workspace / "test_memory.db")
        with db_session(self.db_path) as conn:
            _init_schema(conn)
            _upgrade_schema(conn)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_extract_keywords(self):
        text = "Running `mount_extern2tb.sh` over SMB bridge `192.168.2.1` with NetAuthSysAgent"
        keywords = extract_keywords_from_text(text)
        self.assertIn("mount_extern2tb.sh", keywords)
        self.assertIn("192.168.2.1", keywords)
        self.assertIn("netauthsysagent", keywords)

    def test_determine_category(self):
        self.assertEqual(determine_category_for_content("SMB Mount Sentinel", "checks mount_smbfs reachability"), "infra")
        self.assertEqual(determine_category_for_content("LaunchAgent Daemon", "manages launchd plist supervisor"), "infra")
        self.assertEqual(determine_category_for_content("Find Duplicates CLI", "textual TUI application for duplicate files"), "software")
        self.assertEqual(determine_category_for_content("General System Concept", "overall pipeline flow"), "architecture")

    def test_parse_subfolders_markdown(self):
        subfolders_content = """# Workspace Subfolder Inventory
| Subfolder | Description | Created Date | Last Updated |
| :--- | :--- | :---: | :---: |
| **[`_Utilities`](_Utilities)** | Central repository for multi-host macOS automation, system administration utilities including `mount_extern2tb.sh`. | 2026-05-06 | 2026-10-25 |
| **[`maclocate`](maclocate)** | Fast desktop search utility. | 2026-08-07 | 2026-10-25 |
"""
        sub_file = self.workspace / "SUBFOLDERS.md"
        sub_file.write_text(subfolders_content, encoding="utf-8")

        entries = parse_subfolders_markdown(sub_file)
        self.assertEqual(len(entries), 2)

        u_entry = entries[0]
        self.assertEqual(u_entry["id"], "catalog.subfolder._utilities")
        self.assertIn("mount_extern2tb.sh", u_entry["keywords"])
        self.assertIn("/Volumes/Extern2TB/GitHub/_Utilities", u_entry["fact"])

        m_entry = entries[1]
        self.assertEqual(m_entry["id"], "catalog.subfolder.maclocate")
        self.assertIn("maclocate", m_entry["keywords"])

    def test_parse_memory_markdown(self):
        repo_dir = self.workspace / "test_repo"
        repo_dir.mkdir()
        mem_file = repo_dir / "MEMORY.md"
        mem_content = """# Project Memory

## 🔌 Resilient SMB Automount (`mount_extern2tb.sh`) (September 13, 2026)
In a dual-node macOS setup, unexpected network blips caused SMB mount drops.
Resolved by prioritizing direct Thunderbolt bridge 192.168.2.1 and purging phantom mountpoints.

## 🕒 Cron Schedule Auditor (July 2026)
Automated crontab auditor that validates active system crontab against repository config.
"""
        mem_file.write_text(mem_content, encoding="utf-8")

        entries = parse_memory_markdown(mem_file)
        self.assertEqual(len(entries), 2)

        e1 = entries[0]
        self.assertIn("resilient_smb_automount", e1["id"])
        self.assertEqual(e1["category"], "infra")
        self.assertIn("192.168.2.1", e1["keywords"])
        self.assertIn("mount_extern2tb.sh", e1["keywords"])

        e2 = entries[1]
        self.assertIn("cron_schedule_auditor", e2["id"])
        self.assertIn("crontab", e2["keywords"])

    def test_ingest_documentation_roundtrip(self):
        sub_file = self.workspace / "SUBFOLDERS.md"
        sub_file.write_text("""| Subfolder | Description | Created Date | Last Updated |
| :--- | :--- | :---: | :---: |
| **[`test_app`](test_app)** | Demo application for testing ingestion pipeline. | 2026-01-01 | 2026-10-27 |
""", encoding="utf-8")

        repo_dir = self.workspace / "test_app"
        repo_dir.mkdir()
        mem_file = repo_dir / "MEMORY.md"
        mem_file.write_text("""## 🚀 Test App Architecture
Details on the test app and how it communicates over network interfaces.
""", encoding="utf-8")

        # Run ingestion into test DB with vector reindex disabled (unit test speed)
        result = ingest_documentation(
            subfolders_file=sub_file,
            memory_files=[mem_file],
            dry_run=False,
            reindex=False,
            target_db=self.db_path
        )

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["total_upserted"], 2)

        with db_session(self.db_path) as conn:
            c = conn.cursor()
            rows = c.execute("SELECT id, category, fact, keywords FROM memories ORDER BY id").fetchall()
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0][0], "catalog.subfolder.test_app")
            self.assertIn("catalog.subfolder.test_app", rows[0][0])
            self.assertIn("test_app", rows[1][0])

    def test_trim_log_file(self):
        log_file = self.workspace / "test.log"
        # Write 1500 lines
        log_file.write_text("\n".join([f"line {i}" for i in range(1500)]) + "\n", encoding="utf-8")
        _trim_log_file(log_file, max_lines=1000)
        lines = log_file.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1000)
        self.assertEqual(lines[-1], "line 1499")
        self.assertEqual(lines[0], "line 500")


if __name__ == "__main__":
    unittest.main()
