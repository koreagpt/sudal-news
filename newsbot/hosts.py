"""하루씩 돌아가며 일보를 맡는 당번 사원 (data/hosts.json).

예: 달몽일보(달몽 사원) → 냐옹일보(냐옹 대리) → 뭉뭉일보(뭉뭉 사원) → 솜솜일보(솜솜 인턴) → 다시 달몽일보.

당번이 늘거나 순서가 바뀌면 hosts.json의 changes에 {"start", "order", "first"}를 추가한다. 그 날짜부터만 새 순서가 적용되고
지난 날짜의 당번은 그대로다. 이름·직급이 바뀐 당번은 host의 past에 {"until", 예전 값…}을 남겨, 그 전 날짜에는 예전 모습으로 나온다.
"""
from __future__ import annotations

import json
import os
from datetime import date
from functools import lru_cache
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent


@lru_cache(maxsize=None)
def _load(path: str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load(project: Path = PROJECT) -> dict:
    return _load(str(project / "data" / "hosts.json"))


def _rotation(data: dict, day: str | None) -> dict:
    """그날 적용되는 당번 순서 {"start", "order", "first"(선택)}. day가 없으면 가장 최근 순서."""
    rotations = [{"start": data["start"], "order": data["order"]}] + sorted(data.get("changes", []), key=lambda c: c["start"])
    if day is None:
        return rotations[-1]
    current = rotations[0]
    for rotation in rotations[1:]:
        if rotation["start"] <= day:
            current = rotation
    return current


def _as_of(host: dict, day: str | None) -> dict:
    """그 날짜 기준의 당번 모습. 직급이 바뀌기 전 날짜에는 past에 남긴 예전 이름·소개·말투로 돌려준다."""
    if day:
        for past in sorted(host.get("past", []), key=lambda p: p["until"]):
            if day < past["until"]:
                return {**host, **{key: value for key, value in past.items() if key != "until"}}
    return host


def all_hosts(project: Path = PROJECT, day: str | None = None) -> list[dict]:
    """그날 순서에 든 당번들 (사원증 줄에 보이는 순서). day가 없으면 가장 최근 순서."""
    data = load(project)
    by_id = {host["id"]: host for host in data["hosts"]}
    return [_as_of(by_id[host_id], day) for host_id in _rotation(data, day)["order"]]


def host_for(day: str, project: Path = PROJECT) -> dict:
    """그날의 당번. 시작일 전 날짜는 첫 번째 당번(달몽 사원)이 맡은 것으로 본다.

    HOST_TEST 환경변수(예: nyaong)가 있으면 그 당번으로 바꾼다 — 웹툰 시험(webtoontest)에서만 쓴다.
    """
    data = load(project)
    if os.environ.get("HOST_TEST"):
        return next(host for host in data["hosts"] if host["id"] == os.environ["HOST_TEST"])
    rotation, hosts = _rotation(data, day), all_hosts(project, day)
    offset = (date.fromisoformat(day) - date.fromisoformat(rotation["start"])).days
    if offset < 0:
        return hosts[0]
    first = rotation["order"].index(rotation["first"]) if rotation.get("first") else 0  # 새 순서의 첫날 당번
    return hosts[(offset + first) % len(hosts)]


def site_for(site: dict, day: str, project: Path = PROJECT) -> dict:
    """config의 site에 그날 당번의 이름·소개·색·얼굴을 얹은 사본 (사원증 줄에 쓸 그날의 당번 목록도 함께)."""
    host = host_for(day, project)
    return {
        **site,
        "name": host["paper"],
        "kicker": host["kicker"],
        "tagline": host["tagline"],
        "reporter": host["reporter"],
        "emoji": host["emoji"],
        "theme": host["theme"],
        "face": host["face"],
        "host": host,
        "hosts": all_hosts(project, day),
    }


def josa(word: str, pair: str) -> str:
    """받침에 맞는 조사를 붙인다. pair는 '이/가', '은/는', '을/를', '와/과' 처럼 받침 있을 때/없을 때."""
    with_batchim, without = pair.split("/")
    last = word[-1]
    has = "가" <= last <= "힣" and (ord(last) - ord("가")) % 28 != 0
    return word + (with_batchim if has else without)
