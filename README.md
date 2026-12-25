# FairPost 채용공고 검토 프로그램

**채용공고문에서 다시 살펴볼 표현, 빠진 안내, 담당자가 확인할 질문을 관련 법령과 함께 찾아 주는 프로그램입니다.**

[공개 웹 앱에서 바로 써 보기](https://fairmcp.vercel.app/web/) · [책 독자 바로 시작](https://fairmcp.vercel.app/book) · [24초 영상](docs/assets/fairpost-promo.mp4) · [사용 안내](docs/guide.md) · [업데이트 내역](docs/CHANGELOG.md)

![지어낸 공고문을 붙여 넣고 검토한 화면. 왼쪽 공고문에 표현 3곳이 노란색으로 표시되고, 오른쪽에 이유와 바꿔 쓸 방향이 나온다](docs/images/review.png)

그림의 공고문은 지어낸 것입니다.

## 누가 언제 쓰나요

채용공고를 올리기 전에 한 번 더 읽어 보려는 인사 담당자를 위해 만들었습니다. 공고문을 붙여 넣으면 다음 세 가지를 정리합니다.

- **다시 살펴볼 표현**: 연령, 성별, 용모, 사진처럼 법 조항과 함께 다시 볼 표현과 바꿔 쓸 방향
- **찾지 못한 안내**: 전형 일정, 평가 기준, 결과 통보, 이의제기처럼 공고문에서 확인되지 않은 항목
- **확인할 질문**: 담당자가 실제 운영을 떠올리며 답해 볼 질문

기본 점검은 같은 글과 같은 규칙 버전이면 항상 같은 결과를 냅니다. LLM이나 외부 API를 쓰지 않고, 점수나 등급, 합격 판정을 만들지 않습니다.

> FairPost의 결과는 사람의 검토를 돕는 참고자료이며 공정성 판정이나 법률 자문이
> 아닙니다. “확인되지 않음”은 해당 절차가 없다는 뜻이 아니라 공고문에서 찾지
> 못했다는 뜻입니다.

**책에서 QR로 오셨다면:** 설치 없이 <https://fairmcp.vercel.app/book> 에서 바로
시작합니다. 기본 검사는 브라우저 안에서만 실행되고 공고문을 서버로 보내지
않습니다. 선택형 AI·현행 법령 보강은 직접 켜고 **보강 실행**을 눌렀을 때만 해당
요청이 서버로 전송됩니다.

## 빠른 시작

설치하지 않고 써 보려면 [공개 웹 앱](https://fairmcp.vercel.app/web/)을 여세요. 내 PC에서 쓰려면 Python 3.11 이상이 필요합니다.

macOS, Linux:

```bash
git clone https://github.com/koul777/fairpost-mcp.git
cd fairpost-mcp
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
fairpost web --open-browser
```

Windows PowerShell:

```powershell
git clone https://github.com/koul777/fairpost-mcp.git
cd fairpost-mcp
python -m pip install -e .
fairpost web --open-browser
```

브라우저에 `http://127.0.0.1:8000/web/`이 열리면 **예시 입력**을 누르거나 공고문을 붙여 넣고 **검토 메모 만들기**를 누릅니다.
화면이 저절로 열리지 않으면 이 주소를 직접 여세요. 포트가 이미 쓰이고 있으면 `fairpost web --port 8001 --open-browser`로 실행하고,
끝낼 때는 실행한 창에서 `Ctrl+C`를 누릅니다. Windows에서는 저장소 폴더의 `run_fairpost_web.bat`을 실행해도 됩니다.

### 어떤 방법으로 시작할까요?

| 방법 | 이런 분께 | 필요한 것 | 공고문이 처리되는 곳 |
|---|---|---|---|
| **공개 웹 앱** ([배포 앱](https://fairmcp.vercel.app/web/), 책 독자 주소 [`/book`](https://fairmcp.vercel.app/book)) | 설치 없이 바로 써 보려는 분 | 웹 브라우저 | 기본 모드에서는 공고문이 기기 밖으로 나가지 않습니다. **보강 실행**을 누른 요청만 서버로 전송됩니다. |
| **로컬 화면** (`fairpost web`) | 내부 공고를 내 PC에서만 검토하려는 분 | Python 3.11 이상 | 화면은 `127.0.0.1`에서만 열리고 기본 검사는 브라우저 안에서 실행됩니다. |
| **명령줄** (`fairpost check`) | 파일 여러 개를 점검하거나 JSON 결과가 필요한 분 | Python 3.11 이상 | 내 PC 안에서만 실행됩니다. `--review-packet`은 Korean Law MCP를 설정했을 때만 법령명과 조문번호를 외부에 조회합니다. |
| **로컬 MCP** (`fairpost-mcp`) | Claude Code, Codex 같은 AI 도구에서 부르려는 분 | Python 3.11 이상, MCP 클라이언트 | 서버는 내 PC에서 실행됩니다. 연결한 클라우드 AI 도구는 입력을 처리할 수 있습니다. |

## 할 수 있는 일

### 표현을 고치고 다시 검토하기

위 화면의 공고문에는 "만 35세 이하", "용모 단정한 분", "이력서(사진 부착)"가 들어 있습니다. 표현마다 카드가 하나씩 나오고,
카드의 **이 줄 고쳐 쓰기**에서 고친 줄을 공고문에 바로 반영합니다. 카드 여러 개를 이어서 고친 뒤 한 번만 다시 검토하면 됩니다.

<img src="docs/images/rewrite-line.png" width="560" alt="35세 이하 표현의 카드에서 그 줄을 연령 제한 없음으로 고쳐 쓴 화면">

다시 검토하면 **수정 전후 비교**에서 사라진 항목, 남은 항목, 새로 나온 항목을 봅니다. 표시가 사라져도 검토가 끝났다는 뜻은 아닙니다.
빠진 안내는 예시 문장을 골라 넣을 수 있고, 질문의 답과 검토 근거는 메모로 복사하거나 파일로 저장합니다.

### 명령줄에서 파일 점검하기

```bash
fairpost check examples/posting.txt --pretty
```

위 화면에 넣은 공고문입니다. `findings`(표현) 3개, `slots`(안내 항목) 11개, `questions`(질문) 20개가 든 JSON이 나옵니다. 표현 하나는 다음과 같습니다(일부).

```json
{
  "id": "LOOK-001",
  "matched_text": "용모 단정",
  "message": "용모를 조건으로 읽을 수 있는 표현이 확인되었습니다.",
  "alternatives": ["업무상 필요한 복장ㆍ위생ㆍ안전 기준을 구체적으로 명시"],
  "basis": {"law": "남녀고용평등과 일ㆍ가정 양립 지원에 관한 법률", "article": "제7조"},
  "severity": "medium"
}
```

DOCX, HWPX, 글자층이 있는 PDF는 [kordoc](https://github.com/chrisryugj/kordoc)을 설치하면 파일을 그대로 넘겨 점검합니다.
HWP(`.hwp`), DOC, 그림, 스캔본 PDF는 읽지 못합니다. 설치와 주의할 점은 [문서 파일 점검](docs/guide.md#문서-파일-점검선택)에 있습니다.

### AI 도구에서 부르기(MCP)

```bash
fairpost-mcp
claude mcp add --transport http --scope project fairpost http://127.0.0.1:8000/mcp
```

첫 명령은 서버를 켜 둔 채로 두고, 둘째 명령은 다른 창에서 한 번만 실행합니다. 도구는 열 개이고, 점검 결과에는 표현마다 고칠 줄 번호가 나옵니다.

```text
| AGE-002 | 분배 | "35세 이하" | 8번째 줄 | 고용상 연령차별금지 및 고령자고용촉진에 관한 법률ㆍ제4조의4 | 우선 검토 | 연령 대신 직무 수행에 필요한 자격과 경험을 명시 |
```

MCP와 웹 화면은 주소나 파일을 열지 않습니다. 공고 본문을 붙여 넣으세요. 도구 목록, 원격 MCP, 현행 법령 조회 연결은 [MCP 연결](docs/guide.md#mcp-연결)에 있습니다.

### AI·현행 법령 보강(선택)

서버에 Korean Law MCP와 AI API 키를 설정하고 사용자가 **보강 실행**을 누른 요청에서만 현행 조문을 조회하고 Claude, GPT, Gemini 가운데 하나로
검토용 초안을 만듭니다. 공개 웹 앱은 2026-10-13 확인 때 키가 설정되어 있지 않아 이 기능을 쓸 수 없었습니다. 설정은 [사용 안내](docs/guide.md#ai현행-법령-보강)에 있습니다.

## 속도

2026-12-25에 지어낸 공고문으로 이전 공개판(`6edad91`)과 번갈아 잰 중앙값입니다. Apple M5 Max, Python 3.12.16, Node.js 26.15.1에서 다른 작업이 함께 돌고 있을 때 쟀습니다.

| 점검 | 이전 공개판 | 지금 | 비율 |
|---|---:|---:|---:|
| Python, 새 프로세스의 첫 공고 1,500자 | 50.50ms | 21.37ms | 0.43 |
| Python, 새 공고 1,500자 | 2.95ms | 1.83ms | 0.62 |
| Python, 새 공고 10,000자 | 11.99ms | 5.45ms | 0.45 |
| Python, 새 공고 100,000자 | 111.95ms | 47.61ms | 0.41 |
| 웹 엔진, 화면을 연 뒤 첫 공고 1,500자 | 30.71ms | 18.41ms | 0.61 |
| 웹 엔진, 새 공고 1,500자 | 0.78ms | 0.74ms | 0.94 |
| 웹 엔진, 새 공고 10,000자 | 2.11ms | 1.92ms | 0.92 |

웹 엔진은 브라우저가 아니라 Node.js에서 쟀고, 화면을 그리는 시간은 들어 있지 않습니다. 웹의 두 번째 점검부터는 이전과 차이가 거의 없습니다.
같은 도구로 지어낸 글 3,000편의 결과를 견주면 두 판, 그리고 Python과 웹이 모두 같습니다. 다시 재려면 견줄 판을 따로 꺼내 놓고 실행합니다.

```bash
git worktree add ../fairpost-base 6edad91
python tools/compare_versions.py --against ../fairpost-base
```

## 자료와 개인정보

- 기본 검사는 브라우저나 내 PC 안에서 끝나고 공고문을 서버로 보내지 않습니다.
- 질문의 답과 검토 메모는 지금 연 탭에만 남습니다. **역할별 검토 기록**은 기록 버튼을 눌렀을 때 브라우저 저장소에 남고, 화면에서 지울 수 있습니다.
- 로컬 MCP에서 저장한 답변(`~/.fairpost/answers.json`)과 역할 검토 기록(`~/.fairpost/review_packets.json`)은 암호화하지 않은 글로 저장되고 저절로 지워지지 않습니다. 공용 PC에서는 저장하지 마세요. 답변은 `fairpost purge-answers`로 지웁니다.
- 보강을 실행하면 AI에는 찾은 표현과 관련 조문, 조직 조건만 보내고 공고문 전문은 보내지 않습니다. 메일 주소, 전화번호, 주민등록번호 형식은 보내기 전에 가립니다. 자세한 범위는 [정보 전송 경계](docs/guide.md#정보-전송-경계)에 있습니다.
- 원격 MCP를 쓰면 공고문이 Vercel 서버에서 처리됩니다.

법령 조문은 국가법령정보센터 Open API에서 받아 시행일과 함께 `data/statutes/`에 보관합니다. 질문의 근거는
[NCS 공정채용 누리집](https://www.ncs.go.kr/blind/index.do)의 자료와 가이드입니다. 규칙 개발에 쓴 공고 원문은 저장소에 올리지 않습니다.

## 알려진 한계

- 정해 둔 표현을 찾는 방식이라 말을 조금만 바꿔도 놓칠 수 있습니다. 예를 들어 "이력서(사진 부착)"는 찾지만 "사진을 부착한 이력서"는 찾지 못합니다. 결과가 0건이어도 문제가 없다는 뜻이 아닙니다.
- 문맥에 따라 문제가 없는 표현도 표시할 수 있습니다. 고칠지는 담당자가 정합니다.
- 사람이 정답을 붙인 평가를 아직 마치지 않아 정확도 수치를 내놓지 않습니다. 조건은 [평가 프로토콜](docs/evaluation-protocol.md)에 있습니다.
- 법령은 저장소에 담긴 시점의 조문입니다. 현행 조문은 국가법령정보센터에서 확인하세요.
- 그림이나 첨부 파일에만 있는 내용은 점검하지 않습니다.
- 현재 버전은 `0.3.0` 릴리스 후보입니다. v1.0까지 남은 조건은 [로드맵](docs/roadmap.md)에 있습니다.

## 시험 돌리기

웹 엔진 시험에는 Node.js가 필요합니다. 없으면 그 시험은 건너뜁니다.

```bash
python -m pip install -e ".[dev]"
python -m pytest
python tools/validate_data.py
python tools/export_web_bundle.py --check
```

규칙이나 엔진을 고쳤다면 [릴리스 증거 버전 관리](docs/evidence-versioning.md)의 순서대로 보고서를 다시 만듭니다. 시험을 모두 통과해도 법률 정확도나 현장에서의 쓸모를 증명하지는 않습니다.

## 저장소 구조

```text
core/          결정론적 분석 엔진과 데이터 모델
data/          규칙, 질문, 슬롯, 법령 스냅샷
web/           빌드 없는 정적 웹 앱
cli/           fairpost CLI
mcp_server/    로컬·원격 MCP 서버와 저장소
api/           Vercel 함수 엔트리포인트
tools/         검증, 코퍼스, 평가, 릴리스 도구
tests/         엔진·웹·MCP·보안 회귀 테스트
docs/          설계 결정, 증거와 운영 문서
reports/       버전이 결합된 감사 산출물
```

규칙은 법령 표현 19개, 검토 질문 52개, 안내 항목 11개입니다. 처리 순서와 검증 상태는 [사용 안내](docs/guide.md#동작-구조)에 있습니다.

## 기여와 라이선스

개발 절차는 [CONTRIBUTING.md](CONTRIBUTING.md)를 참고하세요.

- 소스 코드: [MIT](LICENSE)
- 규칙·데이터·문서: [CC BY 4.0](LICENSE-DATA)
