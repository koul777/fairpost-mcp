"""What an AI client gets back when it calls a FairPost tool the wrong way."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import re
from typing import Any, get_args

from mcp.server.fastmcp.exceptions import ToolError
import pytest

from core.review_packet import ReviewAction, ReviewRole, ReviewStage
from mcp_server import server
from mcp_server.storage import LocalAnswerStore, LocalReviewPacketStore

ROOT = Path(__file__).resolve().parents[1]
POSTING = "총무팀 사무원 모집\n- 35세 이하 우대\n문의: 인사팀"
SERVERS = [server.mcp, server.public_mcp, server.claude_mcp]


@pytest.fixture(autouse=True)
def local_stores(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server, "answer_store", LocalAnswerStore(tmp_path / "answers.json"))
    monkeypatch.setattr(
        server, "review_packet_store", LocalReviewPacketStore(tmp_path / "packets.json")
    )
    for name in ("FAIRPOST_KOREAN_LAW_MCP_URL", "FAIRPOST_KOREAN_LAW_MCP_COMMAND"):
        monkeypatch.delenv(name, raising=False)


def call(name: str, target: Any = server.mcp, **arguments: Any) -> Any:
    return asyncio.run(target.call_tool(name, arguments))


def failure(name: str, target: Any = server.mcp, **arguments: Any) -> str:
    with pytest.raises(ToolError) as caught:
        call(name, target, **arguments)
    return str(caught.value)


def test_a_misspelled_packet_id_deletes_nothing() -> None:
    for packet in ("keep", "drop"):
        call("start_role_review", text=POSTING, packet_id=packet)
    message = failure("purge_role_review", packet="drop")
    assert "실행하지 않았습니다" in message and "packet_id" in message
    assert server.review_packet_store.get("keep") and server.review_packet_store.get("drop")

    call("purge_role_review", packet_id="drop")
    assert server.review_packet_store.get("keep") and not server.review_packet_store.get("drop")
    call("purge_role_review")  # Without a name it still deletes them all.
    assert not server.review_packet_store.get("keep")


@pytest.mark.parametrize("target", SERVERS)
def test_a_wrong_argument_name_is_named_and_the_posting_is_not_repeated(target: Any) -> None:
    message = failure("check_job_posting", target, posting=POSTING)
    assert "text: 꼭 필요한 입력인데 없습니다" in message
    assert "posting" in message and "쓸 수 있는 이름: text" in message
    assert "총무팀" not in message and "인사팀" not in message
    message = failure("check_job_posting", target, text=[POSTING])
    assert "text: 문자열이어야 합니다" in message and "총무팀" not in message


def test_a_tool_that_deletes_nothing_still_ignores_an_extra_argument() -> None:
    assert call("check_job_posting", text=POSTING) == call(
        "check_job_posting", text=POSTING, language="ko"
    )


@pytest.mark.parametrize(
    "text",
    [
        "https://example.com/jobs/1",
        "  www.example.or.kr/recruit?id=9\n",
        r"C:\공고\2027년 채용 공고.hwp",
        "채용공고.pdf",
        '"/home/hr/posting.docx"',
        "file:///C:/Users/hr/2027 채용, 최종.docx",
    ],
)
@pytest.mark.parametrize("target", SERVERS)
def test_an_address_gives_no_result(target: Any, text: str) -> None:
    assert "주소나 파일 이름 한 줄로 보여" in failure("check_job_posting", target, text=text)


def test_the_browser_uses_the_same_test_for_an_address() -> None:
    script = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    browser = re.search(r"const ADDRESS_ONLY =\s*/\^\(\?:(.*)\)\$/i;", script)
    assert browser is not None
    pattern = browser.group(1).replace("\\/", "/")
    assert pattern == f"{server._ADDRESS_ONLY.pattern}|{server._FILE_ONLY.pattern}"


@pytest.mark.parametrize(
    "text",
    [
        "https://example.com/jobs/1 에서 접수합니다",
        "경력직 채용\nhttps://example.com",
        "제출 서류: 이력서.hwp 파일\n채용공고.pdf",
        "사무원 모집",
        "사무직 채용: 경력 무관, 제출서류: 이력서.pdf",
    ],
)
def test_a_posting_that_holds_an_address_is_checked(text: str) -> None:
    assert "채용공고 점검 결과" in call("check_job_posting", text=text)[0].text


@pytest.mark.parametrize(
    "text",
    [
        "35세 이하 남성만 뽑습니다. 지원서는 첨부한 양식.docx",
        "여성만 지원 가능 이력서.hwp",
        "https://example.com/apply(35세이하여성만)",
    ],
)
@pytest.mark.parametrize("target", SERVERS)
def test_one_line_with_a_finding_is_checked_even_if_it_looks_like_an_address(
    target: Any, text: str
) -> None:
    only = text.strip()
    assert server._ADDRESS_ONLY.fullmatch(only) or server._FILE_ONLY.fullmatch(only)
    content = call("check_job_posting", target, text=text)
    blocks = content[0] if isinstance(content, tuple) else content
    assert "| SEX-001 |" in blocks[0].text


def test_choices_are_listed_with_the_names_the_browser_shows() -> None:
    page = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    for argument, values in (("stage", ReviewStage), ("role", ReviewRole), ("action", ReviewAction)):
        labels = server.CHOICE_LABELS[argument]
        assert tuple(labels) == get_args(values)
        for value, label in labels.items():
            assert re.search(rf'<option value="{value}"[^>]*>{re.escape(label)}</option>', page)
    message = failure(
        "record_review_event",
        packet_id="p",
        posting_fingerprint="a" * 64,
        stage="면접",
        role="hr_owner",
        action="note",
    )
    assert "implementation(운영)" in message and "role" not in message


def test_the_next_question_says_when_saved_answers_were_not_read() -> None:
    first = call("next_review_question", text=POSTING)[1]
    assert "org_id" in first["notice"]
    identity = first["question"]["id"]
    call("save_answer", org_id="team", question_id=identity, answer="직무기술서와 대조함")
    second = call("next_review_question", text=POSTING, org_id="team")[1]
    assert second["question"]["id"] != identity
    assert "notice" not in second


def test_structured_text_is_the_same_json_without_indentation() -> None:
    for target, name in (
        (server.mcp, "check_job_posting_structured"),
        (server.public_mcp, "check_job_posting_structured"),
        (server.mcp, "prepare_hr_review"),
    ):
        (block,), structured = call(name, target, text=POSTING)
        assert json.loads(block.text) == structured
        assert block.text == json.dumps(structured, ensure_ascii=False, separators=(",", ":"))
