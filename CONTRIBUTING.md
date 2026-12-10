# 기여 안내

## 준비

Python 3.11 이상이 필요합니다. 저장소를 받은 뒤 git 훅을 켜 주세요.

```sh
git config core.hooksPath .githooks
```

훅을 켜면 커밋할 때마다 마크다운 문서와 커밋 메시지를 `hangul-lint`로 검사합니다. 오류가 있거나 커밋 메시지 형식이 틀리면 커밋이 막히고, 경고는 화면에 보여 주기만 합니다.

- 검사를 통과한 문서 끝에는 `<!-- hangul-lint 0.1.0 검사 통과 -->` 주석이 붙습니다. HTML 주석이라 렌더링한 화면에는 보이지 않습니다.
- 일부러 틀리게 쓴 예문, 평가에서 모델이 쓴 문서, 원문 자료는 `.hangul.toml`에서 검사 대상에서 뺐습니다.
- `skills/` 아래 파일에는 이 주석을 붙이지 않습니다. 모델이 스킬 파일을 읽고 자기가 쓰는 문서에도 같은 주석을 따라 붙일 수 있기 때문입니다.

## 커밋 메시지

[Conventional Commits](https://www.conventionalcommits.org/ko/v1.0.0/) 형식을 따르고 설명과 본문은 한국어로 씁니다.

```text
feat(linter): 괄호 앞 띄어쓰기 규칙 추가

- '초안 (Draft)'처럼 괄호 앞을 띄운 곳에 경고 표시
- 따옴표 안의 괄호는 검사에서 제외
```

- 제목은 `유형(범위): 설명` 형식으로 72자 안에 씁니다. 설명은 명사로 끝내고 마침표를 찍지 않습니다.
- 유형은 `feat`, `fix`, `docs`, `style`, `refactor`, `perf`, `test`, `build`, `ci`, `chore`, `revert` 중 하나입니다. 호환성이 깨지는 변경이면 유형 뒤에 `!`를 붙입니다.
- 범위에는 `linter`, `skill`, `hooks`, `eval`처럼 바꾼 곳을 적습니다. 여러 곳에 걸치면 범위를 빼도 됩니다.
- 본문은 필요할 때만 씁니다. 제목 아래 한 줄을 비우고 무엇을 왜 바꿨는지 `-` 목록으로 짧게 적습니다. 항목은 제목처럼 명사로 끝냅니다.

## 테스트

```sh
cd linter && uv run --with pytest python -m pytest tests     # 검사기
uv run --with pytest python -m pytest eval/tests .githooks    # 평가 도구와 git 훅
```

<!-- hangul-lint 0.1.0 검사 통과 -->
