"""正式录包册。查询只碰册页表，不把废帧拼进来。

读侧自带齐套闸门：册脊缺失或载荷字段残缺的半写页一律不亮成齐套完整，
与守卫落库侧的拦截互为两道闸，三面假绿里的正式录包册与齐套展示栏在这一层兜底。
"""

from __future__ import annotations

import json

from drumcan.canfd.bits import parse_hex_bytes
from drumcan.canfd.dlc import length_for_dlc


def _is_complete(row, stub) -> bool:
    if row is None or stub is None:
        return False
    try:
        payload = parse_hex_bytes(str(row["payload_hex"] or ""))
    except ValueError:
        return False
    if len(payload) != int(row["payload_len"]):
        return False
    declared = length_for_dlc(int(row["dlc"]))
    if declared is None or len(payload) != declared:
        return False
    if not str(row["idempotency_key"] or "").strip():
        return False
    return (
        row["crc_hex"] == stub["crc_hex"]
        and int(row["nom_bits"]) == int(stub["nom_bits"])
        and int(row["dat_bits"]) == int(stub["dat_bits"])
    )


def _public(row, complete: bool) -> dict:
    tags = json.loads(row["fault_tags"]) if row["fault_tags"] else []
    return {
        "id": int(row["id"]),
        "source": "folio",
        "complete": bool(complete),
        "channel": row["channel"],
        "arbitration_id": int(row["arbitration_id"]),
        "arbitration_hex": f"{int(row['arbitration_id']):X}",
        "extended": bool(row["extended"]),
        "ecu_name": row["ecu_name"],
        "dlc": int(row["dlc"]),
        "payload_hex": row["payload_hex"],
        "payload_len": int(row["payload_len"]),
        "brs": int(row["brs"]),
        "esi": int(row["esi"]),
        "remote": bool(row["remote"]),
        "sequence": int(row["sequence"]),
        "crc_hex": row["crc_hex"],
        "stuff_count": int(row["stuff_count"]),
        "nom_bits": int(row["nom_bits"]),
        "dat_bits": int(row["dat_bits"]),
        "bit_length": int(row["nom_bits"]) + int(row["dat_bits"]),
        "nominal_bitrate": int(row["nominal_bitrate"]),
        "data_bitrate": int(row["data_bitrate"]),
        "clean": bool(row["clean"]),
        "fault_tags": tags,
        "received_ms": int(row["received_ms"]),
        "wall_text": row["wall_text"],
        "retry_count": int(row["retry_count"]),
        "operator_name": row["operator_name"],
    }


def list_folio(conn, channel: str | None = None, clean_only: bool = False) -> dict:
    clauses = []
    args: list = []
    if channel:
        clauses.append("f.channel = ?")
        args.append(channel)
    if clean_only:
        clauses.append("f.clean = 1")
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = conn.execute(
        f"""
        SELECT f.*, s.folio_id AS stub_id, s.crc_hex AS stub_crc,
               s.nom_bits AS stub_nom, s.dat_bits AS stub_dat
        FROM log_folio f
        LEFT JOIN folio_stub s ON s.folio_id = f.id
        {where}
        ORDER BY f.id DESC
        """,
        args,
    ).fetchall()
    public = []
    for row in rows:
        stub = None if row["stub_id"] is None else {
            "crc_hex": row["stub_crc"],
            "nom_bits": row["stub_nom"],
            "dat_bits": row["stub_dat"],
        }
        complete = _is_complete(row, stub)
        if not complete:
            # 残页绝不在正式册列表冒充齐套完整。
            continue
        public.append(_public(row, complete))
    return {"ok": True, "rows": public}


def get_folio(conn, folio_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM log_folio WHERE id = ?", (folio_id,)).fetchone()
    if row is None:
        return None
    stub = conn.execute(
        "SELECT folio_id, crc_hex, nom_bits, dat_bits, written_ms FROM folio_stub WHERE folio_id = ?",
        (folio_id,),
    ).fetchone()
    if not _is_complete(row, stub):
        return None
    item = _public(row, True)
    item["stub"] = {
        "folio_id": int(stub["folio_id"]),
        "crc_hex": stub["crc_hex"],
        "written_ms": int(stub["written_ms"]),
    }
    return item
