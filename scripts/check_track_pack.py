"""
SUNO TRACK PACK CHECKER

Suno용 10곡 세트(packs/*.md)를 붙여넣기 전에 검사한다.
- 곡별: 제목/스타일/가사 글자 수, 가사 단어 수(120~130), 곡 구조 순서,
        금지어(실존 아티스트명·이별 가사·랩), 여성 보컬 기본값, Outro 길이
- 세트 전체: 곡 수, 제목 중복, 감시 단어('golden','coffee' 등) 곡끼리 반복,
        자주 겹치는 단어, 스타일 프롬프트 표현 반복

규칙 값은 config/track-pack-rules.json 에 있다.

사용법:
    python scripts/check_track_pack.py packs/2026-12-22-winter-cafe.md
    python scripts/check_track_pack.py packs/xxx.md --json

종료 코드: FAIL이 하나라도 있으면 1, 아니면 0 (WARN은 통과).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RULES = ROOT / "config" / "track-pack-rules.json"
JUDGE_RULES = ROOT / "config" / "judge-rules.json"

STOPWORDS = set("""
a an the and or but so if of to in on at by for from with into onto over under up down out off
i me my mine you your yours we us our he she it its they them their this that these those
is am are was were be been being do does did have has had will would can could should just
not no yes all any some one more most very too than then there here when where what who how
let lets let's i'm i'll i've you're it's that's there's don't can't won't im ill ive
""".split())

TAG_RE = re.compile(r"^\s*\[([^\]]+)\]\s*$")
WORD_RE = re.compile(r"[A-Za-z]+(?:'[A-Za-z]+)?")


def load_rules(path: Path = DEFAULT_RULES) -> dict:
    rules = json.loads(Path(path).read_text(encoding="utf-8"))
    artists: list[str] = []
    if JUDGE_RULES.exists():
        judge = json.loads(JUDGE_RULES.read_text(encoding="utf-8"))
        groups = judge.get("rules", {})
        for r in (x for g in (groups.values() if isinstance(groups, dict) else [groups]) for x in g):
            if r.get("id") == "H3_ARTIST_REFERENCE_FORBIDDEN":
                artists = r.get("blocklist_names", [])
    rules["banned"]["artist_names"] = artists
    return rules


# ---------------------------------------------------------------- parsing

def parse_pack(text: str) -> list[dict]:
    """'## 01. Title' 블록마다 '### Style' / '### Lyrics' 아래 첫 코드블록을 읽는다."""
    tracks = []
    parts = re.split(r"^##\s+(\d+)\.\s*(.+?)\s*$", text, flags=re.M)
    for i in range(1, len(parts), 3):
        num, title, body = parts[i], parts[i + 1], parts[i + 2]
        tracks.append({
            "no": int(num),
            "title": title.strip(),
            "style": _block_after(body, "Style"),
            "lyrics": _block_after(body, "Lyrics"),
        })
    return tracks


def _block_after(body: str, heading: str) -> str:
    head = re.search(rf"^###\s+{heading}\b[^\n]*\n", body, flags=re.M | re.I)
    if not head:
        return ""
    section = re.split(r"^###\s", body[head.end():], maxsplit=1, flags=re.M)[0]
    m = re.search(r"^```[^\n]*\n(.*?)^```", section, flags=re.M | re.S)
    return m.group(1).strip("\n") if m else ""


def norm_tag(tag: str) -> str:
    return re.sub(r"[^a-z0-9]", "", tag.lower())


def section_tags(lyrics: str) -> list[str]:
    return [m.group(1).strip() for line in lyrics.splitlines() if (m := TAG_RE.match(line))]


def sung_lines(lyrics: str) -> list[str]:
    return [l for l in lyrics.splitlines() if l.strip() and not TAG_RE.match(l)]


def sung_words(lyrics: str) -> int:
    return sum(len(WORD_RE.findall(l)) for l in sung_lines(lyrics))


def words_of(text: str) -> set[str]:
    return {w.lower() for w in WORD_RE.findall(text)}


def word_hit(word: str, text: str) -> bool:
    return re.search(rf"\b{re.escape(word)}(s|es|ed|ing)?\b", text, flags=re.I) is not None


# ---------------------------------------------------------------- checks

def check_track(t: dict, rules: dict) -> list[dict]:
    out = []

    def add(level, rule, msg):
        out.append({"level": level, "track": t["no"], "title": t["title"], "rule": rule, "msg": msg})

    lim = rules["limits"]
    for field, key in (("title", "title_max_chars"), ("style", "style_max_chars"), ("lyrics", "lyrics_max_chars")):
        n = len(t[field])
        if n == 0:
            add("FAIL", f"{field}_missing", f"{field} 비어 있음")
        elif n > lim[key]:
            add("FAIL", f"{field}_length", f"{field} {n}자 > {lim[key]}자")

    wc = sung_words(t["lyrics"])
    sw = rules["sung_words"]
    t["sung_words"] = wc
    if not sw["min"] <= wc <= sw["max"]:
        add("FAIL", "sung_words", f"가사 {wc}단어 (기준 {sw['min']}~{sw['max']})")

    # structure
    s = rules["structure"]
    tags = [norm_tag(x) for x in section_tags(t["lyrics"])]
    base = [norm_tag(x) for x in s["required_order"]]
    allowed = [base]
    for opt, spec in s.get("optional", {}).items():
        idx = base.index(norm_tag(spec["after"])) + 1
        allowed.append(base[:idx] + [norm_tag(opt)] + base[idx:])
    if tags not in allowed:
        add("FAIL", "structure", "구조 순서 불일치: " + " → ".join(section_tags(t["lyrics"])))

    # outro length
    outro = _section_body(t["lyrics"], "outro")
    if len(outro) > s["outro_max_sung_lines"]:
        add("WARN", "outro_length", f"Outro {len(outro)}줄 (권장 {s['outro_max_sung_lines']}줄 이하, 4분 초과 방지)")

    # banned
    b = rules["banned"]
    full = f"{t['title']}\n{t['style']}\n{t['lyrics']}"
    for name in b["artist_names"]:
        if re.search(rf"\b{re.escape(name)}\b", full, flags=re.I):
            add("FAIL", "artist_name", f"실존 아티스트명 '{name}'")
    for phrase in b["artist_reference_phrases"]:
        if phrase.lower() in full.lower():
            add("FAIL", "artist_reference", f"레퍼런스 표현 '{phrase}' (사운드·시대 묘사로 바꾸기)")
    for pat in b["breakup_patterns"]:
        m = re.search(pat, f"{t['title']}\n{t['lyrics']}", flags=re.I)
        if m:
            add("FAIL", "breakup", f"이별 표현 '{m.group(0)}'")
    for pat in b["rap_patterns"]:
        m = re.search(pat, full, flags=re.I)
        if m:
            add("FAIL", "rap", f"랩 관련 표현 '{m.group(0)}'")

    if not re.search(rules["vocal"]["default_pattern"], t["style"], flags=re.I):
        add("WARN", "vocal_default", "스타일에 female 보컬 표기가 없음 (기본값: 부드러운 여성 보컬)")
    return out


def _section_body(lyrics: str, name: str) -> list[str]:
    lines, inside = [], False
    for line in lyrics.splitlines():
        m = TAG_RE.match(line)
        if m:
            inside = norm_tag(m.group(1)) == name
            continue
        if inside and line.strip():
            lines.append(line)
    return lines


def check_set(tracks: list[dict], rules: dict) -> list[dict]:
    out = []

    def add(level, rule, msg):
        out.append({"level": level, "track": None, "title": None, "rule": rule, "msg": msg})

    if len(tracks) != rules["pack_size"]:
        add("FAIL", "pack_size", f"곡 수 {len(tracks)} (기준 {rules['pack_size']})")

    titles = defaultdict(list)
    for t in tracks:
        titles[t["title"].lower()].append(t["no"])
    for title, nos in titles.items():
        if len(nos) > 1:
            add("FAIL", "duplicate_title", f"제목 중복 '{title}' → {nos}")

    v = rules["set_vocabulary"]
    for w in v["watchlist"]:
        hits = [t["no"] for t in tracks if word_hit(w, f"{t['title']}\n{t['style']}\n{t['lyrics']}")]
        if len(hits) > v["watchlist_max_tracks"]:
            add("FAIL", "watchlist_repeat", f"'{w}' 가 {len(hits)}곡에 반복 → {hits}")

    usage = defaultdict(set)
    for t in tracks:
        for w in words_of(t["title"] + "\n" + "\n".join(sung_lines(t["lyrics"]))):
            if len(w) >= 4 and w not in STOPWORDS:
                usage[w].add(t["no"])
    for w, nos in sorted(usage.items()):
        if len(nos) >= v["common_word_warn_tracks"] and w not in v["watchlist"]:
            add("WARN", "common_word", f"'{w}' 가 {len(nos)}곡에 등장 → {sorted(nos)}")

    n = v["style_ngram"]
    grams = defaultdict(set)
    for t in tracks:
        ws = [w.lower() for w in WORD_RE.findall(t["style"])]
        for i in range(len(ws) - n + 1):
            grams[" ".join(ws[i:i + n])].add(t["no"])
    for g, nos in sorted(grams.items()):
        if len(nos) >= v["style_ngram_warn_tracks"]:
            add("WARN", "style_phrase_repeat", f"스타일 표현 '{g}' 가 {len(nos)}곡에 반복 → {sorted(nos)}")
    return out


def run(text: str, rules: dict) -> dict:
    tracks = parse_pack(text)
    issues = []
    for t in tracks:
        issues += check_track(t, rules)
    issues += check_set(tracks, rules)
    fails = [i for i in issues if i["level"] == "FAIL"]
    return {
        "verdict": "FAIL" if fails else "PASS",
        "fail_count": len(fails),
        "warn_count": len(issues) - len(fails),
        "limits_verified": rules["limits"].get("limits_verified", False),
        "tracks": [
            {"no": t["no"], "title": t["title"], "title_chars": len(t["title"]),
             "style_chars": len(t["style"]), "lyrics_chars": len(t["lyrics"]),
             "sung_words": t.get("sung_words", sung_words(t["lyrics"]))}
            for t in tracks
        ],
        "issues": issues,
    }


def render(report: dict, rules: dict) -> str:
    lim = rules["limits"]
    lines = ["=" * 72, f"SUNO TRACK PACK CHECK — {report['verdict']}  "
             f"(FAIL {report['fail_count']} / WARN {report['warn_count']})", "=" * 72]
    lines.append(f"{'#':>2}  {'TITLE':<34} {'TITLE':>6} {'STYLE':>6} {'LYRICS':>7} {'WORDS':>6}")
    lines.append(f"{'':>2}  {'':<34} {'/' + str(lim['title_max_chars']):>6} "
                 f"{'/' + str(lim['style_max_chars']):>6} {'/' + str(lim['lyrics_max_chars']):>7} "
                 f"{rules['sung_words']['min']}-{rules['sung_words']['max']:>3}")
    for t in report["tracks"]:
        lines.append(f"{t['no']:>2}  {t['title'][:34]:<34} {t['title_chars']:>6} {t['style_chars']:>6} "
                     f"{t['lyrics_chars']:>7} {t['sung_words']:>6}")
    lines.append("")
    for level in ("FAIL", "WARN"):
        group = [i for i in report["issues"] if i["level"] == level]
        lines.append(f"--- {level} ({len(group)}) ---")
        for i in group:
            where = f"#{i['track']:02d} " if i["track"] else "SET "
            lines.append(f"  {where}[{i['rule']}] {i['msg']}")
        lines.append("")
    if not report["limits_verified"]:
        lines.append("NOTE: 가사 3000자 한도는 추정치. 첫 실행 때 Suno에서 실제 한도를 확인하고 "
                     "config/track-pack-rules.json 의 limits_verified 를 true 로 바꾸세요.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Suno 10곡 세트 검사")
    p.add_argument("pack", help="packs/*.md 경로")
    p.add_argument("--rules", default=str(DEFAULT_RULES))
    p.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    rules = load_rules(Path(a.rules))
    report = run(Path(a.pack).read_text(encoding="utf-8"), rules)
    print(json.dumps(report, ensure_ascii=False, indent=2) if a.json else render(report, rules))
    return 1 if report["verdict"] == "FAIL" else 0


if __name__ == "__main__":
    sys.exit(main())
