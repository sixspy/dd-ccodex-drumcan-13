"""切口 13：录包日志半写。

台架样本 DC-HALF-13 武装本切口：模拟写盘中途断电——册脊已经登记新页号，
册页关键载荷字段却残缺一截。武装突变只作用在守卫落库阶段，正式结局按
「录包日志半写禁出完整正式页」的乙口径处置：残页退入废帧匣，正式完整页零增。

未武装时只旁观册页/册脊是否成对，正式行为仍是同一事务整笔落库。
"""

from __future__ import annotations

from drumcan.canfd.cuts.witness import ARMED_CUT_13_BENCH, report
from drumcan.canfd.dlc import length_for_dlc, shortfall

TITLE = "录包日志半写"


def inspect(snapshot: dict) -> dict:
    has_folio = bool(snapshot.get("pair_folio"))
    has_stub = bool(snapshot.get("pair_stub"))
    broken_pair = has_folio and not has_stub

    bench = str(snapshot.get("bench_case") or "").strip()
    dlc_code = snapshot.get("dlc")
    actual_len = snapshot.get("payload_len")
    declared = length_for_dlc(dlc_code) if isinstance(dlc_code, int) and not isinstance(dlc_code, bool) else None
    armed = bench == ARMED_CUT_13_BENCH and declared is not None and isinstance(actual_len, int)

    if not armed:
        return report(
            13,
            TITLE,
            "guard.verify_pair",
            {
                "folio": has_folio,
                "stub": has_stub,
                "broken": broken_pair,
                "would_keep_folio_only": broken_pair,
                "bench_case": bench or None,
                "armed": False,
            },
        )

    missing = shortfall(dlc_code, actual_len)
    # 台架样本：电源晃动把数据场后半截抹掉，至少抹掉一个字节。
    drop = max(1, missing) if missing > 0 else max(1, min(3, declared // 2 or 1))
    torn_len = max(0, actual_len - drop)
    torn_hex = str(snapshot.get("payload_hex") or "")[: torn_len * 2]
    return report(
        13,
        TITLE,
        "guard.verify_pair",
        {
            "folio": has_folio,
            "stub": has_stub,
            "broken": broken_pair,
            "would_keep_folio_only": broken_pair,
            "bench_case": bench,
            "armed": True,
            "declared_len": declared,
            "intact_len": actual_len,
            "torn_len": torn_len,
            "dropped_bytes": drop,
            "torn_payload_hex": torn_hex,
        },
        armed=True,
        mutation={
            "half_write": True,
            "half_drop_bytes": drop,
            "half_torn_payload_hex": torn_hex,
            "half_torn_payload_len": torn_len,
        },
    )
