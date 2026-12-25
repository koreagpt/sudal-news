"""오늘의 뉴스 하나로 그날 당번 사원(달몽·냐옹·뭉뭉)이 주인공인 4컷 웹툰을 만든다: 대본 → 작화 → 검수.

컷온 웹툰 제작 스킬(인물 고정값, 짧고 정확한 대사, 가상 상황 표기, 실제 결과물 검수)과
애니메이션 작화·표정·행동·배경 스킬(설정집, 연기 브리프, 컷별 배경 밀도, 검수 순서)을 자동화했다.
설정은 data/bible.json(공통)과 data/hosts.json(주인공)에 있다.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

from . import KST, fetch, hosts, lettering, llm
from .style import NATURAL_KOREAN

NOTE = "AI 뉴스를 바탕으로 한 가상 상황입니다."
SHOTS = ["롱샷", "미디엄", "클로즈업", "인서트"]
DENSITIES = ["establishing", "context", "contact", "none"]
DENSITY_EN = {
    "establishing": "wide establishing background that clearly introduces the place",
    "context": "background keeps the main structures and recurring props of the place",
    "contact": "minimal background, only the desk, chair or props the character touches",
    "none": "plain soft color background with a simple mood effect, no setting",
}
# 그림 지시문에서 지우는 실존 서비스·회사·언론사 이름 (이름을 보면 그림 모델이 진짜 로고를 그린다)
BRANDS = [
    "ChatGPT", "챗GPT", "챗지피티", "OpenAI", "오픈AI", "GPT", "제미나이", "Gemini", "구글", "Google", "클로드", "Claude",
    "앤트로픽", "Anthropic", "코파일럿", "Copilot", "마이크로소프트", "Microsoft", "애플", "Apple", "아이폰", "iPhone",
    "삼성", "갤럭시", "Galaxy", "네이버", "Naver", "카카오", "Kakao", "라이트룸", "Lightroom", "어도비", "Adobe", "포토샵",
    "메타", "Meta", "인스타그램", "유튜브", "YouTube", "퍼플렉시티", "Perplexity", "노션", "Notion", "슬랙", "Slack",
    "엔비디아", "NVIDIA", "아마존", "Amazon", "그록", "Grok", "딥시크", "DeepSeek", "미드저니", "Midjourney",
    "AI타임스", "TechCrunch", "테크크런치", "The Verge", "더버지", "연합뉴스", "전자신문", "블로터", "지디넷", "ZDNet",
]
_BRAND_RE = re.compile("|".join(re.escape(name) for name in sorted(BRANDS, key=len, reverse=True)), re.IGNORECASE)


def _generic(text: str) -> str:
    """그림 지시문 속 실존 이름을 일반 명사로 바꾼다 (대사·제목은 글꼴로 넣으니 그대로 둔다)."""
    return _BRAND_RE.sub("AI 앱", text)


SHOT_EN = {"롱샷": "long shot", "미디엄": "medium shot", "클로즈업": "close-up", "인서트": "insert close-up of an object or hands"}


def load_bible(project: Path, day: str | None = None) -> dict:
    """공통 설정집에 그날 당번 사원을 주인공(main)으로 얹는다. 날짜가 없으면 첫 번째 당번(달몽 사원)."""
    bible = json.loads((project / "data" / "bible.json").read_text(encoding="utf-8"))
    host = hosts.host_for(day, project) if day else hosts.all_hosts(project)[0]
    bible["host"], bible["main"] = host, host["character"]
    bible["relationships"] = host["relationships"] + bible.get("relationships", [])
    return bible


def _bible_text(bible: dict) -> str:
    """대본 작가에게 줄 설정집 요약."""
    style, main = bible["style"], bible["main"]
    lines = [
        "[그림체]",
        f"- {style['profile']} {style['shape']} {style['color']} {style['background']}",
        f"[주인공: {main['name']}] {main['species']}",
        "- 고정: " + "; ".join(main["fixed"]),
        "- 허용 변형: " + "; ".join(main["allowed_variation"]),
        "- 금지: " + "; ".join(main["forbidden"]),
        f"- 성격: {main['personality']}",
        f"- 연기 습관: {main['acting']}",
        f"- 말투: {main.get('voice', '')}",
        "[조연 — 이 인물만 쓴다]",
    ]
    lines += [f"- {c['name']} ({c['species']}): {c['look']} 성격: {c['personality']} 역할: {c['role']} 말투: {c.get('voice', '')}"
              for c in bible["cast"]]
    if bible.get("relationships"):
        lines.append("[호칭·높임말 — 반드시 지킨다]")
        lines += [f"- {rule}" for rule in bible["relationships"]]
    if bible.get("series"):
        lines.append(f"[연재 방식] {bible['series']['format']} {bible['series']['variety']}")
    lines.append("[장소 설정집 — id: 배치 / 빛]")
    lines += [f"- {loc['id']} {loc['name']}: {loc['layout']} / {loc['light']}" for loc in bible["locations"]]
    return "\n".join(lines)


def recent_topics(project: Path, day: str, limit: int = 12) -> str:
    """최근 웹툰 제목 목록 (기사를 고르는 편집자에게 준다: 같은 종류의 소재를 또 고르지 않게). 2026-12-25 추가."""
    path = project / "data" / "webtoons.json"
    if not path.exists():
        return ""
    toons = [t for t in json.loads(path.read_text(encoding="utf-8")) if t["date"] < day]
    return "\n".join(f"- {t['date']} 「{t['title']}」 {t.get('subtitle', '')}" for t in toons[-limit:])


def recent_episodes(project: Path, day: str, limit: int = 10) -> str:
    """최근 자동 웹툰 요약 (소재·역할·장소·결말이 반복되지 않게 대본 작가에게 준다)."""
    path = project / "data" / "webtoons.json"
    if not path.exists():
        return ""
    toons = [t for t in json.loads(path.read_text(encoding="utf-8")) if t.get("auto") and t["date"] < day and t.get("script")]
    lines = []
    for toon in toons[-limit:]:
        script = toon["script"]
        places = "·".join(dict.fromkeys(panel.get("location", "?") for panel in script["panels"]))
        talkers = "→".join(bubble["speaker"] for panel in script["panels"] for bubble in panel["bubbles"])
        lines.append(f"- {toon['date']} 「{script['title']}」 장소 {places} / 말한 순서 {talkers} / 마무리 \"{script['closing_line1']} {script['closing_line2']}\"")
    return "\n".join(lines)


def script_instructions(bible: dict) -> str:
    host = bible["host"]
    me = host["short"]
    return f"""너는 '한국GPT협회 {host['paper']}'의 웹툰 작가다. 매일 아침 AI 뉴스 하나를 소재로 {hosts.josa(host['name'], '이/가')} 주인공인 세로 4컷 웹툰 대본을 쓴다.

{_bible_text(bible)}

이야기 원칙 (회차 완결형, 오늘의 새 소식이 주인공 — 2026-12-25 운영자 요청으로 바꿈)
- 이 웹툰은 "요즘 AI에 이런 게 새로 나왔다"를 알려 주는 만화다. 오늘 뉴스에서 새로 나온 것(서비스·모델·기능)이 무엇이고 무엇을 해 주는지가 4컷의 중심이다. 흔한 업무 고민에 AI를 끼워 넣은, 어느 날에나 있을 법한 이야기로 바꾸지 않는다.
- 새로 나온 서비스·모델·기능의 이름은 제목이나 1~2컷 대사에 한 번은 나온다. 'AI', 'AI 앱'으로만 뭉뚱그리지 않는다. 낯선 이름은 처음 나올 때 '카카오톡 AI 비서 하츠'처럼 어디의 무엇인지 붙여서 말한다. 이름이 따로 없는 소식이면 무엇을 해 주는지를 사람이 말하듯 완성된 문장으로 푼다(설명 문구를 말풍선에 그대로 붙여 넣지 않는다).
- 2컷이나 3컷에서 그 새 기능이 실제로 하는 일을 한 장면으로 보여 준다(말로 시키니 메시지가 보내진다, 사진 한 장이 입체 공간이 된다 등). 뉴스에 적힌 범위 안에서만 그린다.
- 이야기 틀은 아래에서 오늘 소식에 가장 맞는 것을 하나 고른다. 최근 회차와 같은 틀을 연달아 쓰지 않는다.
  · 처음 써 보기: 소식을 듣고 직접 해 본다 → 되는 것과 아직 안 되는 것을 본다.
  · 기대와 실제: 다 될 줄 알았는데 기사에 나온 조건이나 한계를 만난다.
  · 전과 후: 어제까지 하던 방식과 오늘 달라진 방식을 나란히 보여 준다.
  · 주변 반응: 동료와 팀장이 같은 소식을 서로 다르게 받아들인다(반가움, 의심, 시큰둥).
  · 생활 속 장면: 집, 출퇴근길, 탕비실에서 일이 아니라 생활에 써 본다.
- 기사에 '출시·공개'라고 나온 것은 {hosts.josa(me, '이/가')} 직접 써 보는 장면으로 쓴다. '예정·시험 중·일부 대상'이라고 나온 것은 직접 쓰는 장면을 지어내지 않고, 동료와 그 소식을 두고 주고받는 이야기로 쓴다(나오면 어디에 쓸지, 지금은 어떻게 하고 있는지, 누구는 반기고 누구는 시큰둥한지).
- {hosts.josa(me, '이/가')} 혼자 뉴스를 읽으며 혼잣말하는 컷은 한 컷까지만 쓴다. 나머지 컷은 다른 인물과 말을 주고받거나, 새 기능이 하는 일을 화면이나 행동으로 보여 준다. "나도 써 보고 싶다", "기다려야겠다"로만 닫지 않고, 4컷은 인물다운 행동이나 한마디로 피식 웃게 닫는다.
- 회의록 정리, 보고서·메일 초안, 일정 정리 같은 사무 업무는 그것이 오늘 뉴스의 내용일 때만 다룬다. 뉴스가 다른 내용인데 이런 업무 상황으로 끌고 가지 않는다.
- "AI가 해 준 결과는 직접 확인하자"로 닫는 결말은 최근 회차에 여러 번 나왔다. 오늘 뉴스가 바로 그 내용일 때만 쓰고, 아니면 새 소식에서 달라진 점으로 닫는다.
- 4컷 흐름: 1컷 상황과 소식의 만남 → 2컷 새로 나온 것이 무엇인지 쉬운 말로 → 3컷 그것이 하는 일을 눈으로 확인하거나 뜻밖의 점을 발견 → 4컷 무엇이 달라졌는지 행동으로 보여 주며 닫는다.
- {hosts.josa(me, '이/가')} 이번 화에서 바뀌는 것(막막함→선택, 시큰둥→관심, 의심→인정 등)이 하나 있어야 한다. 성격과 말투는 설정집의 주인공을 따른다.
- 최근 회차와 소재·역할·장소·결말 방식을 겹치지 않게 한다. 같은 인물이 매번 정답을 알려 주는 구도를 반복하지 않는다. 사무실 책상만 쓰지 말고 설정집의 다른 장소(집, 출퇴근 지하철, 탕비실)도 소식에 맞으면 쓴다.
- 뉴스에 없는 사실(수치, 날짜, 기능, 발언)을 사실처럼 쓰지 않는다. 필요하면 일반적인 상황으로 표현한다.
- 실존 인물의 얼굴, 실제 회사 로고, 실제 제품 화면을 그리지 않는다. 서비스 이름은 대사에 꼭 필요할 때만 쓴다.
- scene·acting(그림 지시)에는 서비스·회사·언론사 이름을 쓰지 않는다. 'AI 채팅 앱', '사진 앱', '뉴스 기사'처럼 일반 이름으로 쓴다.
- 혐오, 비하, 정치적 편향, 공포 조장 없이 따뜻하고 피식 웃게 되는 톤으로 쓴다.
- 협회나 강의 광고 문구는 넣지 않는다.
- 마무리 두 줄은 훈계나 표어가 아니라 이번 화에서 달라진 점을 담은 담백한 한 마디로 쓴다 ("~하자", "~해야 한다" 같은 명령·설교 피하기).

대화 원칙 (자연스러운 대화·감정 대사)
- 모든 대사는 바로 앞의 말이나 행동에 대한 반응이다. 두 사람이 각자 설명을 번갈아 읽는 독백 교환을 쓰지 않는다.
- 인물은 자기가 아는 것만 말한다. 작가가 아는 정보를 인물에게 대신 읽히지 않는다.
- 설정집의 말투와 호칭·높임말을 지킨다. 특히 주인공 {me}의 호칭·높임말 규칙을 그대로 따른다.
- 감정은 이유와 행동으로 보여 준다. 느낌표·말줄임표를 남발하지 않는다.
- 한 말풍선은 한 번의 말하기 호흡이다. A→B→A처럼 번갈아 말하면 말풍선을 나누고, 같은 사람이 이어서 하는 말은 한 컷에 두 개까지만.

쉬운 말 규칙 (어른들도 바로 이해하게)
- 처음 보는 50~60대 독자가 뉴스를 안 읽어도 '무슨 AI 기능 이야기인지, 무엇이 달라졌는지, 그래서 어떻게 하면 되는지'를 웹툰만 보고 알 수 있어야 한다.
- 이번 화의 요점은 딱 하나다. 요금제 이름, 날짜, 적용 대상 같은 자잘한 정보는 넣지 않는다.
- 클로드·챗GPT·제미나이처럼 잘 알려진 서비스 이름은 그대로 쓴다. 2컷에서 오늘의 변화를 쉬운 말로 한 번 풀어 준다(예: '이제 클로드가 일할 때마다 허락을 덜 물어본대.').
- 말풍선 하나는 완성된 문장으로 쓴다. '파일 삭제나 중요 내용 변경.'처럼 끊긴 말은 쓰지 않는다.
- 부제도 오늘의 요점을 보충하는 쉬운 문장으로 쓴다. 요금제·날짜 같은 정보 나열은 쓰지 않는다.
- '원문', '그거', '이번엔'처럼 무엇을 가리키는지 앞 대사나 그림으로 설명되지 않은 말을 쓰지 않는다.
- 마무리 두 줄은 비유 없이 오늘의 요점을 그대로 말한다. 나쁜 예: '승인 누르던 손으로 이번엔 원문을 짚었다.' 좋은 예: '허락 누르는 일은 줄었다.', '결과 확인은 여전히 내 몫.'
- 인물의 행동과 소품은 대사와 맞아야 한다. 화면 속 결과를 확인하는 이야기면 화면을 보고, 종이를 짚게 하려면 그 종이가 무엇인지 대사로 먼저 나온다.

연기 규칙 (표정·행동)
- beat: 그 컷에서 독자가 새로 알게 되는 것 하나.
- acting: 누가 무엇을 보는지(시선), 손이 무엇을 쥐거나 만지는지(접촉), 몸 자세와 표정을 함께 쓴다. 얼굴만으로 감정을 해결하지 않는다.
- {hosts.josa(me, '은/는')} 연기 습관을 지킨다. 감탄·웃음 같은 큰 변화는 3컷이나 4컷 한 번에 몰아 준다.
- 휴대전화·태블릿·노트북 화면은 늘 그것을 보는 인물 쪽을 향한다. 독자에게 화면을 보여 줘야 하면 인물의 어깨 너머 구도로 쓰고, 인물이 기기 뒤에서 독자를 보고 있으면 화면이 아니라 기기 뒷면이 보인다고 쓴다. '옆면'이나 '사선'처럼 화면 방향이 애매한 구도는 쓰지 않는다. 화면 내용이 이야기에 꼭 필요하지 않은 컷은 노트북을 그림 밖으로 빼거나 덮어 둔다.
- 같은 크기의 얼굴 클로즈업을 연달아 쓰지 않는다. 롱샷=공간, 미디엄=행동, 클로즈업=감정, 인서트=단서.
- 말풍선이 있는 컷은 말하는 인물의 얼굴이 보이는 롱샷·미디엄·클로즈업으로 한다. 화면이나 손만 크게 보이는 인서트는 말풍선 둘 곳이 없으니 쓰지 않는다.
- 조연은 설정집 인물만, 필요할 때만 쓴다. 주인공과 같은 종의 다른 캐릭터를 만들지 않는다. 다른 당번 사원은 등장시키지 않는다.

배경 규칙
- location은 설정집의 id 중 하나. 설정집에 없는 곳이면 "other".
- density: 1컷은 장소를 알리는 establishing이나 context. 같은 장소가 이어지면 contact나 none으로 줄여 인물과 말풍선이 먼저 읽히게 한다. 장소가 바뀌면 다시 context.
- 설정집의 고정 배치(창 위치, 책상, 화분 등)를 바꾸지 않는다.

글자 규칙 (그림에 그대로 그려지므로 짧고 정확하게)
- title(16자 이내): 처음 보는 사람이 제목만 읽고 '무슨 새 소식인지' 바로 알 수 있게 쓴다. 오늘 새로 나온 것의 이름(서비스·모델·기능)이나 새로 할 수 있게 된 일을 담는다.
  'AI로 ○○하기', 'AI ○○, 확인부터'처럼 어느 날에나 붙일 수 있는 제목은 쓰지 않는다. 은유·말장난·속뜻만으로 된 제목도 쓰지 않는다.
  나쁜 예: 'AI로 회의록 쓰기', 'AI 보고서, 고쳐서 제출' (무엇이 새로 나왔는지 모름), '엎기 전에' (무슨 이야기인지 모름).
  좋은 예: '카톡에 AI 비서가 생겼다', '클로드로 수납장 설계', '사진 한 장이 3D 방으로', '챗봇 바꿔도 설명은 한 번'.
- subtitle(18자 이내): 제목을 보충해 오늘 웹툰의 상황이나 뉴스 핵심을 한 번 더 짚는다. 제목과 같은 말을 반복하지 않는다.
- panels는 정확히 4개. 컷마다 말풍선 1~2개, 말풍선 하나는 18자 이내, 전체 말풍선 6개 이하. 말풍선 글은 의미 단위로 읽히게 쓴다(조사·어미만 따로 떨어지지 않게).
- speaker는 "{me}", "AI", 또는 조연 이름.
- closing_line1, closing_line2는 각각 18자 이내.
- scene은 그림 작가에게 주는 장면 설명(장소, 구도, 소품) 2문장 이내.
- alt는 시각장애인을 위한 4컷 전체 설명. 300자 이내.

{NATURAL_KOREAN}
- 제목과 마무리 두 줄도 이 말투 규칙을 따른다. 광고 문구나 교훈 같은 말 대신, 동료가 피식 웃으며 할 법한 말로 쓴다."""


def script_schema(bible: dict) -> dict:
    location_ids = [loc["id"] for loc in bible["locations"]] + ["other"]
    return {
        "type": "object",
        "properties": {
            "title": {"type": "string"},
            "subtitle": {"type": "string"},
            "panels": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "beat": {"type": "string"},
                        "shot": {"type": "string", "enum": SHOTS},
                        "location": {"type": "string", "enum": location_ids},
                        "density": {"type": "string", "enum": DENSITIES},
                        "characters": {"type": "array", "items": {"type": "string"}},
                        "acting": {"type": "string"},
                        "scene": {"type": "string"},
                        "bubbles": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {"speaker": {"type": "string"}, "text": {"type": "string"}},
                                "required": ["speaker", "text"],
                                "additionalProperties": False,
                            },
                        },
                    },
                    "required": ["beat", "shot", "location", "density", "characters", "acting", "scene", "bubbles"],
                    "additionalProperties": False,
                },
            },
            "closing_line1": {"type": "string"},
            "closing_line2": {"type": "string"},
            "alt": {"type": "string"},
        },
        "required": ["title", "subtitle", "panels", "closing_line1", "closing_line2", "alt"],
        "additionalProperties": False,
    }


def review_instructions(bible: dict) -> str:
    host = bible["host"]
    me = host["short"]
    return f"""너는 웹툰 검수자다. 첫 번째 이미지는 완성된 4컷 웹툰, 두 번째 이미지는 주인공 {host['name']}의 인물 기준 그림이다.
제목, 말풍선, 마무리 문구는 글꼴로 정확히 넣은 것이니 철자는 보지 않는다. 그 대신 아래를 엄격하게 본다. 애매하면 문제로 적는다.
- 위에서 아래로 컷이 정확히 4개인가.
- 그림 속(말풍선·제목·마무리 문구 밖)에 글자, 숫자, 깨진 글씨, 간판 글자, 화면 속 글자, 빈 말풍선이 그려져 있는가. 있으면 art_text에 위치와 함께 적는다. 화면·서류의 단순한 선이나 도형은 괜찮다.
- 모든 컷의 {hosts.josa(me, '이/가')} 인물 기준과 같은 캐릭터인가. 같은 인물인지는 {host['identity_check']}으로 판단한다. 옷은 장소에 따라 달라도 된다: {host['outfit_rule']}. 같은 장소의 연속 컷 안에서 옷이 바뀌는 것만 문제로 본다. character_consistent가 false면 character_notes에 컷 번호와 무엇이 다른지 구체적으로 적는다.
- 조연이 누구인지 바로 알아볼 수 있고 주인공과 헷갈리지 않는가. cast_distinct가 false인 경우는 이것뿐이다: 조연의 종(동물)·얼굴 무늬·안경·옷 색이 기준 시트와 달라 다른 인물로 보일 때, 또는 주인공과 닮은 같은 종의 다른 캐릭터가 있을 때. 사원증·꼬리·바지처럼 구도상 가려지거나 작게 생략된 부분, 체격의 작은 차이는 false 사유가 아니다(필요하면 cast_notes에만 적는다). 조연이 없으면 true.
- 대본에 없는 배경 인물·동물(엑스트라)이 보이면 extras에 컷 번호와 함께 적는다. 엑스트라만으로 cast_distinct를 false로 하지 않는다.
- 실존 회사 로고나 실존 인물 얼굴처럼 보이는 것이 없는가.
- device_backwards: 휴대전화·태블릿·노트북 화면이 그것을 쓰는 인물 반대쪽(독자 쪽)을 향해 있는가. 인물이 기기 뒤에 있는데 독자 쪽에서 화면이 보이면(기기 뒷면에 화면이 그려진 것) 컷 번호와 기기를 적는다. 일부러 화면을 남에게 돌려 보여 주는 장면은 괜찮다.
- bubble_issues: 말풍선이 얼굴·눈·손·중요한 소품을 가리는지, 꼬리가 엉뚱한 인물을 가리키는지, 읽는 순서가 헷갈리는지. 컷 번호와 함께 적는다.
- acting_notes: 시선·접촉·연기에서 아쉬운 점."""

REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "panel_count": {"type": "integer"},
        "art_text": {"type": "array", "items": {"type": "string"}},
        "character_consistent": {"type": "boolean"},
        "character_notes": {"type": "array", "items": {"type": "string"}},
        "cast_distinct": {"type": "boolean"},
        "cast_notes": {"type": "array", "items": {"type": "string"}},
        "extras": {"type": "array", "items": {"type": "string"}},
        "has_real_logo_or_person": {"type": "boolean"},
        "device_backwards": {"type": "array", "items": {"type": "string"}},
        "bubble_issues": {"type": "array", "items": {"type": "string"}},
        "acting_notes": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["panel_count", "art_text", "character_consistent", "character_notes", "cast_distinct", "cast_notes", "extras",
                 "has_real_logo_or_person", "device_backwards", "bubble_issues", "acting_notes"],
    "additionalProperties": False,
}

REGION_INSTRUCTIONS = """너는 웹툰 식자 담당의 보조다. 글자 없이 그려진 컷 이미지마다 인물 위치를 표시한다.
- 좌표는 그 컷 이미지 안의 비율(왼쪽 위 0,0 ~ 오른쪽 아래 1,1)이다.
- characters: 컷에 보이는 대본 인물마다 name(대본에 적힌 이름 그대로), 머리 상자(head_x0~head_y1, 귀까지 포함),
  얼굴 상자(face_x0~face_y1: 눈·코·입이 있는 얼굴 부분만. 토끼의 긴 귀나 뾰족한 귀, 머리털은 넣지 않는다),
  몸 전체 상자(body_x0~body_y1), 입 위치(mouth_x, mouth_y), 얼굴(눈·코·입)이 보이는지 face_visible. 뒷모습이면 false이고 입 위치는 머리 쪽 가장자리로 한다.
  화자가 'AI'면 그 화면이나 휴대전화를 머리 상자로, 화면 가운데를 입으로 한다.
- keep_clear: 말풍선이 가리면 안 되는 것(물건을 쥔 손, 가리키는 손끝, 이야기에 중요한 화면·서류)의 상자.
- feedback이 있으면 지난번 말풍선이 가린 부분을 keep_clear에 꼭 넣는다."""

BOX = {"type": "number"}
REGION_SCHEMA = {
    "type": "object",
    "properties": {
        "panels": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "characters": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string"},
                                "head_x0": BOX, "head_y0": BOX, "head_x1": BOX, "head_y1": BOX,
                                "face_x0": BOX, "face_y0": BOX, "face_x1": BOX, "face_y1": BOX,
                                "body_x0": BOX, "body_y0": BOX, "body_x1": BOX, "body_y1": BOX,
                                "mouth_x": BOX, "mouth_y": BOX,
                                "face_visible": {"type": "boolean"},
                            },
                            "required": ["name", "head_x0", "head_y0", "head_x1", "head_y1",
                                         "face_x0", "face_y0", "face_x1", "face_y1",
                                         "body_x0", "body_y0", "body_x1", "body_y1", "mouth_x", "mouth_y", "face_visible"],
                            "additionalProperties": False,
                        },
                    },
                    "keep_clear": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {"x0": BOX, "y0": BOX, "x1": BOX, "y1": BOX},
                            "required": ["x0", "y0", "x1", "y1"],
                            "additionalProperties": False,
                        },
                    },
                },
                "required": ["characters", "keep_clear"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["panels"],
    "additionalProperties": False,
}
FACE_LIMIT = 0.12  # 말풍선이 얼굴을 이보다 많이 가려야만 둘 수 있으면 그림을 다시 그린다


def pick_topic(news: dict, topic: int | None = None) -> dict:
    """웹툰 소재: 지정한 번호의 뉴스 → AI 추천 → 첫 번째 뉴스 순."""
    items = news.get("items", [])
    if topic and 1 <= topic <= len(items):
        item = items[topic - 1]
        return {"idea": "", **item}
    if news.get("webtoon_suggestion"):
        return news["webtoon_suggestion"]
    if items:
        return {"idea": "", **items[0]}
    raise RuntimeError("웹툰 소재로 쓸 뉴스가 없습니다.")


CLARITY_INSTRUCTIONS = """너는 이 4컷 웹툰을 처음 보는 50~60대 독자다. 원래 뉴스 기사는 읽지 않았다.
4컷 웹툰은 짧아서 모든 정보를 담을 수 없다. 자세한 정보(요금제, 날짜, 적용 대상, 기능의 세부 동작)가 없는 것은 문제가 아니다.
대본의 제목·부제·대사·마무리 두 줄·컷별 행동만 보고, 아래 큰 문제만 본다.
1. 다 읽고 나서 "아, 이런 얘기구나" 하고 요점 하나가 잡히지 않는다.
2. 무엇을 가리키는지 앞에서 나오지 않은 말('원문', '그거', '이번엔' 등)이나, 어른이 모를 영어·전문용어가 풀이 없이 나온다.
   클로드·챗GPT·제미나이·카카오톡처럼 잘 알려진 서비스 이름은 괜찮다.
3. 마무리 두 줄이 비유·말장난이라 뜻을 곰곰이 생각해야 한다.
4. 인물의 행동·소품이 대사와 어긋난다 (예: 화면 속 결과를 본다면서 갑자기 설명 없는 종이를 짚음).
5. 말풍선이 끊긴 말이라 무슨 뜻인지 모르겠다.
6. '오늘 새로 나온 것'이 주어졌는데, 제목·부제·대사 어디에도 그것의 이름이나 그것이 하는 일이 나오지 않아 어느 날에나 있을 법한 AI 이야기로만 읽힌다.
위 여섯 가지 중 하나라도 해당하면 clear는 false, 아니면 true. 사소한 아쉬움으로 false를 주지 않는다.
problems에는 꼭 고쳐야 할 것만 많아야 3개, 짧고 구체적으로 적는다. unclear_words에는 2번에 해당하는 말만 적는다."""

CLARITY_SCHEMA = {
    "type": "object",
    "properties": {
        "clear": {"type": "boolean"},
        "problems": {"type": "array", "items": {"type": "string"}},
        "unclear_words": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["clear", "problems", "unclear_words"],
    "additionalProperties": False,
}


def check_script(model: str, script: dict, new_thing: str = "") -> dict:
    """그리기 전에 '처음 보는 어른이 바로 이해하는지, 오늘의 새 소식이 드러나는지' 글로만 검사한다 (그림 값이 들지 않는다)."""
    lines = [f"오늘 새로 나온 것: {new_thing}"] if new_thing else []
    lines += [f"제목: {script['title']}", f"부제: {script['subtitle']}"]
    for number, panel in enumerate(script["panels"], 1):
        talk = " / ".join(f"{b['speaker']}: {b['text']}" for b in panel["bubbles"])
        lines.append(f"{number}컷 행동: {panel['acting']} | 대사: {talk}")
    lines.append(f"마무리: {script['closing_line1']} {script['closing_line2']}")
    return llm.ask_json(model, CLARITY_INSTRUCTIONS, "\n".join(lines), CLARITY_SCHEMA, "script_clarity", "low")


def write_script(model: str, source: dict, bible: dict, recent: str = "", check_model: str | None = None) -> dict:
    lines = [
        f"뉴스 제목: {source.get('title') or source.get('original_title')}",
        f"원제목: {source.get('original_title', '')}",
        f"요약: {source.get('summary', '')}",
        f"출처: {source.get('source', '')}",
    ]
    if source.get("new_thing"):
        lines.append(f"오늘 새로 나온 것: {source['new_thing']}")
    if source.get("snippet"):
        lines.append(f"기사 발췌: {source['snippet'][:400]}")
    body = fetch.article_text(source.get("link", ""))  # 본문이 있으면 새 기능이 실제로 하는 일을 더 정확히 그릴 수 있다
    if body:
        lines.append("기사 본문 일부 (사실 확인용. 여기 적힌 사실만 쓰고 문장을 그대로 옮기지 않는다):\n" + body)
    if source.get("idea"):
        lines.append(f"편집자의 4컷 아이디어: {source['idea']}")
    if recent:
        lines.append("최근 회차 (소재·역할·장소·결말을 겹치지 않게):\n" + recent)
    feedback: list[str] = []
    for attempt in range(1, 3):  # 이해하기 어려우면 그리기 전에 대본부터 한 번 다시 쓴다
        content = "\n".join(lines)
        if feedback:
            content += "\n\n지난 대본은 처음 보는 어른이 이해하기 어려웠다. 이 점을 고쳐 새로 쓴다:\n- " + "\n- ".join(feedback)
        script = llm.ask_json(model, script_instructions(bible), content, script_schema(bible), "webtoon_script", "low")
        if len(script["panels"]) != 4:
            raise RuntimeError(f"대본의 컷 수가 4개가 아닙니다: {len(script['panels'])}개")
        verdict = check_script(check_model or model, script, source.get("new_thing", ""))
        if verdict["clear"]:
            return script
        feedback = verdict["problems"][:3] + [f"설명 없이 나온 말: {word}" for word in verdict["unclear_words"][:3]]
        print(f"  대본이 이해하기 어려워 다시 씀 ({attempt}회차): {feedback}")
    return script  # 다시 써도 애매하면 마지막 대본으로 진행 (발행은 멈추지 않는다)


def _cast_in(script: dict, bible: dict) -> list[dict]:
    named = set()
    for panel in script["panels"]:
        named.update(panel["characters"])
        named.update(bubble["speaker"] for bubble in panel["bubbles"])
    return [cast for cast in bible["cast"] if any(cast["name"] in name or name in cast["name"] for name in named)]


def image_prompt(script: dict, feedback: list[str], bible: dict) -> str:
    """글자 없는 4컷 그림만 요청한다. 제목·말풍선·마무리 문구는 나중에 글꼴로 넣는다."""
    style, main, host = bible["style"], bible["main"], bible["host"]
    species = host["species_en"]
    locations = {loc["id"]: loc for loc in bible["locations"]}
    cast = _cast_in(script, bible)

    panels = []
    for number, panel in enumerate(script["panels"], 1):
        place = locations.get(panel["location"])
        where = f"Location: {place['name']} — {place['layout']} Light: {place['light']}" if place else "Location: as described."
        speakers = list(dict.fromkeys(bubble["speaker"] for bubble in panel["bubbles"]))
        if len(panel["bubbles"]) >= 2:  # 말풍선이 둘이면 위쪽 띠를 통째로 비워야 각자 머리 위에 하나씩 놓을 수 있다
            space = (f"this panel carries {len(panel['bubbles'])} speech bubbles. Keep the whole top 38% of the panel as plain empty background "
                     f"(wall, window or ceiling): every head, including the tips of long ears, stays below that band. "
                     f"Seat {' and '.join(speakers)} clearly apart, left and right, so each has empty background directly above the head; "
                     f"no faces, ears or hands in the band.")
        else:
            space = (f"leave a clearly empty background area (wall, window or ceiling, about 35% of the panel width "
                     f"and 40% of its height) right above or beside {', '.join(speakers)}'s head for a speech bubble, "
                     f"clear of long ears too; no faces or hands there.")
        panels.append(
            f"Panel {number} ({SHOT_EN[panel['shot']]}; {DENSITY_EN[panel['density']]}). {where}\n"
            f"  Acting: {_generic(panel['acting'])} Scene: {_generic(panel['scene'])}\n"
            f"  Bubble space: {space}"
        )
    cast_lines = "\n".join(f"- {c['name']} ({c['species']}): {c['look']}" for c in cast) or "- none"

    prompt = f"""Draw ONLY the artwork of a vertical 4-panel webtoon, with absolutely no text.
Reference images: the first is the main character sheet ({species}, called {host['short']} in the script), the second is the supporting cast model sheet. Match their character designs and soft drawing style exactly, and paint full warm background scenes.{'' if species == 'otter' else ' The cast sheet also shows an otter coworker in its top row: he is NOT in this episode, never draw the otter.'}
Style: {style['profile']} Shapes: {style['shape']} Lines: {style['line']} Color: {style['color']} Light: {style['light']} Background: {style['background']}

Main character ({species}, {host['short']}): keep identical in every panel: {'; '.join(main['fixed'])}.
Allowed changes: {'; '.join(main['allowed_variation'])}.
Never: {'; '.join(main['forbidden'])}.
Supporting characters (exactly as in the cast sheet, clearly different species and silhouette from the {species}):
{cast_lines}
No other characters at all: no background coworkers, extras or crowds, and no other animals. The office is quiet apart from the named characters.

Page layout: four panels stacked from top to bottom, each a full-width rectangle with a thin dark border and small side margins. Separate the panels with plain cream gutters about 24 pixels tall. Small plain cream margin above the first panel and below the last panel. Keep each location's fixed layout consistent between panels.
{chr(10).join(panels)}

No text anywhere: no speech bubbles, no captions, no title, no letters, no numbers, no signs, no logos, no watermarks. Phone, laptop and monitor screens and papers show only simple icons, blocks or lines; app icons are plain generic shapes (a speech bubble, a lock, a star), never any real app logo or company wordmark. Messy notes are wavy scribble lines only: no question marks, exclamation marks, arrows, numbers or other symbols on papers, notes or screens.
Device orientation (very important): a phone, tablet or laptop screen always faces the character who is using it. When a character sits or stands behind a device and faces the reader, the reader sees only the plain back of that device (a dark case, a camera lens or a small logo-free mark), never a screen. Show a screen to the reader only in an over-the-shoulder view from behind the user, or when a character deliberately turns the device toward someone. Show where each character looks and what their hands touch; hands and objects connect, nothing floats."""
    if feedback:
        prompt += "\n\nThe previous attempt had these problems. Fix them:\n- " + "\n- ".join(feedback)
    return prompt


def art_image_width(art: Path) -> int:
    from PIL import Image

    with Image.open(art) as image:
        return image.width


def detect_regions(model: str, art: Path, panels: list[tuple[int, int]], script: dict, feedback: list[str]) -> list[dict]:
    """컷마다 인물의 머리·몸·입 위치와 가리면 안 되는 곳을 표시받는다 (픽셀 좌표로 돌려줌)."""
    from PIL import Image

    image = Image.open(art).convert("RGB")
    width = image.width
    parts, crops = [], []
    for number, ((top, bottom), panel) in enumerate(zip(panels, script["panels"]), 1):
        crop_path = art.with_name(f"{art.stem}-panel{number}.jpg")
        image.crop((0, top, width, bottom)).save(crop_path, quality=85)
        crops.append(crop_path)
        names = ", ".join(dict.fromkeys(panel["characters"] + [b["speaker"] for b in panel["bubbles"]]))
        parts.append({"type": "input_text", "text": f"{number}컷 — 등장·말하는 인물: {names}"})
        parts.append(llm.image_part(crop_path))
    if feedback:
        parts.append({"type": "input_text", "text": "feedback (지난 말풍선 배치의 문제):\n- " + "\n- ".join(feedback)})
    data = llm.ask_json(model, REGION_INSTRUCTIONS, [{"role": "user", "content": parts}], REGION_SCHEMA, "panel_regions", "low")
    for crop_path in crops:
        crop_path.unlink(missing_ok=True)

    regions = []
    for (top, bottom), found in zip(panels, data["panels"] + [{"characters": [], "keep_clear": []}] * 4):
        h = bottom - top
        clamp = lambda value: min(max(float(value), 0.0), 1.0)  # noqa: E731
        heads = [{
            "name": c["name"],
            "box": (clamp(c["head_x0"]) * width, clamp(c["head_y0"]) * h, clamp(c["head_x1"]) * width, clamp(c["head_y1"]) * h),
            "body": (clamp(c["body_x0"]) * width, clamp(c["body_y0"]) * h, clamp(c["body_x1"]) * width, clamp(c["body_y1"]) * h),
            "face": (clamp(c["face_x0"]) * width, clamp(c["face_y0"]) * h, clamp(c["face_x1"]) * width, clamp(c["face_y1"]) * h),
            "mouth": (clamp(c["mouth_x"]) * width, clamp(c["mouth_y"]) * h),
            "face_visible": bool(c.get("face_visible", True)),
        } for c in found["characters"]]
        keep = [(clamp(k["x0"]) * width, clamp(k["y0"]) * h, clamp(k["x1"]) * width, clamp(k["y1"]) * h) for k in found["keep_clear"]]
        regions.append({"heads": heads, "keep_clear": keep})
    return regions


def layout_bubbles(width: int, panels: list[tuple[int, int]], script: dict, regions: list[dict],
                   lenient: bool = False) -> tuple[list, list[str]]:
    """표시된 위치로 말풍선 자리를 계산하고, 얼굴·중요한 소품을 가릴 수밖에 없는 컷을 알려 준다.

    lenient(마지막 시도)면 얼굴을 크게 가리는 경우만 문제로 본다 — 웹툰을 통째로 버리지 않기 위해.
    """
    layout, crowded = [], []
    for number, ((top, bottom), panel, region) in enumerate(zip(panels, script["panels"], regions), 1):
        bubbles = [(b["text"], b["speaker"]) for b in panel["bubbles"]]
        placed = lettering.place_bubbles(width, bottom - top, bubbles, region["heads"], region["keep_clear"])
        layout.append(placed)
        for bubble, spec in zip(panel["bubbles"], placed):
            if lenient:
                bad = spec["face_overlap"] > FACE_LIMIT * 2
            else:
                bad = (spec["face_overlap"] > FACE_LIMIT or spec.get("closer_to_other") or spec.get("tail_crosses")
                       or spec.get("clear_overlap", 0) > 0.45)
            if bad:
                crowded.append(f"Panel {number}: leave a clearly empty background area (about 35% of the panel width) "
                               f"above or beside {bubble['speaker']}'s head for a speech bubble; keep other heads away from it.")
    return layout, crowded


def review(model: str, image: Path, character: Path, script: dict, bible: dict, cast_sheet: Path | None = None) -> dict:
    cast = _cast_in(script, bible)
    cast_text = "\n".join(f"- {c['name']} ({c['species']}): {c['look']}" for c in cast) or "- 없음"
    speakers = []
    for number, panel in enumerate(script["panels"], 1):
        speakers += [f"{number}컷: {bubble['speaker']} — {bubble['text']}" for bubble in panel["bubbles"]]
    content = [{
        "role": "user",
        "content": [
            {"type": "input_text", "text": "말풍선과 화자:\n" + "\n".join(speakers) + "\n\n등장해야 하는 조연:\n" + cast_text},
            llm.image_part(image),
            llm.image_part(character),
        ],
    }]
    if cast and cast_sheet and cast_sheet.exists():  # 조연이 나오는 날만 세 번째로 조연 기준 시트를 붙인다
        content[0]["content"].append({"type": "input_text", "text": "세 번째 이미지는 조연 기준 시트다. 조연이 이 그림과 같은지 확인한다."})
        content[0]["content"].append(llm.image_part(cast_sheet))
    result = llm.ask_json(model, review_instructions(bible), content, REVIEW_SCHEMA, "webtoon_review", "low")
    result["art_ok"] = (
        result["panel_count"] == 4
        and not result["art_text"]
        and result["character_consistent"]
        and result["cast_distinct"]
        and not result["has_real_logo_or_person"]
        and not result["device_backwards"]
    )
    return result


def make_cast_sheet(project: Path, config: dict) -> Path:
    """조연 기준 시트를 한 번 그려 data/reference/cast-sheet.jpg 로 저장한다 (매일 웹툰의 참고 이미지용)."""
    settings, bible = config["webtoon"], load_bible(project)
    style, main = bible["style"], bible["main"]
    cast = "\n".join(
        f"- {c['species']} ({c['name']}): {c['look']} Personality: {c['personality']}" for c in bible["cast"]
    )
    prompt = f"""Create a character model sheet on a plain cream background, in exactly the same art style as the second reference image.
Style: {style['profile']} Shapes: {style['shape']} Lines: {style['line']} Color: {style['color']}

Top row: a height line-up of three full-body characters standing side by side, front view, neutral pose:
1. The otter office worker from the first reference image, unchanged ({'; '.join(main['fixed'])}).
2 and 3. These supporting office workers, clearly different species and silhouettes from the otter:
{cast}

Bottom row: for each supporting character only, a side view full body plus three head close-ups (neutral, excited, thoughtful), lined up under that character.

Keep every character's colors, clothes, glasses and proportions identical everywhere on the sheet. No text, no labels, no names, no logos, no background scenery."""
    references = [project / settings["references"][0], project / settings["style_reference"]]
    image = llm.draw(settings["image_model"], prompt, references, "1536x1024", "high")
    target = project / "data" / "reference" / "cast-sheet.jpg"
    target.write_bytes(image)
    print(f"조연 기준 시트 저장 → {target.relative_to(project)}")
    return target


def _og_crop(path: Path) -> list[int]:
    """카톡 썸네일에 쓸 윗부분(제목과 1~2컷) 영역."""
    from PIL import Image

    with Image.open(path) as image:
        width = image.width
    left, right = round(width * 0.2), round(width * 0.94)
    return [left, 0, right, round((right - left) * 570 / 520)]


def make(project: Path, config: dict, day: str, news: dict, topic: int | None = None, save: bool = True,
         script: dict | None = None, source: dict | None = None, note: str | None = None) -> dict:
    """웹툰을 만들어 data/webtoons에 저장하고 결과(성공 여부·시도·문제)를 돌려준다.

    1) 대본 → 2) 글자 없는 4컷 작화 → 3) 컷 찾기 → 4) 말풍선 자리 정하기 → 5) 글꼴로 식자 → 6) 검수.
    그림에 문제가 있으면 다시 그리고, 말풍선 위치만 문제면 그림은 두고 자리만 다시 정한다.
    script·source를 주면 대본은 그대로 두고 그림만 다시 그린다 (지난 웹툰 고치기).
    """
    from PIL import Image

    settings = config["webtoon"]
    source = source or pick_topic(news, topic)
    bible = load_bible(project, day)
    # 첫 번째 참고 그림은 그날 당번의 기준 그림, 나머지(조연 시트)는 config 그대로
    references = [project / bible["host"]["reference"]] + [project / path for path in settings["references"][1:]]
    cast_sheet = project / bible["cast_sheet"] if bible.get("cast_sheet") else None
    source_name = source.get("source", "")
    status = {
        "ok": False,
        "attempts": 0,
        "topic": source.get("title") or source.get("original_title"),
        "source": source_name,
        "problems": [],
        "made_at": datetime.now(KST).isoformat(timespec="minutes"),
    }

    script = script or write_script(settings["script_model"], source, bible, recent_episodes(project, day), settings["review_model"])
    status["title"] = script["title"]
    status["script"] = script  # 검수에서 떨어져도 대본은 남겨 둔다
    drafts = project / "data" / "drafts"
    drafts.mkdir(parents=True, exist_ok=True)
    feedback: list[str] = []
    page = None
    for attempt in range(1, settings["max_attempts"] + 1):
        status["attempts"] = attempt
        quality = settings["quality"] if attempt == 1 else settings["retry_quality"]
        print(f"  웹툰 작화 {attempt}차 시도 (화질 {quality}, 글자 없이)")
        art = drafts / f"{day}-try{attempt}-art.jpg"
        art.write_bytes(llm.draw(settings["image_model"], image_prompt(script, feedback, bible), references, settings["size"], quality))
        with Image.open(art) as art_image:
            panels = lettering.find_panels(art_image)
        if len(panels) != 4:
            feedback = [f"Panels must be four separate rectangles divided by clearly visible plain cream gutters (found {len(panels)})."]
            status["problems"] = feedback
            print(f"  컷 4개를 찾지 못함 ({len(panels)}개) → 다시 그림")
            continue

        lettered = lettering.merge_bubbles(script)  # 같은 사람이 연달아 하는 말은 한 말풍선에
        bubble_feedback: list[str] = []
        crowded: list[str] = []
        for layout_try in range(1, 3):  # 그림은 그대로 두고 말풍선 자리만 최대 2번 계산
            regions = detect_regions(settings["review_model"], art, panels, lettered, bubble_feedback)
            layout, crowded = layout_bubbles(art_image_width(art), panels, lettered, regions,
                                             lenient=attempt == settings["max_attempts"])
            if crowded:
                break
            page = drafts / f"{day}-try{attempt}.jpg"
            lettering.compose(art, page, lettered, layout, panels, note or NOTE, source_name)
            verdict = review(settings["review_model"], page, references[0], script, bible, cast_sheet)
            status["acting_notes"] = verdict["acting_notes"] + [f"엑스트라: {extra}" for extra in verdict["extras"]]
            bubble_feedback = verdict["bubble_issues"]
            if not verdict["art_ok"] or not bubble_feedback:
                break
            print(f"  말풍선 자리 다시 계산 {layout_try}회차: {bubble_feedback}")
        if crowded:  # 말풍선 둘 곳이 없는 그림 → 자리를 남기라고 다시 그린다
            feedback = crowded
            status["problems"] = crowded
            print(f"  말풍선 둘 빈 곳이 없음 → 다시 그림: {crowded}")
            continue
        status["bubble_issues"] = bubble_feedback
        if verdict["art_ok"]:
            status["problems"] = bubble_feedback
            break
        feedback = verdict["art_text"] + ([] if verdict["character_consistent"] else
               [f"The {bible['host']['species_en']} must match the character sheet: " + ("; ".join(verdict["character_notes"]) or "same face, fur and proportions in every panel")]) \
            + ([] if verdict["cast_distinct"] else ["Supporting characters must match the cast sheet: " + "; ".join(verdict["cast_notes"])]) \
            + ([f"Remove background extras: {'; '.join(verdict['extras'])}"] if verdict["extras"] else []) \
            + (["Remove anything that looks like a real logo or real person."] if verdict["has_real_logo_or_person"] else []) \
            + ([f"Device screens must face their user; from the reader's side show only the plain back of the device: {'; '.join(verdict['device_backwards'])}"]
               if verdict["device_backwards"] else [])
        status["problems"] = feedback
        print(f"  검수 미통과: {feedback}")
    else:
        print("  [안내] 검수를 통과한 웹툰이 없어 어제 웹툰을 유지합니다. 시도한 그림은 data/drafts/에 있습니다.")
        return status

    if not save:  # 시험 실행: 결과는 data/drafts/에만 남긴다
        status.update(ok=True, image=None, draft=page.name)
        print(f"  시험 실행 완료 → data/drafts/{page.name} (게시하지 않음)")
        return status

    path = project / "data" / "webtoons.json"
    webtoons = json.loads(path.read_text(encoding="utf-8"))
    for old in [toon for toon in webtoons if toon["date"] == day and toon.get("auto")]:
        (project / "data" / "webtoons" / old["image"]).unlink(missing_ok=True)  # 같은 날 다시 만들면 이전 그림 교체
    webtoons = [toon for toon in webtoons if not (toon["date"] == day and toon.get("auto"))]

    stamp = datetime.now(KST).strftime("%H%M%S")
    filename = f"{day}-{stamp}.jpg"
    target = project / "data" / "webtoons" / filename
    target.write_bytes(page.read_bytes())
    webtoons.append({
        "id": f"{day}-{stamp}",
        "date": day,
        "title": script["title"],
        "subtitle": script["subtitle"],
        "image": filename,
        "alt": script["alt"],
        "message": f"{script['closing_line1']} {script['closing_line2']}",
        "note": NOTE,
        "source_name": source_name,
        "source_url": source.get("link", ""),
        "og_crop": _og_crop(target),
        "auto": True,
        "lettering": "font",
        "script": script,
    })
    path.write_text(json.dumps(webtoons, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    status.update(ok=True, image=filename)
    print(f"  웹툰 완성 → data/webtoons/{filename} ({script['title']})")
    return status
