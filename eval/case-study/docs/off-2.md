# hangul 2차 개발 설계

| 항목 | 내용 |
|---|---|
| 대상 버전 | 0.2.0(지금 `.claude-plugin/plugin.json`은 0.1.0) |
| 범위 | Codex 훅 지원, `/hangul:review` 명령, 괄호 앞 띄어쓰기 규칙 |
| 기준 코드 | 이 저장소의 `linter/hangul_lint/`, `bin/hangul-hook`, `hooks/hooks.json`, `skills/spec-writing/scripts/check.py` |

## 1. 배경

### 1.1 지금 구조

1차 결과물은 세 부분으로 나뉜다.

| 구성 | 파일 | 하는 일 |
|---|---|---|
| 검사기 | `linter/hangul_lint/` | `lint_text()`가 규칙 R1~R7을 돌려 `Finding` 목록을 만든다. `fix_text()`는 `fixable`인 오류만 고친다 |
| 명령줄 | `cli.py`, `skills/spec-writing/scripts/check.py` | 파일·폴더를 검사한다. `--json`, `--fix`, `--mode full\|light\|auto`, `--rules`를 받는다 |
| 훅 | `hooks/hooks.json`, `bin/hangul-hook`, `hook.py` | Claude Code의 PostToolUse·Stop·SessionStart·SessionEnd에서 돈다 |

훅의 동작에서 2차 설계에 영향을 주는 점은 다음과 같다.

- `post_tool_use()`는 `tool_name`이 `Write`·`Edit`·`MultiEdit`일 때만 돈다(`hook.py`의 `EDIT_TOOLS`). 검사할 파일은 `tool_input.file_path` 하나다.
- 바뀐 줄은 `changed_lines()`가 정한다. `tool_response.structuredPatch`를 먼저 보고, 없으면 `new_string`을 본문에서 찾는다. 이 결과로 기존 위반 때문에 편집이 막히지 않게 한다.
- `.hangul.toml`이 있으면 답이 하나인 오류를 훅이 직접 고치고(`apply_fixes`), 답이 여럿인 오류는 `decision=block`으로 돌려보낸다. 같은 지문이 세 번째면 경고로 낮춘다(`REPEAT_LIMIT`).
- 설정이 없으면 `light` 모드(R1·R2 오류만)로 알리기만 한다.
- Stop은 쌓인 경고를 한 번 보여 주고, 훅을 거치지 않고 바뀐 문서를 mtime으로 찾아 검사한다(`_walk_md`). 이미 보여 준 지문은 `shown`에 남겨 다시 보이지 않는다.
- 훅 입력을 그대로 저장하는 `HANGUL_HOOK_DUMP`가 이미 있다. 외부 도구의 입력 형식을 확인할 때 쓴다.

### 1.2 문제

1. Codex에서는 스킬만 쓸 수 있다(README "Codex" 절). 모델이 검사 스크립트를 스스로 돌리지 않으면 아무 검사도 일어나지 않는다.
2. 훅은 이번 편집으로 바뀐 줄만 본다. 이미 있는 문서 전체를 검토하려면 `check.py`를 직접 돌리고 결과를 읽어 고쳐야 한다. `check.py`는 답이 없는 경고(R3·R4·R7)에 수정안을 내지 않는다.
3. <!-- hangul-disable-next-line -->'초안 (Draft)'처럼 괄호 앞을 띄어 쓰는 습관을 잡는 규칙이 없다. 지금 괄호는 R2(괄호 풀이 뒤 조사)와 엔진의 `_paren_dup`(괄호 풀이 중복 방지)에서만 다룬다.

### 1.3 이 사본에서 확인하지 못한 것

README는 스킬 `spec-writing`에 규칙 문서와 템플릿이 있다고 하고, 평가 도구 `eval/run_eval.py`와 `eval/report.md`를 언급한다. 이 저장소 사본에는 `skills/spec-writing/scripts/check.py`만 있고 `SKILL.md`, 템플릿, `eval/`은 없다. 이 문서에서 그 파일을 고친다고 쓴 곳은 원본 저장소 기준이며, 파일 이름은 README에서 가져온 추정이다.

## 2. 범위

| 넣는 것 | 빼는 것 |
|---|---|
| Codex CLI에서 저장 직후 검사·자동 수정, 턴 끝 경고 | Codex 앱·IDE 확장, Windows 지원(지금 런처는 `sh` 전용이다) |
| Claude Code 명령 `/hangul:review` | 검토 결과를 PR 댓글로 올리는 기능 |
| 규칙 `R1.paren-spacing` | 다른 문장 부호(따옴표, 쌍점, 줄임표)의 띄어쓰기 |
| 위 세 기능의 테스트와 README 갱신 | 기존 규칙 R1~R7의 판정 기준 변경 |

공통 원칙(1차와 같다)

- 훅은 무슨 일이 있어도 종료 코드 0으로 끝내야 한다.
- 자동 수정은 답이 하나이고 엔진이 `fixable`로 판정한 오류에만 해야 한다.
- 검사기는 Python 3.11 이상의 표준 라이브러리만 써야 한다.

### 2.1 가정 표기

외부 도구의 동작 중 이 저장소 코드로 확인할 수 없는 것은 `가정 A-n`으로 적는다. 구현 첫 단계에서 확인하고, 틀리면 해당 절을 고친다.

---

## 3. 기능 1: Codex 훅 지원

### 3.1 목표

Codex CLI가 마크다운 파일을 고친 직후 Claude Code 훅과 같은 검사를 돌린다. 답이 하나인 오류는 훅이 고치고, 답이 여럿인 오류는 모델에게 돌려보내고, 경고는 턴 끝에 한 번 보여 준다. 판정 로직(`post_tool_use`, `stop`)은 두 도구가 같이 쓴다.

### 3.2 가정

| ID | 가정 | 확인 방법 |
|---|---|---|
| A-1 | Codex CLI는 설정 파일에 이벤트별 명령을 적는 훅 기능이 있고, PostToolUse·Stop·SessionStart에 해당하는 이벤트를 준다. 기능 플래그를 켜야 할 수 있다 | Codex 문서, 실제 실행 |
| A-2 | 훅 명령은 표준 입력으로 JSON을 받고, `session_id`·`cwd`·`tool_name`·`tool_input` 같은 필드가 있다 | `HANGUL_HOOK_DUMP`로 받은 입력을 저장해 본다 |
| A-3 | Codex는 파일을 주로 `apply_patch` 도구로 고친다. 패치 본문은 `*** Begin Patch` … `*** End Patch` 형식이고 `*** Add File:`·`*** Update File:`·`*** Delete File:`·`*** Move to:`·`@@` 머리와 `+`·`-`·공백으로 시작하는 줄로 이뤄진다. 패치가 `tool_input`의 어느 필드에 들어오는지는 모른다 | 같음 |
| A-4 | Codex의 도구 응답에는 Claude Code의 `structuredPatch` 같은 줄 단위 결과가 없다 | 같음 |
| A-5 | 훅 출력 JSON에서 Codex가 알아듣는 키는 Claude Code와 일부만 같다. `decision`·`reason`은 통할 가능성이 높고, `additionalContext`·`systemMessage`는 모른다. 모르는 키는 무시한다 | 출력을 바꿔 가며 실행해 본다 |
| A-6 | Codex에는 `CLAUDE_PLUGIN_ROOT`·`CLAUDE_PLUGIN_DATA`에 해당하는 환경 변수가 없다. 훅 명령은 절대 경로로 적는다 | Codex 문서 |
| A-7 | 셸 명령(`sed -i`, `cat >`)으로 고친 파일은 PostToolUse 입력만으로는 어느 파일인지 알 수 없다 | 같음 |

### 3.3 동작 방식

```
Codex ──(훅 JSON)──▶ bin/hangul-hook --client codex post-tool-use
                        │
                        ▼
              clients.normalize(inp, "codex")  ── apply_patch 본문 해석
                        │  → [Edit(path, changed_lines), ...]
                        ▼
              hook.check_edit()  (지금 post_tool_use의 본체를 파일 단위로 뗀 것)
                        │  → 파일별 결과(고친 것, 막을 것, 쌓을 것)
                        ▼
              clients.render(결과, "codex")  ── Codex가 읽는 JSON으로 바꾼다
```

1. 런처가 `--client codex`를 그대로 넘긴다. `hook.main()`은 첫 인자가 `--client`면 값을 읽고 나머지를 이벤트 이름으로 본다. 인자가 없으면 지금처럼 `claude`로 본다.
2. `clients.normalize()`가 훅 입력을 `Edit` 목록으로 바꾼다.
   - `claude`: 지금 `post_tool_use()` 앞부분과 `changed_lines()`를 그대로 옮긴다.
   - `codex`: `tool_name`이 `apply_patch`(A-3)면 패치 본문을 찾는다. 후보 필드(`input`, `patch`, `command`)를 차례로 보고, 문자열에 `*** Begin Patch`가 든 것을 쓴다. 셸 도구로 `apply_patch`를 부른 경우를 위해 명령 문자열 안의 패치도 찾는다.
3. 패치에서 파일별 바뀐 줄을 구한다.
   - `Add File`: `None`(파일 전체). 지금 `Write`의 `create`와 같다.
   - `Update File`: 덩어리(`@@`)마다 새 쪽 줄(공백 줄과 `+` 줄)을 이어 붙여 저장된 본문에서 찾는다. 찾으면 그 안의 `+` 줄 위치를 바뀐 줄로 삼는다. 못 찾으면 `+` 줄 묶음을 따로 찾는다(지금 `Edit`의 `new_string` 방식).
   - `Move to`가 있으면 새 경로를 검사한다. `Delete File`은 건너뛴다.
4. `check_edit()`은 파일마다 지금 `post_tool_use()`와 같은 판정을 한다. 패치 하나가 여러 파일을 고칠 수 있으므로, 결과를 모아 한 번에 출력한다.
5. `clients.render()`가 결과를 출력 JSON으로 바꾼다. `claude`는 지금 출력과 글자까지 같아야 한다. `codex`는 A-5 확인 결과에 따라 키를 고른다. 확인 전 기본값은 다음과 같다.
   - 고친 내용 알림과 막을 오류를 하나의 `reason`으로 합친다.
   - 막을 오류가 있으면 `decision=block`, 없으면 고친 내용만 `additionalContext`와 `systemMessage`에 함께 넣는다.
6. Stop은 지금 `stop()`을 그대로 쓰고 `render()`만 거친다. A-7처럼 셸로 고친 파일은 Stop의 mtime 검사(`_walk_md`)가 잡는다. PostToolUse를 받지 못하는 환경에서도 Stop만으로 최소한의 검사가 된다.
7. 세션 상태는 `CLAUDE_PLUGIN_DATA`가 없으면 `~/.cache/hangul-lint`에 둔다(지금 `data_dir()` 동작). 두 도구의 `session_id`가 겹치지 않게 상태 폴더 이름 앞에 클라이언트 이름을 붙인다(`sessions/codex-<id>`).

설치는 Codex 훅 설정 견본 파일을 두고 README에 절차를 적는다. 견본의 형식은 A-1 확인 뒤 정한다. 견본에는 `/path/to/Hangul/bin/hangul-hook --client codex <이벤트>` 형태의 명령만 들어간다.

### 3.4 구조

| 구분 | 파일 | 내용 |
|---|---|---|
| 새 파일 | `linter/hangul_lint/clients.py` | `Edit` 자료형, `normalize()`, `render()`, 패치 해석기 `parse_codex_patch()` |
| 새 파일 | `codex/hooks.example.json`(형식은 A-1에 따름) | Codex 훅 설정 견본 |
| 새 파일 | `linter/tests/test_codex_hook.py`, `linter/tests/fixtures/codex/*.json` | 덤프로 받은 실제 입력을 고정한 테스트 |
| 고침 | `linter/hangul_lint/hook.py` | `post_tool_use()`를 입력 해석과 `check_edit(path, changed, ...)`로 나눈다. `main()`이 `--client`를 받는다. `session_dir()`에 클라이언트 이름을 넣는다 |
| 고침 | `bin/hangul-hook` | 인자를 그대로 넘기므로 코드는 그대로 둔다. 머리 주석과 Python 없음 알림 문구만 클라이언트에 맞게 고친다 |
| 고침 | `README.md` | "Codex" 절에 훅 설치 절차와 가정 확인 결과를 적는다 |

### 3.5 요구사항

| ID | 요구사항 |
|---|---|
| CX-1 | 훅은 `--client codex`를 받으면 Codex 입력 형식으로 해석해야 한다. 인자가 없으면 지금과 똑같이 동작해야 한다 |
| CX-2 | 훅은 `apply_patch` 패치 하나에 든 마크다운 파일을 모두 검사해야 한다 |
| CX-3 | 훅은 패치로 생기거나 바뀐 줄의 결과만 다뤄야 한다. 새로 만든 파일은 전체를 다뤄야 한다 |
| CX-4 | 바뀐 줄을 정하지 못하면 그 파일은 고치지도 막지도 말고 경고로만 쌓아야 한다 |
| CX-5 | 자동 수정, 막기, 경고 쌓기의 기준은 Claude Code 훅과 같아야 한다(`.hangul.toml` 유무, `REPEAT_LIMIT`, 기존 문체 기준) |
| CX-6 | Claude Code용 출력은 2차 변경 전과 같아야 한다. 기존 `test_hook.py`는 고치지 않고 통과해야 한다 |
| CX-7 | 훅이 파일을 고쳤으면 모델에게 그 파일을 다시 읽은 뒤 편집하라고 알려야 한다 |
| CX-8 | 두 도구의 세션 상태는 서로 섞여서는 안 된다 |
| CX-9 | 셸 명령으로 바뀐 문서는 Stop에서 검사해야 한다(지금 동작 유지) |

### 3.6 예외 처리

| 상황 | 처리 |
|---|---|
| 패치 본문을 찾지 못함, 형식이 다름 | 아무것도 출력하지 않는다. `log_event`에 `{"event": "post", "skip": "patch-parse"}`를 남긴다. Stop의 mtime 검사가 뒤에서 잡는다 |
| 패치에 마크다운이 아닌 파일만 있음 | 출력 없이 끝낸다 |
| 상대 경로 | 지금처럼 `cwd` 기준으로 푼다. `cwd`가 없으면 프로세스의 현재 폴더를 쓴다 |
| 훅이 파일을 쓰지 못함(샌드박스, 권한) | 지금은 `write_doc()`의 예외가 `main()`까지 올라가 알림이 사라진다. `check_edit()`에서 `OSError`를 잡아 그 파일을 알림 전용으로 낮춘다(Claude Code에도 같이 적용) |
| 검사 중 파일이 바뀜 | 지금처럼 쓰기 직전에 다시 읽어 내용이 같을 때만 쓴다 |
| 모델의 다음 패치 맥락이 훅이 고친 내용과 어긋남 | 모델이 패치 실패를 보고 파일을 다시 읽는다. CX-7 알림으로 미리 줄인다 |
| Stop 입력에 `stop_hook_active`가 없음 | 이미 보여 준 지문은 `shown`에 남으므로 같은 경고로 다시 막지 않는다. 막기가 끝없이 되풀이되지 않는다 |
| Codex가 `decision=block`을 모름(A-5가 틀림) | `render()`에서 막기 대신 알림 키로 바꾼다. 이때 REPEAT_LIMIT 판정은 그대로 둔다 |

### 3.7 테스트

단위 테스트(`test_codex_hook.py`)

| 대상 | 확인할 것 |
|---|---|
| `parse_codex_patch()` | 추가·수정·삭제·이동, 한 패치에 파일 여럿, `@@` 머리 여럿, CRLF 문서, 끝 줄바꿈 없음 표시(`\`) |
| 바뀐 줄 계산 | 같은 줄이 문서에 두 번 나올 때 덩어리 맥락으로 위치를 고르는지 |
| `normalize()` | 덤프에서 가져온 실제 입력 고정 파일로 파일 목록과 바뀐 줄이 맞는지 |
| `check_edit()` | `test_hook.py`의 세 시나리오(새 문서 자동 수정, 바뀐 줄만 검사, 설정 없음 알림)를 Codex 입력으로 다시 돌린 결과 |
| `main(["--client", "codex", "post-tool-use"])` | 깨진 JSON, 알 수 없는 도구에도 종료 코드 0, 출력 없음 |

회귀 테스트로 기존 `linter/tests/` 전체를 고치지 않고 돌린다.

수동 확인은 두 단계로 한다.

1. `HANGUL_HOOK_DUMP=/tmp/hangul-dump`로 Codex를 실행해 A-1~A-5를 확인하고, 덤프를 테스트 고정 파일로 옮긴다.
2. 일부러 틀린 문서(`tests/fixtures/bad_spec.md`)를 Codex에게 새로 쓰게 하고, 파일이 고쳐졌는지와 턴 끝 경고가 한 번만 나오는지 본다.

평가는 원본 저장소의 `eval/run_eval.py`에 `codex-hook` 조건을 더해 `codex-skill`과 비교한다(이 사본에는 `eval/`이 없다).

---

## 4. 기능 2: 기존 문서 검토 명령 `/hangul:review`

### 4.1 목표

사용자가 고른 기존 문서를 모든 규칙으로 검사하고, 고칠 곳마다 원문과 수정안을 한 표로 보여 준다. 사용자가 고르기 전에는 파일을 바꾸지 않는다. 훅이 다루지 않는 기존 위반과, 검사기가 답을 내지 못하는 경고(R3·R4·R7)까지 수정안을 낸다.

### 4.2 가정

| ID | 가정 |
|---|---|
| A-8 | 플러그인 루트의 `commands/review.md`는 `/hangul:review`로 불린다(플러그인 이름 `hangul`이 앞에 붙는다). 앞머리에 `description`·`argument-hint`·`allowed-tools`를 적을 수 있고, 본문의 `$ARGUMENTS`가 사용자 인자로 바뀐다 |
| A-9 | 명령 본문에서 `${CLAUDE_PLUGIN_ROOT}`를 플러그인 폴더 경로로 쓸 수 있다. 안 되면 본문이 모델에게 스킬 폴더의 `scripts/check.py`를 찾아 돌리게 한다 |

이 저장소에는 아직 `commands/` 폴더가 없어 위 형식을 코드로 확인할 수 없다. 구현 뒤 `claude plugin validate .`로 확인한다.

### 4.3 동작 방식

```
/hangul:review docs/api.md docs/design/
   │
   ▼
commands/review.md(모델에게 주는 절차)
   1. check.py --review --json <경로>를 돌린다
   2. 결과를 읽고 "판단 필요" 항목의 수정안을 직접 쓴다
   3. 표로 보여 주고 무엇을 고칠지 묻는다
   4. 고른 항목만 고친다
```

1. 인자로 파일이나 폴더를 받는다. 인자가 없으면 현재 폴더 아래 마크다운을 검사하되, 파일이 20개를 넘으면 목록만 보여 주고 범위를 좁혀 달라고 묻는다.
2. 검사기에 `--review` 옵션을 더한다. `--review`는 파일을 쓰지 않고, 결과마다 아래 정보를 붙인다.

   | 필드 | 내용 | 출처 |
   |---|---|---|
   | `id` | 실행 안에서 고유한 번호(`F1`, `F2` …) | 새로 붙임 |
   | `sentence` | 결과가 든 문장 원문(문장 밖이면 줄 원문) | `doc.sentence_text(…, masked=False)`, `doc.line_text()` |
   | `kind` | `확정`(`fixable` 오류), `제안`(답은 하나지만 자동 수정 대상이 아님: 경고, 따옴표 안, 예시 조각), `판단 필요`(`new`가 없음) | `Finding.fixable`, `Finding.new` |
   | 기존 필드 | `rule`, `level`, `line`, `col`, `context`, `context_new`, `message` | `Finding.to_dict()` |

   문서 단위 요약(`res.notes`, 예: R3 요구 표현 분포)은 파일별 `notes`로 그대로 둔다.
3. 모드는 기본 `full`이다. 사용자가 명시해서 부른 검토이므로 `.hangul.toml`이 없어도 모든 규칙을 돌린다. 설정이 없으면 결과 머리에 "설정 파일 없음: 기본값으로 검사"를 적는다.
4. 모델은 `판단 필요` 항목마다 `message`와 `sentence`를 보고 수정안 문장을 쓴다. 예를 들어 R4.style이면 기준 문체로 바꾼 문장, R7.vague면 수치나 조건을 넣을 자리를 표시한 문장이다. 근거가 없는 수치를 지어내지 않고 `<응답 시간 상한>`처럼 자리 표시로 남긴다.
5. 결과는 파일별 표 하나로 보여 준다.

   | ID | 줄 | 규칙 | 원문 | 수정안 | 종류 |
   |---|---|---|---|---|---|
   | F1 | 12 | R1.loanword | `메세지를` | 메시지를 | 확정 |
   | F2 | 18 | R4.style | 로그를 남깁니다 | 로그를 남긴다 | 판단 필요 |

   파일 하나에 30건을 넘으면 30건만 표로 보이고 나머지는 규칙별 건수로 줄인다.
6. 표 아래에서 "모두 고침 / 확정만 고침 / 번호로 고름 / 고치지 않음" 중 하나를 묻는다. 확정만 고치면 `check.py --fix`를 쓰고, 그 밖에는 모델이 편집 도구로 고른 항목만 고친다. 편집하면 PostToolUse 훅이 바뀐 줄을 다시 검사하므로 결과가 한 번 더 확인된다.

### 4.4 구조

| 구분 | 파일 | 내용 |
|---|---|---|
| 새 파일 | `commands/review.md` | 명령 정의. 앞머리(설명, 인자 힌트, 허용 도구)와 4.3의 절차 |
| 새 파일 | `linter/hangul_lint/review.py` | `review_items(res) -> list[dict]`. `id`·`sentence`·`kind`를 붙이고 줄 순서로 정렬한다 |
| 새 파일 | `linter/tests/test_review.py` | 아래 4.7의 테스트 |
| 고침 | `linter/hangul_lint/cli.py` | `--review` 옵션. `--fix`와 같이 쓰면 사용법 오류(종료 코드 2). 텍스트 출력은 4.3의 표 모양, `--json`이면 `files[].review`를 더한다 |
| 고침 | `linter/hangul_lint/hook.py` | `fingerprint()`가 쓰는 "결과가 든 문장 찾기"를 `review.py`와 함께 쓰도록 `document.py`의 메서드로 옮긴다(동작은 그대로) |
| 고침 | `README.md`, 스킬 규칙 문서 | 명령 소개, 스킬에서 "기존 문서 검토는 `/hangul:review`"를 안내 |

### 4.5 요구사항

| ID | 요구사항 |
|---|---|
| RV-1 | `/hangul:review`는 인자로 받은 파일과 폴더 아래의 마크다운 문서를 검사해야 한다 |
| RV-2 | 사용자가 고칠 항목을 고르기 전에는 어떤 파일도 바꿔서는 안 된다 |
| RV-3 | 결과마다 위치(파일, 줄), 규칙 ID, 원문, 수정안, 종류(확정·제안·판단 필요)를 보여야 한다 |
| RV-4 | `판단 필요` 항목의 수정안은 원문 문장을 바탕으로 써야 하고, 원문에 없는 수치나 사실을 넣어서는 안 된다 |
| RV-5 | `--review`는 `.hangul.toml`이 없어도 모든 규칙으로 검사해야 한다. `--mode`를 주면 그 값을 따라야 한다 |
| RV-6 | `--review`와 `--fix`를 함께 주면 종료 코드 2로 끝나야 한다 |
| RV-7 | `--review`의 종료 코드는 지금 검사와 같아야 한다(0 오류 없음, 1 오류 남음) |
| RV-8 | 파일 하나의 표는 30건까지 보이고, 나머지는 규칙별 건수로 보여야 한다 |
| RV-9 | `--json` 출력의 기존 필드는 바뀌어서는 안 된다. 새 정보는 새 키로만 더해야 한다 |

### 4.6 예외 처리

| 상황 | 처리 |
|---|---|
| 경로가 없음, 읽지 못함, UTF-8이 아님 | 지금 `cli.py`처럼 표준 오류에 "읽지 못함"을 적고 나머지를 계속 검사한다. 명령은 건너뛴 파일 목록을 표 위에 적는다 |
| 마크다운이 아닌 파일 | 폴더 안에서는 건너뛴다(지금 `iter_files`). 파일로 직접 주면 검사하되 결과에 "마크다운이 아님"을 적는다 |
| 한글이 없는 문서 | "검사할 한국어 문장 없음" 한 줄만 보인다 |
| `[paths] exclude`에 걸린 문서 | 건너뛰고 건너뛴 까닭을 적는다 |
| 예외 주석(`hangul-disable`) 구간 | 지금처럼 결과에서 뺀다 |
| 결과 없음 | "고칠 곳 없음"과 검사한 파일 수만 보인다 |
| 고르는 사이에 파일이 바뀜 | 고치기 직전에 `check.py --review --json`을 다시 돌려 같은 `context`가 같은 줄에 있는 항목만 고친다. 없어진 항목은 건너뛰었다고 알린다 |
| NFC가 아닌 문서 | 엔진이 `fixable`을 끄므로 모두 `제안`이 된다. 표 위에 "NFC가 아니어서 자동 수정 불가"를 적는다 |

### 4.7 테스트

| 테스트 | 확인할 것 |
|---|---|
| `test_review.py` | `tests/fixtures/bad_spec.md`의 종류별 건수. 따옴표 안 `메세지`는 `제안`, R4.style과 R7.vague는 `판단 필요`, `JSON를`은 `확정` |
| `test_review.py` | `sentence`가 원문(마스킹 전) 문장인지, 표 안 결과처럼 문장 밖이면 줄 원문인지 |
| `test_review.py` | 30건 초과 문서에서 표가 30건으로 잘리고 규칙별 건수가 맞는지 |
| `test_review.py` | `--review --fix`의 종료 코드 2, `--review` 실행 뒤 파일 내용과 mtime 유지 |
| `test_review.py` | 설정 파일이 없을 때 `full` 모드, `--mode light`일 때 R1·R2만 나오는지 |
| `test_cli.py` | `--json` 출력의 기존 키 집합 유지(RV-9) |

수동 확인은 `claude --plugin-dir .`로 실행해 `/hangul:review linter/tests/fixtures/bad_spec.md`를 부르고, 표, 질문, 고른 항목만 고치는 흐름을 본다. `claude plugin validate .`로 A-8을 확인한다.

---

## 5. 기능 3: 괄호 앞 띄어쓰기 규칙

### 5.1 목표

<!-- hangul-disable -->
앞말을 풀이하거나 원어를 덧붙이는 괄호는 앞말에 붙여 쓴다. '초안 (Draft)', '응답 시간 (latency)'처럼 괄호 앞에 띄운 곳을 찾아 '초안(Draft)'으로 고친다.
<!-- hangul-enable -->

### 5.2 규칙 정의

- 규칙 ID: `R1.paren-spacing`(R1의 띄어쓰기 범주). 설정 `[rules] disable = ["R1.paren-spacing"]`로 끈다. 지금 `Config.rule_enabled()`가 세부 규칙 ID를 처리하므로 설정 코드는 고치지 않는다.
- 근거: 한글 맞춤법 부록 문장 부호의 소괄호 용례는 앞말에 붙여 쓴다. 정확한 조항 문구는 열린 질문 Q5에서 확인한다.
- 잡는 모양: 마스킹한 글 `doc.text`에서 한 줄 안의 아래 모양을 찾는다.

  ```
  (한글 음절)( 하나 이상)\(([^()\n]{1,40})\)
  ```

  공백 구간이 결과 구간이다. `old`는 공백, `new`는 빈 문자열이다. 엔진의 `_finalize()`가 앞뒤 어절까지 넓혀 `context`를 '초안 (Draft)', `context_new`를 '초안(Draft)'으로 만든다.

- 수준과 자동 수정

  | 괄호 안 | 예 | 수준 | 자동 수정 |
  |---|---|---|---|
  | 한글이 없음(영문, 한자, 숫자와 단위, 약어) | <!-- hangul-disable-line -->초안 (Draft), 지연 (ms) | 오류 | 함 |
  | 한글이 있음 | <!-- hangul-disable-line -->재시도 (최대 3회) | 경고 | `--fix-warnings`에서만 |

  한글이 든 괄호는 앞말 풀이가 아니라 문장 전체에 대한 덧붙임일 수 있어 경고로 둔다. 훅은 오류만 자동으로 고치므로(`hook.py`의 `to_fix`) 경고는 턴 끝 알림으로만 나간다.

### 5.3 잡지 않는 경우

| 경우 | 예 | 까닭 |
|---|---|---|
| 앞말이 한글이 아님 | <!-- hangul-disable-line -->`API (v2)`, `저장한다. (선택)` | 영문 문장 관례와 겹친다. 문장 뒤 덧붙임은 앞이 문장 부호다 |
| 괄호가 줄 첫머리, 목록 표지 바로 뒤 | `(1) 요청을 받는다` | 앞말이 없다 |
| 괄호 안이 번호·기호뿐 | <!-- hangul-disable-line -->`단계 (1)`, `방법 (a)`, `안 (가)` | 열거 표지로 쓰인다. `^(\d{1,2}|[A-Za-z]|[가-하])$`이면 건너뛴다 |
| 괄호 안이 40자를 넘거나 닫는 괄호가 다른 줄 | | 풀이가 아니라 삽입문일 가능성이 높다 |
| 코드 블록, 인라인 코드, 링크 주소, 주석 | | 마스킹으로 이미 빠진다 |
| 따옴표 안 | | 검사는 하고 엔진의 `in_quote()`로 자동 수정만 끈다 |
| 예외 주석 구간 | | 지금 `disabled_for()` 처리 |
| 공백이 탭이나 줄 바꿈 | | 표 정렬, 줄 바꿈 서식일 수 있다 |

### 5.4 다른 규칙과의 관계

- R2(조사): `particle.py`의 `_token_before()`는 괄호 앞 공백 하나를 이미 건너뛴다. 공백을 없앤 뒤에도 같은 앞말로 판정하므로 R2 결과는 그대로다. `fix_text()`는 세 번까지 다시 검사하므로 두 수정이 함께 일어나도 결과가 하나로 모인다.
- 엔진 `_paren_dup()`: 정규식이 괄호 앞 공백을 `\s*`로 허용하므로 영향이 없다.
- R1의 다른 수정과 겹침: `apply_fixes()`는 겹치는 구간 중 앞의 것만 고친다. 공백 한 칸은 낱말 수정 구간과 겹치지 않는다.
- 간이 검사: R1 오류이므로 `.hangul.toml`이 없는 곳에서도 알림이 나간다(`LIGHT_RULES`). 알림이 늘어나는 것이 괜찮은지는 Q6에서 정한다.

### 5.5 구조

| 구분 | 파일 | 내용 |
|---|---|---|
| 고침 | `linter/hangul_lint/rules/orthography.py` | `_paren_spacing(doc, claimed)`을 `_su_itda()` 옆에 더하고 `check()`에서 부른다. 모듈 설명에 규칙을 적는다 |
| 고침 | `linter/tests/test_orthography.py` | 5.7의 사례 |
| 새 파일 | `linter/tests/fixtures/paren_spacing.md`, `paren_spacing.fixed.md` | 잡는 경우와 잡지 않는 경우를 모은 문서와 고친 결과 |
| 고침 | `README.md` 규칙 표, 스킬 규칙 문서 | R1 예에 괄호 앞 띄어쓰기를 더한다 |

새 규칙 파일을 따로 두지 않는 까닭: R1의 규칙형 검사(`_rate`, `_su_itda`, `_dependent_noun`)가 모두 `orthography.py`에 있고, `claimed` 목록으로 겹침을 같이 관리한다.

### 5.6 요구사항

| ID | 요구사항 |
|---|---|
| PS-1 | 검사기는 한글 음절과 짧은 괄호 사이의 공백을 `R1.paren-spacing`으로 보고해야 한다 |
| PS-2 | 괄호 안에 한글이 없으면 오류로, 있으면 경고로 보고해야 한다 |
| PS-3 | 자동 수정은 공백만 지워야 하고 괄호와 괄호 안 글자는 그대로 두어야 한다 |
| PS-4 | 5.3의 경우는 보고해서는 안 된다 |
| PS-5 | `[rules] disable`에 `R1.paren-spacing`이나 `R1`을 넣으면 보고해서는 안 된다 |
| PS-6 | 기존 테스트 고정 파일(`bad_spec.md`)의 결과 건수와 수정 결과는 바뀌어서는 안 된다 |
| PS-7 | 수정은 멱등이어야 한다. 고친 결과를 다시 고쳐도 같아야 한다 |

### 5.7 예외 처리

| 상황 | 처리 |
|---|---|
| 공백이 여러 칸 | 모두 지운다(한 결과) |
| 전각 공백, 줄 바꿈 없는 공백(U+00A0) | 1차에서는 잡지 않는다. Q7에서 정한다 |
| 괄호가 겹침 `초안 (Draft (v1))` | 안쪽 괄호가 있으면 정규식이 맞지 않아 건너뛴다 |
| 짝이 안 맞는 괄호 `:(` | 닫는 괄호가 없으면 맞지 않는다 |
| NFC가 아닌 문서 | 엔진이 자동 수정을 끈다(지금 동작) |
| 표의 칸 | 검사한다. 칸 안에서도 붙여 쓰는 것이 같은 규칙이다 |

### 5.8 테스트

<!-- hangul-disable -->
- 잡는 경우: `초안 (Draft)` → `초안(Draft)`, `응답 시간  (latency)`(공백 두 칸), `토큰 (token)를` → `토큰(token)을`(R2와 함께), 제목 `## 배포 (Deploy)`, 표 칸.
- 수준: `재시도 (최대 3회)`는 경고이고 `fixed()`에서 바뀌지 않으며 `fixed(..., include_warnings=True)`에서 고쳐진다.
- 잡지 않는 경우: `API (v2)`, `저장한다. (선택)`, `(1) 요청`, `단계 (1)`, 인라인 코드 뒤, 따옴표 안(보고하되 고치지 않음), 41자 괄호, 줄을 넘는 괄호, `hangul-disable-line`.
<!-- hangul-enable -->
- 회귀: `test_fixture_spec.py`가 고치지 않고 통과해야 한다(PS-6). 수정 결과에 `fixed(once) == once`를 확인한다(PS-7).
- 오탐 측정: 원본 저장소의 평가 결과 문서와 이 저장소의 마크다운 전체에 돌려 오류 건을 손으로 확인한다. 오탐이 5%를 넘으면 오류 조건을 좁힌다.

---

## 6. 구현 순서

| 단계 | 할 일 | 까닭 |
|---|---|---|
| 0 | Codex 가정 확인: `HANGUL_HOOK_DUMP`를 켜고 Codex를 돌려 A-1~A-7을 확인한다. 결과를 이 문서 3.2에 적는다 | 기능 1의 설계가 가정에 달려 있다. 코드를 고치지 않고 할 수 있다 |
| 1 | 기능 3 괄호 앞 띄어쓰기 | 가장 작고 외부 의존이 없다. 기능 2의 검토 결과에도 바로 나온다 |
| 2 | 공통 정리: `hook.py`에서 `check_edit()` 분리, 문장 찾기를 `document.py`로 이동, `write_doc()` 실패를 알림으로 낮춤 | 기능 1·2가 함께 쓴다. 동작을 바꾸지 않는 정리라 기존 테스트로 확인된다 |
| 3 | 기능 2 `--review`와 `/hangul:review` | 검사기 쪽(`review.py`, `cli.py`)을 먼저 하고 명령 파일은 마지막에 쓴다 |
| 4 | 기능 1 Codex 훅(`clients.py`, 견본 설정, README) | 단계 0의 결과로 고정 파일을 만들고 시작한다 |
| 5 | 버전 0.2.0, README 정리, 평가 실행 | |

단계 1과 단계 0은 서로 기다리지 않으므로 함께 진행해도 된다.

## 7. 열린 질문

| ID | 질문 | 정할 때 |
|---|---|---|
| Q1 | Codex 훅 설정 형식, 패치 필드 이름, 출력 키(A-1~A-5)는 실제로 어떤가. A-5가 틀려 Codex가 `decision=block`을 모르면, 답이 여럿인 오류를 Stop으로 모두 미룰 것인가 | 단계 0 |
| Q2 | Codex 설치를 견본 파일과 README 절차로 끝낼 것인가, 경로를 채워 설정에 넣어 주는 설치 스크립트까지 둘 것인가 | 단계 4 |
| Q3 | `/hangul:review`를 명령(`commands/`)이 아니라 스킬로 만들면 Codex에서도 같은 검토를 쓸 수 있다. 명령 이름 `/hangul:review`를 지키면서 두 도구를 함께 지원하는 방법이 있는가 | 단계 3 전 |
| Q4 | 인자 없는 `/hangul:review`의 기본 범위를 현재 폴더 전체로 둘 것인가, git이 바뀌었다고 보는 문서로 둘 것인가 | 단계 3 |
| Q5 | 괄호 앞 붙여 쓰기의 근거 조항 문구를 국립국어원 자료에서 확인해 `message`에 넣는다 | 단계 1 |
| Q6 | 설정이 없는 개인 노트에서도 `R1.paren-spacing` 알림을 낼 것인가. 내지 않으려면 `LIGHT_RULES`를 세부 규칙 단위로 바꿔야 한다 | 단계 1 |
| Q7 | 앞말이 영문인 경우(`API (v2)`), 전각 공백·줄 바꿈 없는 공백을 다음 차수에 넣을 것인가 | 단계 1 오탐 측정 뒤 |
| Q8 | 이 사본에 없는 `SKILL.md`·템플릿·`eval/`의 실제 파일 이름과 위치는 무엇인가 | 단계 1 전 |
