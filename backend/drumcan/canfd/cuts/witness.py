"""切口观察的统一外形。未武装的切口恒为假、突变恒为空；
武装切口（切口十三台架样本 DC-HALF-13）带真标记和突变，守卫层按突变落锤。"""

from __future__ import annotations

ARMED_CUT_13_BENCH = "DC-HALF-13"


def report(cut: int, title: str, watch: str, observation: dict, armed: bool = False, mutation: dict | None = None) -> dict:
    return {
        "cut": cut,
        "title": title,
        "watch": watch,
        "armed": armed,
        "observation": observation,
        "mutation": mutation,
    }


def armed_note(notes: list[dict], cut: int) -> dict | None:
    for note in notes:
        if note.get("cut") == cut and note.get("armed") and isinstance(note.get("mutation"), dict):
            return note
    return None


def apply_armed(snapshot: dict, notes: list[dict]) -> dict:
    """只有武装且带突变的切口才会改写快照。母仓其余十四处都走不到改写。"""
    changed = dict(snapshot)
    for note in notes:
        if note.get("armed") and isinstance(note.get("mutation"), dict):
            changed.update(note["mutation"])
    return changed
