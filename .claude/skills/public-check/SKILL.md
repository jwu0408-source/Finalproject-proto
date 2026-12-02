---
name: public-check
description: 지원자 사이트를 외부(Cloudflare 터널)에 공개하기 전·후에 읽기 전용으로 점검한다 — 서버 상태, 시험 모드 꺼짐, .env·설정 파일 노출, 열린 공고, 주소 일치. 터널 주소가 바뀌었거나 테스터에게 링크를 보내기 전에 사용한다. 아무것도 고치거나 재시작하지 않는다.
---

# 공개 전 점검 (읽기 전용)

**규칙**
- 이 점검은 **읽기만** 한다. 서버 재시작, `settings.yaml`·DB·`.env` 수정, 터널 시작·종료를 하지 않는다. 문제가 보이면 **고칠 방법만 알려 주고** 멈춘다.
- `.env` 내용을 열어 보거나 출력하지 않는다. 노출 여부는 **공개 주소로 요청해서** 본다.
- 시험 모드가 켜져 있을 수 있으므로 `/api/test/login` 같은 시험용 경로를 **호출하지 않는다**(호출하면 시험 계정이 만들어진다).
- 값(공고 수, 포트, 주소)을 이 문서에 박아 두지 않는다. 매번 실제 상태에서 읽는다.

프로젝트 루트는 `C:\big21\interview` 이다. 셸은 Bash(Git Bash)를 쓰고, 프로세스 확인만 PowerShell을 쓴다.

## 0. 공개 주소 정하기
- 사용자가 주소를 줬으면 그것을 쓴다. 아니면 `cache/tunnel.log`에서 가장 마지막 `https://*.trycloudflare.com` 주소를 읽는다.
  `grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' cache/tunnel.log | tail -1`
- 아래에서 `$PUB`는 이 주소다. 주소가 없으면 "터널이 떠 있지 않음"으로 보고하고 1번 이후 공개 주소 항목은 건너뛴다.
- `cloudflared` 프로세스가 살아 있는지도 본다:
  `powershell -NoProfile -Command "Get-Process cloudflared -ErrorAction SilentlyContinue | ForEach-Object { '{0} {1}' -f $_.Id, $_.StartTime }"`

## 1. 서버 상태
- 공개 주소: `curl -s -m 10 -o /dev/null -w '%{http_code}' $PUB/healthz` → 200이어야 한다.
- 이 PC: 지원자·관리자·연습·TTS 서버의 `/healthz`를 본다. 포트는 `config/settings.yaml`과 `tools/serve.py` 도움말에서 확인한다(기본 8765·8766·8767·8768).
- DB: `docker ps --filter name=interview --format '{{.Names}} {{.Status}}'`

## 2. 시험 모드가 꺼져 있는가 (가장 중요)
시험 모드가 켜지면 공유 시험 계정 로그인과 모범 답안 보기가 열린다. 공개 주소에서는 반드시 꺼져 있어야 한다.
1. 프로세스 명령줄:
   `powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^(python|cloudflared)' -and $_.CommandLine -match 'serve\.py|tunnel' } | ForEach-Object { '{0} {1}' -f $_.ProcessId, ($_.CommandLine -replace 'postgresql://\S+','postgresql://***') }"`
   - **프로세스 이름(`Name`)으로 먼저 거른다.** 안 그러면 점검 명령 자신을 담은 셸 프로세스까지 걸려 출력이 어지러워진다. DB 주소(비밀번호 포함)는 위처럼 가려서 출력한다.
   - 서버 하나가 프로세스 2~3개(래퍼·가상환경·실제 python)로 보일 수 있다. 같은 `--site`·`--port`는 한 서버로 센다.
   - **터널이 가리키는 포트의 서버**(`cloudflared` 명령줄의 `--url`에서 확인)에 `--test-mode`가 **없어야** 한다. 있으면 **치명적**.
   - 관리자 서버(8766)의 `--test-mode`는 이 PC 안에서만 쓰이므로 정보로만 적는다. 단 관리자 서버가 터널에 연결되어 있으면 치명적.
2. 경로 노출: `curl -s -m 10 $PUB/openapi.json` 이 열리면 경로 목록에 `/api/test/` 가 있는지 본다(있으면 치명적).
   `openapi.json`이 열려 있다는 것 자체도 **주의**로 적는다(경로 구조가 공개됨).

## 3. 파일 노출 (.env 등)
공개 주소에 아래 경로를 요청하고 상태 코드와 본문 앞부분의 형태만 본다.
`/.env` `/.env.example` `/config/settings.yaml` `/.git/config` `/cache/` `/interview_app/web/applicant.py` `/docs` `/openapi.json`
- 404면 통과.
- **200이어도 본문이 홈 화면 HTML(`<!doctype html`)이면 통과**(화면 라우터가 대신 응답한 것).
- 본문에 `KEY=`, `PASSWORD`, `DATABASE`, `client_secret`, `redirect_uri` 같은 문자열이 있으면 **치명적**. 이때 **본문을 출력하지 말고** 어떤 경로인지만 보고한다.
- `/docs`가 열려 있으면 **주의**.

## 4. 열린 공고
- `curl -s -m 10 $PUB/api/postings` 의 JSON에서 공고의 수와 코드를 읽어 표로 보인다. 응답은 `{"items":[...]}` 모양이고 항목에 `posting_code`, `title`, `job_family_name`, `phase`, `apply_until` 등이 있다(모양이 다르면 먼저 보고 맞춘다). 지원자 화면이 보여 주는 목록이므로 이 개수가 곧 외부 테스터가 보는 공고 수다.
- 기대 개수를 이 문서에 정해 두지 않는다. 사용자가 기대 개수를 말했으면 그것과 비교한다.
- 지원자 응답에 점수·판정·근거·코딩 등급이 섞여 있지 않은지 훑어본다(있으면 **치명적**).

## 5. 주소·로그인 설정 일치
- 관리자 서버 `GET http://127.0.0.1:<관리자포트>/api/config` 의 `applicant_url`이 `$PUB`과 같은지 본다. 다르면 **주의**: 합격 안내 링크가 옛 주소로 나간다. 고치는 방법: 관리자 서버를 새 `--applicant-url`로 다시 띄운다(점검에서는 하지 않는다).
- `config/settings.yaml`의 `google_auth.redirect_uri`를 읽는다(`grep -n redirect_uri config/settings.yaml`). 호스트가 `$PUB`와 다르면 **정보**: 공개 주소에서는 구글 로그인이 안 되고 이메일 가입만 된다. 공개 주소에서 구글 로그인을 쓰려면 구글 콘솔에 `$PUB/api/auth/google/callback`을 등록하고 `redirect_uri`를 바꿔 재시작해야 한다(터널 주소가 바뀔 때마다 반복).

## 6. 보고 형식
항목별로 **통과 / 정보 / 주의 / 치명적**을 표로 한 번에 보인다. 마지막에:
- 치명적이 하나라도 있으면 "**테스터에게 링크를 보내지 마세요**"와 이유 한 줄, 고칠 방법.
- 없으면 공개 주소와, 테스터 안내 문구(이메일·비밀번호로 가입)를 한 줄로 알린다.
- 점검하지 못한 항목(서버가 꺼져 있어 확인 불가 등)은 **확인 못 함**으로 따로 적는다. 통과로 세지 않는다.
