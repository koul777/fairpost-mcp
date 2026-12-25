"""Compare this checkout with another one: are the results the same, and how fast is each?

A change meant only to make checks faster must not change one answer. This tool
checks thousands of synthetic texts with the Python and the web engine of both
checkouts and compares every field of the results, then times the two in turn.

    git worktree add ../fairpost-base origin/main
    python tools/compare_versions.py --against ../fairpost-base

Without ``--against`` it only times this checkout and compares its two engines.
The texts are made up from the postings below and the words of the rules, so no
corpus is needed and nothing private is read. Node.js is needed for the web engine.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import platform
import random
import re
import shutil
from statistics import median
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable, Sequence

ROOT = Path(__file__).resolve().parents[1]
CHUNK = 500  # results held in memory at a time

POSTINGS = (
    "행정직 신입 채용 공고\n담당업무\n- 문서 접수와 회의 준비\n- 비품 관리\n지원자격\n- 만 35세 이하\n- 용모 단정한 분\n"
    "우대사항\n- 관련 자격증 소지자\n전형절차\n서류전형, 1차 면접, 최종 합격\n접수기간: 2026. 3. 2.(월) ~ 3. 13.(금) 18:00\n",
    "카페 매장 직원 모집\n주말 근무가 가능한 여성 우대\n이력서에 사진을 붙여 주세요.\n시급은 면접 때 협의합니다.\n문의: 인사팀\n",
    "[경력] 백엔드 개발자\n주요업무\n· 결제 서비스 API 설계와 운영\n· 장애 원인 분석\n자격요건\n· 개발 경력 3년 이상\n"
    "우대사항\n· 대용량 트래픽 처리 경험\n채용 절차\n서류 검토 → 코딩테스트 → 직무 인터뷰 → 처우 협의\n합격 여부는 2주 안에 개별 안내합니다.\n",
    "시설관리 기간제 근로자 채용\n1. 모집인원: 2명\n2. 근무시간: 09:00~18:00(휴게 1시간)\n3. 보수: 월 230만원\n"
    "4. 제출서류: 이력서, 가족관계증명서, 부모 직업 기재\n5. 제출한 서류는 돌려주지 않습니다.\n장애인 편의 제공이 필요하면 인사팀에 신청하세요.\n",
    "연구원(계약직) 공개채용\n응시자격: 관련 분야 석사 이상, 성별과 나이 제한 없음\n블라인드 채용이므로 출신학교, 사진, 가족관계를 적지 않습니다.\n"
    "전형방법: 서류심사(직무적합성 60점, 연구계획 40점), 발표 면접\n이의신청: 결과 발표 뒤 5일 안에 신청할 수 있습니다.\nAI 면접은 하지 않습니다.\n",
    "생산직 사원 모집\n키 170cm 이상, 군필 남성\n<table><tr><td>근무지</td><td>공장동</td></tr></table>\n기숙사 있음(미혼자만)\n교육비 30만원은 본인 부담\n",
)
# Characters that normalization, line handling or the regexes treat in their own way.
ODD_PIECES = (
    "\u200b", "\ufeff", "\u00a0", "\u3000", "①", "㈜", "Ａ", "２", "ﬁ", "ᄀ", "ㅏ", "가\u0301", "🙂", "\t", "\r\n", "\r",
    "\x0b", "\u2028", "<td>", "</td>", "</tr>", "<b>", "|", "ㆍ", "~", "ſ", "K", "𝟏", "…", "(", ")", ",", ".", ":",
    " " * 40, "9" * 30, "않습니다", "하지 않으면", "없음", "불가", "필수", "제외",
)
NODE_LOAD = """
const fs = require("fs"), path = require("path"), vm = require("vm");
const read = (root) => ["data.js", "engine.js"].map((name) => fs.readFileSync(path.join(root, "web", name), "utf8"));
const start = (sources) => {
  const context = { window: {} };
  context.globalThis = context.window;
  vm.createContext(context);
  for (const source of sources) vm.runInContext(source, context);
  return context.window.FairpostEngine.check;
};
const job = JSON.parse(fs.readFileSync(process.argv[1], "utf8"));
"""
NODE_CHECK = NODE_LOAD + """
const check = start(read(job.root));
fs.writeFileSync(job.output, JSON.stringify(job.texts.map((text) => check(text))));
"""
NODE_TIME = NODE_LOAD + """
const checks = job.roots.map((root) => start(read(root)));
const time = (check, text) => { const from = performance.now(); check(text); return performance.now() - from; };
for (const check of checks) for (const text of job.warmup) check(text);
process.stdout.write(JSON.stringify(job.rows.map((texts) => texts.map((text, index) => {
  const times = [];
  for (let turn = 0; turn < checks.length; turn += 1) {
    const which = (turn + index) % checks.length;
    times[which] = time(checks[which], text);
  }
  return times;
}))));
"""
NODE_FIRST = NODE_LOAD + """
const sources = read(job.roots[0]);
const check = start(sources);
const from = performance.now();
check(job.text);
process.stdout.write(String(performance.now() - from));
"""
PYTHON_FIRST = (
    "import json, sys, time; job = json.load(open(sys.argv[1], encoding='utf-8')); "
    "sys.path.insert(0, job['roots'][0]); from core.engine import FairpostEngine; "
    "engine = FairpostEngine(); start = time.perf_counter(); engine.check(job['text']); "
    "print((time.perf_counter() - start) * 1000)"
)


def load_engine(root: Path) -> Any:
    """The Python engine of a checkout; two of them can live in one process."""
    for name in [name for name in sys.modules if name == "core" or name.startswith("core.")]:
        del sys.modules[name]
    sys.path.insert(0, str(root))
    try:
        from core import engine as module
    finally:
        sys.path.pop(0)
    if not Path(module.__file__).resolve().is_relative_to(root):
        raise RuntimeError(f"다른 폴더의 엔진이 열렸습니다: {module.__file__}")
    return module.FairpostEngine()


def mixed_texts(count: int, seed: int) -> list[str]:
    """Postings cut and shuffled, with words of the rules and odd characters put in."""
    rng = random.Random(seed)
    lines = [line for posting in POSTINGS for line in posting.splitlines(keepends=True)]
    sources = [*sorted((ROOT / "data" / "rules").glob("*.yaml")), ROOT / "data" / "slots.yaml"]
    words = sorted({word for path in sources for word in re.findall(r"[가-힣]{2,9}", path.read_text(encoding="utf-8"))})

    def one() -> str:
        kind = rng.random()
        if kind < 0.35:
            text = "".join(rng.choice(lines) for _ in range(rng.randint(1, 14)))
        elif kind < 0.55:
            text = " ".join(rng.choice(words) for _ in range(rng.randint(2, 60)))
        elif kind < 0.75:
            text = "".join(rng.choice(lines).replace("\n", rng.choice(" |\t")) for _ in range(rng.randint(2, 25)))
        else:
            pieces = [rng.choice((rng.choice(words), rng.choice(ODD_PIECES), " ", "\n", rng.choice(lines)[:20])) for _ in range(rng.randint(3, 80))]
            text = "".join(pieces)
        for _ in range(rng.choice((0, 0, 1, 3, 8))):
            at = rng.randint(0, len(text))
            text = text[:at] + rng.choice((rng.choice(ODD_PIECES), rng.choice(words))) + text[at:]
        return text

    return [one() for _ in range(count)]


def posting_of(length: int, number: int) -> str:
    """A posting of ``length`` characters that no cache has seen before."""
    turn = number % len(POSTINGS)
    body = f"제{number}차 채용 공고\n" + "".join(POSTINGS[turn:] + POSTINGS[:turn])
    return (body * (length // len(body) + 1))[:length]


def run_node(script: str, job: dict[str, Any], folder: Path) -> str:
    path = folder / "job.json"
    path.write_text(json.dumps(job), encoding="utf-8")
    done = subprocess.run(["node", "-e", script, str(path)], capture_output=True, text=True, encoding="utf-8")
    if done.returncode:
        raise RuntimeError(done.stderr[-2000:])
    return done.stdout


def compare_results(roots: Sequence[Path], texts: list[str], folder: Path, node: bool) -> int:
    engines = [load_engine(root) for root in roots]
    pairs: dict[str, int] = {}

    def differ(name: str, left: list[Any], right: list[Any], start: int) -> None:
        places = [start + index for index, (a, b) in enumerate(zip(left, right, strict=True)) if a != b]
        pairs[name] = pairs.get(name, 0) + len(places)
        for place in places[:3]:
            print(f"  다름: {name}, {place}번 글 {texts[place][:60]!r}")

    for start in range(0, len(texts), CHUNK):
        part = texts[start:start + CHUNK]
        python = [json.loads(json.dumps([engine.check(text).to_dict() for text in part])) for engine in engines]
        web = []
        for root in roots if node else ():
            output = folder / "results.json"
            run_node(NODE_CHECK, {"root": str(root), "texts": part, "output": str(output)}, folder)
            web.append(json.loads(output.read_text(encoding="utf-8")))
        if len(roots) == 2:
            differ("Python 비교 대상과 현재", python[1], python[0], start)
            if node:
                differ("웹 비교 대상과 현재", web[1], web[0], start)
        if node:
            differ("현재 Python과 웹", python[0], web[0], start)
    for name, count in pairs.items():
        print(f"{name}: 글 {len(texts):,}편 가운데 결과가 다른 글 {count}편")
    return sum(pairs.values())


def time_rows(repeats: int) -> list[tuple[str, list[str]]]:
    rows = [(f"새 공고 {length:,}자", [posting_of(length, number) for number in range(count)])
            for length, count in ((1_500, repeats), (3_000, repeats), (10_000, repeats), (100_000, max(5, repeats // 6)))]
    rows.append(("같은 공고 다시 점검 3,000자", [posting_of(3_000, 7)] * repeats))
    rows.append(("줄바꿈 없는 공고 10,000자", [posting_of(10_000, 1_000 + number).replace("\n", " ") for number in range(repeats)]))
    return rows


def time_python(roots: Sequence[Path], rows: list[tuple[str, list[str]]], warmup: list[str]) -> list[list[list[float]]]:
    engines = [load_engine(root) for root in roots]
    for engine in engines:
        for text in warmup:
            engine.check(text)

    def once(engine: Any, text: str) -> float:
        start = time.perf_counter()
        engine.check(text)
        return (time.perf_counter() - start) * 1000

    results = []
    for _, texts in rows:
        times = []
        for index, text in enumerate(texts):
            both = [0.0] * len(engines)
            for turn in range(len(engines)):
                which = (turn + index) % len(engines)
                both[which] = once(engines[which], text)
            times.append(both)
        results.append(times)
    return results


def first_checks(roots: Sequence[Path], repeats: int, run: Callable[[Path], float]) -> list[list[float]]:
    return [[run(root) for root in roots] for _ in range(repeats)]


def print_times(name: str, times: list[list[float]]) -> None:
    current = median(row[0] for row in times)
    if len(times[0]) == 1:
        print(f"| {name} | {current:.2f} |")
        return
    ratio = median(row[0] / row[1] for row in times)
    print(f"| {name} | {median(row[1] for row in times):.2f} | {current:.2f} | {ratio:.2f} |")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="두 판의 점검 결과가 같은지 보고 속도를 번갈아 잽니다.")
    parser.add_argument("--against", type=Path, help="비교할 저장소 폴더(예: origin/main을 꺼낸 폴더)")
    parser.add_argument("--texts", type=int, default=3_000, help="결과를 비교할 지어낸 글 수(0이면 건너뜀)")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--repeats", type=int, default=60, help="속도를 잴 횟수(0이면 건너뜀)")
    arguments = parser.parse_args(argv)
    roots = [ROOT]
    if arguments.against:
        roots.append(arguments.against.resolve())
        if not (roots[1] / "core" / "engine.py").is_file():
            parser.error(f"{arguments.against}에 core/engine.py가 없습니다.")
    node = shutil.which("node") is not None
    if not node:
        print("Node.js를 찾지 못해 웹 엔진은 건너뜁니다.")
    different = 0
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        if arguments.texts > 0:
            different = compare_results(roots, mixed_texts(arguments.texts, arguments.seed), folder, node)
        if arguments.repeats > 0:
            rows = time_rows(arguments.repeats)
            warmup = [posting_of(3_000, 5_000 + number) for number in range(40)]
            job = {"roots": [str(root) for root in roots], "text": posting_of(1_500, 1)}

            def first_python(root: Path) -> float:
                path = folder / "first.json"
                path.write_text(json.dumps({**job, "roots": [str(root)]}), encoding="utf-8")
                command = [sys.executable, "-B", "-c", PYTHON_FIRST, str(path)]
                return float(subprocess.run(command, capture_output=True, text=True, check=True, cwd=folder).stdout)

            def first_web(root: Path) -> float:
                return float(run_node(NODE_FIRST, {**job, "roots": [str(root)]}, folder))

            print(f"\n{platform.system()} {platform.machine()}, Python {platform.python_version()}, 걸린 시간의 중앙값(밀리초)\n")
            print("| 점검 | 비교 대상 | 현재 | 비율 |\n|---|---:|---:|---:|" if len(roots) == 2 else "| 점검 | 현재 |\n|---|---:|")
            few = max(5, arguments.repeats // 4)
            print_times("Python, 새 프로세스의 첫 공고 1,500자", first_checks(roots, few, first_python))
            for (row, _), times in zip(rows, time_python(roots, rows, warmup), strict=True):
                print_times(f"Python, {row}", times)
            if node:
                print_times("웹, 화면을 연 뒤 첫 공고 1,500자", first_checks(roots, few, first_web))
                output = run_node(NODE_TIME, {**job, "warmup": warmup, "rows": [texts for _, texts in rows]}, folder)
                for (row, _), times in zip(rows, json.loads(output), strict=True):
                    print_times(f"웹, {row}", times)
    return 1 if different else 0


if __name__ == "__main__":
    raise SystemExit(main())
