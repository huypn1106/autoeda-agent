"""Report versioning service: create, read, patch (edit), diff, and optimistic locking."""
from __future__ import annotations

import copy
import uuid
from datetime import datetime, timezone
from typing import Any

from .store import ReportStore


class ReportConflictError(RuntimeError):
    """Raised when a mutation or turn targets a stale base_version."""


class ReportService:
    """Manages immutable versioned AutoEDA reports."""

    def __init__(self, store: ReportStore | None = None) -> None:
        self.store = store or ReportStore()

    def create_from_session(self, session: dict[str, Any], *, user_id: str | None = None) -> dict[str, Any]:
        report_id = f"r_{uuid.uuid4().hex[:8]}"
        owner = user_id or session.get("user_id") or "user_alice"
        findings_entries: list[dict[str, Any]] = []
        for idx, f in enumerate(session.get("findings", [])):
            self.store.put_finding(report_id, f)
            findings_entries.append(
                {
                    "finding_id": f["finding_id"],
                    "pinned": False,
                    "hidden": False,
                    "order": idx,
                    "origin_turn_id": None,
                }
            )
        self.store.put_profile(report_id, session.get("profile", {}))

        version_doc: dict[str, Any] = {
            "report_id": report_id,
            "version": 1,
            "parent_version": None,
            "session_id": session["session_id"],
            "user_id": owner,
            "dataset_ref": copy.deepcopy(session["dataset_ref"]),
            "findings": findings_entries,
            "notes": [],
            "summary": {
                "text": str(session.get("summary") or ""),
                "narrative_status": "fallback_template",
            },
            "created_by_turn": None,
            "change_kind": "initial",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        self.store.save_version(version_doc)
        return self.hydrate_report(version_doc)

    def _check_base_version(self, report_id: str, base_version: int) -> dict[str, Any]:
        latest_num = self.store.latest_version_number(report_id)
        if latest_num is None:
            raise KeyError(f"Report not found: {report_id}")
        if base_version != latest_num:
            raise ReportConflictError(
                f"Stale base_version={base_version}; latest version for {report_id} is {latest_num}."
            )
        latest = self.store.get_version(report_id, latest_num)
        assert latest is not None
        return latest

    def _check_owner(self, doc: dict[str, Any], user_id: str | None) -> None:
        if user_id and doc.get("user_id") and doc["user_id"] != user_id:
            raise PermissionError(f"User {user_id!r} cannot modify report owned by {doc['user_id']!r}.")

    def hydrate_report(self, version_doc: dict[str, Any]) -> dict[str, Any]:
        """Attach finding objects, profile summary, versions list, and turn history for API/UI."""
        rid = version_doc["report_id"]
        finding_map = self.store.get_all_findings(rid)
        entries_sorted = sorted(version_doc["findings"], key=lambda e: (not e["pinned"], e["order"]))
        hydrated_findings = []
        for entry in entries_sorted:
            f = finding_map.get(entry["finding_id"])
            if f is None:
                continue
            hydrated_findings.append(
                {
                    **entry,
                    "finding": f,
                    "notes": [n for n in version_doc["notes"] if n["finding_id"] == entry["finding_id"]],
                }
            )
        all_versions = [
            {
                "version": v["version"],
                "parent_version": v["parent_version"],
                "change_kind": v.get("change_kind", "initial"),
                "created_by_turn": v.get("created_by_turn"),
                "finding_count": len(v["findings"]),
                "created_at": v["created_at"],
            }
            for v in self.store.list_versions(rid)
        ]
        return {
            **version_doc,
            "hydrated_findings": hydrated_findings,
            "profile": self.store.get_profile(rid),
            "versions": all_versions,
            "turns": self.store.list_turns(rid),
        }

    def get_report(self, report_id: str, version: int | None = None) -> dict[str, Any]:
        doc = self.store.get_version(report_id, version)
        if doc is None:
            raise KeyError(f"Report {report_id} (version={version}) not found")
        return self.hydrate_report(doc)

    def patch_report(
        self,
        report_id: str,
        *,
        base_version: int,
        user_id: str | None = None,
        pin_finding_id: str | None = None,
        unpin_finding_id: str | None = None,
        hide_finding_id: str | None = None,
        unhide_finding_id: str | None = None,
        reorder_finding_ids: list[str] | None = None,
        note: dict[str, str] | None = None,
        created_by_turn: str | None = None,
    ) -> dict[str, Any]:
        latest = self._check_base_version(report_id, base_version)
        self._check_owner(latest, user_id)

        new_findings = copy.deepcopy(latest["findings"])
        new_notes = copy.deepcopy(latest["notes"])
        by_id = {e["finding_id"]: e for e in new_findings}

        if pin_finding_id:
            if pin_finding_id not in by_id:
                raise KeyError(f"Finding {pin_finding_id} not in report {report_id}")
            by_id[pin_finding_id]["pinned"] = True
        if unpin_finding_id and unpin_finding_id in by_id:
            by_id[unpin_finding_id]["pinned"] = False
        if hide_finding_id:
            if hide_finding_id not in by_id:
                raise KeyError(f"Finding {hide_finding_id} not in report {report_id}")
            by_id[hide_finding_id]["hidden"] = True
        if unhide_finding_id and unhide_finding_id in by_id:
            by_id[unhide_finding_id]["hidden"] = False
        if reorder_finding_ids:
            pos = {fid: i for i, fid in enumerate(reorder_finding_ids)}
            next_idx = len(pos)
            for e in new_findings:
                e["order"] = pos[e["finding_id"]] if e["finding_id"] in pos else next_idx
                if e["finding_id"] not in pos:
                    next_idx += 1
        if note:
            fid = note["finding_id"]
            if fid not in by_id:
                raise KeyError(f"Finding {fid} not in report {report_id}")
            new_notes.append(
                {
                    "finding_id": fid,
                    "text": note["text"],
                    "user": user_id or latest["user_id"],
                    "created_at": datetime.now(timezone.utc).isoformat(),
                }
            )

        new_ver = {
            **latest,
            "version": latest["version"] + 1,
            "parent_version": latest["version"],
            "findings": new_findings,
            "notes": new_notes,
            "created_by_turn": created_by_turn,
            "change_kind": "edit",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        self.store.save_version(new_ver)
        return self.hydrate_report(new_ver)

    def append_findings(
        self,
        report_id: str,
        *,
        base_version: int,
        new_findings: list[dict[str, Any]],
        origin_turn_id: str,
        user_id: str | None = None,
        summary_text: str | None = None,
    ) -> dict[str, Any]:
        latest = self._check_base_version(report_id, base_version)
        self._check_owner(latest, user_id)

        entries = copy.deepcopy(latest["findings"])
        existing_ids = {e["finding_id"] for e in entries}
        # Prepend newly discovered findings so users immediately see them at the top
        for f in new_findings:
            self.store.put_finding(report_id, f)
            if f["finding_id"] not in existing_ids:
                entries.insert(
                    0,
                    {
                        "finding_id": f["finding_id"],
                        "pinned": False,
                        "hidden": False,
                        "order": 0,
                        "origin_turn_id": origin_turn_id,
                    },
                )
        for idx, e in enumerate(entries):
            e["order"] = idx

        summary = copy.deepcopy(latest["summary"])
        if summary_text:
            summary["text"] = summary_text

        new_ver = {
            **latest,
            "version": latest["version"] + 1,
            "parent_version": latest["version"],
            "findings": entries,
            "summary": summary,
            "created_by_turn": origin_turn_id,
            "change_kind": "analysis",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        self.store.save_version(new_ver)
        return self.hydrate_report(new_ver)

    def diff_versions(self, report_id: str, from_version: int, to_version: int) -> dict[str, Any]:
        v_from = self.store.get_version(report_id, from_version)
        v_to = self.store.get_version(report_id, to_version)
        if v_from is None or v_to is None:
            raise KeyError(f"Version not found for report {report_id}: from={from_version}, to={to_version}")

        from_map = {e["finding_id"]: e for e in v_from["findings"]}
        to_map = {e["finding_id"]: e for e in v_to["findings"]}

        added = [fid for fid in to_map if fid not in from_map]
        removed = [fid for fid in from_map if fid not in to_map]
        changed: list[dict[str, Any]] = []
        for fid in to_map:
            if fid in from_map:
                a, b = from_map[fid], to_map[fid]
                diffs = {}
                for field in ("pinned", "hidden", "order"):
                    if a.get(field) != b.get(field):
                        diffs[field] = {"from": a.get(field), "to": b.get(field)}
                if diffs:
                    changed.append({"finding_id": fid, "changes": diffs})

        from_notes = {(n["finding_id"], n["text"], n["created_at"]) for n in v_from["notes"]}
        added_notes = [
            n for n in v_to["notes"] if (n["finding_id"], n["text"], n["created_at"]) not in from_notes
        ]

        return {
            "report_id": report_id,
            "from_version": from_version,
            "to_version": to_version,
            "added_finding_ids": added,
            "removed_finding_ids": removed,
            "changed_findings": changed,
            "added_notes": added_notes,
        }
