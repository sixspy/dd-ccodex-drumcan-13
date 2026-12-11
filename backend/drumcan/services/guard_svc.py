"""正式册的整笔写入：册页、册脊、占用和序号游标同一事务。

切口十三（台架样本 DC-HALF-13）武装时，在成对落库之后模拟电源晃动造成的半写：
册脊保留新页号，册页载荷字段被抹掉一截。齐套闸门不认这种残页——
按乙口径整笔退入废帧匣，正式完整页零增，缺字段页永不晋升。
"""

from __future__ import annotations

import json
import time

from drumcan.canfd.bits import parse_hex_bytes
from drumcan.canfd.dlc import length_for_dlc
from drumcan.services.clock_svc import peek_next

HALF_FOLIO_REASON = "half_folio"
PAIR_BROKEN_REASON = "pair_broken"


class HalfWriteQuarantined(RuntimeError):
    """半写残页已被齐套闸门挡下并退入废帧匣。"""

    def __init__(self, folio_id: int, scrap_id: int, reason_code: str) -> None:
        super().__init__(f"半写残页 {folio_id} 已退入废帧匣 {scrap_id}（{reason_code}）")
        self.folio_id = folio_id
        self.scrap_id = scrap_id
        self.reason_code = reason_code


def wall_now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def verify_pair(conn, folio_id: int) -> bool:
    """册页与册脊成对且 CRC、位长一致（保留给切口观察与旧调用方）。"""
    ok, _reason, _row = folio_completeness(conn, folio_id)
    return ok


def folio_completeness(conn, folio_id: int) -> tuple[bool, str | None, object]:
    """齐套闸门：成对、字段齐、载荷字节数与长度码阶梯一致，缺一不可。

    旧版 verify_pair 只比对 CRC 与位长，半写抹掉载荷后两者仍相同，
    残页会骗过核对冒充完整正式页——载荷字段必须在这一闸逐项验明。
    """
    folio = conn.execute(
        "SELECT id, crc_hex, nom_bits, dat_bits, dlc, payload_hex, payload_len, idempotency_key FROM log_folio WHERE id = ?",
        (folio_id,),
    ).fetchone()
    stub = conn.execute(
        "SELECT folio_id, crc_hex, nom_bits, dat_bits FROM folio_stub WHERE folio_id = ?",
        (folio_id,),
    ).fetchone()
    if folio is None or stub is None:
        return False, PAIR_BROKEN_REASON, folio
    if (
        folio["crc_hex"] != stub["crc_hex"]
        or int(folio["nom_bits"]) != int(stub["nom_bits"])
        or int(folio["dat_bits"]) != int(stub["dat_bits"])
    ):
        return False, PAIR_BROKEN_REASON, folio
    if not str(folio["idempotency_key"] or "").strip():
        return False, HALF_FOLIO_REASON, folio
    payload_hex = str(folio["payload_hex"] or "")
    try:
        actual_bytes = parse_hex_bytes(payload_hex)
    except ValueError:
        return False, HALF_FOLIO_REASON, folio
    if len(actual_bytes) != int(folio["payload_len"]):
        return False, HALF_FOLIO_REASON, folio
    declared = length_for_dlc(int(folio["dlc"]))
    if declared is None or len(actual_bytes) != declared:
        return False, HALF_FOLIO_REASON, folio
    return True, None, folio


def commit_folio(conn, report: dict, operator_name: str) -> int:
    ms = peek_next(conn)
    wall = wall_now()
    wire = report.get("wire") or {}
    half_write = report.get("half_write") if isinstance(report.get("half_write"), dict) else None
    conn.execute("BEGIN")
    try:
        cur = conn.execute(
            """
            INSERT INTO log_folio (
                channel, arbitration_id, extended, ecu_name, dlc, payload_hex, payload_len,
                brs, esi, remote, sequence, crc_hex, stuff_count, nom_bits, dat_bits,
                nominal_bitrate, data_bitrate, clean, fault_tags, received_ms, wall_text,
                retry_count, idempotency_key, operator_name
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
            """,
            (
                report["channel"],
                int(report["arbitration"]["value"]),
                1 if report["arbitration"]["extended"] else 0,
                report["ecu_name"],
                int(report["dlc"]["code"]),
                report["payload_hex"],
                int(report["dlc"]["actual_len"]),
                int(report["brs"]["control"]),
                int(report["esi"]["bit"]),
                1 if report["remote"]["remote"] else 0,
                int(report["sequence"]["value"]),
                wire.get("crc_hex") or "",
                int(wire.get("stuff_count") or 0),
                int(wire.get("nom_bits") or 0),
                int(wire.get("dat_bits") or 0),
                int(report["nominal_bitrate"]),
                int(report["data_bitrate"]),
                1 if report.get("clean") else 0,
                json.dumps(report.get("fault_tags") or [], ensure_ascii=False),
                ms,
                wall,
                report["idempotency_key"],
                operator_name,
            ),
        )
        folio_id = int(cur.lastrowid)
        conn.execute(
            """
            INSERT INTO folio_stub (folio_id, crc_hex, nom_bits, dat_bits, written_ms)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                folio_id,
                wire.get("crc_hex") or "",
                int(wire.get("nom_bits") or 0),
                int(wire.get("dat_bits") or 0),
                ms,
            ),
        )
        conn.execute(
            """
            INSERT INTO occupancy (
                channel, nom_bits, dat_bits, nominal_bitrate, data_bitrate, at_ms, source
            ) VALUES (?, ?, ?, ?, ?, ?, 'folio')
            """,
            (
                report["channel"],
                int(wire.get("nom_bits") or 0),
                int(wire.get("dat_bits") or 0),
                int(report["nominal_bitrate"]),
                int(report["data_bitrate"]),
                ms,
            ),
        )
        conn.execute(
            """
            INSERT INTO seq_cursor (channel, last_sequence, last_ms)
            VALUES (?, ?, ?)
            ON CONFLICT(channel) DO UPDATE SET
                last_sequence = excluded.last_sequence,
                last_ms = excluded.last_ms
            """,
            (report["channel"], int(report["sequence"]["value"]), ms),
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise

    # 成对落库已提交；故障模拟、齐套闸门与退匣收进同一事务，
    # 别的连接在任何已提交快照上都见不到残缺册页。
    conn.execute("BEGIN")
    post_failed = False
    try:
        if half_write and half_write.get("half_write"):
            # 台架故障注入：电源晃动，册脊留下新页号，册页载荷被抹掉一截。
            conn.execute(
                "UPDATE log_folio SET payload_hex = ?, payload_len = ? WHERE id = ?",
                (
                    half_write.get("half_torn_payload_hex") or "",
                    int(half_write.get("half_torn_payload_len") or 0),
                    folio_id,
                ),
            )

        ok, reason_code, _row = folio_completeness(conn, folio_id)
        if not ok:
            post_failed = True
            reason_code = reason_code or PAIR_BROKEN_REASON
            scrap_id = _quarantine_inner(conn, folio_id, operator_name, reason_code)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    if post_failed:
        raise HalfWriteQuarantined(folio_id, scrap_id, reason_code)
    return folio_id


def quarantine(conn, folio_id: int, operator_name: str, reason_code: str = PAIR_BROKEN_REASON) -> int:
    """册脊缺失或册页残缺时撤回册页，半写残页只进废帧匣，不留在正式册。"""
    conn.execute("BEGIN")
    try:
        scrap_id = _quarantine_inner(conn, folio_id, operator_name, reason_code)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return scrap_id


def _quarantine_inner(conn, folio_id: int, operator_name: str, reason_code: str) -> int:
    row = conn.execute("SELECT * FROM log_folio WHERE id = ?", (folio_id,)).fetchone()
    reason_text = {
        PAIR_BROKEN_REASON: "录包册页与册脊没有成对落库",
        HALF_FOLIO_REASON: "录包半写：册页关键载荷字段残缺，禁止冒充完整正式页",
    }.get(reason_code, reason_code)
    if row is None:
        return 0
    cur = conn.execute(
        """
        INSERT INTO scrap_bin (
            channel, arbitration_id, extended, dlc, payload_hex, sequence,
            reasons, summary, received_ms, wall_text, operator_name,
            nom_bits, dat_bits, nominal_bitrate, data_bitrate
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            row["channel"],
            row["arbitration_id"],
            row["extended"],
            row["dlc"],
            row["payload_hex"],
            row["sequence"],
            json.dumps([{"code": reason_code, "text": reason_text}], ensure_ascii=False),
            reason_text,
            row["received_ms"],
            row["wall_text"],
            operator_name,
            row["nom_bits"],
            row["dat_bits"],
            row["nominal_bitrate"],
            row["data_bitrate"],
        ),
    )
    scrap_id = int(cur.lastrowid)
    conn.execute("DELETE FROM folio_stub WHERE folio_id = ?", (folio_id,))
    conn.execute("DELETE FROM log_folio WHERE id = ?", (folio_id,))
    return scrap_id


def bump_retry(conn, folio_id: int) -> dict:
    row = conn.execute(
        "SELECT id, retry_count, payload_hex, received_ms, wall_text FROM log_folio WHERE id = ?",
        (folio_id,),
    ).fetchone()
    if row is None:
        raise RuntimeError("重传找不到原册页")
    conn.execute(
        "UPDATE log_folio SET retry_count = retry_count + 1 WHERE id = ?",
        (folio_id,),
    )
    return {
        "folio_id": int(row["id"]),
        "retry_count": int(row["retry_count"]) + 1,
        "payload_hex": row["payload_hex"],
        "received_ms": int(row["received_ms"]),
        "wall_text": row["wall_text"],
    }
