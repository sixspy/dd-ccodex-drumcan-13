"""投喂与预览的入口。预览不落库，投喂才写册或写匣。"""

from __future__ import annotations

from drumcan.canfd.reasons import pack
from drumcan.services.decode_svc import judge
from drumcan.services.guard_svc import HalfWriteQuarantined, bump_retry, commit_folio
from drumcan.services.scrap_svc import write_scrap


def _slim(report: dict, keep_stream: bool) -> dict:
    data = dict(report)
    wire = dict(data.get("wire") or {}) if data.get("wire") else None
    if wire is not None and not keep_stream:
        wire.pop("dynamic_stuffed", None)
        wire.pop("fields", None)
    data["wire"] = wire
    if not keep_stream:
        data.pop("cut_watch", None)
    return data


def _quarantined_response(report: dict, exc: HalfWriteQuarantined) -> dict:
    """乙口径唯一可观测结局：半写残页退入废帧匣，正式完整页零增。"""
    data = _slim(report, False)
    data["disposition"] = "scrap"
    data["clean"] = False
    reasons = list(data.get("reasons") or [])
    packed = pack(exc.reason_code)
    if not any(item.get("code") == packed["code"] for item in reasons):
        reasons.append(packed)
    data["reasons"] = reasons
    return {
        "ok": True,
        "disposition": "scrap",
        "would": "scrap",
        "persisted": True,
        "folio_id": None,
        "scrap_id": exc.scrap_id,
        "half_write": True,
        "reason_code": exc.reason_code,
        "report": data,
    }


def ingest(conn, body: dict, operator_name: str, persist: bool) -> dict:
    report = judge(conn, body)
    if not persist:
        return {
            "ok": True,
            "disposition": "preview",
            "would": report["disposition"],
            "persisted": False,
            "folio_id": None,
            "scrap_id": None,
            "report": _slim(report, True),
        }
    if report["disposition"] == "retry":
        bumped = bump_retry(conn, int(report["retry_folio_id"]))
        return {
            "ok": True,
            "disposition": "retry",
            "would": "retry",
            "persisted": True,
            "folio_id": bumped["folio_id"],
            "scrap_id": None,
            "retry_count": bumped["retry_count"],
            "received_ms": bumped["received_ms"],
            "report": _slim(report, False),
        }
    if report["disposition"] != "folio":
        scrap_id = write_scrap(conn, report, operator_name)
        return {
            "ok": True,
            "disposition": "scrap",
            "would": "scrap",
            "persisted": True,
            "folio_id": None,
            "scrap_id": scrap_id,
            "report": _slim(report, False),
        }
    try:
        folio_id = commit_folio(conn, report, operator_name)
    except HalfWriteQuarantined as exc:
        return _quarantined_response(report, exc)
    return {
        "ok": True,
        "disposition": "folio",
        "would": "folio",
        "persisted": True,
        "folio_id": folio_id,
        "scrap_id": None,
        "report": _slim(report, False),
    }
