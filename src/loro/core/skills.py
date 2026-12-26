"""What a mistake is about. That decides how it is practised."""

from enum import StrEnum

from loro.core.grading import Result

DICTATE = "dictate"


class Skill(StrEnum):
    """The values are shown to the user."""

    MEANING = "Meaning"
    SPELLING = "Spelling"
    ACCENTS = "Accents"
    CONJUGATION = "Conjugation"
    ARTICLES = "Gender and articles"
    AGREEMENT = "Plurals and agreement"
    SMALL_WORDS = "Small words"
    HEARING = "Hearing"


ABOUT = {
    Skill.MEANING: "The word itself was not there. You translate it.",
    Skill.SPELLING: "You knew the word. You type it.",
    Skill.ACCENTS: "Only the accent. You type the word.",
    Skill.CONJUGATION: "You knew the verb, but not this form. You practise the form.",
    Skill.ARTICLES: "el or la, un or una. You type the noun with its article.",
    Skill.AGREEMENT: "The right word with the wrong ending. You hear and type it in sentences.",
    Skill.SMALL_WORDS: "lo, la, a, de and the like. You practise them in sentences.",
    Skill.HEARING: "You heard another word. You hear it again, in other sentences.",
}
_SKILLS = {
    Result.WRONG_WORD: Skill.MEANING,
    Result.SPELLING: Skill.SPELLING,
    Result.ACCENT: Skill.ACCENTS,
    Result.FORM: Skill.CONJUGATION,
    Result.ARTICLE: Skill.ARTICLES,
    Result.AGREEMENT: Skill.AGREEMENT,
    Result.SMALL_WORD: Skill.SMALL_WORDS,
}


def kinds_for(source: str) -> dict[Skill, Result]:
    """What a mistake from there can be about, with the category it is saved as."""
    found = {skill_of(source, r): r for r in reversed(_SKILLS)}
    return {skill: found[skill] for skill in Skill if skill in found}


def skill_of(source: str, category: str) -> Skill:
    result = Result(category)
    if source == DICTATE and result in (Result.WRONG_WORD, Result.SMALL_WORD):
        return Skill.HEARING
    return _SKILLS[result]
