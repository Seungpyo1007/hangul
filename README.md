# hangul

hangul은 Claude Code나 Codex로 한국어 설계 문서를 쓸 때 맞춤법과 문체를 잡아 주는 플러그인입니다.

- 스킬 `spec-writing`: 문서를 쓰기 전에 모델이 문서 종류별 문체, 요구 표현, 표기, 조사, 용어 규칙과 템플릿을 읽게 합니다.
- 검사기 `hangul-lint`: 마크다운 문서를 규칙 7개(R1~R7)로 검사하고, `--fix`를 주면 고칠 수 있는 곳을 바로 고칩니다. Python 3.11 이상의 표준 라이브러리만 씁니다.
- 훅: 모델이 문서를 저장할 때마다 검사기를 돌립니다. Claude Code에서만 쓸 수 있습니다.

## 예시

이런 문서를 검사하면 다음과 같이 나옵니다.

```text
$ cat docs/design.md
# 알림 서비스 설계

## 요구사항

- 서버는 메세지를 최대 30일 동안 보관해야 한다.
- 클라이언트는 받은 JSON를 화면에 표시하여야 한다.
- 전송에 실패하면 적절히 재시도해야 한다.
- 실패 내역은 관리자 화면에 표시함.

$ python3 skills/spec-writing/scripts/check.py docs/design.md
docs/design.md
  L5:7  오류  R1.loanword  '메세지를' → '메시지를'  외래어 표기법 [자동]
  L6:17  오류  R2.particle  'JSON를' → 'JSON을'  앞말 'JSON'[제이슨]에 맞는 조사는 '을' [자동]
  L6:23  경고  R3.mixed  '표시하여야 한다.' → '표시해야 한다.'  필수 표현 혼용: '해야 한다' 형식으로 통일한다 [자동]
  L7:12  경고  R7.vague  '적절히'  검증할 수 없는 표현 '적절히'. 기준(수치·조건)을 밝힌다
  L8:14  경고  R4.list  '화면에 표시함.'  같은 목록의 다른 항목 3개는 문장형이다. 한 가지로 맞춘다
  요약  필수 2형식 혼용: 해야 한다 2 / 하여야 한다 1
파일 1개 · 오류 2건 · 경고 3건 (자동 수정 가능 3건: --fix)
```

## 설치

저장소를 받은 뒤 플러그인으로 등록하면 됩니다.

```sh
git clone https://github.com/Seungpyo1007/hangul.git /path/to/hangul
claude plugin marketplace add /path/to/hangul
claude plugin install hangul@hangul-local
```

설치하지 않고 한 세션에서만 써 보려면 `claude --plugin-dir /path/to/hangul`로 실행하세요.

설치만 해도 모델이 문서를 저장할 때마다 훅이 표기와 조사 오류를 찾아 모델에게 알려 줍니다. 모든 규칙으로 검사하고 바로 고치게 하려면 저장소 루트에 `.hangul.toml`을 두세요.

```sh
cp /path/to/hangul/config/hangul.toml.example .hangul.toml
```

| | 설정 없음 | `.hangul.toml` 있음 |
|---|---|---|
| 검사 규칙 | R1, R2의 오류만 | R1~R7 전부 |
| 오류 | 모델에게 알리기만 함 | 훅이 바로 고침. 고칠 방법이 여럿이면 모델이 고치게 함 |
| 경고 | 없음 | 응답이 끝날 때 한 번에 보여 줌 |

- 이번에 바뀐 줄만 검사하기 때문에 기존 문서에 남아 있던 오류로 작업이 막히지는 않습니다.
- 기존 문서를 고칠 때는 그 문서가 원래 쓰던 문체(한다체, 합니다체, 해요체)를 기준으로 봅니다.
- 훅을 잠깐 끄려면 `HANGUL_LINT=off claude`처럼 환경 변수를 주고 실행하면 됩니다.

### Codex

Codex용 훅은 아직 없어서 스킬만 쓸 수 있습니다. 스킬 폴더를 가리키는 링크를 만들면 됩니다.

```sh
mkdir -p ~/.agents/skills
ln -s /path/to/hangul/skills/spec-writing ~/.agents/skills/spec-writing
```

한 프로젝트에서만 쓰려면 그 저장소의 `.agents/skills/` 아래에 링크를 만드세요. 링크 대신 폴더를 복사하면 검사 스크립트가 검사기를 찾지 못하니 `HANGUL_LINT_ROOT=/path/to/hangul/linter`를 설정해 주세요.

## 문서 종류별 문체

스킬은 문서 종류에 맞춰 문체를 고릅니다. 한국 개발자 사이트의 글 196편을 세어 정한 기준이고, 자세한 내용은 [docs/tone-research.md](docs/tone-research.md)에 있습니다.

| 문서 | 문체 |
|---|---|
| 설계 문서, 명세서, 요구사항 명세, ADR, API·개념 문서 | 한다체 |
| README, 설치·사용 안내, 공지, 블로그 글 | 합니다체 |
| 공공기관 양식, 회의록, 변경 이력 | 개조식 |

기존 문서를 고칠 때는 그 문서의 문체를 따르고, 해요체는 사용자가 정했을 때만 씁니다. 저장소에서 파일마다 문체를 정해 두려면 `.hangul.toml`에 경로별로 적으세요. 정해 둔 파일은 그 문체를 기준으로 검사합니다.

```toml
[style.paths]
"*README.md" = "hapnida"
"docs/forms/*" = "gaejosik"
```

## 검사기만 쓰기

플러그인 없이 검사기만 쓸 수도 있습니다.

```sh
python3 /path/to/hangul/skills/spec-writing/scripts/check.py docs/            # 검사
python3 /path/to/hangul/skills/spec-writing/scripts/check.py --fix docs/a.md  # 자동 수정
python3 /path/to/hangul/skills/spec-writing/scripts/check.py --json docs/     # JSON 출력
python3 /path/to/hangul/skills/spec-writing/scripts/check.py --style hapnida README.md  # 문체를 정해서 검사
```

종료 코드는 오류가 없으면 0, 오류가 있으면 1, 사용법이 틀렸으면 2입니다.

## 규칙

<!-- hangul-disable -->
| ID | 검사 대상 | 예 | 수준 | 자동 수정 |
|---|---|---|---|---|
| R1 | 표기, 사이시옷, 띄어쓰기 | 메세지→메시지, 최대값→최댓값, 할수 있다→할 수 있다 | 오류 | O |
| R2 | 영문과 코드 뒤 조사 | JSON를→JSON을, `config.yaml`으로→로 | 읽는 법을 아는 말은 오류, 모르는 약어는 경고 | 오류만 |
| R3 | 요구 표현 | 해야 한다, 하여야 한다, 할 필요가 있다를 한 문서에 섞어 씀 | 경고 | 같은 수준 안에서 형식 통일만 |
| R4 | 문체 | 한다체 문서 속 합니다체 문장, 서술문 속 '완료.', 개조식 문서 속 '~한다.', 문장형과 개조식이 섞인 목록 | 경고 | 없음 |
| R5 | 용어 혼용 | 사용자/유저, 오류/에러 | 경고(프로젝트 용어집은 오류) | 용어집만 |
| R6 | 번역투 | 되어진다→된다, 하는 것이 가능하다→할 수 있다 | 이중 피동은 오류, 나머지는 경고 | 이중 피동, '~게 되다' 겹침 등 |
| R7 | 애매한 요구어 | 필수나 권장 문장 속 적절히, 빠르게, 필요 시 | 경고(문서당 3건까지) | 없음 |
<!-- hangul-enable -->

표기는 국립국어원 표준국어대사전과 외래어 표기 용례를 따릅니다. 그래서 '컨텍스트'도 '콘텍스트'로 고치라고 나옵니다. 팀에서 정한 표기가 있으면 `.hangul.toml`의 `[orthography] allow`에 넣거나 `contested = "warn"`으로 경고만 내게 하세요. <!-- hangul-disable-line R1 -- 비표준 표기 예시 -->

코드 블록, 인라인 코드, front matter, HTML 주석, 링크 주소는 검사하지 않습니다. 따옴표 안은 검사만 하고 고치지는 않습니다. 해요체 문서의 요구 표현(R3), 번역투(R6), 애매한 요구어(R7)는 아직 검사하지 못합니다.

일부 구간을 검사에서 빼려면 주석을 달면 됩니다.

```md
<!-- hangul-disable R1 -->
… 이 사이는 R1을 검사하지 않습니다 …
<!-- hangul-enable -->

메세지 <!-- hangul-disable-line -->
<!-- hangul-disable-next-line R2 -->
```

### 프로젝트 용어집

`.hangul/glossary.tsv`에 정한 용어와 쓰지 않을 변형을 탭으로 나눠 적어 두면, 문서에 변형이 나올 때 오류로 잡고 정한 용어로 고칩니다.

```
preferred	variants	level	note
테넌트	입주사|고객사	error	계약 단위
할당량	쿼터	error
```

## 평가

같은 과제 8개를 세 가지 조건(플러그인 없음, 스킬만, 스킬과 훅)으로 Claude Code(Opus 5.5)에 맡겼습니다. 결과 문서는 어느 조건에서 나왔는지 숨긴 채 Sonnet에게 비교하게 했습니다.

| | 플러그인 없음 | 스킬 | 스킬+훅 |
|---|---|---|---|
| 검사기 위반(1,000음절당) | 2.51 | 0 | 0 |
| 블라인드 판정(플러그인 없음과 비교) | - | 8승 | 7승 1무 |

위반 0건은 모델이 같은 검사기로 스스로 고친 결과라서 참고로만 봐 주세요. 훅을 더해서 달라진 점은 거의 없었습니다. 무료 계정 Codex(gpt-6-luna)로 과제 3개를 돌렸을 때도 위반은 0건이었고 판정은 2승 1무였습니다. 자세한 내용은 [eval/report.md](eval/report.md)에 있습니다.

문서 종류별 문체 규칙을 넣은 뒤에는 README, 공지, 공공기관 양식 과제로 다시 평가했습니다. 바꾸기 전 스킬은 README를 세 번 모두 한다체로 썼지만 새 스킬은 합니다체로 썼고, 공공기관 양식은 새 스킬만 개조식으로 썼습니다. 말투만 묻는 블라인드 판정에서는 처음에 공지와 해요체 도움말에서 바꾸기 전 스킬이 이겼습니다. 해요체 문서에 '~하세요' 명령형을 줄이고 공지에 높임 표현을 쓰게 지침을 고친 뒤 다시 평가했더니, 바꾸기 전 스킬이 이긴 쌍은 없었습니다(새 스킬 2승 4무).

같은 요청으로 쓴 두 문서를 문장 단위로 나란히 놓고 비교한 사례 연구도 두 편 있습니다.

- [eval/case-study.md](eval/case-study.md): 이 저장소의 다음 버전 설계 문서를 쓰게 했습니다. 플러그인을 끈 쪽도 저장소에 있는 규칙 표를 읽을 수 있어서 판정은 세 번 모두 무승부였습니다.
- [eval/case-study-rfp.md](eval/case-study-rfp.md): 충청남도 제안요청서의 요구사항 양식을 채우게 했습니다. 판정은 네 번 모두 플러그인 쪽이 이겼지만, 원문이 개조식으로 쓴 문장까지 한다체로 바꿔 놓았습니다. 그래서 지금은 공공기관 양식을 개조식으로 쓰게 바꿨습니다.

### 다시 돌리기

```sh
python3 eval/run_eval.py canary --arms claude-base,claude-skill,claude-hook  # 격리 확인
python3 eval/run_eval.py run --arms claude-base,claude-skill --runs 1        # 빠른 모드
python3 eval/run_eval.py report eval/runs/<실행 ID>
```

Codex는 로그인 정보가 파일로 남도록 로그인해 두어야 합니다. 무료 계정은 사용 한도가 작으니 과제를 몇 개만 골라 돌리세요.

```sh
codex login -c cli_auth_credentials_store=file
python3 eval/run_eval.py run --arms codex-base,codex-skill --tasks api-design,edit-hapnida,glossary --label codex
```

## 개발

```sh
git config core.hooksPath .githooks                         # 커밋 전 검사 훅 켜기(처음 한 번)
cd linter && uv run --with pytest python -m pytest tests     # 테스트
PYTHONPATH=linter python3 -m hangul_lint <경로>             # 검사기 직접 실행
claude plugin validate .                                     # 매니페스트 검사
```

커밋 규칙은 [CONTRIBUTING.md](CONTRIBUTING.md)를 참고하세요. 잘못 잡는 표기나 버그를 발견하면 이슈로 알려 주세요.

## 라이선스

MIT 라이선스입니다. 가져온 코드와 참고 자료의 출처는 [NOTICE](NOTICE)에 적어 두었습니다.

<!-- hangul-lint 0.1.0 검사 통과 -->
