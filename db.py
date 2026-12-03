# -*- coding: utf-8 -*-
r"""SQLite database layer — enhanced with:
  - Palace spatial memory: wings, rooms, drawers, closets, halls, tunnels
  - Temporal knowledge graph: entity-relationship with validity windows
  - Confidence labels: EXTRACTED / INFERRED / AMBIGUOUS
  - Graph-style edges between memories

Inspired by: Graphify (safishamsi/graphify) + MemPalace (MemPalace/mempalace)
"""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import get_config, Confidence
from .profiles import (
    build_runtime_profile,
    compose_profile_from_presets,
    get_default_profile,
    list_default_profiles,
    list_personality_presets,
    list_profession_presets,
    normalize_profile_payload,
    refresh_profile_scaffold,
    parse_json_object,
)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _uid() -> str:
    return uuid.uuid4().hex[:16]


def _json_dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False)


def _json_loads(s: str | None) -> Any:
    if not s:
        return []
    try:
        return json.loads(s)
    except (json.JSONDecodeError, TypeError):
        return []


class MemoryDB:
    """Enhanced SQLite database with Palace + Temporal Graph support."""

    def __init__(self, db_path: str | None = None) -> None:
        cfg = get_config()
        self.db_path = db_path or cfg.db_path
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._connections: list[sqlite3.Connection] = []
        self._connections_lock = threading.Lock()
        self._closed = False
        self._init_tables()

    @property
    def conn(self) -> sqlite3.Connection:
        """Return one tuned SQLite connection per worker thread."""
        if self._closed:
            raise RuntimeError("MemoryDB is closed")
        connection = getattr(self._local, "connection", None)
        if connection is None:
            connection = sqlite3.connect(
                self.db_path,
                timeout=30.0,
                check_same_thread=False,
            )
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA journal_mode=DELETE")
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA busy_timeout=30000")
            connection.execute("PRAGMA synchronous=NORMAL")
            connection.execute("PRAGMA temp_store=MEMORY")
            connection.execute("PRAGMA cache_size=-32768")
            connection.execute("PRAGMA mmap_size=268435456")
            self._local.connection = connection
            with self._connections_lock:
                self._connections.append(connection)
        return connection

    # ═══════════════════════════════════════════════════════════════════════
    # Schema
    # ═══════════════════════════════════════════════════════════════════════

    def _init_tables(self) -> None:
        schema_sql = """
        -- ── Projects ────────────────────────────────────────────────────
        CREATE TABLE IF NOT EXISTS projects (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL UNIQUE,
            slug TEXT NOT NULL UNIQUE,
            description TEXT DEFAULT '',
            context_type TEXT DEFAULT 'auto',
            profile_id TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS project_revisions (
            project_id TEXT PRIMARY KEY,
            revision INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
        );

        -- ── Palace: Wings (person / project / topic) ─────────────────────
        CREATE TABLE IF NOT EXISTS wings (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            name TEXT NOT NULL,
            slug TEXT NOT NULL,
            description TEXT DEFAULT '',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (project_id) REFERENCES projects(id)
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_wings_slug ON wings(project_id, slug);

        -- ── Palace: Rooms (specific topics within a wing) ────────────────
        CREATE TABLE IF NOT EXISTS rooms (
            id TEXT PRIMARY KEY,
            wing_id TEXT NOT NULL,
            name TEXT NOT NULL,
            slug TEXT NOT NULL,
            description TEXT DEFAULT '',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (wing_id) REFERENCES wings(id) ON DELETE CASCADE
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_rooms_slug ON rooms(wing_id, slug);

        -- ── Palace: Halls (memory type / classification) ─────────────────
        CREATE TABLE IF NOT EXISTS halls (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL UNIQUE,
            description TEXT DEFAULT ''
        );
        -- Seed default halls
        INSERT OR IGNORE INTO halls (id, name, description) VALUES
            ('facts', 'Facts', 'Verifiable facts and truths'),
            ('events', 'Events', 'Things that happened at specific times'),
            ('decisions', 'Decisions', 'Architectural and design decisions'),
            ('preferences', 'Preferences', 'User and team preferences'),
            ('architecture', 'Architecture', 'System design and structure'),
            ('bugs', 'Bugs', 'Bugs discovered and their fixes'),
            ('rules', 'Rules', 'Coding rules and conventions'),
            ('tasks', 'Tasks', 'Task tracking and snapshots'),
            ('general', 'General', 'Uncategorized memories');

        CREATE TABLE IF NOT EXISTS memory_profiles (
            profile_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            description TEXT DEFAULT '',
            version TEXT DEFAULT '1',
            traits TEXT NOT NULL DEFAULT '{}',
            profession TEXT NOT NULL DEFAULT '{}',
            development_plan TEXT NOT NULL DEFAULT '{}',
            calibration TEXT NOT NULL DEFAULT '{}',
            source TEXT DEFAULT 'custom',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        );

        -- ── Memories (with confidence labels) ────────────────────────────
        CREATE TABLE IF NOT EXISTS memories (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            profile_id TEXT,
            memory_layer TEXT DEFAULT 'semantic',
            wing_id TEXT,
            room_id TEXT,
            hall_id TEXT DEFAULT 'general',
            memory_type TEXT NOT NULL,
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            steelprint_revision INTEGER NOT NULL DEFAULT 0,
            -- Confidence: EXTRACTED | INFERRED | AMBIGUOUS
            confidence_label TEXT DEFAULT 'INFERRED',
            confidence_score REAL DEFAULT 0.5,
            tags TEXT DEFAULT '[]',
            source_files TEXT DEFAULT '[]',
            importance REAL DEFAULT 0.0,
            confidence REAL DEFAULT 0.0,
            novelty REAL DEFAULT 0.0,
            reusability REAL DEFAULT 0.0,
            actionability REAL DEFAULT 0.0,
            base_score REAL DEFAULT 0.0,
            store_score REAL DEFAULT 0.0,
            score REAL DEFAULT 0.0,
            trait_features TEXT DEFAULT '{}',
            profession_features TEXT DEFAULT '{}',
            score_reason TEXT DEFAULT '',
            promotion_state TEXT DEFAULT 'raw',
            hit_count INTEGER DEFAULT 0,
            last_hit_at TEXT,
            status TEXT DEFAULT 'active',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
            deprecated_at TEXT,
            FOREIGN KEY (project_id) REFERENCES projects(id),
            FOREIGN KEY (wing_id) REFERENCES wings(id),
            FOREIGN KEY (room_id) REFERENCES rooms(id),
            FOREIGN KEY (hall_id) REFERENCES halls(id)
        );
        CREATE INDEX IF NOT EXISTS idx_mem_project ON memories(project_id);
        CREATE INDEX IF NOT EXISTS idx_mem_profile ON memories(profile_id);
        CREATE INDEX IF NOT EXISTS idx_mem_layer ON memories(memory_layer);
        CREATE INDEX IF NOT EXISTS idx_mem_wing ON memories(wing_id);
        CREATE INDEX IF NOT EXISTS idx_mem_room ON memories(room_id);
        CREATE INDEX IF NOT EXISTS idx_mem_hall ON memories(hall_id);
        CREATE INDEX IF NOT EXISTS idx_mem_type ON memories(memory_type);
        CREATE INDEX IF NOT EXISTS idx_mem_status ON memories(status);
        CREATE INDEX IF NOT EXISTS idx_mem_score ON memories(score);
        CREATE INDEX IF NOT EXISTS idx_mem_confidence_label ON memories(confidence_label);
        CREATE INDEX IF NOT EXISTS idx_mem_project_status_type_score
            ON memories(project_id, status, memory_type, score DESC, updated_at DESC);
        CREATE INDEX IF NOT EXISTS idx_mem_project_status_updated
            ON memories(project_id, status, updated_at DESC);
        CREATE INDEX IF NOT EXISTS idx_mem_project_status_score_updated
            ON memories(project_id, status, score DESC, updated_at DESC);

        -- ── Memory edges (graph relationships) ───────────────────────────
        CREATE TABLE IF NOT EXISTS memory_edges (
            id TEXT PRIMARY KEY,
            source_id TEXT NOT NULL,
            target_id TEXT NOT NULL,
            relation TEXT NOT NULL DEFAULT 'related_to',
            confidence_label TEXT DEFAULT 'INFERRED',
            confidence_score REAL DEFAULT 0.5,
            metadata TEXT DEFAULT '{}',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (source_id) REFERENCES memories(id) ON DELETE CASCADE,
            FOREIGN KEY (target_id) REFERENCES memories(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_edges_source ON memory_edges(source_id);
        CREATE INDEX IF NOT EXISTS idx_edges_target ON memory_edges(target_id);
        CREATE INDEX IF NOT EXISTS idx_edges_relation ON memory_edges(relation);

        -- ── Temporal Knowledge Graph (entity-relationship with time) ─────
        CREATE TABLE IF NOT EXISTS temporal_triples (
            id TEXT PRIMARY KEY,
            subject TEXT NOT NULL,
            predicate TEXT NOT NULL,
            object TEXT NOT NULL,
            valid_from TEXT,
            valid_to TEXT,
            confidence_label TEXT DEFAULT 'INFERRED',
            confidence_score REAL DEFAULT 0.5,
            drawer_ref TEXT,
            metadata TEXT DEFAULT '{}',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            invalidated_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_triple_subject ON temporal_triples(subject);
        CREATE INDEX IF NOT EXISTS idx_triple_object ON temporal_triples(object);
        CREATE INDEX IF NOT EXISTS idx_triple_predicate ON temporal_triples(predicate);
        CREATE INDEX IF NOT EXISTS idx_triple_valid ON temporal_triples(valid_from, valid_to);

        -- ── Memory Candidates ────────────────────────────────────────────
        CREATE TABLE IF NOT EXISTS memory_candidates (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            profile_id TEXT,
            memory_layer TEXT DEFAULT 'semantic',
            wing_id TEXT,
            room_id TEXT,
            hall_id TEXT DEFAULT 'general',
            source_type TEXT NOT NULL,
            raw_text TEXT NOT NULL,
            extracted_title TEXT,
            extracted_content TEXT,
            candidate_type TEXT,
            reason TEXT,
            confidence_label TEXT DEFAULT 'INFERRED',
            importance INTEGER DEFAULT 0,
            confidence REAL DEFAULT 0.0,
            novelty REAL DEFAULT 0.0,
            reusability REAL DEFAULT 0.0,
            actionability REAL DEFAULT 0.0,
            base_score REAL DEFAULT 0.0,
            store_score REAL DEFAULT 0.0,
            score REAL DEFAULT 0.0,
            trait_features TEXT DEFAULT '{}',
            profession_features TEXT DEFAULT '{}',
            score_reason TEXT DEFAULT '',
            status TEXT DEFAULT 'pending',
            duplicate_of TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            reviewed_at TEXT,
            FOREIGN KEY (project_id) REFERENCES projects(id),
            FOREIGN KEY (duplicate_of) REFERENCES memories(id)
        );
        CREATE INDEX IF NOT EXISTS idx_candidates_status ON memory_candidates(status);
        CREATE INDEX IF NOT EXISTS idx_candidates_project_status_score
            ON memory_candidates(project_id, status, score DESC);
        CREATE INDEX IF NOT EXISTS idx_candidates_profile ON memory_candidates(profile_id);
        CREATE INDEX IF NOT EXISTS idx_candidates_layer ON memory_candidates(memory_layer);

        -- ── Reviews, Compactions, Tasks, Decisions (unchanged core) ──────
        CREATE TABLE IF NOT EXISTS memory_reviews (
            id TEXT PRIMARY KEY,
            candidate_id TEXT NOT NULL,
            reviewer TEXT DEFAULT 'memory_curator',
            decision TEXT NOT NULL,
            merged_to TEXT,
            reason TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (candidate_id) REFERENCES memory_candidates(id),
            FOREIGN KEY (merged_to) REFERENCES memories(id)
        );

        CREATE TABLE IF NOT EXISTS memory_compactions (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            wing_id TEXT,
            scope TEXT DEFAULT 'all',
            memories_before INTEGER,
            memories_after INTEGER,
            removed_count INTEGER,
            merged_count INTEGER,
            deprecated_count INTEGER,
            summary TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (project_id) REFERENCES projects(id)
        );

        CREATE TABLE IF NOT EXISTS task_snapshots (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            task_name TEXT NOT NULL,
            status TEXT DEFAULT 'pending',
            completed TEXT DEFAULT '[]',
            remaining TEXT DEFAULT '[]',
            notes TEXT DEFAULT '',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (project_id) REFERENCES projects(id)
        );
        CREATE INDEX IF NOT EXISTS idx_tasks_project ON task_snapshots(project_id);
        CREATE INDEX IF NOT EXISTS idx_tasks_project_created
            ON task_snapshots(project_id, created_at DESC);

        CREATE TABLE IF NOT EXISTS decisions (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            rationale TEXT DEFAULT '',
            alternatives TEXT DEFAULT '[]',
            status TEXT DEFAULT 'active',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (project_id) REFERENCES projects(id)
        );
        CREATE INDEX IF NOT EXISTS idx_decisions_project ON decisions(project_id);
        CREATE INDEX IF NOT EXISTS idx_decisions_project_created
            ON decisions(project_id, created_at DESC);

        CREATE TABLE IF NOT EXISTS outcome_records (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            profile_id TEXT,
            task TEXT NOT NULL DEFAULT '',
            outcome_type TEXT NOT NULL,
            memory_ids TEXT DEFAULT '[]',
            feedback TEXT DEFAULT '',
            reflection TEXT DEFAULT '',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (project_id) REFERENCES projects(id),
            FOREIGN KEY (profile_id) REFERENCES memory_profiles(profile_id)
        );
        CREATE INDEX IF NOT EXISTS idx_outcome_project ON outcome_records(project_id);
        CREATE INDEX IF NOT EXISTS idx_outcome_profile ON outcome_records(profile_id);
        CREATE INDEX IF NOT EXISTS idx_outcome_type ON outcome_records(outcome_type);

        -- Memory Steelprint: immutable provenance and grounded-answer audit trail.
        CREATE TABLE IF NOT EXISTS provenance_sources (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            source_type TEXT NOT NULL DEFAULT 'document',
            uri TEXT NOT NULL,
            title TEXT DEFAULT '',
            version TEXT DEFAULT '',
            content_hash TEXT NOT NULL,
            trust_score REAL DEFAULT 0.8,
            metadata TEXT DEFAULT '{}',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
            UNIQUE(project_id, uri, version, content_hash)
        );
        CREATE INDEX IF NOT EXISTS idx_provenance_project
            ON provenance_sources(project_id, created_at DESC);

        CREATE TABLE IF NOT EXISTS evidence_spans (
            id TEXT PRIMARY KEY,
            source_id TEXT NOT NULL,
            page_number INTEGER,
            paragraph_number INTEGER,
            section_title TEXT DEFAULT '',
            line_start INTEGER,
            line_end INTEGER,
            char_start INTEGER,
            char_end INTEGER,
            quoted_text TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            locator TEXT DEFAULT '',
            metadata TEXT DEFAULT '{}',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (source_id) REFERENCES provenance_sources(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_evidence_source ON evidence_spans(source_id);

        CREATE TABLE IF NOT EXISTS memory_steelprints (
            id TEXT PRIMARY KEY,
            memory_id TEXT NOT NULL,
            evidence_id TEXT NOT NULL,
            claim_subject TEXT DEFAULT '',
            claim_predicate TEXT DEFAULT '',
            claim_object TEXT DEFAULT '',
            support_type TEXT NOT NULL DEFAULT 'supports',
            entailment_score REAL DEFAULT 1.0,
            steelprint_hash TEXT NOT NULL,
            memory_revision INTEGER NOT NULL DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (memory_id) REFERENCES memories(id) ON DELETE CASCADE,
            FOREIGN KEY (evidence_id) REFERENCES evidence_spans(id) ON DELETE CASCADE,
            UNIQUE(memory_id, evidence_id, claim_subject, claim_predicate, claim_object, memory_revision)
        );
        CREATE INDEX IF NOT EXISTS idx_steelprint_memory ON memory_steelprints(memory_id);
        CREATE INDEX IF NOT EXISTS idx_steelprint_claim
            ON memory_steelprints(claim_subject, claim_predicate);

        CREATE TABLE IF NOT EXISTS memory_conflicts (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            memory_id_a TEXT NOT NULL,
            memory_id_b TEXT NOT NULL,
            claim_subject TEXT DEFAULT '',
            claim_predicate TEXT DEFAULT '',
            conflict_type TEXT NOT NULL DEFAULT 'contradiction',
            severity REAL DEFAULT 0.5,
            explanation TEXT DEFAULT '',
            status TEXT DEFAULT 'open',
            detected_at TEXT DEFAULT CURRENT_TIMESTAMP,
            resolved_at TEXT,
            memory_revision_a INTEGER NOT NULL DEFAULT 0,
            memory_revision_b INTEGER NOT NULL DEFAULT 0,
            stamp_id_a TEXT NOT NULL DEFAULT '',
            stamp_id_b TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
            FOREIGN KEY (memory_id_a) REFERENCES memories(id) ON DELETE CASCADE,
            FOREIGN KEY (memory_id_b) REFERENCES memories(id) ON DELETE CASCADE,
            UNIQUE(memory_id_a, memory_id_b, claim_subject, claim_predicate, memory_revision_a, memory_revision_b, stamp_id_a, stamp_id_b)
        );
        CREATE INDEX IF NOT EXISTS idx_conflicts_project_status
            ON memory_conflicts(project_id, status, severity DESC);

        CREATE TABLE IF NOT EXISTS grounded_answers (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            question TEXT NOT NULL,
            answer TEXT NOT NULL,
            policy TEXT NOT NULL DEFAULT 'strict',
            status TEXT NOT NULL,
            confidence REAL DEFAULT 0.0,
            citation_coverage REAL DEFAULT 0.0,
            verification TEXT DEFAULT '{}',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_grounded_answers_project
            ON grounded_answers(project_id, created_at DESC);

        CREATE TABLE IF NOT EXISTS answer_claims (
            id TEXT PRIMARY KEY,
            answer_id TEXT NOT NULL,
            sentence_index INTEGER NOT NULL,
            claim_text TEXT NOT NULL,
            factual INTEGER NOT NULL DEFAULT 1,
            support_status TEXT NOT NULL DEFAULT 'unchecked',
            support_score REAL DEFAULT 0.0,
            contradiction_score REAL DEFAULT 0.0,
            verification_reason TEXT DEFAULT '',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (answer_id) REFERENCES grounded_answers(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_answer_claims_answer ON answer_claims(answer_id);

        CREATE TABLE IF NOT EXISTS answer_citations (
            id TEXT PRIMARY KEY,
            claim_id TEXT NOT NULL,
            evidence_id TEXT NOT NULL,
            citation_label TEXT DEFAULT '',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (claim_id) REFERENCES answer_claims(id) ON DELETE CASCADE,
            FOREIGN KEY (evidence_id) REFERENCES evidence_spans(id) ON DELETE CASCADE,
            UNIQUE(claim_id, evidence_id)
        );
        CREATE INDEX IF NOT EXISTS idx_answer_citations_claim ON answer_citations(claim_id);

        CREATE TABLE IF NOT EXISTS hallucination_evaluations (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            name TEXT NOT NULL,
            metrics TEXT NOT NULL DEFAULT '{}',
            cases TEXT NOT NULL DEFAULT '[]',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_hallucination_eval_project
            ON hallucination_evaluations(project_id, created_at DESC);

        CREATE TRIGGER IF NOT EXISTS trg_project_revision_create
        AFTER INSERT ON projects
        BEGIN
            INSERT OR IGNORE INTO project_revisions(project_id, revision)
            VALUES (NEW.id, 0);
        END;

        CREATE TRIGGER IF NOT EXISTS trg_project_revision_update
        AFTER UPDATE OF description, context_type, profile_id ON projects
        BEGIN
            INSERT INTO project_revisions(project_id, revision, updated_at)
            VALUES (NEW.id, 1, CURRENT_TIMESTAMP)
            ON CONFLICT(project_id) DO UPDATE SET
                revision = revision + 1, updated_at = CURRENT_TIMESTAMP;
        END;

        DROP TRIGGER IF EXISTS trg_memory_revision_insert;
        DROP TRIGGER IF EXISTS trg_memory_revision_update;
        DROP TRIGGER IF EXISTS trg_memory_revision_delete;

        CREATE TRIGGER IF NOT EXISTS trg_candidate_revision_insert
        AFTER INSERT ON memory_candidates
        BEGIN
            INSERT INTO project_revisions(project_id, revision, updated_at)
            VALUES (NEW.project_id, 1, CURRENT_TIMESTAMP)
            ON CONFLICT(project_id) DO UPDATE SET
                revision = revision + 1, updated_at = CURRENT_TIMESTAMP;
        END;

        CREATE TRIGGER IF NOT EXISTS trg_candidate_revision_update
        AFTER UPDATE ON memory_candidates
        BEGIN
            INSERT INTO project_revisions(project_id, revision, updated_at)
            VALUES (NEW.project_id, 1, CURRENT_TIMESTAMP)
            ON CONFLICT(project_id) DO UPDATE SET
                revision = revision + 1, updated_at = CURRENT_TIMESTAMP;
        END;

        CREATE TRIGGER IF NOT EXISTS trg_task_revision_insert
        AFTER INSERT ON task_snapshots
        BEGIN
            INSERT INTO project_revisions(project_id, revision, updated_at)
            VALUES (NEW.project_id, 1, CURRENT_TIMESTAMP)
            ON CONFLICT(project_id) DO UPDATE SET
                revision = revision + 1, updated_at = CURRENT_TIMESTAMP;
        END;

        CREATE TRIGGER IF NOT EXISTS trg_decision_revision_insert
        AFTER INSERT ON decisions
        BEGIN
            INSERT INTO project_revisions(project_id, revision, updated_at)
            VALUES (NEW.project_id, 1, CURRENT_TIMESTAMP)
            ON CONFLICT(project_id) DO UPDATE SET
                revision = revision + 1, updated_at = CURRENT_TIMESTAMP;
        END;
        """
        try:
            self.conn.executescript(schema_sql)
        except sqlite3.OperationalError as exc:
            if not self._is_additive_migration_error(exc):
                raise
            self.conn.rollback()
            self._migrate_existing_schema()
            self.conn.executescript(schema_sql)

        self._migrate_existing_schema()
        self._migrate_steelprint_versions()
        self.conn.execute(
            """INSERT OR IGNORE INTO project_revisions(project_id, revision)
               SELECT id, 0 FROM projects"""
        )
        self._ensure_default_wings()
        self.conn.commit()

    @staticmethod
    def _is_additive_migration_error(exc: sqlite3.OperationalError) -> bool:
        message = str(exc).lower()
        return (
            "no such column" in message
            or "has no column named" in message
            or "no such table" in message
        )

    def _table_exists(self, table: str) -> bool:
        row = self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (table,),
        ).fetchone()
        return row is not None

    def _table_columns(self, table: str) -> set[str]:
        if not self._table_exists(table):
            return set()
        return {
            row["name"]
            for row in self.conn.execute(f"PRAGMA table_info({table})").fetchall()
        }

    def _ensure_columns(self, table: str, columns: dict[str, str]) -> None:
        if not self._table_exists(table):
            return
        existing = self._table_columns(table)
        for name, definition in columns.items():
            if name not in existing:
                self.conn.execute(
                    f"ALTER TABLE {table} ADD COLUMN {name} {definition}"
                )

    def _seed_default_profiles(self) -> None:
        if not self._table_exists("memory_profiles"):
            return
        now = _now()
        for profile in list_default_profiles():
            self.conn.execute(
                """INSERT OR IGNORE INTO memory_profiles
                   (profile_id, name, description, version, traits, profession,
                    development_plan, calibration, source, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    profile["profile_id"],
                    profile.get("name", profile["profile_id"]),
                    profile.get("description", ""),
                    profile.get("version", "1"),
                    _json_dumps(profile.get("traits", {})),
                    _json_dumps(profile.get("profession", {})),
                    _json_dumps(profile.get("development_plan", {})),
                    _json_dumps(profile.get("calibration", {})),
                    "built-in",
                    now,
                    now,
                ),
            )

    def _migrate_existing_schema(self) -> None:
        """Add columns introduced by newer Memery versions to old databases."""
        self._ensure_columns("projects", {
            "slug": "TEXT DEFAULT ''",
            "description": "TEXT DEFAULT ''",
            "context_type": "TEXT DEFAULT 'auto'",
            "profile_id": "TEXT",
            "created_at": "TEXT",
            "updated_at": "TEXT",
        })
        self._ensure_columns("memory_profiles", {
            "name": "TEXT DEFAULT ''",
            "description": "TEXT DEFAULT ''",
            "version": "TEXT DEFAULT '1'",
            "traits": "TEXT DEFAULT '{}'",
            "profession": "TEXT DEFAULT '{}'",
            "development_plan": "TEXT DEFAULT '{}'",
            "calibration": "TEXT DEFAULT '{}'",
            "source": "TEXT DEFAULT 'custom'",
            "created_at": "TEXT",
            "updated_at": "TEXT",
        })
        self._ensure_columns("wings", {
            "project_id": "TEXT",
            "name": "TEXT DEFAULT ''",
            "slug": "TEXT DEFAULT ''",
            "description": "TEXT DEFAULT ''",
            "created_at": "TEXT",
        })
        self._ensure_columns("rooms", {
            "wing_id": "TEXT",
            "name": "TEXT DEFAULT ''",
            "slug": "TEXT DEFAULT ''",
            "description": "TEXT DEFAULT ''",
            "created_at": "TEXT",
        })
        self._ensure_columns("halls", {
            "name": "TEXT DEFAULT ''",
            "description": "TEXT DEFAULT ''",
        })
        self._ensure_columns("memories", {
            "project_id": "TEXT",
            "profile_id": "TEXT",
            "memory_layer": "TEXT DEFAULT 'semantic'",
            "wing_id": "TEXT",
            "room_id": "TEXT",
            "hall_id": "TEXT DEFAULT 'general'",
            "memory_type": "TEXT DEFAULT 'fact'",
            "title": "TEXT DEFAULT ''",
            "content": "TEXT DEFAULT ''",
            "steelprint_revision": "INTEGER NOT NULL DEFAULT 0",
            "confidence_label": "TEXT DEFAULT 'INFERRED'",
            "confidence_score": "REAL DEFAULT 0.5",
            "tags": "TEXT DEFAULT '[]'",
            "source_files": "TEXT DEFAULT '[]'",
            "importance": "REAL DEFAULT 0.0",
            "confidence": "REAL DEFAULT 0.0",
            "novelty": "REAL DEFAULT 0.0",
            "reusability": "REAL DEFAULT 0.0",
            "actionability": "REAL DEFAULT 0.0",
            "base_score": "REAL DEFAULT 0.0",
            "store_score": "REAL DEFAULT 0.0",
            "score": "REAL DEFAULT 0.0",
            "trait_features": "TEXT DEFAULT '{}'",
            "profession_features": "TEXT DEFAULT '{}'",
            "score_reason": "TEXT DEFAULT ''",
            "promotion_state": "TEXT DEFAULT 'raw'",
            "hit_count": "INTEGER DEFAULT 0",
            "last_hit_at": "TEXT",
            "status": "TEXT DEFAULT 'active'",
            "created_at": "TEXT",
            "updated_at": "TEXT",
            "deprecated_at": "TEXT",
        })
        self._ensure_columns("memory_edges", {
            "source_id": "TEXT",
            "target_id": "TEXT",
            "relation": "TEXT DEFAULT 'related_to'",
            "confidence_label": "TEXT DEFAULT 'INFERRED'",
            "confidence_score": "REAL DEFAULT 0.5",
            "metadata": "TEXT DEFAULT '{}'",
            "created_at": "TEXT",
        })
        self._ensure_columns("temporal_triples", {
            "subject": "TEXT DEFAULT ''",
            "predicate": "TEXT DEFAULT ''",
            "object": "TEXT DEFAULT ''",
            "valid_from": "TEXT",
            "valid_to": "TEXT",
            "confidence_label": "TEXT DEFAULT 'INFERRED'",
            "confidence_score": "REAL DEFAULT 0.5",
            "drawer_ref": "TEXT",
            "metadata": "TEXT DEFAULT '{}'",
            "created_at": "TEXT",
            "invalidated_at": "TEXT",
        })
        self._ensure_columns("memory_candidates", {
            "project_id": "TEXT",
            "profile_id": "TEXT",
            "memory_layer": "TEXT DEFAULT 'semantic'",
            "wing_id": "TEXT",
            "room_id": "TEXT",
            "hall_id": "TEXT DEFAULT 'general'",
            "source_type": "TEXT DEFAULT 'conversation'",
            "raw_text": "TEXT DEFAULT ''",
            "extracted_title": "TEXT",
            "extracted_content": "TEXT",
            "candidate_type": "TEXT",
            "reason": "TEXT",
            "confidence_label": "TEXT DEFAULT 'INFERRED'",
            "importance": "REAL DEFAULT 0.0",
            "confidence": "REAL DEFAULT 0.0",
            "novelty": "REAL DEFAULT 0.0",
            "reusability": "REAL DEFAULT 0.0",
            "actionability": "REAL DEFAULT 0.0",
            "base_score": "REAL DEFAULT 0.0",
            "store_score": "REAL DEFAULT 0.0",
            "score": "REAL DEFAULT 0.0",
            "trait_features": "TEXT DEFAULT '{}'",
            "profession_features": "TEXT DEFAULT '{}'",
            "score_reason": "TEXT DEFAULT ''",
            "status": "TEXT DEFAULT 'pending'",
            "duplicate_of": "TEXT",
            "created_at": "TEXT",
            "reviewed_at": "TEXT",
        })
        self._ensure_columns("memory_reviews", {
            "candidate_id": "TEXT",
            "reviewer": "TEXT DEFAULT 'memory_curator'",
            "decision": "TEXT DEFAULT ''",
            "merged_to": "TEXT",
            "reason": "TEXT",
            "created_at": "TEXT",
        })
        self._ensure_columns("memory_compactions", {
            "project_id": "TEXT",
            "wing_id": "TEXT",
            "scope": "TEXT DEFAULT 'all'",
            "memories_before": "INTEGER",
            "memories_after": "INTEGER",
            "removed_count": "INTEGER",
            "merged_count": "INTEGER",
            "deprecated_count": "INTEGER",
            "summary": "TEXT",
            "created_at": "TEXT",
        })
        self._ensure_columns("task_snapshots", {
            "project_id": "TEXT",
            "task_name": "TEXT DEFAULT ''",
            "status": "TEXT DEFAULT 'pending'",
            "completed": "TEXT DEFAULT '[]'",
            "remaining": "TEXT DEFAULT '[]'",
            "notes": "TEXT DEFAULT ''",
            "created_at": "TEXT",
        })
        self._ensure_columns("decisions", {
            "project_id": "TEXT",
            "title": "TEXT DEFAULT ''",
            "content": "TEXT DEFAULT ''",
            "rationale": "TEXT DEFAULT ''",
            "alternatives": "TEXT DEFAULT '[]'",
            "status": "TEXT DEFAULT 'active'",
            "created_at": "TEXT",
        })
        self._ensure_columns("outcome_records", {
            "project_id": "TEXT",
            "profile_id": "TEXT",
            "task": "TEXT DEFAULT ''",
            "outcome_type": "TEXT DEFAULT ''",
            "memory_ids": "TEXT DEFAULT '[]'",
            "feedback": "TEXT DEFAULT ''",
            "reflection": "TEXT DEFAULT ''",
            "created_at": "TEXT",
        })
        self.conn.execute(
            "UPDATE projects SET slug = name WHERE (slug IS NULL OR slug = '')"
        )
        self.conn.execute(
            "UPDATE memories SET base_score = score WHERE base_score IS NULL OR base_score = 0"
        )
        self.conn.execute(
            "UPDATE memories SET store_score = score WHERE store_score IS NULL OR store_score = 0"
        )
        if self._table_exists("memory_candidates"):
            self.conn.execute(
                "UPDATE memory_candidates SET base_score = score WHERE base_score IS NULL OR base_score = 0"
            )
            self.conn.execute(
                "UPDATE memory_candidates SET store_score = score WHERE store_score IS NULL OR store_score = 0"
            )
        self._seed_default_profiles()
        self.conn.commit()

    def _migrate_steelprint_versions(self) -> None:
        """Preserve old rows and IDs while extending their uniqueness to revisions.

        Legacy rows are assigned baseline revision zero. Their content hashes
        still need revalidation by Steelprint; pre-upgrade edit history is unknown.
        DDL and copies are transactional, with foreign keys enabled throughout.
        """
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            if "memory_revision" not in self._table_columns("memory_steelprints"):
                self.conn.execute("""CREATE TABLE memory_steelprints_v2 (
            id TEXT PRIMARY KEY,
            memory_id TEXT NOT NULL,
            evidence_id TEXT NOT NULL,
            claim_subject TEXT DEFAULT '',
            claim_predicate TEXT DEFAULT '',
            claim_object TEXT DEFAULT '',
            support_type TEXT NOT NULL DEFAULT 'supports',
            entailment_score REAL DEFAULT 1.0,
            steelprint_hash TEXT NOT NULL,
            memory_revision INTEGER NOT NULL DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (memory_id) REFERENCES memories(id) ON DELETE CASCADE,
            FOREIGN KEY (evidence_id) REFERENCES evidence_spans(id) ON DELETE CASCADE,
            UNIQUE(memory_id, evidence_id, claim_subject, claim_predicate, claim_object, memory_revision)
        );""")
                self.conn.execute("""
                    INSERT INTO memory_steelprints_v2
                    (id, memory_id, evidence_id, claim_subject, claim_predicate,
                     claim_object, support_type, entailment_score, steelprint_hash, created_at)
                    SELECT id, memory_id, evidence_id, claim_subject, claim_predicate,
                           claim_object, support_type, entailment_score, steelprint_hash, created_at
                    FROM memory_steelprints
                """)
                # A legacy stamp that no longer matches current content must not
                # block a fresh stamp under the old uniqueness key. Conservatively
                # advance the affected memory as a whole; retain all old rows.
                from .steelprint import _hash
                stale_memories = set()
                for row in self.conn.execute("""
                    SELECT ms.*, m.content AS memory_content,
                           e.content_hash AS span_hash
                    FROM memory_steelprints_v2 ms
                    JOIN memories m ON m.id=ms.memory_id
                    JOIN evidence_spans e ON e.id=ms.evidence_id
                """):
                    expected = _hash(row["memory_id"], row["memory_content"],
                                     row["evidence_id"], row["span_hash"],
                                     row["claim_subject"], row["claim_predicate"],
                                     row["claim_object"], row["support_type"])
                    if expected != row["steelprint_hash"]:
                        stale_memories.add(row["memory_id"])
                self.conn.executemany(
                    "UPDATE memories SET steelprint_revision=1 WHERE id=? AND steelprint_revision=0",
                    [(mid,) for mid in stale_memories],
                )
                self.conn.execute("DROP TABLE memory_steelprints")
                self.conn.execute("ALTER TABLE memory_steelprints_v2 RENAME TO memory_steelprints")
            if "memory_revision_a" not in self._table_columns("memory_conflicts"):
                self.conn.execute("""CREATE TABLE memory_conflicts_v2 (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            memory_id_a TEXT NOT NULL,
            memory_id_b TEXT NOT NULL,
            claim_subject TEXT DEFAULT '',
            claim_predicate TEXT DEFAULT '',
            conflict_type TEXT NOT NULL DEFAULT 'contradiction',
            severity REAL DEFAULT 0.5,
            explanation TEXT DEFAULT '',
            status TEXT DEFAULT 'open',
            detected_at TEXT DEFAULT CURRENT_TIMESTAMP,
            resolved_at TEXT,
            memory_revision_a INTEGER NOT NULL DEFAULT 0,
            memory_revision_b INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
            FOREIGN KEY (memory_id_a) REFERENCES memories(id) ON DELETE CASCADE,
            FOREIGN KEY (memory_id_b) REFERENCES memories(id) ON DELETE CASCADE,
            UNIQUE(memory_id_a, memory_id_b, claim_subject, claim_predicate, memory_revision_a, memory_revision_b)
        );""")
                self.conn.execute("""
                    INSERT INTO memory_conflicts_v2
                    (id, project_id, memory_id_a, memory_id_b, claim_subject, claim_predicate,
                     conflict_type, severity, explanation, status, detected_at, resolved_at)
                    SELECT id, project_id, memory_id_a, memory_id_b, claim_subject, claim_predicate,
                           conflict_type, severity, explanation, status, detected_at, resolved_at
                    FROM memory_conflicts
                """)
                self.conn.execute("DROP TABLE memory_conflicts")
                self.conn.execute("ALTER TABLE memory_conflicts_v2 RENAME TO memory_conflicts")
            if "stamp_id_a" not in self._table_columns("memory_conflicts"):
                # The old key did not identify the evidence pair that was reviewed.
                # Preserve all old rows/decisions, but never infer their pair.
                projects = [row[0] for row in self.conn.execute(
                    "SELECT DISTINCT project_id FROM memory_conflicts"
                )]
                self.conn.execute("""CREATE TABLE memory_conflicts_v3 (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            memory_id_a TEXT NOT NULL,
            memory_id_b TEXT NOT NULL,
            claim_subject TEXT DEFAULT '',
            claim_predicate TEXT DEFAULT '',
            conflict_type TEXT NOT NULL DEFAULT 'contradiction',
            severity REAL DEFAULT 0.5,
            explanation TEXT DEFAULT '',
            status TEXT DEFAULT 'open',
            detected_at TEXT DEFAULT CURRENT_TIMESTAMP,
            resolved_at TEXT,
            memory_revision_a INTEGER NOT NULL DEFAULT 0,
            memory_revision_b INTEGER NOT NULL DEFAULT 0,
            stamp_id_a TEXT NOT NULL DEFAULT '',
            stamp_id_b TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
            FOREIGN KEY (memory_id_a) REFERENCES memories(id) ON DELETE CASCADE,
            FOREIGN KEY (memory_id_b) REFERENCES memories(id) ON DELETE CASCADE,
            UNIQUE(memory_id_a, memory_id_b, claim_subject, claim_predicate, memory_revision_a, memory_revision_b, stamp_id_a, stamp_id_b)
        );""")
                self.conn.execute("""
                    INSERT INTO memory_conflicts_v3
                    (id, project_id, memory_id_a, memory_id_b, claim_subject, claim_predicate,
                     conflict_type, severity, explanation, status, detected_at, resolved_at,
                     memory_revision_a, memory_revision_b)
                    SELECT id, project_id, memory_id_a, memory_id_b, claim_subject, claim_predicate,
                           conflict_type, severity, explanation, status, detected_at, resolved_at,
                           memory_revision_a, memory_revision_b
                    FROM memory_conflicts
                """)
                self.conn.execute("DROP TABLE memory_conflicts")
                self.conn.execute("ALTER TABLE memory_conflicts_v3 RENAME TO memory_conflicts")
                # Re-evaluate live pairs inside the same migration transaction.
                # Legacy resolutions remain historical; new pairs start open.
                from .steelprint import MemorySteelprint
                service = MemorySteelprint(self)
                for project_id in projects:
                    service._detect_conflicts_in_transaction(project_id)
            self.conn.execute("CREATE INDEX IF NOT EXISTS idx_steelprint_memory ON memory_steelprints(memory_id)")
            self.conn.execute("CREATE INDEX IF NOT EXISTS idx_steelprint_claim ON memory_steelprints(claim_subject, claim_predicate)")
            self.conn.execute("CREATE INDEX IF NOT EXISTS idx_conflicts_project_status ON memory_conflicts(project_id, status, severity DESC)")
            self.conn.execute("""
                CREATE TRIGGER IF NOT EXISTS trg_steelprint_memory_revision
                AFTER UPDATE OF content, title, project_id, memory_type ON memories
                WHEN NEW.content IS NOT OLD.content OR NEW.title IS NOT OLD.title
                  OR NEW.project_id IS NOT OLD.project_id OR NEW.memory_type IS NOT OLD.memory_type
                BEGIN
                    UPDATE memories SET steelprint_revision = OLD.steelprint_revision + 1
                    WHERE id = NEW.id;
                END
            """)

    def _ensure_default_wings(self) -> None:
        if not self._table_exists("projects") or not self._table_exists("wings"):
            return
        columns = self._table_columns("wings")
        if not {"id", "project_id", "name", "slug"}.issubset(columns):
            return
        self.conn.execute(
            """INSERT OR IGNORE INTO wings
               (id, project_id, name, slug, description, created_at)
               SELECT lower(hex(randomblob(8))), p.id, p.name,
                      COALESCE(NULLIF(p.slug, ''), lower(replace(p.name, ' ', '-'))),
                      COALESCE(p.description, ''), COALESCE(p.created_at, CURRENT_TIMESTAMP)
               FROM projects p
               WHERE NOT EXISTS (
                   SELECT 1 FROM wings w WHERE w.project_id = p.id
               )"""
        )

    # ═══════════════════════════════════════════════════════════════════════
    # Wings (Palace)
    # ═══════════════════════════════════════════════════════════════════════

    def create_wing(self, project_id: str, name: str, slug: str | None = None,
                    description: str = "") -> dict:
        slug = slug or name.lower().replace(" ", "_").replace("-", "_").strip("_")
        wid = _uid()
        now = _now()
        self.conn.execute(
            "INSERT INTO wings (id, project_id, name, slug, description, created_at) VALUES (?,?,?,?,?,?)",
            (wid, project_id, name, slug, description, now),
        )
        self.conn.commit()
        return self.get_wing(wid)  # type: ignore

    def get_wing(self, wid: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM wings WHERE id=?", (wid,)).fetchone()
        return dict(row) if row else None

    def get_wing_by_slug(self, project_id: str, slug: str) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM wings WHERE project_id=? AND slug=?", (project_id, slug)
        ).fetchone()
        return dict(row) if row else None

    def list_wings(self, project_id: str | None = None) -> list[dict]:
        if project_id:
            rows = self.conn.execute(
                "SELECT * FROM wings WHERE project_id=? ORDER BY name", (project_id,)
            ).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM wings ORDER BY name").fetchall()
        return [dict(r) for r in rows]

    def delete_wing(self, wid: str) -> bool:
        cur = self.conn.execute("DELETE FROM wings WHERE id=?", (wid,))
        self.conn.commit()
        return cur.rowcount > 0

    # ═══════════════════════════════════════════════════════════════════════
    # Rooms (Palace)
    # ═══════════════════════════════════════════════════════════════════════

    def create_room(self, wing_id: str, name: str, slug: str | None = None,
                    description: str = "") -> dict:
        slug = slug or name.lower().replace(" ", "_").replace("-", "_").strip("_")
        rid = _uid()
        now = _now()
        self.conn.execute(
            "INSERT INTO rooms (id, wing_id, name, slug, description, created_at) VALUES (?,?,?,?,?,?)",
            (rid, wing_id, name, slug, description, now),
        )
        self.conn.commit()
        return self.get_room(rid)  # type: ignore

    def get_room(self, rid: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM rooms WHERE id=?", (rid,)).fetchone()
        return dict(row) if row else None

    def get_room_by_slug(self, wing_id: str, slug: str) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM rooms WHERE wing_id=? AND slug=?", (wing_id, slug)
        ).fetchone()
        return dict(row) if row else None

    def list_rooms(self, wing_id: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM rooms WHERE wing_id=? ORDER BY name", (wing_id,)
        ).fetchall()
        return [dict(r) for r in rows]

    # ═══════════════════════════════════════════════════════════════════════
    # Halls
    # ═══════════════════════════════════════════════════════════════════════

    def list_halls(self) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM halls ORDER BY name").fetchall()
        return [dict(r) for r in rows]

    def get_hall(self, hid: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM halls WHERE id=?", (hid,)).fetchone()
        return dict(row) if row else None

    def _normalize_hall_id(self, hall_id: str | None) -> str:
        if not hall_id:
            return "general"
        hall_id = str(hall_id).strip() or "general"
        return hall_id if self.get_hall(hall_id) else "general"

    @staticmethod
    def _clean_text(value: Any, default: str = "") -> str:
        if value is None:
            return default
        text = str(value).strip()
        return text if text else default

    @classmethod
    def _normalize_memory_type(cls, memory_type: Any) -> str:
        return cls._clean_text(memory_type, "fact")

    @classmethod
    def _normalize_memory_content(cls, content: Any) -> str:
        content_text = cls._clean_text(content)
        if not content_text:
            raise ValueError("content cannot be empty.")
        return content_text

    @classmethod
    def _normalize_memory_title(cls, title: Any, content: str) -> str:
        return cls._clean_text(title) or content[:60] or "Untitled"

    @staticmethod
    def _normalize_string_list(value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, (list, tuple, set)):
            values = value
        else:
            values = [value]
        return [str(item).strip() for item in values if item is not None and str(item).strip()]

    @staticmethod
    def _normalize_float(value: Any, default: float = 0.0) -> float:
        if value is None or value == "":
            return default
        try:
            return float(value)
        except (TypeError, ValueError):
            return default

    # ═══════════════════════════════════════════════════════════════════════
    # Projects
    # ═══════════════════════════════════════════════════════════════════════

    def create_project(
        self,
        name: str,
        slug: str | None = None,
        description: str = "",
        context_type: str = "auto",
        profile_id: str | None = None,
    ) -> dict:
        slug = slug or name.lower().replace(" ", "-").replace("_", "-")
        pid = _uid()
        now = _now()
        if not profile_id:
            profile_id = self._configured_default_profile_id()
        if profile_id and not self.get_memory_profile(profile_id):
            profile_id = None
        self.conn.execute(
            """INSERT INTO projects
               (id, name, slug, description, context_type, profile_id, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (pid, name, slug, description, context_type, profile_id, now, now),
        )
        self.conn.commit()
        # Auto-create a default wing for this project
        self.create_wing(pid, name, slug, description)
        return self.get_project(pid)  # type: ignore

    def get_project(self, pid: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
        return dict(row) if row else None

    def get_project_by_name(self, name: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM projects WHERE name=?", (name,)).fetchone()
        return dict(row) if row else None

    def list_projects(self) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM projects ORDER BY name").fetchall()
        return [dict(r) for r in rows]

    def list_memory_profiles(self) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM memory_profiles ORDER BY source, profile_id"
        ).fetchall()
        return [
            refresh_profile_scaffold(build_runtime_profile(dict(row)))
            for row in rows
        ]

    def list_personality_presets(self) -> list[dict]:
        return list_personality_presets()

    def list_profession_presets(self) -> list[dict]:
        return list_profession_presets()

    def get_memory_profile(self, profile_id: str | None) -> dict | None:
        if not profile_id:
            return None
        row = self.conn.execute(
            "SELECT * FROM memory_profiles WHERE profile_id=?", (profile_id,)
        ).fetchone()
        if row:
            return refresh_profile_scaffold(build_runtime_profile(dict(row)))
        default = get_default_profile(profile_id)
        if default:
            return default
        return None

    def _configured_default_profile_id(self) -> str | None:
        cfg = get_config()
        profile_id = (cfg.default_profile_id or "").strip()
        if profile_id and self.get_memory_profile(profile_id):
            return profile_id
        return None

    def get_active_profile_for_project(self, project_id: str) -> dict | None:
        project = self.get_project(project_id)
        if not project:
            return None
        profile = self.get_memory_profile(project.get("profile_id"))
        if profile:
            return profile
        configured_profile_id = self._configured_default_profile_id()
        if configured_profile_id:
            return self.get_memory_profile(configured_profile_id)
        context_type = (project.get("context_type") or "").lower()
        fallback_by_context = {
            "software": "software_engineer_v1",
            "research": "research_scientist_v1",
            "general": "generalist_v1",
            "learning": "generalist_v1",
            "business": "generalist_v1",
        }
        return self.get_memory_profile(fallback_by_context.get(context_type, "generalist_v1"))

    def upsert_memory_profile(
        self,
        profile_id: str,
        traits: Any,
        profession: Any,
        development_plan: Any | None = None,
        calibration: Any | None = None,
        name: str | None = None,
        description: str | None = None,
        version: str = "1",
        source: str = "custom",
    ) -> dict:
        existing = self.conn.execute(
            "SELECT source FROM memory_profiles WHERE profile_id=?", (profile_id,)
        ).fetchone()
        if existing and existing["source"] == "built-in" and source != "built-in":
            raise ValueError(
                f"Built-in memory profile '{profile_id}' cannot be overwritten."
            )
        profile = normalize_profile_payload(
            profile_id=profile_id,
            traits=traits,
            profession=profession,
            development_plan=development_plan,
            calibration=calibration,
            name=name,
            description=description,
            version=version,
        )
        now = _now()
        self.conn.execute(
            """INSERT INTO memory_profiles
               (profile_id, name, description, version, traits, profession,
                development_plan, calibration, source, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(profile_id) DO UPDATE SET
                   name=excluded.name,
                   description=excluded.description,
                   version=excluded.version,
                   traits=excluded.traits,
                   profession=excluded.profession,
                   development_plan=excluded.development_plan,
                   calibration=excluded.calibration,
                   source=excluded.source,
                   updated_at=excluded.updated_at""",
            (
                profile["profile_id"],
                profile["name"],
                profile["description"],
                profile["version"],
                _json_dumps(profile["traits"]),
                _json_dumps(profile["profession"]),
                _json_dumps(profile["development_plan"]),
                _json_dumps(profile["calibration"]),
                source,
                now,
                now,
            ),
        )
        self.conn.commit()
        return self.get_memory_profile(profile_id)  # type: ignore

    def compose_memory_profile(
        self,
        personality_id: str,
        profession_id: str,
        profile_id: str | None = None,
    ) -> dict:
        profile = compose_profile_from_presets(
            personality_id=personality_id,
            profession_id=profession_id,
            profile_id=profile_id,
        )
        return self.upsert_memory_profile(
            profile_id=profile["profile_id"],
            traits=profile["traits"],
            profession=profile["profession"],
            development_plan=profile["development_plan"],
            calibration=profile["calibration"],
            name=profile["name"],
            description=profile["description"],
            version=profile["version"],
            source="composed",
        )

    def delete_memory_profile(self, profile_id: str) -> dict | None:
        profile = self.get_memory_profile(profile_id)
        if not profile:
            return None
        row = self.conn.execute(
            "SELECT source FROM memory_profiles WHERE profile_id=?", (profile_id,)
        ).fetchone()
        if row and row["source"] == "built-in":
            return {"protected": True, "profile": profile}
        now = _now()
        self.conn.execute(
            "UPDATE projects SET profile_id=NULL, updated_at=? WHERE profile_id=?",
            (now, profile_id),
        )
        self.conn.execute("DELETE FROM memory_profiles WHERE profile_id=?", (profile_id,))
        self.conn.commit()
        return {"deleted": True, "profile": profile}

    def set_project_profile(self, project_id: str, profile_id: str | None) -> dict | None:
        if profile_id and not self.get_memory_profile(profile_id):
            return None
        now = _now()
        self.conn.execute(
            "UPDATE projects SET profile_id=?, updated_at=? WHERE id=?",
            (profile_id, now, project_id),
        )
        self._bump_project_revision(self.conn, project_id)
        self.conn.commit()
        return self.get_project(project_id)

    def get_project_revision(self, project_id: str) -> int:
        row = self.conn.execute(
            "SELECT revision FROM project_revisions WHERE project_id=?",
            (project_id,),
        ).fetchone()
        return int(row["revision"]) if row else 0

    @staticmethod
    def _bump_project_revision(connection: sqlite3.Connection, project_id: str) -> None:
        connection.execute(
            """INSERT INTO project_revisions(project_id, revision, updated_at)
               VALUES (?, 1, CURRENT_TIMESTAMP)
               ON CONFLICT(project_id) DO UPDATE SET
                   revision = revision + 1, updated_at = CURRENT_TIMESTAMP""",
            (project_id,),
        )

    # ═══════════════════════════════════════════════════════════════════════
    # Memories (enhanced with palace + confidence labels)
    # ═══════════════════════════════════════════════════════════════════════

    def write_memory(
        self,
        project_id: str,
        memory_type: str,
        title: str,
        content: str,
        wing_id: str | None = None,
        room_id: str | None = None,
        hall_id: str = "general",
        confidence_label: str = Confidence.INFERRED,
        confidence_score: float = 0.5,
        tags: list[str] | None = None,
        source_files: list[str] | None = None,
        importance: float = 0.0,
        confidence: float = 0.0,
        novelty: float = 0.0,
        reusability: float = 0.0,
        actionability: float = 0.0,
        profile_id: str | None = None,
        memory_layer: str = "semantic",
        base_score: float | None = None,
        store_score: float | None = None,
        trait_features: dict | str | None = None,
        profession_features: dict | str | None = None,
        score_reason: str = "",
        promotion_state: str = "raw",
    ) -> dict:
        mid = _uid()
        now = _now()
        memory_type = self._normalize_memory_type(memory_type)
        content = self._normalize_memory_content(content)
        title = self._normalize_memory_title(title, content)
        hall_id = self._normalize_hall_id(hall_id)
        confidence_label = self._clean_text(confidence_label, Confidence.INFERRED)
        confidence_score = self._normalize_float(confidence_score, 0.5)
        tags = self._normalize_string_list(tags)
        source_files = self._normalize_string_list(source_files)
        importance = self._normalize_float(importance)
        confidence = self._normalize_float(confidence)
        novelty = self._normalize_float(novelty)
        reusability = self._normalize_float(reusability)
        actionability = self._normalize_float(actionability)
        calculated_score = self._calc_score(
            importance, confidence, novelty, reusability, actionability
        )
        base_score = self._normalize_float(base_score, calculated_score)
        store_score = self._normalize_float(store_score, calculated_score)
        score = store_score
        trait_features = parse_json_object(trait_features)
        profession_features = parse_json_object(profession_features)
        self.conn.execute(
            """INSERT INTO memories (id, project_id, profile_id, memory_layer,
               wing_id, room_id, hall_id,
               memory_type, title, content, confidence_label, confidence_score,
               tags, source_files,
               importance, confidence, novelty, reusability, actionability,
               base_score, store_score, score, trait_features, profession_features,
               score_reason, promotion_state, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                mid, project_id, profile_id, memory_layer,
                wing_id, room_id, hall_id,
                memory_type, title, content, confidence_label, confidence_score,
                _json_dumps(tags or []), _json_dumps(source_files or []),
                importance, confidence, novelty, reusability, actionability,
                base_score, store_score, score,
                _json_dumps(trait_features), _json_dumps(profession_features),
                score_reason, promotion_state, now, now,
            ),
        )
        if memory_type not in {
            "project_core", "latest_conversation_summary", "project_summary",
        }:
            self._bump_project_revision(self.conn, project_id)
        self.conn.commit()
        return self.get_memory(mid)  # type: ignore

    def write_memories_batch(self, items: list[dict]) -> list[dict]:
        """Insert many memories in one transaction."""
        if not items:
            return []
        rows = []
        ids = []
        now = _now()
        project_ids_to_bump = set()
        for item in items:
            mid = item.get("id") or _uid()
            ids.append(mid)
            try:
                content = self._normalize_memory_content(item.get("content"))
            except ValueError as exc:
                raise ValueError(f"Memory at index {len(rows)}: {exc}") from exc
            project_id = item["project_id"]
            memory_type = self._normalize_memory_type(item.get("memory_type", "fact"))
            title = self._normalize_memory_title(item.get("title"), content)
            importance = self._normalize_float(item.get("importance", 0.0))
            confidence = self._normalize_float(item.get("confidence", 0.0))
            novelty = self._normalize_float(item.get("novelty", 0.0))
            reusability = self._normalize_float(item.get("reusability", 0.0))
            actionability = self._normalize_float(item.get("actionability", 0.0))
            calculated_score = self._calc_score(
                importance, confidence, novelty, reusability, actionability,
            )
            base_score = self._normalize_float(item.get("base_score"), calculated_score)
            store_score = self._normalize_float(item.get("store_score"), calculated_score)
            if memory_type not in {
                "project_core", "latest_conversation_summary", "project_summary",
            }:
                project_ids_to_bump.add(project_id)
            rows.append((
                mid, project_id, item.get("profile_id"), item.get("memory_layer", "semantic"),
                item.get("wing_id"), item.get("room_id"),
                self._normalize_hall_id(item.get("hall_id", "general")),
                memory_type, title, content,
                self._clean_text(item.get("confidence_label"), Confidence.INFERRED),
                self._normalize_float(item.get("confidence_score"), confidence or 0.5),
                _json_dumps(self._normalize_string_list(item.get("tags"))),
                _json_dumps(self._normalize_string_list(item.get("source_files"))),
                importance, confidence, novelty, reusability, actionability,
                base_score, store_score, store_score,
                _json_dumps(parse_json_object(item.get("trait_features"))),
                _json_dumps(parse_json_object(item.get("profession_features"))),
                self._clean_text(item.get("score_reason")),
                self._clean_text(item.get("promotion_state"), "raw"),
                now, now,
            ))
        connection = self.conn
        try:
            connection.executemany(
                """INSERT INTO memories (id, project_id, profile_id, memory_layer,
                   wing_id, room_id, hall_id,
                   memory_type, title, content, confidence_label, confidence_score,
                   tags, source_files, importance, confidence, novelty, reusability,
                   actionability, base_score, store_score, score, trait_features,
                   profession_features, score_reason, promotion_state,
                   created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                rows,
            )
            for project_id in project_ids_to_bump:
                self._bump_project_revision(connection, project_id)
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        return self.search_memories_by_ids(ids)

    def get_memory(self, mid: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM memories WHERE id=?", (mid,)).fetchone()
        return dict(row) if row else None

    def get_project_summary(self, project_id: str) -> dict | None:
        """Return the active, auto-generated summary for a project."""
        return self.get_singleton_memory(project_id, "project_summary")

    def get_singleton_memory(self, project_id: str, memory_type: str) -> dict | None:
        """Return the active singleton memory of a given project-level type."""
        row = self.conn.execute(
            """SELECT * FROM memories
               WHERE project_id=? AND memory_type=? AND status='active'
               ORDER BY updated_at DESC LIMIT 1""",
            (project_id, memory_type),
        ).fetchone()
        return dict(row) if row else None

    def get_top_level_memories(self, project_id: str) -> dict[str, dict]:
        """Read all pinned project memories with one indexed query."""
        rows = self.conn.execute(
            """SELECT * FROM memories
               WHERE project_id=? AND status='active'
                 AND memory_type IN (
                    'project_core', 'latest_conversation_summary', 'project_summary'
                 )""",
            (project_id,),
        ).fetchall()
        return {row["memory_type"]: dict(row) for row in rows}

    def update_memory(self, mid: str, **kwargs) -> dict | None:
        existing = self.get_memory(mid)
        if not existing:
            return None
        now = _now()
        score_fields = {"importance", "confidence", "novelty", "reusability", "actionability"}
        if score_fields & set(kwargs.keys()):
            merged = {**existing, **kwargs}
            calculated = self._calc_score(
                merged["importance"], merged["confidence"],
                merged["novelty"], merged["reusability"], merged["actionability"],
            )
            kwargs.setdefault("base_score", calculated)
            kwargs.setdefault("store_score", calculated)
            kwargs["score"] = kwargs["store_score"]
        for json_field in ("trait_features", "profession_features"):
            if json_field in kwargs:
                kwargs[json_field] = _json_dumps(parse_json_object(kwargs[json_field]))
        kwargs["updated_at"] = now
        set_clause = ", ".join(f"{k}=?" for k in kwargs)
        values = list(kwargs.values()) + [mid]
        self.conn.execute(f"UPDATE memories SET {set_clause} WHERE id=?", values)
        resulting_type = kwargs.get("memory_type", existing.get("memory_type"))
        if resulting_type not in {
            "project_core", "latest_conversation_summary", "project_summary",
        }:
            self._bump_project_revision(self.conn, existing["project_id"])
        self.conn.commit()
        return self.get_memory(mid)

    def search_memories(
        self,
        project_id: str | None = None,
        wing_id: str | None = None,
        room_id: str | None = None,
        hall_id: str | None = None,
        memory_type: str | None = None,
        memory_layer: str | None = None,
        profile_id: str | None = None,
        keyword: str | None = None,
        tags: list[str] | None = None,
        confidence_label: str | None = None,
        min_score: float | None = None,
        status: str = "active",
        limit: int = 50,
    ) -> list[dict]:
        conditions = ["status=?"]
        params: list[Any] = [status]
        if project_id:
            conditions.append("project_id=?")
            params.append(project_id)
        if wing_id:
            conditions.append("wing_id=?")
            params.append(wing_id)
        if room_id:
            conditions.append("room_id=?")
            params.append(room_id)
        if hall_id:
            conditions.append("hall_id=?")
            params.append(hall_id)
        if memory_type:
            conditions.append("memory_type=?")
            params.append(memory_type)
        if memory_layer:
            conditions.append("memory_layer=?")
            params.append(memory_layer)
        if profile_id:
            conditions.append("profile_id=?")
            params.append(profile_id)
        if keyword:
            conditions.append("(title LIKE ? OR content LIKE ?)")
            params.extend([f"%{keyword}%", f"%{keyword}%"])
        if confidence_label:
            conditions.append("confidence_label=?")
            params.append(confidence_label)
        if min_score is not None:
            conditions.append("score >= ?")
            params.append(min_score)
        if tags:
            tag_conds = " OR ".join(["tags LIKE ?" for _ in tags])
            conditions.append(f"({tag_conds})")
            params.extend([f"%{t}%" for t in tags])
        where = " AND ".join(conditions)
        if memory_type is None:
            pinned = self.conn.execute(
                f"""SELECT * FROM memories WHERE {where}
                    AND memory_type IN (
                        'project_core', 'latest_conversation_summary', 'project_summary'
                    )
                    ORDER BY CASE memory_type
                        WHEN 'project_core' THEN 0
                        WHEN 'latest_conversation_summary' THEN 1
                        ELSE 2 END
                    LIMIT ?""",
                [*params, limit],
            ).fetchall()
            remaining = max(0, limit - len(pinned))
            ordinary = []
            if remaining:
                ordinary_rows = self.conn.execute(
                    f"""SELECT * FROM memories WHERE {where}
                        ORDER BY store_score DESC, score DESC, updated_at DESC LIMIT ?""",
                    [*params, remaining + 3],
                ).fetchall()
                ordinary = [
                    row for row in ordinary_rows
                    if row["memory_type"] not in {
                        "project_core", "latest_conversation_summary", "project_summary",
                    }
                ][:remaining]
            return [dict(row) for row in [*pinned, *ordinary]]
        rows = self.conn.execute(
            f"""SELECT * FROM memories WHERE {where}
                ORDER BY store_score DESC, score DESC, updated_at DESC LIMIT ?""",
            [*params, limit],
        ).fetchall()
        return [dict(row) for row in rows]

    def search_memories_by_ids(self, ids: list[str]) -> list[dict]:
        if not ids:
            return []
        placeholders = ",".join("?" for _ in ids)
        rows = self.conn.execute(
            f"SELECT * FROM memories WHERE id IN ({placeholders})", ids
        ).fetchall()
        return [dict(r) for r in rows]

    def record_memory_hit(self, mid: str) -> None:
        self.record_memory_hits([mid])

    def record_memory_hits(self, memory_ids: list[str]) -> None:
        """Increment a retrieval result set in one transaction."""
        ids = list(dict.fromkeys(str(mid) for mid in memory_ids if str(mid).strip()))
        if not ids:
            return
        now = _now()
        self.conn.executemany(
            "UPDATE memories SET hit_count = hit_count + 1, last_hit_at = ? WHERE id = ?",
            [(now, mid) for mid in ids],
        )
        self.conn.commit()

    def delete_memory(self, mid: str) -> bool:
        existing = self.get_memory(mid)
        if not existing:
            return False
        self.conn.execute("DELETE FROM memory_edges WHERE source_id=? OR target_id=?", (mid, mid))
        cur = self.conn.execute("DELETE FROM memories WHERE id=?", (mid,))
        if existing["memory_type"] not in {
            "project_core", "latest_conversation_summary", "project_summary",
        }:
            self._bump_project_revision(self.conn, existing["project_id"])
        self.conn.commit()
        return cur.rowcount > 0

    def deprecate_memory(self, mid: str) -> bool:
        existing = self.get_memory(mid)
        if not existing:
            return False
        now = _now()
        cur = self.conn.execute(
            "UPDATE memories SET status='deprecated', deprecated_at=? WHERE id=?", (now, mid)
        )
        if existing["memory_type"] not in {
            "project_core", "latest_conversation_summary", "project_summary",
        }:
            self._bump_project_revision(self.conn, existing["project_id"])
        self.conn.commit()
        return cur.rowcount > 0

    def list_memories(
        self, project_id: str | None = None, wing_id: str | None = None,
        status: str = "active", limit: int = 200,
    ) -> list[dict]:
        conditions = ["status=?"]
        params: list[Any] = [status]
        if project_id:
            conditions.append("project_id=?")
            params.append(project_id)
        if wing_id:
            conditions.append("wing_id=?")
            params.append(wing_id)
        where = " AND ".join(conditions)
        pinned = self.conn.execute(
            f"""SELECT * FROM memories WHERE {where}
                AND memory_type IN (
                    'project_core', 'latest_conversation_summary', 'project_summary'
                )
                ORDER BY CASE memory_type
                    WHEN 'project_core' THEN 0
                    WHEN 'latest_conversation_summary' THEN 1
                    ELSE 2 END
                LIMIT ?""",
            [*params, limit],
        ).fetchall()
        remaining = max(0, limit - len(pinned))
        ordinary = []
        if remaining:
            ordinary_rows = self.conn.execute(
                f"""SELECT * FROM memories WHERE {where}
                    ORDER BY score DESC, updated_at DESC LIMIT ?""",
                [*params, remaining + 3],
            ).fetchall()
            ordinary = [
                row for row in ordinary_rows
                if row["memory_type"] not in {
                    "project_core", "latest_conversation_summary", "project_summary",
                }
            ][:remaining]
        return [dict(row) for row in [*pinned, *ordinary]]

    def list_summary_memories(self, project_id: str, limit: int = 120) -> list[dict]:
        """Return the bounded, highest-value source set for project summaries."""
        priority_types = (
            "goal", "principle", "architecture", "decision", "preference",
            "product_rule", "coding_rule", "api_contract", "db_schema",
            "error_pattern", "practice_pattern", "retrieval_cue",
        )
        collected: list[dict] = []
        seen = set()
        per_type = max(4, min(12, limit // len(priority_types)))
        for memory_type in priority_types:
            rows = self.conn.execute(
                """SELECT * FROM memories
                   WHERE project_id=? AND status='active' AND memory_type=?
                     AND title NOT LIKE '[Graph]%'
                   ORDER BY score DESC, updated_at DESC LIMIT ?""",
                (project_id, memory_type, per_type),
            ).fetchall()
            for row in rows:
                item = dict(row)
                if item["id"] not in seen:
                    seen.add(item["id"])
                    collected.append(item)

        remaining = max(0, limit - len(collected))
        if remaining:
            placeholders = ",".join("?" for _ in priority_types)
            rows = self.conn.execute(
                f"""SELECT * FROM memories
                    WHERE project_id=? AND status='active'
                      AND memory_type NOT IN ({placeholders})
                      AND memory_type NOT IN (
                        'project_core', 'latest_conversation_summary', 'project_summary'
                      )
                      AND title NOT LIKE '[Graph]%'
                    ORDER BY updated_at DESC LIMIT ?""",
                (project_id, *priority_types, remaining),
            ).fetchall()
            collected.extend(dict(row) for row in rows)
        return collected[:limit]

    # ═══════════════════════════════════════════════════════════════════════
    # Memory Edges (graph relationships)
    # ═══════════════════════════════════════════════════════════════════════

    def add_edge(
        self,
        source_id: str,
        target_id: str,
        relation: str = "related_to",
        confidence_label: str = Confidence.INFERRED,
        confidence_score: float = 0.5,
        metadata: dict | None = None,
    ) -> dict:
        eid = _uid()
        now = _now()
        self.conn.execute(
            "INSERT INTO memory_edges (id, source_id, target_id, relation, confidence_label, confidence_score, metadata, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (eid, source_id, target_id, relation, confidence_label, confidence_score,
             _json_dumps(metadata or {}), now),
        )
        self.conn.commit()
        row = self.conn.execute("SELECT * FROM memory_edges WHERE id=?", (eid,)).fetchone()
        return dict(row)

    def get_neighbors(self, memory_id: str, direction: str = "both",
                      max_hops: int = 1) -> list[dict]:
        """Get graph neighbors of a memory node."""
        results: list[dict] = []
        if direction in ("out", "both"):
            rows = self.conn.execute(
                "SELECT * FROM memory_edges WHERE source_id=?", (memory_id,)
            ).fetchall()
            for r in rows:
                mem = self.get_memory(r["target_id"])
                if mem:
                    results.append({"edge": dict(r), "node": mem, "direction": "out"})
        if direction in ("in", "both"):
            rows = self.conn.execute(
                "SELECT * FROM memory_edges WHERE target_id=?", (memory_id,)
            ).fetchall()
            for r in rows:
                mem = self.get_memory(r["source_id"])
                if mem:
                    results.append({"edge": dict(r), "node": mem, "direction": "in"})
        return results

    def find_path(self, source_id: str, target_id: str, max_depth: int = 4) -> list[dict] | None:
        """BFS path between two nodes."""
        from collections import deque
        if source_id == target_id:
            return []
        visited = {source_id}
        queue = deque([(source_id, [])])
        while queue:
            current, path = queue.popleft()
            if len(path) >= max_depth:
                continue
            neighbors = self.get_neighbors(current, direction="both")
            for n in neighbors:
                nid = n["node"]["id"]
                if nid == target_id:
                    return path + [n]
                if nid not in visited:
                    visited.add(nid)
                    queue.append((nid, path + [n]))
        return None

    # ═══════════════════════════════════════════════════════════════════════
    # Temporal Knowledge Graph
    # ═══════════════════════════════════════════════════════════════════════

    def add_triple(
        self,
        subject: str,
        predicate: str,
        obj: str,
        valid_from: str | None = None,
        valid_to: str | None = None,
        confidence_label: str = Confidence.INFERRED,
        confidence_score: float = 0.5,
        drawer_ref: str | None = None,
        metadata: dict | None = None,
    ) -> dict:
        tid = _uid()
        now = _now()
        self.conn.execute(
            """INSERT INTO temporal_triples (id, subject, predicate, object,
               valid_from, valid_to, confidence_label, confidence_score,
               drawer_ref, metadata, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (tid, subject, predicate, obj, valid_from, valid_to,
             confidence_label, confidence_score, drawer_ref,
             _json_dumps(metadata or {}), now),
        )
        self.conn.commit()
        row = self.conn.execute("SELECT * FROM temporal_triples WHERE id=?", (tid,)).fetchone()
        return dict(row)

    def query_entity(self, entity: str, direction: str = "both",
                     as_of: str | None = None) -> list[dict]:
        """Query all triples about an entity, optionally filtered by time."""
        if as_of:
            rows = self.conn.execute(
                """SELECT * FROM temporal_triples
                   WHERE (subject=? OR object=?)
                   AND (valid_from IS NULL OR valid_from <= ?)
                   AND (valid_to IS NULL OR valid_to >= ?)
                   AND invalidated_at IS NULL
                   ORDER BY created_at DESC""",
                (entity, entity, as_of, as_of),
            ).fetchall()
        elif direction == "both":
            rows = self.conn.execute(
                "SELECT * FROM temporal_triples WHERE (subject=? OR object=?) AND invalidated_at IS NULL ORDER BY created_at DESC",
                (entity, entity),
            ).fetchall()
        elif direction == "out":
            rows = self.conn.execute(
                "SELECT * FROM temporal_triples WHERE subject=? AND invalidated_at IS NULL ORDER BY created_at DESC",
                (entity,),
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM temporal_triples WHERE object=? AND invalidated_at IS NULL ORDER BY created_at DESC",
                (entity,),
            ).fetchall()
        return [dict(r) for r in rows]

    def invalidate_triple(self, triple_id: str, ended: str | None = None) -> bool:
        """Mark a triple as invalidated (no longer true)."""
        now = _now()
        cur = self.conn.execute(
            "UPDATE temporal_triples SET invalidated_at=?, valid_to=? WHERE id=?",
            (now, ended, triple_id),
        )
        self.conn.commit()
        return cur.rowcount > 0

    def get_timeline(self, entity: str) -> list[dict]:
        """Get a timeline of changes for an entity."""
        rows = self.conn.execute(
            """SELECT * FROM temporal_triples
               WHERE subject=? OR object=?
               ORDER BY COALESCE(valid_from, created_at) DESC""",
            (entity, entity),
        ).fetchall()
        return [dict(r) for r in rows]

    # ═══════════════════════════════════════════════════════════════════════
    # Memory Candidates (enhanced)
    # ═══════════════════════════════════════════════════════════════════════

    def create_candidate(
        self,
        project_id: str,
        source_type: str,
        raw_text: str,
        extracted_title: str | None = None,
        extracted_content: str | None = None,
        candidate_type: str | None = None,
        wing_id: str | None = None,
        room_id: str | None = None,
        hall_id: str = "general",
        confidence_label: str = Confidence.INFERRED,
        reason: str | None = None,
        importance: float = 0.0,
        confidence: float = 0.0,
        novelty: float = 0.0,
        reusability: float = 0.0,
        actionability: float = 0.0,
        profile_id: str | None = None,
        memory_layer: str = "semantic",
        base_score: float | None = None,
        store_score: float | None = None,
        trait_features: dict | str | None = None,
        profession_features: dict | str | None = None,
        score_reason: str = "",
    ) -> dict:
        cid = _uid()
        now = _now()
        score = self._calc_score(importance, confidence, novelty, reusability, actionability)
        base_score = self._normalize_float(base_score, score)
        store_score = self._normalize_float(store_score, score)
        trait_features = parse_json_object(trait_features)
        profession_features = parse_json_object(profession_features)
        self.conn.execute(
            """INSERT INTO memory_candidates (id, project_id, profile_id, memory_layer,
               wing_id, room_id, hall_id,
               source_type, raw_text, extracted_title, extracted_content,
               candidate_type, reason, confidence_label,
               importance, confidence, novelty, reusability, actionability,
               base_score, store_score, score, trait_features, profession_features,
               score_reason, status, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'pending',?)""",
            (
                cid, project_id, profile_id, memory_layer,
                wing_id, room_id, hall_id,
                source_type, raw_text, extracted_title, extracted_content,
                candidate_type, reason, confidence_label,
                importance, confidence, novelty, reusability, actionability,
                base_score, store_score, store_score,
                _json_dumps(trait_features), _json_dumps(profession_features),
                score_reason, now,
            ),
        )
        self.conn.commit()
        return self.get_candidate(cid)  # type: ignore

    def get_candidate(self, cid: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM memory_candidates WHERE id=?", (cid,)).fetchone()
        return dict(row) if row else None

    def update_candidate(self, cid: str, **kwargs) -> dict | None:
        now = _now()
        score_fields = {"importance", "confidence", "novelty", "reusability", "actionability"}
        if score_fields & set(kwargs.keys()):
            existing = self.get_candidate(cid)
            if existing:
                merged = {**existing, **kwargs}
                calculated = self._calc_score(
                    merged["importance"], merged["confidence"],
                    merged["novelty"], merged["reusability"], merged["actionability"],
                )
                kwargs.setdefault("base_score", calculated)
                kwargs.setdefault("store_score", calculated)
                kwargs["score"] = kwargs["store_score"]
        for json_field in ("trait_features", "profession_features"):
            if json_field in kwargs:
                kwargs[json_field] = _json_dumps(parse_json_object(kwargs[json_field]))
        kwargs["reviewed_at"] = now
        set_clause = ", ".join(f"{k}=?" for k in kwargs)
        values = list(kwargs.values()) + [cid]
        self.conn.execute(f"UPDATE memory_candidates SET {set_clause} WHERE id=?", values)
        self.conn.commit()
        return self.get_candidate(cid)

    def list_pending_candidates(self, project_id: str | None = None,
                                wing_id: str | None = None) -> list[dict]:
        conditions = ["status='pending'"]
        params: list[Any] = []
        if project_id:
            conditions.append("project_id=?")
            params.append(project_id)
        if wing_id:
            conditions.append("wing_id=?")
            params.append(wing_id)
        where = " AND ".join(conditions)
        rows = self.conn.execute(
            f"SELECT * FROM memory_candidates WHERE {where} ORDER BY score DESC", params
        ).fetchall()
        return [dict(r) for r in rows]

    # ═══════════════════════════════════════════════════════════════════════
    # Reviews, Compactions, Tasks, Decisions
    # ═══════════════════════════════════════════════════════════════════════

    def create_review(self, candidate_id: str, decision: str,
                      merged_to: str | None = None, reason: str | None = None,
                      reviewer: str = "memory_curator") -> dict:
        rid = _uid()
        now = _now()
        self.conn.execute(
            "INSERT INTO memory_reviews (id, candidate_id, reviewer, decision, merged_to, reason, created_at) VALUES (?,?,?,?,?,?,?)",
            (rid, candidate_id, reviewer, decision, merged_to, reason, now),
        )
        self.conn.commit()
        row = self.conn.execute("SELECT * FROM memory_reviews WHERE id=?", (rid,)).fetchone()
        return dict(row)

    def create_compaction(self, project_id: str, scope: str = "all",
                          wing_id: str | None = None, memories_before: int = 0,
                          memories_after: int = 0, removed_count: int = 0,
                          merged_count: int = 0, deprecated_count: int = 0,
                          summary: str = "") -> dict:
        cid = _uid()
        now = _now()
        self.conn.execute(
            """INSERT INTO memory_compactions (id, project_id, wing_id, scope,
               memories_before, memories_after, removed_count, merged_count,
               deprecated_count, summary, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (cid, project_id, wing_id, scope, memories_before, memories_after,
             removed_count, merged_count, deprecated_count, summary, now),
        )
        self.conn.commit()
        row = self.conn.execute("SELECT * FROM memory_compactions WHERE id=?", (cid,)).fetchone()
        return dict(row)

    def record_task_snapshot(self, project_id: str, task_name: str,
                             status: str = "pending", completed: list[str] | None = None,
                             remaining: list[str] | None = None,
                             notes: str = "") -> dict:
        tid = _uid()
        now = _now()
        self.conn.execute(
            "INSERT INTO task_snapshots (id, project_id, task_name, status, completed, remaining, notes, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (tid, project_id, task_name, status, _json_dumps(completed or []),
             _json_dumps(remaining or []), notes, now),
        )
        self.conn.commit()
        row = self.conn.execute("SELECT * FROM task_snapshots WHERE id=?", (tid,)).fetchone()
        return dict(row)

    def get_latest_task_snapshot(self, project_id: str, task_name: str) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM task_snapshots WHERE project_id=? AND task_name=? ORDER BY created_at DESC LIMIT 1",
            (project_id, task_name),
        ).fetchone()
        return dict(row) if row else None

    def list_task_snapshots(self, project_id: str, limit: int = 50) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM task_snapshots WHERE project_id=? ORDER BY created_at DESC LIMIT ?",
            (project_id, limit),
        ).fetchall()
        return [dict(r) for r in rows]

    def record_decision(self, project_id: str, title: str, content: str,
                        rationale: str = "",
                        alternatives: list[str] | None = None) -> dict:
        did = _uid()
        now = _now()
        self.conn.execute(
            "INSERT INTO decisions (id, project_id, title, content, rationale, alternatives, created_at) VALUES (?,?,?,?,?,?,?)",
            (did, project_id, title, content, rationale, _json_dumps(alternatives or []), now),
        )
        self.conn.commit()
        row = self.conn.execute("SELECT * FROM decisions WHERE id=?", (did,)).fetchone()
        return dict(row)

    def list_decisions(self, project_id: str, limit: int = 50) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM decisions WHERE project_id=? ORDER BY created_at DESC LIMIT ?",
            (project_id, limit),
        ).fetchall()
        return [dict(r) for r in rows]

    # ═══════════════════════════════════════════════════════════════════════
    # Helpers
    # ═══════════════════════════════════════════════════════════════════════

    def record_outcome(
        self,
        project_id: str,
        outcome_type: str,
        task: str = "",
        memory_ids: list[str] | None = None,
        feedback: str = "",
        reflection: str = "",
        profile_id: str | None = None,
    ) -> dict:
        oid = _uid()
        now = _now()
        memory_ids = self._normalize_string_list(memory_ids)
        self.conn.execute(
            """INSERT INTO outcome_records
               (id, project_id, profile_id, task, outcome_type, memory_ids,
                feedback, reflection, created_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (
                oid, project_id, profile_id, task, outcome_type,
                _json_dumps(memory_ids), feedback, reflection, now,
            ),
        )
        for memory_id in memory_ids:
            existing = self.get_memory(memory_id)
            if not existing:
                continue
            current = float(existing.get("store_score") or existing.get("score") or 0)
            if outcome_type == "success":
                new_score = min(1.0, current + 0.03)
                self.conn.execute(
                    """UPDATE memories
                       SET store_score=?, score=?, hit_count=hit_count+1,
                           last_hit_at=?, updated_at=?
                       WHERE id=?""",
                    (new_score, new_score, now, now, memory_id),
                )
            elif outcome_type in {"ineffective", "harmful"}:
                delta = 0.05 if outcome_type == "ineffective" else 0.12
                new_score = max(0.0, current - delta)
                promotion_state = (
                    "quarantined"
                    if outcome_type == "harmful"
                    else existing.get("promotion_state", "raw")
                )
                self.conn.execute(
                    """UPDATE memories
                       SET store_score=?, score=?, promotion_state=?, updated_at=?
                       WHERE id=?""",
                    (new_score, new_score, promotion_state, now, memory_id),
                )
        self._bump_project_revision(self.conn, project_id)
        self.conn.commit()
        row = self.conn.execute(
            "SELECT * FROM outcome_records WHERE id=?", (oid,)
        ).fetchone()
        return dict(row)

    def list_outcomes(self, project_id: str | None = None, limit: int = 50) -> list[dict]:
        params: list[Any] = []
        where = ""
        if project_id:
            where = "WHERE project_id=?"
            params.append(project_id)
        rows = self.conn.execute(
            f"SELECT * FROM outcome_records {where} ORDER BY created_at DESC LIMIT ?",
            [*params, limit],
        ).fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def _calc_score(importance: float, confidence: float, novelty: float,
                    reusability: float, actionability: float) -> float:
        return round(
            importance * 0.30 + confidence * 0.20 +
            novelty * 0.15 + reusability * 0.20 + actionability * 0.15, 4)

    def get_stats(self, project_id: str | None = None) -> dict:
        """Get memory stats for a project."""
        params: list[Any] = []
        where = ""
        if project_id:
            where = "WHERE project_id=?"
            params = [project_id]

        total = self.conn.execute(
            f"SELECT COUNT(*) as c FROM memories {where}", params
        ).fetchone()["c"]
        by_type = {}
        rows = self.conn.execute(
            f"SELECT memory_type, COUNT(*) as c FROM memories {where} GROUP BY memory_type", params
        ).fetchall()
        for r in rows:
            by_type[r["memory_type"]] = r["c"]
        by_confidence = {}
        rows2 = self.conn.execute(
            f"SELECT confidence_label, COUNT(*) as c FROM memories {where} GROUP BY confidence_label", params
        ).fetchall()
        for r in rows2:
            by_confidence[r["confidence_label"]] = r["c"]
        by_layer = {}
        rows3 = self.conn.execute(
            f"SELECT memory_layer, COUNT(*) as c FROM memories {where} GROUP BY memory_layer", params
        ).fetchall()
        for r in rows3:
            by_layer[r["memory_layer"] or "semantic"] = r["c"]
        by_profile = {}
        rows4 = self.conn.execute(
            f"SELECT profile_id, COUNT(*) as c FROM memories {where} GROUP BY profile_id", params
        ).fetchall()
        for r in rows4:
            by_profile[r["profile_id"] or "unprofiled"] = r["c"]

        edge_count = self.conn.execute("SELECT COUNT(*) as c FROM memory_edges").fetchone()["c"]
        triple_count = self.conn.execute("SELECT COUNT(*) as c FROM temporal_triples WHERE invalidated_at IS NULL").fetchone()["c"]
        outcome_count = self.conn.execute(
            "SELECT COUNT(*) as c FROM outcome_records"
            + (" WHERE project_id=?" if project_id else ""),
            params,
        ).fetchone()["c"]

        return {
            "total_memories": total,
            "by_type": by_type,
            "by_confidence": by_confidence,
            "by_layer": by_layer,
            "by_profile": by_profile,
            "total_edges": edge_count,
            "active_triples": triple_count,
            "outcomes": outcome_count,
        }

    def close(self) -> None:
        self._closed = True
        with self._connections_lock:
            connections = list(self._connections)
            self._connections.clear()
        for connection in connections:
            try:
                connection.close()
            except sqlite3.Error:
                pass
