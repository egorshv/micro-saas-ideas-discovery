#!/usr/bin/env python3
"""Offline structural and consistency checks; no network or market-truth claims.

Python 3.10+, standard library only. Implements the JSON Schema subset used by
this repository, not a general-purpose JSON Schema engine.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Iterable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parents[1]
WEIGHTS = {"demand": 30, "distribution": 25, "feasibility": 20,
           "economics": 15, "differentiation": 10}
DEFAULT_POLICY = {"lookback_days": 90, "context_days": 365,
                  "min_independent_signals": 3, "min_recent_signals": 2,
                  "min_commercial_signals": 1, "max_finalists": 3}
BUYER_SOURCES = {"user_post", "review", "job_post", "interview_note", "experiment_artifact"}
COMMERCIAL = {"purchase_intent", "reported_spend", "verified_payment"}
DEMAND_SIGNALS = COMMERCIAL | {"problem"}
RECOMMENDATIONS = {"TEST_FIRST", "BUILD_CANDIDATE"}
READABLE = {"read", "supplied"}
MAX_FILE_BYTES = 20 * 1024 * 1024
SUPPORTED_SCHEMA_KEYS = {
    "$schema", "title", "description", "type", "enum", "required", "properties",
    "additionalProperties", "items", "minItems", "maxItems", "uniqueItems",
    "minimum", "maximum", "minLength", "maxLength", "pattern", "format",
}


@dataclass(frozen=True)
class Issue:
    severity: str
    code: str
    path: str
    message: str


@dataclass
class Result:
    issues: list[Issue] = field(default_factory=list)
    statistics: dict[str, Any] = field(default_factory=dict)

    def add(self, code: str, path: str, message: str, *, warning: bool = False) -> None:
        self.issues.append(Issue("warning" if warning else "error", code, path, message))

    @property
    def ok(self) -> bool:
        return not any(i.severity == "error" for i in self.issues)

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "errors": sum(i.severity == "error" for i in self.issues),
                "warnings": sum(i.severity == "warning" for i in self.issues),
                "issues": [asdict(i) for i in self.issues], "statistics": self.statistics,
                "scope": "Offline consistency only; not source verification or market validation."}


def _reject_constant(value: str) -> None:
    raise ValueError(f"Non-finite JSON number is not allowed: {value}")


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"Duplicate JSON key: {key!r}")
        out[key] = value
    return out


def parse_json(text: str) -> Any:
    return json.loads(text, object_pairs_hook=_unique_keys, parse_constant=_reject_constant)


def read_text(path: Path) -> str:
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError(f"File exceeds {MAX_FILE_BYTES // (1024 * 1024)} MiB: {path}")
    return path.read_text(encoding="utf-8-sig")


def load_inputs(report_path: Path, evidence_path: Path) -> tuple[Any, list[Any]]:
    report = parse_json(read_text(report_path))
    evidence = []
    for line_no, line in enumerate(read_text(evidence_path).splitlines(), 1):
        if not line.strip():
            continue
        try:
            evidence.append(parse_json(line))
        except (ValueError, RecursionError) as exc:
            raise ValueError(f"{evidence_path}:{line_no}: {exc}") from exc
    return report, evidence


def check_schema_definition(schema: dict[str, Any]) -> None:
    """Fail closed when a local schema adds a keyword this checker does not support."""
    unknown = set(schema) - SUPPORTED_SCHEMA_KEYS
    if unknown:
        raise ValueError(f"Unsupported schema keywords: {sorted(unknown)}")
    for child in schema.get("properties", {}).values():
        check_schema_definition(child)
    if "items" in schema:
        check_schema_definition(schema["items"])
    if schema.get("format") not in (None, "date", "uri"):
        raise ValueError(f"Unsupported schema format: {schema['format']}")


def _is_type(value: Any, type_name: str) -> bool:
    return {
        "null": value is None,
        "boolean": type(value) is bool,
        "integer": type(value) is int,
        "number": type(value) is int or (type(value) is float and math.isfinite(value)),
        "string": isinstance(value, str),
        "array": isinstance(value, list),
        "object": isinstance(value, dict),
    }.get(type_name, False)


def _date(value: str) -> date:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("Date must use YYYY-MM-DD")
    return date.fromisoformat(value)


def _http_url(value: str) -> bool:
    try:
        url = urlsplit(value)
        return (url.scheme in ("http", "https") and bool(url.hostname)
                and not url.username and not url.password
                and not any(ch.isspace() for ch in value))
    except ValueError:
        return False


def validate_shape(value: Any, schema: dict[str, Any], path: str, result: Result) -> None:
    types = schema.get("type", [])
    types = [types] if isinstance(types, str) else types
    if types and not any(_is_type(value, kind) for kind in types):
        result.add("schema.type", path, f"Expected {types}; got {type(value).__name__}.")
        return
    if value is None:
        return
    if "enum" in schema and value not in schema["enum"]:
        result.add("schema.enum", path, f"Expected one of {schema['enum']!r}.")
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                result.add("schema.required", path, f"Missing required field {key!r}.")
        props = schema.get("properties", {})
        for key, item in value.items():
            if key not in props:
                if schema.get("additionalProperties") is False:
                    result.add("schema.extra", path, f"Unexpected field {key!r}.")
            else:
                validate_shape(item, props[key], f"{path}.{key}", result)
    elif isinstance(value, list):
        if len(value) < schema.get("minItems", 0) or len(value) > schema.get("maxItems", math.inf):
            result.add("schema.items", path, "Array length is outside schema bounds.")
        if schema.get("uniqueItems"):
            serialized = [json.dumps(x, sort_keys=True, ensure_ascii=False) for x in value]
            if len(set(serialized)) != len(serialized):
                result.add("schema.unique", path, "Duplicate array items.")
        for index, item in enumerate(value):
            if "items" in schema:
                validate_shape(item, schema["items"], f"{path}[{index}]", result)
    elif isinstance(value, str):
        if (len(value) < schema.get("minLength", 0)
                or len(value) > schema.get("maxLength", math.inf)
                or (schema.get("minLength", 0) > 0 and not value.strip())):
            result.add("schema.length", path, "String is blank or outside length bounds.")
        if "pattern" in schema and not re.fullmatch(schema["pattern"], value):
            result.add("schema.pattern", path, f"Does not match {schema['pattern']!r}.")
        if schema.get("format") == "date":
            try:
                _date(value)
            except ValueError:
                result.add("schema.date", path, "Invalid date; expected calendar date YYYY-MM-DD.")
        if schema.get("format") == "uri" and not _http_url(value):
            result.add("schema.uri", path, "Expected absolute HTTP(S) URL without credentials.")
    elif type(value) in (int, float):
        if value < schema.get("minimum", -math.inf) or value > schema.get("maximum", math.inf):
            result.add("schema.range", path, "Number is outside schema bounds.")


def canonical_url(value: str) -> str:
    """Remove common tracking parameters; preserve comment anchors and meaningful query keys."""
    url = urlsplit(value)
    query = [(k, v) for k, v in parse_qsl(url.query, keep_blank_values=True)
             if not k.lower().startswith("utm_") and k.lower() not in {"fbclid", "gclid", "msclkid"}]
    return urlunsplit((url.scheme.lower(), url.netloc.lower(), url.path.rstrip("/") or "/",
                       urlencode(sorted(query)), url.fragment))


def independent_groups(records: Iterable[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Conservative transitive grouping by origin, actor, company, URL or local artifact."""
    records = list(records)
    parent = list(range(len(records)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    seen: dict[tuple[str, str], int] = {}
    for index, rec in enumerate(records):
        keys = [(field, rec[field]) for field in ("origin_id", "actor_id", "organization_id") if rec[field]]
        if rec["url"]:
            keys.append(("url", canonical_url(rec["url"])))
        if rec["artifact_ref"]:
            keys.append(("artifact", rec["artifact_ref"].replace("\\", "/")))
        for key in keys:
            if key in seen:
                parent[find(index)] = find(seen[key])
            else:
                seen[key] = index
    groups: dict[int, list[dict[str, Any]]] = {}
    for index, rec in enumerate(records):
        groups.setdefault(find(index), []).append(rec)
    return list(groups.values())


def demand_statistics(records: list[dict[str, Any]], as_of: date,
                      policy: dict[str, Any], allow_synthetic: bool) -> dict[str, Any]:
    eligible = []
    for rec in records:
        event = rec["event_at"] or rec["published_at"]
        if not event:
            continue
        age = (as_of - _date(event)).days
        if (rec["access"] in READABLE and rec["source_kind"] in BUYER_SOURCES
                and rec["icp_fit"] == "yes" and rec["stance"] == "supports"
                and rec["actor_id"] and rec["commercial_signal"] in DEMAND_SIGNALS
                and rec["epistemic_status"] != "researcher_inference"
                and rec["reliability"] in {"high", "medium"}
                and (allow_synthetic or not rec["synthetic"])
                and 0 <= age <= policy["context_days"]):
            eligible.append(rec)
    groups = independent_groups(eligible)
    recent = sum(any((as_of - _date(rec["event_at"] or rec["published_at"])).days
                     <= policy["lookback_days"] for rec in group) for group in groups)
    commercial = sum(any(rec["commercial_signal"] in COMMERCIAL for rec in group) for group in groups)
    return {"eligible_records": len(eligible), "independent_signals": len(groups),
            "recent_signals": recent, "commercial_signals": commercial,
            "groups": [[rec["id"] for rec in group] for group in groups]}


def _walk_refs(value: Any, path: str = "report") -> Iterable[tuple[str, list[str]]]:
    if isinstance(value, dict):
        for key, child in value.items():
            child_path = f"{path}.{key}"
            if key in {"evidence_ids", "payment_evidence_ids"}:
                yield child_path, child
            else:
                yield from _walk_refs(child, child_path)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _walk_refs(child, f"{path}[{index}]")


def _close(a: float, b: float) -> bool:
    return math.isclose(a, b, rel_tol=0, abs_tol=0.011)


def validate_report(report: Any, evidence: Any, *, allow_synthetic: bool = False) -> Result:
    result = Result()
    schemas = [parse_json((ROOT / "assets" / name).read_text(encoding="utf-8"))
               for name in ("report.schema.json", "evidence.schema.json")]
    for schema in schemas:
        check_schema_definition(schema)
    validate_shape(report, schemas[0], "report", result)
    if not isinstance(evidence, list):
        result.add("schema.type", "evidence", "Evidence must be a list of JSONL records.")
        return result
    for index, rec in enumerate(evidence):
        validate_shape(rec, schemas[1], f"evidence[{index}]", result)
    if not result.ok:
        return result  # Do not dereference structurally invalid input.

    as_of = _date(report["as_of"])
    policy = report["policy"]
    candidates = report["candidates"]
    candidate_ids = {c["id"] for c in candidates}
    evidence_by_id = {rec["id"]: rec for rec in evidence}
    if len(candidate_ids) != len(candidates):
        result.add("id.duplicate", "report.candidates", "Candidate IDs must be unique.")
    if len(evidence_by_id) != len(evidence):
        result.add("id.duplicate", "evidence", "Evidence IDs must be unique.")
    for path, refs in _walk_refs(report):
        for ref in refs:
            if ref not in evidence_by_id:
                result.add("reference.missing", path, f"Unknown evidence ID {ref}.")

    if not _close(sum(policy["weights"].values()), 100):
        result.add("policy.weights", "report.policy.weights", "Weights must sum to 100.")
    changed = any(policy[k] != value for k, value in DEFAULT_POLICY.items()) or policy["weights"] != WEIGHTS
    if changed and not policy["override_reason"]:
        result.add("policy.override", "report.policy", "Non-default thresholds/weights require override_reason.")
    if policy["lookback_days"] > policy["context_days"]:
        result.add("policy.window", "report.policy", "lookback_days cannot exceed context_days.")
    if policy["min_recent_signals"] > policy["min_independent_signals"] or policy["min_commercial_signals"] > policy["min_independent_signals"]:
        result.add("policy.thresholds", "report.policy", "Recent/commercial minima cannot exceed the independent minimum.")
    founder = report["founder"]
    if founder["hours_per_week"] is not None:
        available = founder["hours_per_week"] * founder["development_weeks"]
        if founder["effective_build_hours"] > available:
            result.add("capacity.hours", "report.founder", "Effective build hours exceed stated weekly capacity.")
    elif not founder["assumptions"]:
        result.add("capacity.assumption", "report.founder", "Unknown weekly capacity needs an explicit assumption.")
    if report["research_status"] == "offline_fixture":
        if not allow_synthetic:
            result.add("synthetic.mode", "report.research_status", "Offline fixtures require --allow-synthetic; never treat them as market evidence.")
        if any(not rec["synthetic"] for rec in evidence):
            result.add("synthetic.mixed", "evidence", "Every fixture record must be explicitly synthetic.")
    elif any(rec["synthetic"] for rec in evidence):
        result.add("synthetic.mixed", "evidence", "Synthetic records belong only in offline_fixture reports.")
    if allow_synthetic:
        result.add("synthetic.allowed", "report", "TEST MODE: synthetic records are allowed for mechanics only.", warning=True)

    for rec in evidence:
        path = f"evidence.{rec['id']}"
        if not rec["url"] and not rec["artifact_ref"]:
            result.add("evidence.locator", path, "Provide a direct URL or a local artifact_ref.")
        if rec["artifact_ref"]:
            ref = rec["artifact_ref"]
            parts = PurePosixPath(ref.replace("\\", "/")).parts
            if (PurePosixPath(ref).is_absolute() or PureWindowsPath(ref).is_absolute()
                    or ".." in parts or ":" in ref or not parts):
                result.add("evidence.artifact_path", path, "artifact_ref must stay inside the research directory.")
        if rec["synthetic"] and not allow_synthetic:
            result.add("synthetic.record", path, "Synthetic records cannot validate a real research report.")
        if rec["url"]:
            host = urlsplit(rec["url"]).hostname or ""
            if (host.endswith(".invalid") or host in {"example.com", "example.org", "example.net"}) and not rec["synthetic"]:
                result.add("evidence.placeholder", path, "Placeholder domains cannot be real market evidence.")
        for field in ("published_at", "checked_at"):
            if rec[field] and _date(rec[field]) > as_of:
                result.add("date.future", f"{path}.{field}", "Date is later than report.as_of.")
        if rec["published_at"] and _date(rec["published_at"]) > _date(rec["checked_at"]) and rec["access"] in READABLE:
            result.add("date.order", path, "A read source cannot be published after its checked_at date.")
        if rec["event_at"] and _date(rec["event_at"]) > as_of and rec["commercial_signal"] in DEMAND_SIGNALS:
            result.add("date.future_event", path, "Future events are context, not completed demand signals.")
        for cid in rec["candidate_ids"]:
            if cid not in candidate_ids:
                result.add("reference.candidate", path, f"Unknown candidate {cid}.")
        if rec["commercial_signal"] == "verified_payment":
            if (rec["source_kind"] != "experiment_artifact" or rec["access"] not in READABLE
                    or rec["epistemic_status"] != "observed_fact" or rec["payment_for"] == "none"):
                result.add("payment.classification", path, "Verified payment needs a read/supplied payment artifact, observed_fact and payment_for.")
        if rec["commercial_signal"] == "reported_spend" and rec["epistemic_status"] != "source_claim":
            result.add("evidence.reported_spend", path, "Reported spending remains a source_claim, not observed payment.")
        if rec["source_kind"] in {"pricing", "official_docs", "news", "directory", "community_rules"} and rec["commercial_signal"] in DEMAND_SIGNALS:
            result.add("evidence.context", path, "This source kind is context, not a primary buyer demand signal.")
        if rec["access"] not in READABLE:
            result.add("evidence.unread", path, "Unread/snippet source cannot support strong factual claims or demand counts.", warning=True)

    if len(report["shortlist"]) > policy["max_finalists"]:
        result.add("shortlist.limit", "report.shortlist", "Too many finalists for policy.max_finalists.")
    for cid in report["shortlist"]:
        if cid not in candidate_ids:
            result.add("shortlist.missing", "report.shortlist", f"Unknown candidate {cid}.")
    if report["mode"] == "refresh" and (not report["previous_run"] or not report["change_log"]):
        result.add("refresh.history", "report", "Refresh needs previous_run and a change_log, including an explicit no-change entry when appropriate.")
    if report["mode"] != "refresh" and (report["previous_run"] or report["change_log"]):
        result.add("refresh.mode", "report", "History/change_log belong to refresh mode.")
    for entry in report["change_log"]:
        if entry["candidate_id"] is not None and entry["candidate_id"] not in candidate_ids:
            result.add("reference.candidate", "report.change_log", f"Unknown candidate {entry['candidate_id']}.")
    for query in report["search"]["queries"]:
        if _date(query["searched_at"]) > as_of:
            result.add("date.future", "report.search.queries", "Search cannot be after report.as_of.")
    if report["research_status"] == "live" and not report["search"]["queries"]:
        result.add("search.empty", "report.search", "Live research needs a search log.")

    for candidate in candidates:
        _validate_candidate(candidate, report, evidence_by_id, result, as_of, allow_synthetic)
    result.statistics["evidence_records"] = len(evidence)
    result.statistics["candidates"] = len(candidates)
    result.statistics["shortlisted"] = len(report["shortlist"])
    return result


def _validate_candidate(c: dict[str, Any], report: dict[str, Any], evidence_by_id: dict[str, dict[str, Any]],
                        result: Result, as_of: date, allow_synthetic: bool) -> None:
    path = f"report.candidates.{c['id']}"
    policy, founder = report["policy"], report["founder"]
    records = [evidence_by_id[eid] for eid in c["evidence_ids"] if eid in evidence_by_id]
    for rec in records:
        if c["id"] not in rec["candidate_ids"]:
            result.add("reference.membership", path, f"{rec['id']} does not link back to this candidate.")
    for subpath, refs in _walk_refs(c, path):
        if subpath == f"{path}.evidence_ids":
            continue
        for eid in refs:
            if eid not in c["evidence_ids"]:
                result.add("reference.scope", subpath, f"{eid} is not in this candidate's evidence_ids.")
    stats = demand_statistics(records, as_of, policy, allow_synthetic)
    result.statistics[c["id"]] = stats
    if c["gates"]["demand"]["status"] == "PASS":
        for stat, rule in (("independent_signals", "min_independent_signals"),
                           ("recent_signals", "min_recent_signals"),
                           ("commercial_signals", "min_commercial_signals")):
            if stats[stat] < policy[rule]:
                result.add("demand.threshold", path, f"{stat}={stats[stat]} is below {policy[rule]}; demand cannot PASS.")
    states = [gate["status"] for gate in c["gates"].values()]
    expected = "REJECT" if "FAIL" in states else "RESEARCH_MORE" if "UNKNOWN" in states else None
    if expected and c["verdict"] != expected:
        result.add("verdict.gates", path, f"Gate states require verdict {expected}.")
    if not expected and c["verdict"] not in RECOMMENDATIONS:
        result.add("verdict.gates", path, "All PASS requires TEST_FIRST or verified BUILD_CANDIDATE.")
    for name, gate in c["gates"].items():
        if gate["status"] == "UNKNOWN" and not gate["resolve_by"]:
            result.add("gate.next_step", f"{path}.gates.{name}", "UNKNOWN requires resolve_by.")
        if gate["status"] == "PASS" and name in {"demand", "buyer_access", "differentiation", "access_risk"} and not gate["evidence_ids"]:
            result.add("gate.evidence", f"{path}.gates.{name}", "PASS requires linked evidence for this gate.")
        if gate["status"] == "PASS" and name in {"buyer_access", "differentiation", "access_risk"}:
            linked = [evidence_by_id[eid] for eid in gate["evidence_ids"] if eid in evidence_by_id]
            if linked and not any(rec["access"] in READABLE for rec in linked):
                result.add("gate.readable", f"{path}.gates.{name}", "PASS cannot rely only on snippets or unavailable sources.")
    if c["id"] in report["shortlist"] and (c["verdict"] not in RECOMMENDATIONS or c["stage"] != "deep"):
        result.add("shortlist.eligibility", path, "Only deep TEST_FIRST/BUILD_CANDIDATE candidates may be shortlisted.")
    if c["verdict"] in RECOMMENDATIONS and c["stage"] != "deep":
        result.add("candidate.stage", path, "A recommendation requires deep research.")
    if c["stage"] == "deep":
        for key in ("mvp", "economics", "distribution", "experiment", "claims", "alternatives"):
            if not c[key]:
                result.add("candidate.deep", path, f"Deep candidate requires {key}.")
    if not founder["country"] and c["gates"]["access_risk"]["status"] == "PASS":
        result.add("access.country", path, "Unknown founder country cannot establish payment eligibility; use UNKNOWN.")
    claim_ids = [claim["id"] for claim in c["claims"]]
    if len(claim_ids) != len(set(claim_ids)):
        result.add("id.claim", path, "Claim IDs must be unique within a candidate.")
    for claim in c["claims"]:
        if claim["kind"] != "assumption" and not claim["evidence_ids"]:
            result.add("claim.evidence", path, f"{claim['id']} needs sources, or must be marked assumption.")
        if claim["kind"] == "fact":
            linked = [evidence_by_id[eid] for eid in claim["evidence_ids"] if eid in evidence_by_id]
            if linked and not any(rec["access"] in READABLE and rec["epistemic_status"] == "observed_fact" for rec in linked):
                result.add("claim.fact", path, f"{claim['id']} has no read observed_fact support; qualify the claim.")
        if claim["kind"] in {"assumption", "inference"} and not claim["limitation"]:
            result.add("claim.limitation", path, f"{claim['id']} needs an explicit limitation.")
    values = [entry["value"] for entry in c["scores"].values()]
    if None in values:
        if c["weighted_total"] is not None:
            result.add("score.unknown", path, "Unknown component requires weighted_total: null.")
    else:
        calculated = round(sum(c["scores"][k]["value"] / 5 * weight for k, weight in policy["weights"].items()), 2)
        if c["weighted_total"] is None or not _close(c["weighted_total"], calculated):
            result.add("score.total", path, f"Expected weighted_total {calculated}.")
    if c["verdict"] in RECOMMENDATIONS and None in values:
        result.add("score.incomplete", path, "Recommended candidates need complete comparable scores.")

    if c["mvp"]:
        mvp = c["mvp"]
        for task in mvp["tasks"]:
            if task["hours_low"] > task["hours_high"]:
                result.add("mvp.range", path, "A task has hours_low > hours_high.")
        for suffix in ("low", "high"):
            total = sum(task[f"hours_{suffix}"] for task in mvp["tasks"]) + mvp["contingency_hours"]
            if not _close(mvp[f"total_hours_{suffix}"], total):
                result.add("mvp.total", path, f"Expected total_hours_{suffix}={total}.")
        if mvp["contingency_hours"] == 0:
            result.add("mvp.reserve", path, "No contingency reserve; explain the risk.", warning=True)
        if c["gates"]["mvp"]["status"] == "PASS":
            if mvp["total_hours_high"] > founder["effective_build_hours"]:
                result.add("mvp.capacity", path, "Upper MVP estimate exceeds the effective build-hour budget.")
            if mvp["total_calendar_days"] > founder["max_calendar_days"]:
                result.add("mvp.calendar", path, "MVP calendar estimate exceeds the allowed calendar.")
            for dep in mvp["dependencies"]:
                if dep["critical"] and (dep["status"] != "verified" or dep["lead_time_days"] is None or not dep["included_in_calendar"]):
                    result.add("mvp.dependency", path, f"Critical dependency {dep['name']!r} is not verified and scheduled.")
                if dep["critical"] and dep["status"] == "verified" and not dep["evidence_ids"]:
                    result.add("mvp.dependency_evidence", path, "Verified critical dependencies require linked evidence.")
                if dep["critical"] and dep["lead_time_days"] is not None and dep["lead_time_days"] > mvp["total_calendar_days"]:
                    result.add("mvp.lead_time", path, "Critical dependency wait exceeds the full MVP calendar.")
    elif c["gates"]["mvp"]["status"] == "PASS":
        result.add("mvp.missing", path, "MVP cannot PASS without an estimate.")

    if c["economics"]:
        econ = c["economics"]
        if {s["name"] for s in econ["scenarios"]} != {"base", "stress"}:
            result.add("economics.scenarios", path, "Include one base and one stress scenario.")
        for scenario in econ["scenarios"]:
            expected_surplus = scenario["accounts"] * (scenario["revenue_per_account_month"] - scenario["variable_cost_per_account_month"]) - scenario["fixed_cost_month"]
            expected_support = scenario["accounts"] * scenario["support_hours_per_account_month"]
            if not _close(expected_surplus, scenario["surplus_before_founder_pay_and_tax"]):
                result.add("economics.total", path, "Incorrect cash-surplus calculation.")
            if not _close(expected_support, scenario["support_hours_month"]):
                result.add("economics.support", path, "Incorrect support-hour calculation.")
            if (founder["max_support_hours_week"] is not None
                    and expected_support > founder["max_support_hours_week"] * 4
                    and c["gates"]["recurrence_economics"]["status"] == "PASS"):
                result.add("economics.capacity", path, "Support exceeds the stated four-week capacity; reduce scope or revise gate.")
    elif c["gates"]["recurrence_economics"]["status"] == "PASS":
        result.add("economics.missing", path, "Economics cannot PASS without scenarios.")

    if c["distribution"]:
        dist = c["distribution"]
        for channel_name in ("primary", "backup"):
            channel = dist[channel_name]
            rules = channel["rules_check"]
            if not channel["evidence_ids"]:
                result.add("channel.evidence", path, f"{channel_name} channel needs concrete sources.")
            if rules["status"] == "verified" and (not rules["checked_at"] or not rules["evidence_ids"]):
                result.add("channel.rules", path, "Verified channel rules need a date and evidence.")
            if rules["checked_at"] and _date(rules["checked_at"]) > as_of:
                result.add("date.future", path, "Channel rules checked after as_of.")
        if c["gates"]["buyer_access"]["status"] == "PASS" and dist["primary"]["rules_check"]["status"] == "unknown":
            result.add("channel.unknown", path, "Primary channel rules remain unknown.")
        for example in dist["access_examples"]:
            if not example["evidence_ids"]:
                result.add("channel.example", path, "Access examples require evidence links.")
        if founder["promotion_budget"] is not None and dist["currency"] == founder["budget_currency"]:
            if sum(phase["budget_cap_money"] for phase in dist["plan"]) > founder["promotion_budget"] and c["gates"]["buyer_access"]["status"] == "PASS":
                result.add("channel.budget", path, "Promotion plan exceeds founder budget.")
        elif founder["promotion_budget"] is not None:
            result.add("channel.currency", path, "Different currencies: promotion affordability needs a dated conversion outside this checker.", warning=True)
    elif c["gates"]["buyer_access"]["status"] == "PASS":
        result.add("channel.missing", path, "Buyer access cannot PASS without a distribution plan.")

    if c["experiment"]:
        _validate_experiment(c, evidence_by_id, result, path, as_of, allow_synthetic)
    elif c["verdict"] == "BUILD_CANDIDATE":
        result.add("experiment.missing", path, "BUILD_CANDIDATE needs a completed paid experiment.")


def _validate_experiment(c: dict[str, Any], evidence_by_id: dict[str, dict[str, Any]],
                         result: Result, path: str, as_of: date, allow_synthetic: bool) -> None:
    exp = c["experiment"]
    if exp["targets"]["contacts"] < 1 or exp["targets"]["paid_pilots"] < 1:
        result.add("experiment.targets", path, "A willingness-to-pay test needs contacts and at least one target paid pilot.")
    for label in ("targets", "actual"):
        counts = exp[label]
        if counts is not None and (counts["conversations"] > counts["contacts"] or counts["paid_pilots"] > counts["contacts"]):
            result.add("experiment.counts", path, f"{label}: conversations/pilots cannot exceed contacted prospects.")
    if exp["outcome"] == "planned" and (exp["actual"] is not None or exp["payment_evidence_ids"]):
        result.add("experiment.planned", path, "Planned experiments cannot claim actual results or payments.")
    if exp["outcome"] != "planned" and exp["actual"] is None:
        result.add("experiment.actual", path, "Completed/inconclusive tests need actual counts.")
    if exp["outcome"] == "pass" and exp["actual"] is not None:
        for key, target in exp["targets"].items():
            if exp["actual"][key] < target:
                result.add("experiment.threshold", path, f"Success claimed below the predeclared {key} target.")
    valid_payments = []
    for eid in exp["payment_evidence_ids"]:
        rec = evidence_by_id.get(eid)
        if rec is None:
            continue  # The general reference check reports it.
        event = rec["event_at"] or rec["published_at"]
        valid = (rec["commercial_signal"] == "verified_payment" and rec["payment_for"] == "proposed_product"
                 and rec["source_kind"] == "experiment_artifact" and rec["access"] in READABLE
                 and rec["epistemic_status"] == "observed_fact" and rec["icp_fit"] == "yes"
                 and rec["actor_id"] and c["id"] in rec["candidate_ids"] and rec["stance"] == "supports"
                 and rec["reliability"] in {"high", "medium"} and event and _date(event) <= as_of
                 and (allow_synthetic or not rec["synthetic"]))
        if valid:
            valid_payments.append(rec)
        else:
            result.add("payment.invalid", path, f"{eid} is not verified payment evidence for this proposed product.")
    payment_count = len(independent_groups(valid_payments))
    if exp["actual"] is not None and exp["actual"]["paid_pilots"] > payment_count:
        result.add("payment.coverage", path, "Claimed paid pilots exceed independent verified payment artifacts.")
    if c["verdict"] == "BUILD_CANDIDATE" and (exp["outcome"] != "pass" or payment_count < 1):
        result.add("payment.build", path, "BUILD_CANDIDATE requires a successful test and verified payment for the proposed product.")
    if exp["outcome"] == "fail" and c["verdict"] in RECOMMENDATIONS:
        result.add("experiment.failed", path, "A failed experiment requires reassessing gates before recommending the candidate.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="Path to report.json")
    parser.add_argument("evidence", type=Path, help="Path to evidence.jsonl")
    parser.add_argument("--json", action="store_true", dest="json_output", help="Print machine-readable diagnostics")
    parser.add_argument("--allow-synthetic", action="store_true", help="For synthetic test fixtures ONLY")
    parser.add_argument("--strict", action="store_true", help="Treat warnings as failures")
    args = parser.parse_args(argv)
    try:
        report, evidence = load_inputs(args.report, args.evidence)
        result = validate_report(report, evidence, allow_synthetic=args.allow_synthetic)
    except (OSError, UnicodeError, ValueError, RecursionError) as exc:
        payload = {"ok": False, "input_error": str(exc)}
        print(json.dumps(payload, ensure_ascii=False) if args.json_output else f"INPUT ERROR: {exc}",
              file=sys.stdout if args.json_output else sys.stderr)
        return 2
    strict_failure = args.strict and bool(result.issues)
    exit_code = 0 if result.ok and not strict_failure else 1
    if args.json_output:
        payload = result.to_dict()
        payload["exit_code"] = exit_code
        payload["strict"] = args.strict
        print(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False))
    else:
        print("PASS (mechanical checks only)" if exit_code == 0 else "FAIL")
        for issue in result.issues:
            print(f"{issue.severity.upper()} [{issue.code}] {issue.path}: {issue.message}")
        print("Scope: source truth, real independence and market demand were NOT verified.")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
