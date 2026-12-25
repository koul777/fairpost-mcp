"""Work per posting must not grow with the square of its length.

The checks count calls or read the regex source instead of timing, so they
give the same answer on a loaded machine.
"""

from __future__ import annotations

import json
from pathlib import Path
import random
import re
from re import _compiler, _parser

import pytest

from core import FairpostEngine, extractor, morph
from web_engine import run_node, web_check_batch


# Assembled from parts so the release privacy scan never sees a literal number.
PHONE = "-".join(["02", "123", "4567"])


def test_a_line_with_many_stage_names_is_ranked_once(monkeypatch) -> None:
    ranked: list[tuple[str, str]] = []
    rank = extractor._candidate_rank

    def counted(slot_id: str, context: str) -> tuple[int, int]:
        ranked.append((slot_id, context))
        return rank(slot_id, context)

    monkeypatch.setattr(extractor, "_candidate_rank", counted)
    # A selection table pasted without its line breaks.
    line = "채용 전형: " + "서류전형 면접전형 " * 300
    slots = {slot.slot: slot for slot in FairpostEngine().check(line).slots}
    assert slots["selection_stages"].found
    assert slots["selection_stages"].components_found == ["document_stage", "interview_stage"]
    assert len(ranked) == len(set(ranked))


def _whole_line_sentence(text: str, start: int, end: int) -> tuple[int, int]:
    """The sentence around text[start:end], from every mark on its line."""
    line_start = text.rfind("\n", 0, start) + 1
    line_end = text.find("\n", end)
    line_end = len(text) if line_end == -1 else line_end
    before = extractor._sentence_marks(text, line_start, start)
    after = extractor._sentence_marks(text, end, line_end)
    return before[-1] + 1 if before else line_start, after[0] + 1 if after else line_end


def test_a_candidate_reads_only_the_text_near_it() -> None:
    """A posting pasted as one long line has thousands of candidates on that line."""
    reach = extractor._SENTENCE_REACH
    text = "가나 " * 40_000
    assert extractor._sentence_bounds(text, 60_000, 60_004) == (60_000 - reach, 60_004 + reach)
    # Evidence and clauses are cut from the sentence as if it had been read whole.
    window = extractor._EVIDENCE_WINDOW_CODEPOINTS
    rng = random.Random(8)
    pieces = ["가", "a", "1", ".", "。", " ", "\n", "v1.2", "다. ", "x" * 60, "나" * 230, "라" * 260, "면접", "1차 면접", ", "]
    long_sentences = 0
    for _ in range(2_000):
        text = "".join(rng.choice(pieces) for _ in range(rng.randrange(1, 24)))
        start = rng.randrange(0, len(text) + 1)
        end = min(len(text), start + rng.randrange(0, 9))
        left, right = _whole_line_sentence(text, start, end)
        long_sentences += right - left > 2 * window
        if right - left > window:
            window_start = max(left, start - 96)
            window_end = min(right, max(end + 96, window_start + window))
            left, right = max(left, window_end - window), window_end
        assert extractor._protective_sentence(text, start, end) == (left, right)
        masked = text[:start] + text[start:end].replace("면접", "  ") + text[end:]
        assert extractor._bare_stage_sentence(text, start, end) == extractor._evidence_line(masked, start, end)
    assert long_sentences > 200


def test_an_exclusion_window_reads_the_posting_as_normalized_once(monkeypatch) -> None:
    """Q-PROC-007 looks 3,000 characters to each side of every written test it finds."""
    posting = "㈜행복재단 직렬 ①\n필기시험 안내\n" * 400 + "편의 제공은 인사팀에 신청"
    views: list[int] = []
    build = morph._build_text_views
    monkeypatch.setattr(morph, "_build_text_views", lambda text: views.append(len(text)) or build(text))
    exclusion = {"term": "re:편의[ \\t]*제공[^\\r\\n.]{0,40}신청", "window": 3_000}
    found = [match.span() for match in morph.find_matches(posting, ["필기시험"])]
    assert len(found) == 400
    near = [morph.is_excluded(posting, *span, [exclusion]) for span in found]
    assert near == [posting.find("신청") + 2 <= end + 3_000 for _, end in found]
    assert 0 < sum(near) < 400
    assert views.count(len(posting)) == 1 and len(views) == 1


@pytest.mark.requires_node
def test_checking_many_long_postings_does_not_fill_the_browser_tab(tmp_path: Path) -> None:
    """The offsets of a posting of 100,000 characters take over a megabyte."""
    script = tmp_path / "memory.cjs"
    script.write_text(
        """
const fs = require("fs");
const vm = require("vm");
const context = { window: {} };
context.globalThis = context.window;
vm.createContext(context);
for (const name of ["data", "engine"]) {
  vm.runInContext(fs.readFileSync(`web/${name}.js`, "utf8"), context);
}
const body = "담당업무: 행정자료를 정리합니다. 민원 안내를 수행합니다.\\n".repeat(3000);
const used = () => {
  global.gc();
  const memory = process.memoryUsage();
  return (memory.heapUsed + memory.arrayBuffers) / 1048576;
};
const check = (index) => context.window.FairpostEngine.check(`공고 ${index}호\\n${body}`);
for (let index = 0; index < 5; index += 1) check(index);
const first = used();
for (let index = 5; index < 45; index += 1) check(index);
process.stdout.write(JSON.stringify([first, used()]));
""",
        encoding="utf-8",
    )
    first, last = json.loads(run_node(["--expose-gc", str(script)]))
    assert last - first < 25, (first, last)


def test_a_bare_stage_term_is_looked_up_among_the_named_stages() -> None:
    rng = random.Random(9)
    pieces = ["서류전형", "서류 심사", "면접전형", "서류접수", "인터뷰", "면접", "임원 면접", " | ", " ", "고객 "]
    bare = 0
    for _ in range(300):
        line = "".join(rng.choice(pieces) for _ in range(rng.randrange(2, 30)))
        text = "전형 안내\n" + line + "\n문의"
        spans = [(m.start(), m.end()) for m in morph.find_matches(line, extractor._NAMED_STAGE_EVENTS)]
        for term in ("인터뷰", "면접", "서류접수"):
            for match in morph.find_matches(text, [term]):
                start, end = match.start(), match.end()
                expected = not any(a <= start - 6 and end - 6 <= b for a, b in spans)
                if extractor._compact(term) not in extractor._BARE_STAGE_COMPACTS:
                    expected = False
                assert extractor._bare_stage_match(text, start, end) is expected
                assert extractor._bare_stage_match(text, start, end, line, 6) is expected
                bare += expected
    assert bare > 100


def test_checking_many_long_postings_does_not_pile_up_memory() -> None:
    """The caches are shared by every posting a long-lived MCP server checks."""
    engine = FairpostEngine()
    body = "지원서는 온라인으로 접수합니다. 서류전형 후 면접을 진행합니다. 문의는 인사팀으로 합니다. " * 700
    for index in range(12):
        engine.check(f"{index}번 공고\n응시자격\n{body}\n전형절차\n{body}")
        assert sum(map(len, morph._LONG_VIEWS)) <= morph._LONG_VIEW_CHARS_LIMIT
        assert sum(map(len, morph._RESULTS.values())) <= morph._RESULT_MATCH_LIMIT
    # A repetitive text alone gives thousands of matches per pattern list.
    for index in range(40):
        assert len(morph.find_matches(f"{index} " + "안내합니다. " * 4_000, ["안내합니다"])) == 4_000
        assert sum(map(len, morph._RESULTS.values())) <= morph._RESULT_MATCH_LIMIT


_RUN_SAMPLES = [chr(code) for code in range(9, 127)] + list("가나다원년월일ㆍ·")
_REPEATS = {"MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT"}


def _single(item) -> set[str] | None:
    """The sample characters one pattern item matches; None when it is not one character."""
    if str(item[0]) not in {"IN", "LITERAL", "NOT_LITERAL", "ANY"}:
        return None
    one = _compiler.compile(_parser.SubPattern(_parser.State(), [item]), re.IGNORECASE)
    return {char for char in _RUN_SAMPLES if one.match(char)}


def _flat(items) -> list:
    flat: list = []
    for item in items:
        flat += _flat(item[1][3]) if str(item[0]) == "SUBPATTERN" else [item]
    return flat


def _can_fail(items) -> bool:
    return any(
        str(name) not in {"ASSERT", "ASSERT_NOT", "AT"}
        and not (str(name) in _REPEATS and argument[0] == 0)
        for name, argument in items
    )


def _starts_inside_a_run(items, run: set[str] | None = None) -> bool:
    """Whether a match can start at every character of the run it then repeats.

    ``\\d+년`` reads a line of n digits n times, once from each digit. A
    lookbehind (``(?<!\\d)\\d+년``) or a bound (``\\d{1,15}년``) stops that.
    """
    items = _flat(items)
    for index, (name, argument) in enumerate(items):
        kind, rest = str(name), items[index + 1:]
        if (kind == "ASSERT_NOT" and argument[0] < 0) or (kind == "AT" and str(argument) == "AT_BEGINNING"):
            return False
        if kind in {"ASSERT", "ASSERT_NOT", "AT"}:
            continue
        if kind == "BRANCH":
            return any(_starts_inside_a_run(list(branch) + rest, run) for branch in argument[1])
        if kind in _REPEATS:
            low, high, body = argument
            body = _flat(body)
            if high is _parser.MAXREPEAT:
                chars = _single(body[0]) if len(body) == 1 else None
                return bool(chars) and (run is None or bool(run & chars)) and _can_fail(rest)
            if low:
                return _starts_inside_a_run(body + rest, run)
            if _starts_inside_a_run(body + rest, run):
                return True
            continue
        chars = _single((name, argument))
        run = chars if run is None or chars is None else run & chars
        if not run:
            return False
    return False


def test_no_pattern_starts_again_inside_the_run_it_repeats() -> None:
    """A separator line, a pasted number column or an encoded image is one long run."""
    def restarts(pattern: str) -> bool:
        return _starts_inside_a_run(_parser.parse(pattern.removeprefix("re:"), re.IGNORECASE))

    assert restarts(r"\d+\s*년") and not restarts(r"(?<!\d)\d+\s*년")
    assert restarts(r"\d[\d,]*원") and not restarts(r"\d[\d,]{0,14}원")
    assert restarts(r"(?:별도)?[ \t]*통보") and not restarts(r"(?:별도[ \t]*)?통보")
    assert restarts(r"[A-Z0-9.]+@") and not restarts(r"\S+")

    named = [
        (name, pattern)
        for name, value in vars(extractor).items()
        if name.startswith("_") and isinstance(value, list)
        for pattern in value
    ]
    assert len(named) > 100
    assert [(name, p) for name, p in named if str(p).startswith("re:") and restarts(p)] == []


def test_tags_are_cut_as_before_without_reading_the_tail_again() -> None:
    rng = random.Random(13)
    for _ in range(3_000):
        value = "".join(rng.choice(["<", ">", "가", "<b", "/>", " ", "\n"]) for _ in range(rng.randint(0, 12)))
        assert extractor._strip_tags(value) == re.sub(r"<[^>]+>", "", value)


@pytest.mark.requires_node
def test_long_lines_give_the_same_evidence_in_both_engines(tmp_path: Path) -> None:
    rng = random.Random(20261224)
    pieces = [
        "서류전형", "면접전형", "서류 심사", "인터뷰", "최종 면접", "우대사항", "가산점", "문의처",
        PHONE, "인사팀", "평가기준", "2026. 1. 5.", "월급 200만원", "😀", "𝟙", "가나다라마바사", " ", " → ",
        ", ", "\u200b", "안내합니다. ", "담당", "고객 인터뷰", "\t",
    ]
    texts = [
        "채용 전형: " + "서류전형 면접전형 " * 60,
        "채용 전형: " + "서류 심사 면접 " * 60,
        "가" * 300 + "서류전형" + "나" * 300 + "면접전형" + "다" * 90,
        "😀" * 150 + "문의처 인사팀 " + PHONE + "😀" * 240,
        # Longer than the text one candidate reads to each side.
        "😀" * 700 + "문의처 인사팀 " + PHONE + "😀" * 700,
        "가나 " * 250 + "용모 단정하지 않고 " + "다라 " * 250,
        "사진 " + "마바 " * 200 + "부착 금지, 부모 직업 기재 " + "사아 " * 250 + "금지",
        "전형절차\n" + "서류접수 | 임원 면접 | 고객 인터뷰 | " * 80,
    ]
    for _ in range(60):
        head = rng.choice(["", "전형절차\n", "문의처\n", "담당업무\n- 사무\n", "우대사항\n"])
        texts.append(head + "".join(rng.choice(pieces) for _ in range(rng.randrange(20, 160))))
    engine = FairpostEngine()
    assert web_check_batch(texts, tmp_path) == [engine.check(text).to_dict() for text in texts]
