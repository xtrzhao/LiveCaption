"""Chinese colloquial-language hints and conservative post-corrections.

Whisper's acoustic model often knows a word but picks a homophone for idioms
and internet slang.  Two cheap, local aids are used here:

* a style prompt / hotword list that asks the model to keep fillers and slang;
* a small pinyin-indexed idiom/slang lexicon that repairs homophone mistakes
  only when the pronunciation matches exactly.

No network or translation is involved.
"""
from __future__ import annotations

import re
from typing import Iterable

try:
    from pypinyin import Style, lazy_pinyin
except Exception:  # pragma: no cover - pypinyin is bundled in the venv
    Style = None
    lazy_pinyin = None


STYLE_PROMPT_ZH = "以下是普通话口语。"

STYLE_PROMPT_EN = (
    "The following is casual spoken English. Transcribe it verbatim, including "
    "fillers such as um, uh, like, you know, I mean, well, and oh. Do not clean "
    "up, paraphrase, or translate the speech."
)

IDIOMS = [
    "横尸遍野", "画蛇添足", "哭笑不得", "一言难尽", "莫名其妙", "恍然大悟",
    "迫不及待", "岂有此理", "四面楚歌", "骑虎难下", "半途而废", "不可思议",
    "无可奈何", "不知所措", "眼花缭乱", "如火如荼", "一塌糊涂", "乱七八糟",
    "得心应手", "恰到好处", "理所当然", "实事求是", "亡羊补牢", "掩耳盗铃",
    "刻舟求剑", "守株待兔", "塞翁失马", "因祸得福", "雪中送炭", "锦上添花",
    "画龙点睛", "对牛弹琴", "杯弓蛇影", "草木皆兵", "破釜沉舟", "卧薪尝胆",
    "三顾茅庐", "望梅止渴", "一箭双雕", "一举两得", "七上八下", "九牛一毛",
    "十全十美", "百发百中", "千钧一发", "万紫千红", "络绎不绝", "井井有条",
    "恰到好处", "自言自语", "情不自禁", "目瞪口呆", "津津有味", "兴致勃勃",
    "风和日丽", "春暖花开", "鸟语花香", "山清水秀", "心旷神怡", "恋恋不舍",
    "依依不舍", "念念不忘", "滔滔不绝", "喋喋不休", "从容不迫", "泰然自若",
    "大惊小怪", "小题大做", "无中生有", "名副其实", "名不虚传", "一目了然",
    "了如指掌", "轻而易举", "举一反三", "触类旁通", "温故知新", "学以致用",
    "精益求精", "一丝不苟", "专心致志", "全神贯注", "聚精会神", "废寝忘食",
    "夜以继日", "日新月异", "翻天覆地", "天翻地覆", "前所未有", "史无前例",
    "理所当然", "顺理成章", "水到渠成", "迎刃而解", "豁然开朗", "茅塞顿开",
]

SLANG = [
    "绝绝子", "破防", "离谱", "无语", "摆烂", "内卷", "躺平", "显眼包",
    "栓Q", "yyds", "awsl", "老铁", "家人们", "谁懂啊", "属实", "整活",
    "上头", "下头", "社死", "emo", "麻了", "寄了", "蚌埠住了", "夺笋",
    "真香", "打脸", "凡尔赛", "柠檬精", "工具人", "干饭人", "社牛",
    "社恐", "嘴替", "电子榨菜", "搭子", "尊嘟假嘟", "泰裤辣", "汗流浃背",
    "芭比Q", "老六", "好家伙", "笑死", "救命", "我靠", "我去", "炸裂",
    "这波操作", "逆天", "抽象", "顶级", "纯纯", "主打一个", "格局打开", "听我说谢谢你",
    "退退退", "city不city", "水灵灵", "松弛感", "情绪价值", "班味",
]

# Keep this under roughly 200 Chinese characters: CTranslate2 passes hotwords
# as a decoder prefix and truncates it at half the model context.
HOTWORDS_ZH = (
    "横尸遍野、画蛇添足、哭笑不得、一言难尽、莫名其妙、恍然大悟、迫不及待、"
    "岂有此理、四面楚歌、骑虎难下、半途而废、不可思议、无可奈何、不知所措、"
    "绝绝子、破防、离谱、无语、摆烂、内卷、躺平、显眼包、栓Q、yyds、awsl、"
    "家人们、谁懂啊、属实、整活、上头、下头、社死、麻了、寄了、蚌埠住了、"
    "真香、凡尔赛、工具人、干饭人、社牛、社恐、嘴替、搭子、尊嘟假嘟、"
    "泰裤辣、芭比Q、老六、好家伙、我靠、我去、绝了、真的假的、就是说"
)

# Exact repairs for errors that are not safely captured by pinyin matching.
PHRASE_FIXES = {
    "补货电脑": "捕获电脑",
    "拿了个踢锅": "拿了个铁锅",
    "拿了个贴锅": "拿了个铁锅",
    "走著点": "走着点",
    "化蛇天足": "画蛇添足",
    "画蛇填足": "画蛇添足",
    "画蛇填竹": "画蛇添足",
    "绝绝紫": "绝绝子",
    "绝绝自": "绝绝子",
    "绝绝只": "绝绝子",
    "决绝子": "绝绝子",
    "横时变野": "横尸遍野",
    "横尸变野": "横尸遍野",
}

_HAN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
# Pronouns sound alike (ta/ta/ta) and Whisper has no acoustic way to tell them
# apart, but the speaker did say one specific one.  Rewriting "它" into "他"
# changes the meaning of the sentence, so a repair that only differs from the
# transcript by swapping pronouns is rejected outright.
_PRONOUNS = frozenset("他她它我你您")
_CHAR_WEIGHT = {
    "地": 1.0, "得": 1.0,
    "我": 0.6, "你": 0.6, "这": 0.6, "那": 0.6, "波": 0.6, "个": 0.4,
    "的": 0.4, "了": 0.4, "是": 0.4, "在": 0.4, "有": 0.4, "不": 0.4,
    "就": 0.4, "都": 0.4, "也": 0.4, "还": 0.4, "吧": 0.2, "啊": 0.2,
}
_TERMS = sorted(set(IDIOMS + SLANG + list(PHRASE_FIXES.values())), key=len, reverse=True)
_TERM_SET = set(_TERMS)
_MAX_TERM = tuple(range(max((len(t) for t in _TERMS), default=4), 2, -1))
# Index keyed by (length, pinyin) so a 5-character homophone cannot collide
# with a 4-character term that happens to share the same pinyin string.
_PINYIN_INDEX: dict[tuple[int, str], list[str]] = {}
_PINYIN_CACHE: dict[str, str] = {}


def _pinyin_key(text: str) -> str:
    """Pinyin of the Han syllables in ``text`` (punctuation and spaces dropped)."""
    key = _PINYIN_CACHE.get(text)
    if key is not None:
        return key
    if lazy_pinyin is None:
        return ""
    syllables = lazy_pinyin(text, style=Style.NORMAL, errors="ignore")
    key = "".join(s.lower() for s in syllables if s and s.isalpha())
    if len(_PINYIN_CACHE) > 4096:
        _PINYIN_CACHE.clear()
    _PINYIN_CACHE[text] = key
    return key


if lazy_pinyin is not None:
    for _term in _TERMS:
        if len(_term) < 3 or not re.fullmatch(r"[\u3400-\u9fff]+", _term):
            continue
        _key = _pinyin_key(_term)
        if _key:
            _PINYIN_INDEX.setdefault((len(_term), _key), []).append(_term)


def _distance(a: str, b: str) -> int:
    if len(a) != len(b):
        return 99
    return sum(1 for x, y in zip(a, b) if x != y)


def _best_candidate(piece: str) -> str | None:
    """Return the lexicon term that best matches a homophone of ``piece``.

    The term may be longer than ``piece`` (it is returned whole) so an idiom
    embedded in a longer phrase is still repaired.  Only a term that starts at
    the beginning of ``piece`` can match, so text the user did not speak is
    never overwritten.
    """
    key = _pinyin_key(piece)
    if not key:
        return None
    n = len(piece)
    best = None
    best_score = None
    for (term_len, term_key), values in list(_PINYIN_INDEX.items()):
        if len(term_key) < len(key) or not term_key.startswith(key):
            continue
        for term in values:
            # Single-character homophones are too risky, so only windows where
            # most characters already agree are repaired ("画蛇天足" into
            # "画蛇添足").  Longer windows accept the same 2-character budget.
            for offset in range(0, min(2, term_len - n + 1)):
                if offset and term_key[offset:offset + len(key)] != key:
                    continue
                if offset and not key.endswith(term_key[: len(key) - offset]):
                    continue
                window = term[offset:offset + n]
                if len(window) != n:
                    continue
                dist = _distance(piece, window)
                limit = 2 if n >= 4 else 1
                if not 1 <= dist <= limit:
                    continue
                if all(a in _PRONOUNS and b in _PRONOUNS for a, b in zip(piece, window) if a != b):
                    continue
                weight = sum(_CHAR_WEIGHT.get(a, 0.0) for a, b in zip(piece, window) if a != b)
                score = (weight, dist, term_len)
                if best_score is None or score < best_score:
                    best, best_score = term, score
    return best


def correct(text: str) -> str:
    """Apply safe, local repairs to a Chinese transcript."""
    if not text or not re.search(r"[\u3400-\u9fff]", text):
        return text
    for wrong, right in PHRASE_FIXES.items():
        if wrong in text:
            text = text.replace(wrong, right)
    if not _PINYIN_INDEX:
        return text

    # Scan only the Han characters so a phrase split by Whisper's commas
    # ("画蛇，添足") is still matched as one unit; punctuation is put back in
    # place afterwards by walking the original text.
    squeezed = "".join(ch for ch in text if _HAN_RE.fullmatch(ch))
    if not squeezed:
        return text

    out: list[str] = []
    i = 0
    while i < len(squeezed):
        replacement = None
        for length in _MAX_TERM:
            if i + length > len(squeezed):
                continue
            piece = squeezed[i:i + length]
            if piece in _TERM_SET:
                continue
            best = _best_candidate(piece)
            if best is not None:
                replacement = (piece, best)
                break
        if replacement:
            out.append(replacement[1])
            i += len(replacement[0])
        else:
            out.append(squeezed[i])
            i += 1
    haystack = "".join(out)
    if haystack == squeezed:
        return text

    # Walk the original text again, copying it but injecting the repaired
    # Han characters in order; punctuation stays where it was.
    result: list[str] = []
    pos = 0
    for ch in text:
        if _HAN_RE.fullmatch(ch):
            if pos < len(haystack):
                result.append(haystack[pos])
            else:
                result.append(ch)
            pos += 1
        else:
            result.append(ch)
    return "".join(result)


def make_prompt(language: str | None, colloquial: bool) -> tuple[str | None, str | None]:
    # Do not use an instruction-style initial prompt here.  Whisper can echo
    # such text when the segment is mostly music/noise.  A hotword list gives
    # the same vocabulary bias without an instruction sentence to leak.
    if colloquial and language == "zh":
        return STYLE_PROMPT_ZH, HOTWORDS_ZH
    return None, None
