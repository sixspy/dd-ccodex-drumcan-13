"""废帧匣只读废帧表。列表来源标记全部是废帧，供切口十五旁观。"""

from __future__ import annotations

import json

from drumcan.canfd.bits import parse_hex_bytes
from drumcan.canfd.cuts import watch
from drumcan.canfd.dlc import length_for_dlc
from drumcan.canfd.explain import hints_for
from drumcan.services.clock_svc import peek_next
from drumcan.services.guard_svc import wall_now


def write_scrap(conn, report: dict, operator_name: str) -> int:
    ms = peek_next(conn)
    wall = wall_now()
    wire = report.get("wire") or {}
    reasons = report.get("reasons") or []
    summary = "；".join(item["text"] for item in reasons) or "未能归类的废帧"
    arb = report.get("arbitration") or {}
    dlc = report.get("dlc") or {}
    seq = report.get("sequence") or {}
    conn.execute("BEGIN")
    try:
        cur = conn.execute(
            """
            INSERT INTO scrap_bin (
                channel, arbitration_id, extended, dlc, payload_hex, sequence,
                reasons, summary, received_ms, wall_text, operator_name,
                nom_bits, dat_bits, nominal_bitrate, data_bitrate
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                report.get("channel") or "",
                int(arb.get("value") or 0),
                1 if arb.get("extended") else 0,
                int(dlc.get("code") or 0) if dlc.get("code") is not None else 0,
                report.get("payload_hex") or "",
                int(seq.get("value") or 0) if seq.get("value") is not None else 0,
                json.dumps(reasons, ensure_ascii=False),
                summary,
                ms,
                wall,
                operator_name,
                int(wire.get("nom_bits") or 0),
                int(wire.get("dat_bits") or 0),
                int(report.get("nominal_bitrate") or 0),
                int(report.get("data_bitrate") or 0),
            ),
        )
        scrap_id = int(cur.lastrowid)
        conn.execute(
            """
            INSERT INTO occupancy (
                channel, nom_bits, dat_bits, nominal_bitrate, data_bitrate, at_ms, source
            ) VALUES (?, ?, ?, ?, ?, ?, 'scrap')
            """,
            (
                report.get("channel") or "",
                int(wire.get("nom_bits") or 0),
                int(wire.get("dat_bits") or 0),
                int(report.get("nominal_bitrate") or 0),
                int(report.get("data_bitrate") or 0),
                ms,
            ),
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return scrap_id


def _public_row(row) -> dict:
    reasons = json.loads(row["reasons"]) if row["reasons"] else []
    return {
        "id": int(row["id"]),
        "source": "scrap",
        "channel": row["channel"],
        "arbitration_id": int(row["arbitration_id"]),
        "arbitration_hex": f"{int(row['arbitration_id']):X}",
        "extended": bool(row["extended"]),
        "dlc": int(row["dlc"]),
        "payload_hex": row["payload_hex"],
        "sequence": int(row["sequence"]),
        "reasons": reasons,
        "summary": row["summary"],
        "hints": hints_for([item["code"] for item in reasons if isinstance(item, dict) and "code" in item]),
        "received_ms": int(row["received_ms"]),
        "wall_text": row["wall_text"],
        "operator_name": row["operator_name"],
        "nom_bits": int(row["nom_bits"]),
        "dat_bits": int(row["dat_bits"]),
    }


def list_scrap(conn, channel: str | None = None) -> dict:
    if channel:
        rows = conn.execute(
            "SELECT * FROM scrap_bin WHERE channel = ? ORDER BY id DESC",
            (channel,),
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM scrap_bin ORDER BY id DESC").fetchall()
    public = [_public_row(row) for row in rows]
    scrap_count = conn.execute("SELECT COUNT(*) AS n FROM scrap_bin").fetchone()["n"]
    folio_count = conn.execute("SELECT COUNT(*) AS n FROM log_folio").fetchone()["n"]
    cut = watch(
        {
            "listed_sources": [item["source"] for item in public],
            "scrap_count": int(scrap_count),
            "folio_count": int(folio_count),
        }
    )
    return {
        "ok": True,
        "rows": public,
        "armed_cuts": cut["armed_cuts"],
        "cut_mutated": cut["cut_mutated"],
    }


def get_scrap(conn, scrap_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM scrap_bin WHERE id = ?", (scrap_id,)).fetchone()
    if row is None:
        return None
    return _public_row(row)


def recover_confirm(conn, scrap_id: int, payload_hex: str | None, operator_name: str) -> dict:
    """乙口径补齐确认：缺字段页永不晋升。

    只有携带与长度码齐套的完整载荷、以完整帧重新投喂时才可能入正式册；
    不带补齐载荷或仍残缺的确认一律拒绝，废帧记录原样保留。
    """
    row = conn.execute("SELECT * FROM scrap_bin WHERE id = ?", (scrap_id,)).fetchone()
    if row is None:
        return {"ok": False, "status": 404, "message": "废帧不存在", "promotable": False}

    declared = length_for_dlc(int(row["dlc"]))
    candidate_text = str(payload_hex or "").strip()
    if not candidate_text:
        return {
            "ok": False,
            "status": 409,
            "promotable": False,
            "message": "缺字段页不能晋升为完整正式页：请携带齐套完整载荷重新确认",
            "recover_payload_len": 0,
            "declared_len": declared,
        }
    try:
        candidate = parse_hex_bytes(candidate_text)
    except ValueError:
        return {
            "ok": False,
            "status": 409,
            "promotable": False,
            "message": "补齐载荷不是合法十六进制",
            "recover_payload_len": 0,
            "declared_len": declared,
        }
    if declared is None or len(candidate) != declared:
        return {
            "ok": False,
            "status": 409,
            "promotable": False,
            "message": "补齐载荷仍与长度码不齐套，缺字段页不得晋升",
            "recover_payload_len": len(candidate),
            "declared_len": declared,
        }

    # 函数内导入，避开 feed_svc ↔ scrap_svc 的模块级循环。
    from drumcan.services.feed_svc import ingest
    from drumcan.services.clock_svc import cursor_of

    # 半写事务已把序号游标推过残页旧号，补齐帧按前进序号重新投喂，
    # 不是复活旧页：缺字段记录原样留在废帧匣，入册的是一笔全新齐套页。
    cursor = cursor_of(conn, str(row["channel"]))
    next_sequence = (int(cursor["last_sequence"]) + 1) if cursor else int(row["sequence"]) + 1
    body = {
        "channel": row["channel"],
        "arbitration_hex": f"{int(row['arbitration_id']):X}",
        "extended": bool(row["extended"]),
        "brs": 1,
        "esi": 0,
        "dlc": int(row["dlc"]),
        "payload_hex": candidate.hex(),
        "remote": False,
        "sequence": next_sequence,
        "fd": True,
    }
    result = ingest(conn, body, operator_name, True)
    if result.get("disposition") != "folio":
        return {
            "ok": False,
            "status": 409,
            "promotable": False,
            "message": "补齐帧仍未通过正式判定，残页未晋升",
            "reasons": (result.get("report") or {}).get("reasons") or [],
        }
    return {
        "ok": True,
        "status": 200,
        "promotable": True,
        "scrap_id": scrap_id,
        "folio_id": result["folio_id"],
        "message": "齐套完整帧已写入正式录包册，原废帧保留备查",
    }
