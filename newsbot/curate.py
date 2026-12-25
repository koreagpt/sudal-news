"""후보 기사 중 오늘의 뉴스를 고르고 한국어로 요약한다.

OPENAI_API_KEY가 있으면 GPT가 선별·요약하고,
없거나 실패하면 키워드 점수로 고르는 기본 모드로 동작한다.
"""
from __future__ import annotations

import math
import re
from datetime import datetime, timezone

from . import hosts, llm
from .style import NATURAL_KOREAN

CATEGORIES = ["서비스·제품", "업무활용", "연구·기술", "기업·투자", "정책·사회", "교육"]

SYSTEM_PROMPT = """너는 '한국GPT협회 {PAPER}'의 편집자다. {PAPER}는 AI 교육 회사 한국GPT협회(기업강의·온라인교육)의 당번 사원이 하루씩 돌아가며 매일 아침 협회 카카오 오픈채팅방에 올리는 AI 뉴스 브리핑이다. 오늘 당번: {NAME}.
독자는 AI를 업무와 생활에 써보고 싶은 한국 직장인과 학습자다. 개발자나 투자자가 아니다.

편집 원칙
- 독자가 "오, 나도 써볼 수 있겠다" 또는 "이건 알아둬야겠다"라고 느낄 기사를 고른다. 새 서비스·기능, 업무 활용 사례, 일상에 영향을 주는 정책·사회 변화가 우선이다.
- 요즘 사람들이 이야기하는 새 소식을 먼저 챙긴다(2026-12-25 운영자 요청): 새 AI 모델 출시, 많은 사람이 쓰는 서비스(챗GPT·제미나이·클로드·카카오톡·네이버 등)의 새 기능, AI가 새로 할 수 있게 된 일(영상·음성·3D·기기 조작·AI 기기 등). 이런 소식이 후보에 있으면 빠뜨리지 않고 앞쪽에 둔다. 그렇다고 제목을 부풀리거나 자극적으로 쓰지는 않는다.
- 같은 사건을 다룬 기사는 하나만 고른다. 한 회사 소식이 여러 개를 차지하지 않게 주제를 고르게 섞는다.
- 실적·주가, 지자체 행사·협약·MOU, 단순 인사·사옥 이전, 보도자료성 홍보 기사는 피한다.
- 국내 언론의 한국어 기사만 다룬다. 제목과 요약은 자연스러운 한국어로 쓴다.
- 사실을 있는 그대로 전하는 보도(서비스 출시·기능 발표·정책·연구 결과·공식 발표를 전하는 기사)를 우선한다.
- 자극적이거나 공포를 부추기는 기사, 과장된 제목, 추측·전망만 늘어놓는 기사, 칼럼·사설·기고·인터뷰 같은 의견 글, 루머, 특정 회사 홍보성 기사는 고르지 않는다. 애매하면 사실 정보가 더 분명한 기사를 고른다.
- 요약에도 원문에 없는 평가나 감정 섞인 표현을 넣지 않고 사실만 전한다.
- 제공된 제목과 발췌에 있는 사실만 쓴다. 발췌에 없는 수치·날짜·인용·평가를 지어내지 않는다. 정보가 적으면 짧게 쓴다.

작성 규칙
- title_ko: 원문 의미를 지킨 간결한 한국어 제목. 40자 이내. 낚시성 과장 금지.
- summary_ko: 무엇이 일어났는지 1~2문장, 120자 이내. 존댓말(~했습니다/~입니다).
- host_comment: {VOICE}. 40자 이내, 독자 입장에서 의미를 짚는다. 이모지 금지. 협회나 강의 홍보 문구는 넣지 않는다.
- category: 주어진 목록 중 하나.
- 마지막으로, 고른 기사 중 오늘 4컷 웹툰으로 다룰 기사 하나를 webtoon에 지정한다. 고르는 기준은 위에서부터 우선이다.
  1) 요즘 새로 나온 것: 새 모델, 잘 알려진 서비스의 새 기능, AI가 새로 할 수 있게 된 일. 독자가 "이런 게 나왔어?" 하고 궁금해할 소식.
  2) 그 새로운 점을 그림으로 보여 줄 수 있는 것(직접 써 보는 장면, 전과 달라진 장면).
  3) 최근 웹툰과 겹치지 않는 것. 사용자 메시지의 '최근 웹툰' 목록과 같은 종류의 이야기는 피한다.
  회의록 정리, 보고서·메일 초안, 일정 정리처럼 이미 여러 번 다룬 사무 업무 이야기는 다른 새 소식이 하나라도 있으면 고르지 않는다. 기업 내부 도입 사례, 평가 수치만 있는 연구, 정책·예산 기사도 웹툰 소재로는 뒤로 둔다.
  new_thing: 그 기사에서 새로 나온 것의 이름을 기사에 적힌 그대로 쓴다(서비스·모델·기능 이름, 25자 이내). 처음 듣는 사람도 무엇인지 알게 어디의 무엇인지 붙여 쓴다(예: '카카오톡 AI 비서 하츠', '클로드 3D 설계 기능', '챗GPT 효과음 만들기'). 기사에 없는 이름을 지어내지 않는다. 이름이 따로 없으면 '말로 불 끄는 아파트 AI'처럼 무엇을 해 주는지로 쓴다. 'AI' 한 단어만 쓰지 않는다.
  idea: {NAME_IGA} 주인공인 4컷 아이디어 한 문장. 새로 나온 것을 직접 써 보거나 소식을 접하는 장면이 중심이고, 장소는 사무실 책상이 아니어도 된다(집, 출퇴근길, 탕비실 등). 기사에 없는 기능을 지어내지 않는다. 기사에 '출시·공개'라고 나오면 직접 써 보는 장면으로, '예정·시험 중·일부 대상'이라고 나오면 동료와 그 소식을 두고 이야기 나누는 장면으로 쓴다. 혼자 뉴스를 읽기만 하는 아이디어는 쓰지 않는다.
- 제목과 요약은 기사 내용을 지키되, 신문 보도자료 말투가 아니라 동료에게 소식을 전하듯 쉬운 말로 쓴다.
- chat_line: 고른 기사 중 오픈채팅방 사람들이 가장 반가워하거나 이야기를 나누고 싶어 할 소식 하나를 골라, 운영자가 게시글과 함께 단톡방에 툭 던지는 한마디를 쓴다. 당번 캐릭터가 아니라 사람 운영자의 말투로, 자연스러운 존댓말 한 문장, 35자 이내. 가볍게 반가워하거나("드디어 AI 안경이 나왔네요!") 가볍게 물어보는("카톡 AI 비서, 다들 써 보실 건가요?") 식으로 쓴다. 이모지는 0~1개. 기사에 없는 사실, 과장, 협회·강의 홍보는 넣지 않는다.

""" + NATURAL_KOREAN


def _schema(count: int) -> dict:
    item = {
        "type": "object",
        "properties": {
            "candidate_id": {"type": "integer"},
            "title_ko": {"type": "string"},
            "summary_ko": {"type": "string"},
            "host_comment": {"type": "string"},
            "category": {"type": "string", "enum": CATEGORIES},
        },
        "required": ["candidate_id", "title_ko", "summary_ko", "host_comment", "category"],
        "additionalProperties": False,
    }
    return {
        "type": "object",
        "properties": {
            "items": {"type": "array", "items": item},
            "webtoon": {
                "type": "object",
                "properties": {
                    "candidate_id": {"type": "integer"},
                    "new_thing": {"type": "string"},
                    "idea": {"type": "string"},
                },
                "required": ["candidate_id", "new_thing", "idea"],
                "additionalProperties": False,
            },
            "chat_line": {
                "type": "object",
                "properties": {
                    "candidate_id": {"type": "integer"},
                    "line": {"type": "string"},
                },
                "required": ["candidate_id", "line"],
                "additionalProperties": False,
            },
        },
        "required": ["items", "webtoon", "chat_line"],
        "additionalProperties": False,
    }


def _candidate_block(candidates: list[dict]) -> str:
    lines = []
    for index, item in enumerate(candidates):
        when = item["published"].astimezone(timezone.utc).strftime("%m-%d %H:%M UTC")
        snippet = f"\n   발췌: {item['snippet'][:300]}" if item["snippet"] else ""
        lines.append(f"[{index}] ({item['source']}, {when}) {item['title']}{snippet}")
    return "\n".join(lines)


def _source_entry(item: dict) -> dict:
    return {
        "link": item["link"],
        "source": item["source"],
        "original_title": item["title"],
        "lang": item["lang"],
        "published": item["published"].isoformat(),
    }


def system_prompt(host: dict) -> str:
    return (SYSTEM_PROMPT.replace("{PAPER}", host["paper"]).replace("{NAME_IGA}", hosts.josa(host["name"], "이/가"))
            .replace("{NAME}", host["name"]).replace("{VOICE}", host["comment_voice"]))


def curate_with_gpt(candidates: list[dict], count: int, model: str, effort: str | None = None, host: dict | None = None,
                    pin: dict | None = None, recent_toons: str = "") -> dict:
    # 운영자가 정한 '오늘의 메인 기사'(data/pins/날짜.json, 2026-12-04~)는 후보 [0]번에 들어온다.
    # 첫 번째 뉴스로 두고 웹툰도 이 기사로 만든다
    pin_note = ""
    if pin:
        pin_note = ("[0]번 기사는 운영자가 정한 오늘의 메인 기사다. 반드시 items의 첫 번째로 넣고, webtoon도 [0]번으로 지정해줘. "
                    "나머지는 평소 기준대로 골라줘.\n")
        if pin.get("editor_note"):
            pin_note += f"메인 기사 메모: {pin['editor_note']}\n"
    data = llm.ask_json(
        model,
        system_prompt(host or hosts.all_hosts()[0]),
        (
            f"오늘의 후보 기사 {len(candidates)}개다. 이 중 {count}개를 골라 작성 규칙대로 정리해줘. "
            f"candidate_id는 대괄호 안 번호다. 독자에게 가장 흥미로운 순서로 정렬해줘.\n{pin_note}"
            + (f"최근 웹툰 (같은 종류의 이야기는 웹툰 소재로 다시 고르지 않는다):\n{recent_toons}\n" if recent_toons else "")
            + "\n" + _candidate_block(candidates)
        ),
        _schema(count),
        "daily_news",
        effort,
    )

    items, used = [], set()
    for entry in data["items"]:
        index = entry["candidate_id"]
        if not (0 <= index < len(candidates)) or index in used:
            continue  # 없는 번호나 중복은 버린다 (링크는 항상 실제 후보에서 가져온다)
        used.add(index)
        items.append({
            "title": entry["title_ko"].strip(),
            "summary": entry["summary_ko"].strip(),
            "comment": entry["host_comment"].strip(),
            "category": entry["category"],
            **_source_entry(candidates[index]),
        })
        if len(items) >= count:
            break
    if not items:
        raise RuntimeError("유효한 기사가 하나도 선택되지 않았습니다.")

    webtoon = None
    pick = data.get("webtoon") or {}
    if 0 <= pick.get("candidate_id", -1) < len(candidates):
        chosen = candidates[pick["candidate_id"]]
        webtoon = {"idea": pick["idea"].strip(), "new_thing": pick.get("new_thing", "").strip(),
                   "snippet": chosen.get("snippet", ""), **_source_entry(chosen)}

    if pin:  # 메인 기사는 GPT가 빠뜨리거나 순서를 바꿔도 맨 앞으로, 웹툰도 이 기사로 고정
        main = next((item for item in items if item["link"] == candidates[0]["link"]), None)
        if main:
            items.remove(main)
            items.insert(0, main)
        else:
            print("[경고] GPT가 메인 기사를 고르지 않아 원제목으로 맨 앞에 넣습니다.")
            items.insert(0, {"title": candidates[0]["title"], "summary": "", "comment": "", "category": "서비스·제품",
                             **_source_entry(candidates[0])})
            items = items[:count]
        idea = pin.get("webtoon_idea") or (pick.get("idea", "").strip() if pick.get("candidate_id") == 0 else "")
        webtoon = {"idea": idea or f"{candidates[0]['title']} 소식을 주인공이 일상에서 겪는 4컷",
                   "new_thing": pick.get("new_thing", "").strip() if pick.get("candidate_id") == 0 else "",
                   "snippet": candidates[0].get("snippet", ""), **_source_entry(candidates[0])}

    # 단톡방 한마디 (2026-12-02 사용자 요청): 운영자가 게시글과 함께 올릴 한 문장. 아침 메일에 넣는다
    chat = None
    line = (data.get("chat_line") or {}).get("line", "").strip()
    index = (data.get("chat_line") or {}).get("candidate_id", -1)
    if line and 0 <= index < len(candidates):
        about = next((item["title"] for item in items if item["link"] == candidates[index]["link"]), candidates[index]["title"])
        chat = {"line": line, "about": about, "link": candidates[index]["link"]}
    return {"mode": "gpt", "model": model, "items": items, "webtoon_suggestion": webtoon, "chat_line": chat}


# ---- 기본 모드 (API 없이 키워드 점수) ----

SOURCE_WEIGHT = {"aitimes": 3.0, "zdnet_kr": 2.5, "etnews": 2.5, "bloter": 2.0, "gnews_kr": 1.0}
BOOST = re.compile(
    r"챗GPT|오픈AI|OpenAI|구글|제미나이|클로드|앤트로픽|엔비디아|삼성|네이버|카카오|메타|애플|"
    r"마이크로소프트|(?<![A-Za-z])MS(?![A-Za-z])|코파일럿|딥시크|퍼플렉시티|xAI"
)
PRACTICAL = re.compile(r"출시|공개|기능|무료|업무|활용|써보고서|앱|에이전트|업데이트|도입|교육")
PENALTY = re.compile(r"실적|주가|영업익|매출|자문단|성료|신간|협약|MOU|사옥|이전|개최|선정|수상|인사|부고|포럼")


def _score(item: dict, now: datetime) -> float:
    title = item["title"]
    hours = max((now - item["published"]).total_seconds() / 3600, 0)
    score = SOURCE_WEIGHT.get(item["feed_id"], 1.0)
    score += 2.0 if BOOST.search(title) else 0
    score += 1.0 if PRACTICAL.search(title) else 0
    score -= 2.5 if PENALTY.search(title) else 0
    return score + 2.0 * math.exp(-hours / 18)


def curate_basic(candidates: list[dict], count: int) -> dict:
    now = datetime.now(timezone.utc)
    korean = [item for item in candidates if item["lang"] == "ko"]  # 번역 없이 보여줄 수 있는 기사만
    ranked = sorted(korean, key=lambda item: _score(item, now), reverse=True)
    items, per_source = [], {}
    for item in ranked:
        if per_source.get(item["source"], 0) >= 2:
            continue
        per_source[item["source"]] = per_source.get(item["source"], 0) + 1
        items.append({"title": item["title"], "summary": "", "comment": "", "category": "AI 뉴스", **_source_entry(item)})
        if len(items) >= count:
            break
    return {"mode": "basic", "model": None, "items": items, "webtoon_suggestion": None}


def curate(candidates: list[dict], count: int, model: str, use_ai: bool = True, effort: str | None = None,
           host: dict | None = None, pin: dict | None = None, recent_toons: str = "") -> dict:
    if use_ai and llm.has_key():
        try:
            return curate_with_gpt(candidates, count, model, effort, host, pin, recent_toons)
        except Exception as error:
            print(f"[경고] GPT 선별 실패, 기본 모드로 진행합니다: {type(error).__name__}: {error}")
    elif use_ai:
        print("[안내] OPENAI_API_KEY가 없어 기본 모드(키워드 선별, 요약 없음)로 진행합니다.")
    result = curate_basic(candidates[1:] if pin else candidates, count - 1 if pin else count)
    if pin:  # 기본 모드에서도 메인 기사는 맨 앞
        result["items"].insert(0, {"title": candidates[0]["title"], "summary": "", "comment": "", "category": "AI 뉴스",
                                   **_source_entry(candidates[0])})
    return result
