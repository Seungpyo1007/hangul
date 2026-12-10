# envcheck

envcheck는 `.env` 파일에 필요한 값이 모두 들어 있는지 배포 전에 확인하는 명령줄 도구입니다. 값의 이름과 형식을 `env.schema`에 적어 두면 빠진 값이나 형식이 틀린 값을 찾아 알려 줍니다.

- 필수 값 누락, 형식 오류(숫자·URL·참거짓), 정의하지 않은 값 검사
- 여러 환경 파일(`.env.staging`, `.env.production`)을 한 번에 검사
- CI에서 쓰기 좋은 종료 코드와 JSON 출력

## 설치

Python 3.10 이상이 필요합니다.

```sh
pip install envcheck
```

## 사용법

저장소 루트에 `env.schema`를 만든 뒤 검사할 파일을 지정하세요.

```sh
envcheck .env.production
```

```text
.env.production
  L3  DATABASE_URL  값이 없음
  L7  WORKERS       숫자가 아님: "four"
오류 2건
```

## 스키마

`env.schema`에는 한 줄에 값 하나씩 이름, 형식, 필수 여부를 적습니다.

```text
DATABASE_URL  url   required
WORKERS       int   optional  default=4
DEBUG         bool  optional
```

## 옵션

| 옵션 | 설명 |
|---|---|
| `--schema <경로>` | 스키마 파일 경로. 기본값은 `env.schema` |
| `--json` | 결과를 JSON으로 출력 |
| `--strict` | 스키마에 없는 값도 오류로 처리 |

## 종료 코드

| 코드 | 뜻 |
|---|---|
| 0 | 오류 없음 |
| 1 | 오류 있음 |
| 2 | 사용법이 틀림 |

## 기여

버그나 제안은 이슈로 알려 주세요. 코드를 고쳤다면 `pytest`로 테스트를 돌린 뒤에 보내 주세요.

## 라이선스

MIT 라이선스입니다.
