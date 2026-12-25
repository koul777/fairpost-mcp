"""The shortcuts that keep a check fast must not change a single answer."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
import random
import re
import subprocess
import sys
import unicodedata
from functools import lru_cache
from pathlib import Path

import pytest

from core import extractor, morph
from core.engine import FairpostEngine

ROOT = Path(__file__).resolve().parents[1]


@lru_cache(maxsize=1)
def _engine() -> FairpostEngine:
    return FairpostEngine()


def _pattern_lists() -> list[list[str]]:
    """Every list of patterns in the rules, the slots and core/extractor.py."""
    lists = []
    for rule in _engine().ruleset.rules:
        trigger = rule["trigger"]
        lists.append(trigger.get("patterns", []))
        lists.extend([item["term"]] for item in trigger.get("exclude", []))
        lists.extend(group["patterns"] for group in (trigger.get("context_groups") or {}).values())
    for definition in _engine().ruleset.slots.values():
        lists.append(definition.get("accept_patterns", []))
        lists.extend(item.get("patterns", []) for item in definition.get("components", []))
    lists.extend(
        value for value in vars(extractor).values()
        if isinstance(value, list) and value and all(isinstance(item, str) for item in value)
    )
    return [list(patterns) for patterns in lists if patterns]


def _pieces(patterns: list[str]) -> list[str]:
    """Words of the patterns, so that random texts of them come close to matching."""
    words = {word for pattern in patterns for word in re.findall(r"[가-힣]+|[A-Za-z]+", pattern)}
    return sorted(words) + [
        " ", " ", " ", "\n", "\n", "\t", ",", ".", ":", "：", "|", "/", "-", "~", "(", ")", "○", ";",
        "0", "1", "2", "20", "30", "35", "2026", "1588-1234", "세", "명", "만", "cm", "KG", "ſ", "ı", "İ", "K",
        "않", "없", "지", "는", "을", "하지 않습니다", "금지", "무관", "제외",
    ]


def _texts(seed: int, count: int, pieces: list[str], longest: int = 60) -> list[str]:
    rng = random.Random(seed)
    return ["".join(rng.choice(pieces) for _ in range(rng.randrange(1, longest))) for _ in range(count)]


def _spans(matches: list) -> list[tuple[int, int]]:
    return [(match.start(), match.end()) for match in matches]


def test_first_characters_spell_out_what_ignorecase_matches() -> None:
    every_character = "".join(map(chr, range(0x110000)))
    for letter in map(chr, range(ord("a"), ord("z") + 1)):
        matched = set(re.findall(letter, every_character, re.IGNORECASE))
        literal = morph._re_constants.LITERAL
        assert morph._class_members(literal, ord(letter)) == matched
        assert morph._class_members(literal, ord(letter.upper())) == matched


def test_scanning_from_the_first_characters_finds_what_finditer_finds() -> None:
    patterns = sorted({pattern for patterns in _pattern_lists() for pattern in patterns})
    used = found = 0
    for index, pattern in enumerate(patterns):
        regex = morph.pattern_to_regex(pattern)
        starts = morph._match_starts(regex.pattern)
        if starts is None:
            continue
        used += 1
        pieces = _pieces([pattern])
        words = [piece for piece in pieces if piece in pattern]
        for text in _texts(index, 150, pieces + words * 4):
            expected = [match.span() for match in regex.finditer(text)]
            actual = [match.span() for match in morph._matches_from_starts(regex, starts, text)]
            assert actual == expected, (pattern, text)
            found += len(expected)
    assert used > 40 and found > 1_000


def test_a_scanner_gives_the_same_matches_before_and_after_it_has_read_enough() -> None:
    pattern = r"re:(?<!\d)[2-6]0\s*대\s*(?:남성|여성)?\s*우대"
    text = "20대 여성 우대, 120대 우대, 30 대 우대\n" * 40
    scanner = morph._Scanner(pattern)
    first = [match.span() for match in scanner(text)]
    assert scanner.starts is None and len(first) == 80
    while scanner.unread > 0:
        list(scanner(text))
    assert scanner.starts is not None
    assert [match.span() for match in scanner(text)] == first


def test_pattern_lists_find_what_each_pattern_finds() -> None:
    """A list skipped by its characters, and patterns skipped by their literals, have no match."""
    lists = _pattern_lists()
    together = morph.PatternLists(lists)
    rng = random.Random(4)
    skipped = matched = 0
    pieces = {index: _pieces(patterns) for index, patterns in enumerate(lists)}
    for text in [
        text
        for seed in range(300)
        for text in _texts(seed, 1, pieces[rng.randrange(len(lists))], 30)
    ] + ["", " ", "㈜ＡＩ 면접 우대", "\u200b부모 직업\u200b 기재"]:
        results = together.find_matches(text)
        for patterns, result in zip(lists, results, strict=True):
            # One pattern at a time, compiled and read without any of the shortcuts.
            spans: set[tuple[int, int]] = set()
            views = morph._TextViews(text)
            for pattern in patterns:
                regex = morph.pattern_to_regex(pattern)
                is_regex = pattern.startswith("re:")
                if not (is_regex and views.normalized_differs):
                    spans.update(match.span() for match in regex.finditer(text))
                view = views.normalized if is_regex else views.matched
                if (views.normalized_differs if is_regex else view[0] != text):
                    plain = regex if is_regex else morph.pattern_to_regex(morph._match_plain(pattern))
                    spans.update(
                        (view[1][match.start()], view[2][match.end() - 1])
                        for match in plain.finditer(view[0]) if match.end() > match.start()
                    )
            assert _spans(result) == sorted(spans), (patterns, text)
            assert _spans(morph.find_matches(text, patterns)) == sorted(spans)
            matched += bool(spans)
            gate = morph._list_plan(tuple(patterns))[0]
            skipped += gate is not None and gate.isdisjoint(text)
    assert matched > 1_000 and skipped > 1_000


def test_patterns_ruled_out_for_a_text_match_in_none_of_its_parts() -> None:
    lists = [definition["accept_patterns"] for definition in _engine().ruleset.slots.values()]
    lists.append(extractor._PROTECTIVE_WORDINGS)
    ruled_out = 0
    for index, patterns in enumerate(lists):
        for text in _texts(index, 80, _pieces(patterns)):
            possible = set(morph._possible_patterns(text, patterns))
            others = [pattern for pattern in patterns if pattern not in possible]
            ruled_out += len(others)
            for part in [text, *re.split(r"(?<=\s)", text), *text.split("\n")]:
                assert not morph.find_matches(part, others), (others, part)
    assert ruled_out > 1_000


def test_protective_wordings_are_regexes() -> None:
    """The shortcut in _protective_clause_governs cuts sentences at any character, which
    only the raw text allows; a plain word is also looked for in rewritten endings."""
    assert all(pattern.startswith("re:") for pattern in extractor._PROTECTIVE_WORDINGS)


def test_protective_clause_shortcut_gives_the_answer_of_the_whole_reading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pieces = [
        "부모 직업", "출신학교", "가족", "사진", "기재 금지", "수집하지 않습니다", "묻지 않음", "무관", "불문",
        "을 ", "는 ", "과 ", ", ", ". ", "\n", "; ", "하고 ", "하며 ", "기재해 주세요", "필수", "제출", " ", "단, ",
        "미기재 시 탈락", "블라인드 ", "\u200b", "제한 없음", "불이익",
    ]
    cases = []
    for text in _texts(9, 1_500, pieces, 14):
        for match in morph.find_matches(text, ["부모 직업", "출신학교", "가족", "사진"]):
            cases.append((text, match.start(), match.end()))
    quick = [extractor._protective_clause_governs(*case) for case in cases]
    monkeypatch.setattr(extractor, "_possible_patterns", lambda text, patterns: patterns)
    assert quick == [extractor._protective_clause_governs(*case) for case in cases]
    assert 200 < sum(quick) < len(quick) - 200


def _found_in_window(
    text: str, left: int, right: int, pattern: str, overlap: tuple[int, int] | None
) -> bool:
    """morph._term_in_window without looking for the literals of the pattern first."""
    views = morph._TextViews(text)
    is_regex = pattern.startswith("re:")
    unchanged = (text, range(len(text)), range(1, len(text) + 1))
    readings = []
    if not (is_regex and views.normalized_differs):
        readings.append((pattern, unchanged))
    if is_regex and views.normalized_differs:
        readings.append((pattern, views.normalized))
    if not is_regex and views.matched[0] != text:
        readings.append((morph._match_plain(pattern), views.matched))
    for reading, (view, starts, ends) in readings:
        low, high = bisect_left(starts, left), bisect_right(ends, right)
        if high < low:
            continue
        for start, end in morph._window_spans(morph.pattern_to_regex(reading), view, low, high):
            if start == end and view is not text:
                continue
            if overlap is None or (starts[start] < overlap[1] and ends[end - 1] > overlap[0]):
                return True
    return False


@pytest.mark.parametrize("overlap", [False, True])
def test_a_term_ruled_out_by_its_literals_is_not_in_the_window(overlap: bool) -> None:
    terms = [
        "re:(?<!미)기재\\s*(?:금지|불가)", "re:무관", "직업 무관", "re:부모[^\\n]{0,6}무관",
        "re:무관(?!\\s*하지)", "기재하지 않음",
    ]
    pieces = [
        "부모", "직업", "무관", " ", "기재", "미", "금지", "불가", "\n", "\u200b", "ㆍ", "（", "을", "하지 ",
        "않습니다", "①",
    ]
    excluded = checked = 0
    for text in _texts(11, 800, pieces, 16):
        for match in morph.find_matches(text, ["부모", "직업"]):
            start, end = match.start(), match.end()
            for window in (0, 4, 20):
                left, right = max(0, start - window), min(len(text), end + window)
                for term in terms:
                    expected = _found_in_window(text, left, right, term, (start, end) if overlap else None)
                    rule = {"term": term, "window": window, "overlap_candidate": overlap}
                    assert morph.is_excluded(text, start, end, [rule]) is expected, (text, term)
                    assert morph.is_excluded(text, start, end, [{**rule, "candidate": "부모"}]) is (
                        expected and match.group(0) == "부모"
                    )
                    if not overlap:
                        assert morph.found_in_window(text, left, right, [term]) is expected
                    excluded += expected
                    checked += 1
    assert 100 < excluded < checked - 100


def test_a_letter_of_no_heading_decides_only_lines_that_are_no_heading() -> None:
    compact = "".join(extractor._SECTION_BY_COMPACT_ALIAS)
    kept = re.compile(f"[{extractor._KEPT_LETTERS}]")
    for char in map(chr, range(0x110000)):
        expected = kept.match(char) is not None and char.lower() not in compact
        assert (extractor._NOT_IN_HEADINGS.match(char) is not None) is expected
        assert char == "합" or "합" not in unicodedata.normalize("NFKC", char)
    assert extractor._heading_name("☆ 뷁뷁 합류 여정 ☆"[2:-2]) == "전형절차"
    assert extractor._heading_name("■ PREFERRED skills") == "우대사항"
    assert extractor._heading_name("■ 뷁 우대사항") is None


def test_checking_a_posting_again_gives_an_equal_result_of_its_own() -> None:
    engine = FairpostEngine()
    postings = [
        f"{number}번 공고\n자격요건: 35세 이하 여성, 용모 단정한 분\n전형절차: 서류전형, AI 면접\n"
        "가족관계증명서와 부모 직업을 기재해 주세요."
        for number in range(2 * morph._RECENT_TEXTS)
    ]
    first = [engine.check(posting).to_dict() for posting in postings]
    assert first[0]["findings"] and first[0]["questions"]
    for posting, expected in zip(postings, first, strict=True):
        for _ in range(2):
            result = engine.check(posting)
            assert result.to_dict() == expected
            for question in result.questions:
                for reference in vars(question).values():
                    for value in getattr(reference, "__dict__", {}).values():
                        if isinstance(value, list):
                            value.clear()
        assert len(engine._patterns._recent) <= morph._RECENT_TEXTS
        assert engine.check(posting).to_dict() == expected


def test_a_posting_with_thousands_of_matches_is_not_kept() -> None:
    lists = morph.PatternLists([["안내"], ["모집"]])
    text = "안내 " * (morph._RECENT_MATCH_LIMIT + 1)
    assert len(lists.find_matches(text)[0]) == morph._RECENT_MATCH_LIMIT + 1
    assert not lists._recent
    assert lists.find_matches("모집 안내") is lists.find_matches("모집 안내")


def test_the_first_check_compiles_only_the_patterns_a_posting_needs() -> None:
    """Compiling all of them made the first check of a process take half a second."""
    script = (
        "from core import morph\nfrom core.engine import FairpostEngine\n"
        "FairpostEngine().check('사무직 1명 모집\\n지원자격: 경력 3년 이상\\n접수: 이메일')\n"
        "scanners = morph._SCANNERS.values()\n"
        "print(len(scanners), sum(item.regex is not None for item in scanners))"
    )
    done = subprocess.run(
        [sys.executable, "-B", "-c", script], cwd=ROOT, capture_output=True, text=True, check=True
    )
    known, compiled = map(int, done.stdout.split())
    assert known > 300 and compiled < known / 2


@pytest.mark.requires_node
def test_web_shortcuts_change_no_answer() -> None:
    script = Path(__file__).with_name("js_speed_shortcuts.cjs")
    done = subprocess.run(
        ["node", str(script)], cwd=ROOT, capture_output=True, text=True, encoding="utf-8"
    )
    assert (done.returncode, done.stdout) == (0, "ok"), done.stderr[-2_000:]
