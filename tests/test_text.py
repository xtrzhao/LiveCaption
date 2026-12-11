"""Dependency-light tests for Chinese text clean-up and homophone repair.

Run from the project root:  python tests/test_text.py
Only needs pypinyin (the app dependency); no GPU, model or audio device.
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# The fixtures are Chinese but a CI console may use a legacy code page
# (cp1252 on English Windows).  Diagnostic prints must never be able to abort
# the run, so make the streams replace unencodable characters instead of
# raising UnicodeEncodeError.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(errors="backslashreplace")
        except Exception:  # pragma: no cover - exotic replacement streams
            pass

import lexicon  # noqa: E402


def test_prompt_and_lexicon_module_loads() -> None:
    prompt, hotwords = lexicon.make_prompt("zh", True)
    assert prompt == lexicon.STYLE_PROMPT_ZH
    assert hotwords == lexicon.HOTWORDS_ZH


def test_context_replacement_keeps_subject() -> None:
    """A homophone repair must fix the idiom without rewriting the subject."""
    text = "它这波操作简直是画蛇天足"
    fixed = lexicon.correct(text)
    print(f"      before: {text}  after: {fixed}")
    assert fixed == "它这波操作简直是画蛇添足", fixed


def test_pronoun_subject_is_never_swapped() -> None:
    """ta/ta/ta are homophones; the pronoun the speaker said must survive."""
    for pronoun in ("它", "他", "她"):
        text = f"{pronoun}这波操作简直是画蛇天足"
        assert lexicon.correct(text) == f"{pronoun}这波操作简直是画蛇添足", text
    # A real homophone repair mixed with a pronoun is still allowed: the
    # subject stays, only the misheard idiom is corrected.
    text = "它说这波操作真是摸名奇妙"
    assert lexicon.correct(text) == "它说这波操作真是莫名其妙", lexicon.correct(text)


def test_exact_phrase_mapping() -> None:
    assert lexicon.correct("这个工具可以补货电脑正在播放的声音。") == "这个工具可以捕获电脑正在播放的声音。"


def test_pinyin_repairs() -> None:
    assert lexicon.correct("这简直是化蛇天足。") == "这简直是画蛇添足。"
    assert lexicon.correct("真的绝绝紫，纯纯的显眼包。") == "真的绝绝子，纯纯的显眼包。"
    assert lexicon.correct("最后哪里横时变野。") == "最后哪里横尸遍野。"
    assert lexicon.correct("他这话真是摸名奇妙。") == "他这话真是莫名其妙。"


def test_correct_speech_is_untouched() -> None:
    for text in (
        "这个事儿吧，我靠，真的绝绝子。",
        "他这波操作简直是画蛇添足。",
        "这件事让人哭笑不得。",
        "我们明天再说吧。",
        "这是一个测试。",
        "家人们谁懂啊。",
        "显眼包一个。",
        "他走了。他不走吧？我躺。他会不会就在这里？收拾啊。",
        "它这波操作简直是画蛇添足。",
        "她这波操作简直是画蛇添足。",
    ):
        assert lexicon.correct(text) == text, text


def test_english_is_unchanged() -> None:
    text = "Hello, this is a test of the live caption tool."
    assert lexicon.correct(text) == text


def test_prompt_builder() -> None:
    assert lexicon.make_prompt("auto", True) == (None, None)
    assert lexicon.make_prompt("en", True) == (None, None)
    assert lexicon.make_prompt("zh", False) == (None, None)


def test_long_transcript_is_corrected_end_to_end() -> None:
    """Regression guard: long sentences are scanned to the very last character."""
    raw = (
        "嗯,这个事儿吧,真是让我哭笑不得他这波操作简直是画蛇天足,"
        "我都直接破防了家人们谁懂啊,这也太离谱了吧我靠,真的绝绝自,纯纯的显眼包"
    )
    fixed = lexicon.correct(raw)
    print(f"      corrected: {fixed}")
    assert "画蛇添足" in fixed, fixed
    assert "绝绝子" in fixed, fixed
    assert "绝绝自" not in fixed, fixed


def main() -> int:
    tests = [value for name, value in sorted(globals().items()) if name.startswith("test_") and callable(value)]
    failed = 0
    for test in tests:
        try:
            test()
            print(f"PASS  {test.__name__}")
        except AssertionError as exc:
            failed += 1
            print(f"FAIL  {test.__name__}: {exc}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
