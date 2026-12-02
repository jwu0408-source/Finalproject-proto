"""Redis 보조 저장소 (필수요청사항: 빠르게 처리해야 하는 일은 Redis). 10_architecture 규칙을 코드로 지킨다.

- **체크포인트·State·재개에는 쓰지 않는다**(PostgresSaver만). **모든 키에 TTL을 건다**(TTL 없는 쓰기 함수가 없다). **tier 1·2 본문·개인정보·점수는 올리지 않는다**(값은 개수·시각 같은 숫자뿐).
- 지금 쓰는 곳: 로그인 실패 횟수(지원자·담당관 계정 잠금). 서버가 여러 개여도 같은 횟수를 세고, 재시작해도 남는다.
- Redis가 꺼져 있거나 접속이 안 되면 프로세스 메모리로 대신한다(같은 동작, 공유·재시작 보존만 없다). 접속은 첫 사용 때 한 번 확인하고 실패하면 잠시 메모리로 간다.
- 값(주소·접두어·시간 제한)은 settings redis 한 곳, 비밀번호가 든 주소는 환경변수 REDIS_URL.
"""
from __future__ import annotations

import os
import secrets
import time
from collections import defaultdict, deque

from interview_app.config import Settings

_clients: dict[str, object] = {}
_down_until = 0.0                                                         # 접속 실패 뒤 다시 시도하기까지(초 단위 시각)


def client(settings: Settings):
    """Redis 클라이언트(없으면 None). 설정에서 꺼져 있거나 접속이 안 되면 None."""
    global _down_until
    if not settings.get("redis.enabled") or time.time() < _down_until:
        return None
    url = os.environ.get("REDIS_URL") or settings.get("redis.url")
    c = _clients.get(url)
    if c is None:
        try:
            import redis
            c = redis.Redis.from_url(url, socket_timeout=settings.get("redis.socket_timeout_s"), socket_connect_timeout=settings.get("redis.socket_timeout_s"), decode_responses=True)
            c.ping()
        except Exception:                                                 # noqa: BLE001  접속 실패는 메모리로 대신한다(주소·비밀번호는 로그에 남기지 않는다)
            _down_until = time.time() + 15
            return None
        _clients[url] = c
    return c


class TimerStore:
    """코딩 시험 타이머의 기준 시각(서버 시계). 화면(탭)이 아니라 서버가 들고 있어서 창을 닫았다 다시 들어와도 시간이 처음부터 다시 시작되지 않는다.
    start_ms: 코딩 시작(처음 한 번만 기록) · paused_ms: 3번을 준비하느라 멈춘 시간 합계 · pause_ms: 지금 멈춘 상태면 멈춘 시각. 키마다 TTL, 값은 시각·밀리초 숫자뿐이다."""

    def __init__(self, settings: Settings):
        self.S = settings
        self._mem: dict[str, tuple[float, dict]] = {}

    def _key(self, app_id: int) -> str:
        return f"{self.S.get('redis.key_prefix')}timer:{int(app_id)}"

    @staticmethod
    def _now() -> int:
        return int(time.time() * 1000)

    def _load(self, app_id: int) -> dict:
        r = client(self.S)
        if r is not None:
            try:
                h = r.hgetall(self._key(app_id))
                return {k: int(v) for k, v in h.items()}
            except Exception:                                           # noqa: BLE001
                pass
        hit = self._mem.get(self._key(app_id))
        return dict(hit[1]) if hit and hit[0] > time.time() else {}

    def _save(self, app_id: int, h: dict) -> None:
        ttl, k = int(self.S.get("exam.timer_ttl_s")), self._key(app_id)
        r = client(self.S)
        if r is not None:
            try:
                p = r.pipeline()
                p.delete(k)
                if h:
                    p.hset(k, mapping={a: int(b) for a, b in h.items()})
                    p.expire(k, ttl)                                    # TTL 없는 쓰기는 없다
                p.execute()
                return
            except Exception:                                           # noqa: BLE001
                pass
        self._mem[k] = (time.time() + ttl, dict(h))

    def state(self, app_id: int) -> dict:
        h = self._load(app_id)
        return {"start_ms": h.get("start_ms"), "paused_ms": h.get("paused_ms", 0), "pause_ms": h.get("pause_ms"), "now_ms": self._now()}

    def start(self, app_id: int) -> dict:
        """코딩 시작. 이미 시작했으면 그대로 둔다(다시 들어와도 시간이 되돌아가지 않는다)."""
        h = self._load(app_id)
        if "start_ms" not in h:
            h.update(start_ms=self._now(), paused_ms=0)
            self._save(app_id, h)
        return self.state(app_id)

    def pause(self, app_id: int) -> None:
        h = self._load(app_id)
        if "start_ms" in h and "pause_ms" not in h:
            h["pause_ms"] = self._now()
            self._save(app_id, h)

    def resume(self, app_id: int) -> None:
        h = self._load(app_id)
        if "pause_ms" in h:                                              # 멈춰 있을 때만(여러 번 불러도 한 번만 더한다)
            h["paused_ms"] = h.get("paused_ms", 0) + (self._now() - h.pop("pause_ms"))
            self._save(app_id, h)


class DraftStore:
    """코딩 창에서 작성 중인 코드 초안(탭을 실수로 닫아도 다시 들어오면 되살린다). 지원 건·문항마다 한 칸(덮어쓰기), 키마다 TTL.
    저장하는 것은 지원자가 쓰는 코드·메모·언어뿐이다(점수·개인정보·tier 1·2 본문 없음). 제출 기록(DB)과는 별개이고, 제출 전의 임시 보관이다."""

    def __init__(self, settings: Settings):
        self.S = settings
        self._mem: dict[str, tuple[float, str]] = {}                    # 키 → (만료 시각, JSON 글)

    def _key(self, app_id: int, slot: int) -> str:
        return f"{self.S.get('redis.key_prefix')}draft:{int(app_id)}:{int(slot)}"

    def put(self, app_id: int, slot: int, payload: dict) -> None:
        import json
        ttl, body, k = int(self.S.get("exam.draft_ttl_s")), json.dumps(payload, ensure_ascii=False), self._key(app_id, slot)
        r = client(self.S)
        if r is not None:
            try:
                r.set(k, body, ex=ttl)                                  # TTL 없는 쓰기는 없다
                return
            except Exception:                                           # noqa: BLE001
                pass
        self._mem[k] = (time.time() + ttl, body)

    def get(self, app_id: int, slot: int) -> dict | None:
        import json
        k = self._key(app_id, slot)
        r = client(self.S)
        if r is not None:
            try:
                v = r.get(k)
                if v is not None:
                    return json.loads(v)
            except Exception:                                           # noqa: BLE001
                pass
        hit = self._mem.get(k)
        if hit and hit[0] > time.time():
            return json.loads(hit[1])
        self._mem.pop(k, None)
        return None


class FailCounter:
    """시간 창 안의 실패 횟수 세기(로그인 잠금). Redis 정렬 집합(시각 = 점수) 또는 메모리 큐. 키마다 TTL이 있다."""

    def __init__(self, name: str, settings: Settings):
        self.name, self.S = name, settings
        self._mem: dict[str, deque] = defaultdict(deque)

    def _key(self, who: str) -> str:
        return f"{self.S.get('redis.key_prefix')}fail:{self.name}:{who.lower()}"

    def add(self, who: str, window_s: float) -> None:
        now = time.time()
        r = client(self.S)
        if r is not None:
            try:
                k = self._key(who)
                p = r.pipeline()
                p.zremrangebyscore(k, 0, now - window_s)
                p.zadd(k, {f"{now}:{secrets.token_hex(4)}": now})                # 같은 시각에 실패가 겹쳐도 한 건으로 합쳐지지 않게 이름을 유일하게
                p.expire(k, int(window_s) + 1)                           # TTL: 창이 지나면 키가 사라진다
                p.execute()
                return
            except Exception:                                           # noqa: BLE001
                pass
        self._mem[who.lower()].append(now)

    def count(self, who: str, window_s: float) -> int:
        now = time.time()
        r = client(self.S)
        if r is not None:
            try:
                k = self._key(who)
                r.zremrangebyscore(k, 0, now - window_s)
                return int(r.zcard(k))
            except Exception:                                           # noqa: BLE001
                pass
        q = self._mem[who.lower()]
        while q and now - q[0] > window_s:
            q.popleft()
        return len(q)

    def reset(self, who: str) -> None:
        r = client(self.S)
        if r is not None:
            try:
                r.delete(self._key(who))
            except Exception:                                           # noqa: BLE001
                pass
        self._mem.pop(who.lower(), None)

    def clear(self) -> None:
        """시험용: 이 이름의 모든 기록을 지운다."""
        r = client(self.S)
        if r is not None:
            try:
                for k in r.scan_iter(f"{self.S.get('redis.key_prefix')}fail:{self.name}:*"):
                    r.delete(k)
            except Exception:                                           # noqa: BLE001
                pass
        self._mem.clear()
