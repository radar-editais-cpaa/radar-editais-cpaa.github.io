from __future__ import annotations

import datetime as dt
import json
import sqlite3
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .dates import compute_urgency_badge, format_date_br, has_far_future_sentinel, now_iso, parse_single_date
from .dedup import are_duplicates, merge_editais
from .models import Edital, RunStats, SourceHealth


_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS editais (
    uid TEXT PRIMARY KEY,
    canonical_url TEXT,
    call_code TEXT,
    title TEXT NOT NULL,
    agency TEXT,
    sources_json TEXT,
    scope TEXT,
    category TEXT,
    modality TEXT,
    eligibility TEXT,
    eligibility_reason TEXT,
    adherence TEXT,
    score INTEGER,
    matched_themes_json TEXT,
    summary TEXT,
    value_text TEXT,
    global_value_brl REAL,
    project_value_brl REAL,
    currency TEXT,
    is_high_value INTEGER,
    needs_manual_review INTEGER,
    major_agency INTEGER,
    deadline_text TEXT,
    deadline_iso TEXT,
    is_rolling INTEGER,
    days_remaining INTEGER,
    urgency_badge TEXT,
    status TEXT,
    exclusion_reason TEXT,
    notes TEXT,
    pdf_url TEXT,
    content_hash TEXT,
    analyzed_by TEXT,
    analyzed_hash TEXT,
    first_seen_at TEXT,
    last_seen_at TEXT,
    previous_deadline_iso TEXT,
    change_type TEXT,
    priority_rank INTEGER,
    funder_hint TEXT DEFAULT '',
    title_pt TEXT DEFAULT '',
    partnership_info TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    started_at TEXT,
    finished_at TEXT,
    mode TEXT,
    stats_json TEXT
);

CREATE TABLE IF NOT EXISTS source_status (
    source_id TEXT PRIMARY KEY,
    source_name TEXT,
    status TEXT,
    items_found INTEGER,
    error_message TEXT,
    duration_ms INTEGER,
    checked_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_editais_status ON editais(status);
CREATE INDEX IF NOT EXISTS idx_editais_deadline ON editais(deadline_iso);
CREATE INDEX IF NOT EXISTS idx_editais_high_value ON editais(is_high_value);
"""


def _edital_to_row(e: Edital) -> tuple:
    return (
        e.uid,
        e.canonical_url,
        e.call_code,
        e.title,
        e.agency,
        json.dumps(e.sources, ensure_ascii=False),
        e.scope,
        e.category,
        e.modality,
        e.eligibility,
        e.eligibility_reason,
        e.adherence,
        int(e.score),
        json.dumps(e.matched_themes, ensure_ascii=False),
        e.summary,
        e.value_text,
        e.global_value_brl,
        e.project_value_brl,
        e.currency,
        1 if e.is_high_value else 0,
        1 if e.needs_manual_review else 0,
        1 if e.major_agency else 0,
        e.deadline_text,
        e.deadline_iso,
        1 if e.is_rolling else 0,
        e.days_remaining,
        e.urgency_badge,
        e.status,
        e.exclusion_reason,
        e.notes,
        e.pdf_url,
        e.content_hash,
        e.analyzed_by,
        e.analyzed_hash,
        e.first_seen_at,
        e.last_seen_at,
        e.previous_deadline_iso,
        e.change_type,
        int(e.priority_rank),
        e.funder_hint or "",
        e.title_pt or "",
        e.partnership_info or "",
    )


def _row_to_edital(row: sqlite3.Row) -> Edital:
    return Edital(
        uid=row["uid"],
        canonical_url=row["canonical_url"] or "",
        call_code=row["call_code"] or "",
        title=row["title"],
        agency=row["agency"] or "",
        sources=json.loads(row["sources_json"] or "[]"),
        scope=row["scope"] or "nacional",
        category=row["category"] or "",
        modality=row["modality"] or "",
        eligibility=row["eligibility"] or "",
        eligibility_reason=row["eligibility_reason"] or "",
        adherence=row["adherence"] or "",
        score=int(row["score"] or 0),
        matched_themes=json.loads(row["matched_themes_json"] or "[]"),
        summary=row["summary"] or "",
        value_text=row["value_text"] or "Não informado",
        global_value_brl=row["global_value_brl"],
        project_value_brl=row["project_value_brl"],
        currency=row["currency"] or "BRL",
        is_high_value=bool(row["is_high_value"]),
        needs_manual_review=bool(row["needs_manual_review"]),
        major_agency=bool(row["major_agency"]),
        deadline_text=row["deadline_text"] or "Não informado",
        deadline_iso=row["deadline_iso"],
        is_rolling=bool(row["is_rolling"]),
        days_remaining=row["days_remaining"],
        urgency_badge=row["urgency_badge"] or "",
        status=row["status"] or "aberto",
        exclusion_reason=row["exclusion_reason"] or "",
        notes=row["notes"] or "",
        pdf_url=row["pdf_url"] or "",
        content_hash=row["content_hash"] or "",
        analyzed_by=row["analyzed_by"] or "regras",
        analyzed_hash=row["analyzed_hash"] or "",
        first_seen_at=row["first_seen_at"] or "",
        last_seen_at=row["last_seen_at"] or "",
        previous_deadline_iso=row["previous_deadline_iso"],
        change_type=row["change_type"] or "ATIVO",
        priority_rank=int(row["priority_rank"] or 0),
        funder_hint=row["funder_hint"] if "funder_hint" in row.keys() and row["funder_hint"] else "",
        title_pt=row["title_pt"] if "title_pt" in row.keys() and row["title_pt"] else "",
        partnership_info=row["partnership_info"] if "partnership_info" in row.keys() and row["partnership_info"] else "",
    )


class EditalStorage:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(_SCHEMA_SQL)
        # Migração segura para bancos criados antes das novas colunas
        cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(editais)").fetchall()}
        if "funder_hint" not in cols:
            self.conn.execute("ALTER TABLE editais ADD COLUMN funder_hint TEXT DEFAULT ''")
        if "title_pt" not in cols:
            self.conn.execute("ALTER TABLE editais ADD COLUMN title_pt TEXT DEFAULT ''")
        if "partnership_info" not in cols:
            self.conn.execute("ALTER TABLE editais ADD COLUMN partnership_info TEXT DEFAULT ''")
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def get_all(self) -> List[Edital]:
        cur = self.conn.execute("SELECT * FROM editais ORDER BY priority_rank DESC, deadline_iso ASC")
        return [_row_to_edital(r) for r in cur.fetchall()]

    def find_matching_existing(self, candidate: Edital, existing_list: List[Edital], threshold: float = 0.84) -> Optional[Edital]:
        for ex in existing_list:
            if ex.uid == candidate.uid or are_duplicates(ex, candidate, title_threshold=threshold):
                return ex
        return None

    def upsert_batch(
        self,
        candidates: List[Edital],
        title_threshold: float = 0.84,
    ) -> Tuple[List[Edital], Dict[str, int]]:
        """Persiste editais com deduplicação contra o banco e detecção de novidades/prorrogações."""
        existing = self.get_all()
        ts = now_iso()
        counts = {"new": 0, "extended": 0, "updated": 0, "unchanged": 0}
        saved: List[Edital] = []

        for cand in candidates:
            match = self.find_matching_existing(cand, existing, threshold=title_threshold)
            if match is None:
                cand.first_seen_at = cand.first_seen_at or ts
                cand.last_seen_at = ts
                cand.change_type = "NOVO"
                self._insert_or_replace(cand)
                existing.append(cand)
                saved.append(cand)
                counts["new"] += 1
                continue

            old_deadline = match.deadline_iso
            old_hash = match.content_hash
            old_analyzed_hash = match.analyzed_hash
            old_analyzed_by = match.analyzed_by
            old_uid = match.uid
            old_first_seen = match.first_seen_at

            merged = merge_editais(match, cand)
            merged.uid = old_uid
            merged.first_seen_at = old_first_seen or ts
            merged.last_seen_at = ts

            # Se o candidato veio da análise do Gemini, mantém os campos refinados
            if cand.analyzed_by == "regras+gemini":
                merged.category = cand.category
                merged.eligibility = cand.eligibility
                merged.eligibility_reason = cand.eligibility_reason
                merged.adherence = cand.adherence
                merged.modality = cand.modality
                merged.summary = cand.summary
                merged.value_text = cand.value_text
                merged.global_value_brl = cand.global_value_brl
                merged.project_value_brl = cand.project_value_brl
                merged.is_high_value = cand.is_high_value
                merged.needs_manual_review = cand.needs_manual_review
                merged.notes = cand.notes or merged.notes
                merged.status = cand.status
                merged.exclusion_reason = cand.exclusion_reason
                merged.funder_hint = cand.funder_hint or merged.funder_hint
                merged.title_pt = cand.title_pt or merged.title_pt
                merged.partnership_info = cand.partnership_info or merged.partnership_info
                merged.pdf_url = cand.pdf_url or merged.pdf_url
                merged.is_rolling = cand.is_rolling or merged.is_rolling
                if cand.deadline_iso and not merged.deadline_iso:
                    merged.deadline_iso = cand.deadline_iso
                    merged.deadline_text = cand.deadline_text
                    merged.days_remaining = cand.days_remaining
                    merged.urgency_badge = cand.urgency_badge
                if (
                    cand.deadline_text
                    and cand.deadline_text != "Não informado"
                    and (not merged.deadline_text or merged.deadline_text == "Não informado")
                ):
                    merged.deadline_text = cand.deadline_text
                merged.analyzed_by = "regras+gemini"
                merged.analyzed_hash = cand.analyzed_hash or cand.content_hash
            else:
                merged.title_pt = match.title_pt or cand.title_pt
                merged.partnership_info = cand.partnership_info or match.partnership_info
                merged.analyzed_by = old_analyzed_by
                merged.analyzed_hash = old_analyzed_hash

            if cand.deadline_iso and old_deadline and cand.deadline_iso > old_deadline:
                merged.previous_deadline_iso = old_deadline
                merged.deadline_iso = cand.deadline_iso
                merged.deadline_text = cand.deadline_text
                merged.days_remaining = cand.days_remaining
                merged.urgency_badge = cand.urgency_badge
                if merged.status == "encerrado":
                    merged.status = "aberto"
                merged.change_type = "PRORROGADO"
                counts["extended"] += 1
            elif cand.deadline_iso and old_deadline and cand.deadline_iso < old_deadline and cand.analyzed_by == "regras":
                # Corrige prazo oficial caso a coleta anterior tivesse uma data deslocada/equivocada
                merged.deadline_iso = cand.deadline_iso
                merged.deadline_text = cand.deadline_text
                merged.days_remaining = cand.days_remaining
                merged.urgency_badge = cand.urgency_badge
                merged.change_type = "ATUALIZADO"
                counts["updated"] += 1
            elif cand.content_hash and cand.content_hash != old_hash:
                merged.content_hash = cand.content_hash
                merged.change_type = "ATUALIZADO"
                counts["updated"] += 1
            else:
                merged.change_type = "ATIVO"
                counts["unchanged"] += 1

            self._insert_or_replace(merged)
            saved.append(merged)

        self.conn.commit()
        return saved, counts

    def _insert_or_replace(self, edital: Edital) -> None:
        self.conn.execute(
            """
            INSERT OR REPLACE INTO editais (
                uid, canonical_url, call_code, title, agency, sources_json, scope,
                category, modality, eligibility, eligibility_reason, adherence, score,
                matched_themes_json, summary, value_text, global_value_brl,
                project_value_brl, currency, is_high_value, needs_manual_review,
                major_agency, deadline_text, deadline_iso, is_rolling, days_remaining,
                urgency_badge, status, exclusion_reason, notes, pdf_url, content_hash,
                analyzed_by, analyzed_hash, first_seen_at, last_seen_at,
                previous_deadline_iso, change_type, priority_rank, funder_hint,
                title_pt, partnership_info
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            _edital_to_row(edital),
        )

    def refresh_deadlines(
        self,
        urgent_days: int = 15,
        warning_days: int = 30,
        today: Optional[dt.date] = None,
    ) -> int:
        """Atualiza contagem regressiva e marca como encerrados editais vencidos."""
        ref_today = today or dt.date.today()
        expired_count = 0
        rows = self.get_all()
        for e in rows:
            # Normaliza datas cruas ISO / timestamps ou anos sentinela (ex.: 2076) sem deadline_iso
            if not e.deadline_iso and e.deadline_text and e.deadline_text != "Não informado":
                if has_far_future_sentinel(e.deadline_text):
                    e.is_rolling = True
                    e.deadline_text = "Fluxo contínuo"
                else:
                    parsed_iso = parse_single_date(e.deadline_text)
                    if parsed_iso:
                        e.deadline_iso = parsed_iso
                        e.deadline_text = (
                            "Fluxo contínuo até {}".format(format_date_br(parsed_iso))
                            if e.is_rolling
                            else format_date_br(parsed_iso)
                        )
            elif e.deadline_iso and e.deadline_text:
                raw_dl = e.deadline_text.strip()
                if raw_dl == e.deadline_iso or (raw_dl.startswith(e.deadline_iso) and "T" in raw_dl):
                    e.deadline_text = (
                        "Fluxo contínuo até {}".format(format_date_br(e.deadline_iso))
                        if e.is_rolling
                        else format_date_br(e.deadline_iso)
                    )
                elif raw_dl.lower().startswith("fluxo contínuo até ") and e.deadline_iso in raw_dl:
                    e.deadline_text = "Fluxo contínuo até {}".format(format_date_br(e.deadline_iso))

            days, badge = compute_urgency_badge(
                e.deadline_iso,
                is_rolling=e.is_rolling,
                urgent_days=urgent_days,
                warning_days=warning_days,
                today=ref_today,
            )
            e.days_remaining = days
            e.urgency_badge = badge
            if e.status == "aberto" and days is not None and days < 0:
                e.status = "encerrado"
                e.change_type = "ENCERRADO"
                expired_count += 1
            self._insert_or_replace(e)
        self.conn.commit()
        return expired_count

    def save_source_health(self, health_list: List[SourceHealth]) -> None:
        for h in health_list:
            self.conn.execute(
                """
                INSERT OR REPLACE INTO source_status (
                    source_id, source_name, status, items_found, error_message, duration_ms, checked_at
                ) VALUES (?,?,?,?,?,?,?)
                """,
                (
                    h.source_id,
                    h.source_name,
                    h.status,
                    int(h.items_found),
                    h.error_message,
                    int(h.duration_ms),
                    h.checked_at,
                ),
            )
        self.conn.commit()

    def get_source_health(self) -> List[SourceHealth]:
        cur = self.conn.execute("SELECT * FROM source_status ORDER BY source_name ASC")
        return [
            SourceHealth(
                source_id=r["source_id"],
                source_name=r["source_name"],
                status=r["status"],
                items_found=int(r["items_found"] or 0),
                error_message=r["error_message"] or "",
                duration_ms=int(r["duration_ms"] or 0),
                checked_at=r["checked_at"] or "",
            )
            for r in cur.fetchall()
        ]

    def record_run(self, stats: RunStats) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO runs (run_id, started_at, finished_at, mode, stats_json) VALUES (?,?,?,?,?)",
            (
                stats.run_id,
                stats.started_at,
                stats.finished_at,
                stats.mode,
                json.dumps(stats.to_dict(), ensure_ascii=False),
            ),
        )
        self.conn.commit()
