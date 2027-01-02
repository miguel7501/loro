"""The forms of a verb in each tense, and an explanation of how they are made."""

import csv
import re
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field, replace
from pathlib import Path

from loro.core.content import Phrase
from loro.core.language import later, tr

# (who, German)
PEOPLE = (
    ("yo", "ich"),
    ("tú", "du"),
    ("él, ella, usted", "er, sie, Sie"),
    ("nosotros", "wir"),
    ("vosotros", "ihr"),
    ("ellos, ustedes", "sie, Sie (Plural)"),
)
PRONOUNS = (
    ("yo",),
    ("tú",),
    ("él", "ella", "usted"),
    ("nosotros", "nosotras"),
    ("vosotros", "vosotras"),
    ("ellos", "ellas", "ustedes"),
)
ENDINGS = {
    "ar": ("o", "as", "a", "amos", "áis", "an"),
    "er": ("o", "es", "e", "emos", "éis", "en"),
    "ir": ("o", "es", "e", "imos", "ís", "en"),
}
REFLEXIVE = ("me", "te", "se", "nos", "os", "se")
PRESENT, PERFECT, PAST, IMPERFECT, FUTURE = "present", "perfect", "past", "imperfect", "future"
TENSES = {  # in the order in which they are taught
    PRESENT: later("Present"),
    PERFECT: later("Perfect"),
    PAST: later("Simple past"),
    IMPERFECT: later("Imperfect"),
    FUTURE: later("Future"),
}
_IN_A_SENTENCE = {
    PRESENT: later("present"),
    PERFECT: later("perfect"),
    PAST: later("simple past"),
    IMPERFECT: later("imperfect"),
    FUTURE: later("future"),
}
HAVE = ("he", "has", "ha", "hemos", "habéis", "han")
OTHER_ENDINGS = {
    (PAST, "ar"): ("é", "aste", "ó", "amos", "asteis", "aron"),
    (PAST, "er"): ("í", "iste", "ió", "imos", "isteis", "ieron"),
    (IMPERFECT, "ar"): ("aba", "abas", "aba", "ábamos", "abais", "aban"),
    (IMPERFECT, "er"): ("ía", "ías", "ía", "íamos", "íais", "ían"),
    (FUTURE, "ar"): ("é", "ás", "á", "emos", "éis", "án"),
}
SHORT_PAST = ("e", "iste", "o", "imos", "isteis", "ieron")  # of verbs with a stem of its own
BOOT = (0, 1, 2, 5)  # the forms whose stress falls on the stem

# What the general rules below do not explain
SPECIAL = {
    "ser": later(
        "This verb follows no pattern, so its six forms have to be learned one by one. It is worth it: ser is the most common verb of all. German sein and English to be are just as irregular (bin, bist, ist; am, are, is)."
    ),
    "estar": later(
        "Almost regular. Only yo is special: estoy, with -oy like soy, voy and doy. The stress is always on the ending, which is why estás, está and están need an accent."
    ),
    "ir": later(
        "The forms look nothing like ir. Think of a verb var with the endings of -ar verbs: vas, va, vamos, vais, van. Only yo is special: voy, like soy, estoy and doy. Vais has no accent because it is a single syllable."
    ),
    "dar": later(
        "The endings are those of any -ar verb. Only yo is special: doy, like soy, estoy and voy. Dais has no accent because it is a single syllable."
    ),
    "ver": later(
        "Regular, except that yo keeps an e: veo, not vo. Veis has no accent because it is a single syllable."
    ),
    "saber": later(
        "Only yo is irregular: sé, with an accent to tell it from the pronoun se. All other forms are regular."
    ),
    "oír": later(
        "Yo gets a g: oigo. In tú, él and ellos, the i between two vowels becomes a y: oyes, oye, oyen. Oímos keeps its accent so that o and i stay two syllables: o-í-mos."
    ),
    "haber": later(
        "Haber has no meaning of its own: together with a participle it builds the perfect, he comido, like German haben and English to have. The forms are short and have to be learned: he, has, ha, han. The h is silent. To own something is tener, and there is is hay."
    ),
    "oler": later(
        "The o becomes ue where the stress falls on it, and no Spanish word begins with ue, so an h goes in front: huelo, hueles, huele, huelen. It is silent. Olemos and oléis keep the o."
    ),
    "hay": later(
        "Hay has only this one form. It comes from the verb haber and means both there is and there are, like German es gibt: hay un bar, hay dos bares. So there is nothing to conjugate.\n\nHay introduces something new: hay un banco en la plaza. For something already known, use estar: el banco está en la plaza. A good test: with un, dos, mucho or no article, use hay; with el, la or mi, use estar."
    ),
}
SPECIAL_THEN = {
    (PAST, "ser"): later(
        "Ser and ir have the same simple past. The sentence tells which one it is: fue fácil, it was easy; fue al mercado, he went to the market."
    ),
    (PAST, "ir"): later(
        "Ir borrows the simple past of ser. A goal with a shows that it is ir: fui a la playa. None of the forms has an accent."
    ),
    (PAST, "dar"): later(
        "Dar takes the endings of an -er verb: di, diste, dio. Di and dio are a single syllable, so they need no accent."
    ),
    (PAST, "ver"): later("Regular, but vi and vio are a single syllable, so they need no accent."),
    (
        IMPERFECT,
        "ser",
    ): later(
        "One of only three irregular verbs in this tense: era, eras, era. Éramos has an accent."
    ),
    (
        IMPERFECT,
        "ir",
    ): later(
        "One of only three irregular verbs in this tense: iba, ibas, iba. Íbamos has an accent."
    ),
    (IMPERFECT, "ver"): later(
        "It keeps its e: veía, not vía. Only ser, ir and ver are irregular in this tense."
    ),
    (PERFECT, "hay"): later(
        "Ha habido is there has been and there have been: ha habido un problema."
    ),
    (PAST, "hay"): later("Hubo is there was, for something that happened: ayer hubo una fiesta."),
    (
        IMPERFECT,
        "hay",
    ): later("Había is there was and there were, for how things were: había mucha gente."),
    (FUTURE, "hay"): later("Habrá is there will be: mañana habrá una fiesta."),
}
HAY = {PERFECT: "ha habido", PAST: "hubo", IMPERFECT: "había", FUTURE: "habrá"}


def tense_name(tense: str) -> str:
    """Inside of a sentence."""
    return tr(_IN_A_SENTENCE[tense])


@dataclass(frozen=True)
class Sentence:
    verb: str
    form: str  # as it appears in the text, in lower case
    person: int  # index into PEOPLE
    phrase: Phrase
    simple: bool  # any other person fits as well, without further changes
    also: tuple[str, ...] = ()  # other right answers
    tense: str = PRESENT
    pronoun: str = ""  # the object pronouns, if the sentence is about them, such as "me lo"
    noun: str = ""  # what they stand for
    source: str = ""  # the sentence with the noun
    rule: str = ""  # if it is only for this one
    match: str = ""  # a word that has to match the noun, and how it is shown: bueno for buenas
    shown: str = ""


@dataclass(frozen=True)
class Verb:
    """A verb in one tense. The one in the present knows the others."""

    infinitive: str
    forms: tuple[str, ...]  # six, or a single one for hay
    sentences: tuple[Sentence, ...] = ()
    same: tuple[str, ...] = field(default=(), compare=False)  # verbs with the same pattern
    tense: str = PRESENT
    others: Mapping[str, "Verb"] = field(default_factory=dict, compare=False)  # other tenses

    def of(self, tense: str) -> "Verb | None":
        return self if tense == self.tense else self.others.get(tense)

    @property
    def reflexive(self) -> bool:
        return self.infinitive.endswith("se")

    @property
    def base(self) -> str:
        return self.infinitive.removesuffix("se")

    @property
    def group(self) -> str:
        return self.base[-2:].replace("í", "i")

    @property
    def stem(self) -> str:
        return self.base[:-2]

    @property
    def bare(self) -> tuple[str, ...]:
        """The forms without me, te, se."""
        return tuple(f.split(" ", 1)[1] if self.reflexive else f for f in self.forms)

    @property
    def regular(self) -> tuple[str, ...]:
        """What the forms would be if nothing were special."""
        if self.tense == PRESENT:
            return tuple(self.stem + e for e in ENDINGS[self.group])
        if self.tense == PERFECT:
            return tuple(f"{have} {self.stem}{self._participle}" for have in HAVE)
        return tuple(self._start + e for e in self._endings)

    @property
    def _participle(self) -> str:
        return "ado" if self.group == "ar" else "ido"

    @property
    def _start(self) -> str:
        """What the endings of a tense other than the present are added to."""
        return self.base.replace("í", "i") if self.tense == FUTURE else self.stem

    @property
    def _endings(self) -> tuple[str, ...]:
        group = "ar" if self.group == "ar" or self.tense == FUTURE else "er"
        return OTHER_ENDINGS[self.tense, group]

    @property
    def spelled(self) -> tuple[str, ...]:
        """The regular forms, written so that they sound right. Not for the present."""
        forms, stem = list(self.regular), self.stem
        vowel = stem[-1:] in ("a", "e", "o") and self.group != "ar"
        if self.tense == PERFECT and vowel:
            forms = [f"{have} {stem}ído" for have in HAVE]
        elif self.tense == PAST and vowel:
            forms = [stem + e for e in ("í", "íste", "yó", "ímos", "ísteis", "yeron")]
        elif self.tense == PAST and self.group == "ir" and re.search("(?<![gq])u$", stem):
            forms[2], forms[5] = f"{stem}yó", f"{stem}yeron"
        elif self.tense == PAST and self.group == "ar":
            for old, new in (("c", "qu"), ("g", "gu"), ("z", "c")):
                if stem.endswith(old):
                    forms[0] = f"{stem[: -len(old)]}{new}é"
        return tuple(forms)

    @property
    def change(self) -> tuple[str, str] | None:
        """A vowel change of the stem, such as ("e", "ie")."""
        if self.base in SPECIAL:
            return None
        ending = len(ENDINGS[self.group][5])
        changed = self.bare[5][:-ending]
        for old, new in (("e", "ie"), ("o", "ue"), ("u", "ue"), ("e", "i")):
            at = self.stem.rfind(old)
            if at >= 0 and changed == self.stem[:at] + new + self.stem[at + 1 :]:
                return old, new
        return None

    @property
    def expected_yo(self) -> str:
        """The yo form if only the vowel change applied."""
        return self.bare[5][: -len(ENDINGS[self.group][5])] + "o"

    @property
    def pattern(self) -> str:
        """Verbs with the same pattern are conjugated alike."""
        if self.base in SPECIAL:
            return self.infinitive
        a, b = self.expected_yo, self.bare[0]
        same = next((i for i, (x, y) in enumerate(zip(a, b, strict=False)) if x != y), len(a))
        yo = f"{a[same:]} {b[same:]}"  # such as "co zco"
        accent = "í" if "í" in self.bare[0] else ""
        return f"{self.group} {self.change} {yo} {accent} {self.reflexive}"

    def pieces(self, person: int) -> list[tuple[str, str]]:
        """The form cut into (text, kind): "stem", "ending" or "odd", which is unlike the rule."""
        form, bare = self.forms[person], self.bare[person]
        if len(self.forms) == 1:
            return [(form, "odd")]
        prefix = [(form[: -len(bare)], "ending")] if form != bare else []
        if self.tense != PRESENT:
            return prefix + self._other_pieces(person)
        ending = ENDINGS[self.group][person]
        if bare == self.regular[person]:
            return [*prefix, (self.stem, "stem"), (ending, "ending")]
        if bare.endswith(ending) and bare[: -len(ending)]:
            stem = bare[: -len(ending)]
            if self.change:
                old, new = self.change
                at = self.stem.rfind(old)
                if stem[:at] == self.stem[:at] and stem[at : at + len(new)] == new:
                    tail = stem[at + len(new) :]
                    kind = "stem" if tail == self.stem[at + 1 :] else "odd"
                    parts = [(stem[:at], "stem"), (new, "odd"), (tail, kind), (ending, "ending")]
                    return prefix + [p for p in parts if p[0]]
            return [*prefix, *_unlike(stem, self.stem), (ending, "ending")]
        return [*prefix, (bare, "odd")]

    def _other_pieces(self, person: int) -> list[tuple[str, str]]:
        bare = self.bare[person]
        if self.tense == PERFECT:
            have, _, done = bare.partition(" ")
            if bare == self.regular[person]:
                return [(f"{have} ", "ending"), (self.stem, "stem"), (self._participle, "ending")]
            return [(f"{have} ", "ending"), (done, "odd")]
        endings = [self._endings[person]]
        if self.tense == PAST and not self.bare[0].endswith(("é", "í")):
            endings.append(SHORT_PAST[person])
        for ending in endings:
            if bare.endswith(ending) and bare[: -len(ending)]:
                stem = bare[: -len(ending)]
                odd = self.tense == FUTURE and stem != self._start
                parts = [(stem, "odd")] if odd else _unlike(stem, self._start)
                return [*parts, (ending, "ending")]
        return [(bare, "odd")]

    @property
    def is_regular(self) -> bool:
        return len(self.forms) == len(PEOPLE) and self.bare == self.regular

    @property
    def is_irregular(self) -> bool:
        """More than a matter of spelling. In the present, that counts as well."""
        return not self.is_regular and (self.tense == PRESENT or self.bare != self.spelled)

    def explanation(self) -> list[tuple[str, str]]:
        """(heading, text) pairs: only what is special about this verb. The endings, leaving out
        yo, and how to build sentences are the same for every verb: see the grammar rules."""
        if self.tense != PRESENT:
            return [] if self.is_regular else self._what_is_special_then()
        if self.infinitive == "hay":
            return [(tr("Only one form"), tr(SPECIAL["hay"]))]
        parts = self._what_is_special()
        if self.same and not self.is_regular:
            parts.append((tr("Conjugated the same way"), ", ".join(self.same)))
        return parts

    def _what_is_special(self) -> list[tuple[str, str]]:
        parts = []
        b = self.bare
        if self.base in SPECIAL:
            parts.append((tr("What is special"), tr(SPECIAL[self.base])))
        if self.change:
            old, new = self.change
            boot = [b[i] for i in BOOT if i or b[0] == self.expected_yo]
            parts.append(
                (
                    tr("The vowel changes: {old} → {new}", old=old, new=new),
                    (
                        tr(
                            "The {old} becomes {new} where the stress falls on the stem: {boot}. With nosotros and vosotros the stress is on the ending, so the {old} stays: {b3}, {b4}.",
                            old=old,
                            new=new,
                            boot=", ".join(boot),
                            b3=b[3],
                            b4=b[4],
                        )
                    ),
                )
            )
        if self.base not in SPECIAL and b[0] != self.expected_yo:
            parts.append((tr("yo is special"), self._special_yo()))
        odd = [f for f, r in zip(b, self.regular, strict=True) if f != r]
        if self.base not in SPECIAL and not self.change and "í" not in b[0] and len(odd) > 1:
            parts.append(
                (
                    tr("Irregular forms"),
                    tr("These do not follow the rule: {odd}.", odd=", ".join(odd)),
                )
            )
        if "í" in b[0]:
            parts.append(
                (
                    tr("The accent"),
                    (
                        tr(
                            "The stress is on the i, not on the syllable before it: {stressed}. The "
                            "accent shows that. {nosotros} and {vosotros} do not need it.",
                            stressed=", ".join(b[i] for i in BOOT),
                            nosotros=b[3].capitalize(),
                            vosotros=b[4],
                        )
                    ),
                )
            )
        if self.reflexive:
            parts.append(
                (
                    tr("me, te, se"),
                    (
                        tr(
                            "The -se at the end of {infinitive} means oneself. It moves in front of the verb and changes with the person: me, te, se, nos, os, se. German has the same in ich setze mich, du setzt dich, but not always for the same verbs. With no: no {forms0}. After another verb it stays at the end: quiero {base}me.",
                            infinitive=self.infinitive,
                            forms0=self.forms[0],
                            base=self.base,
                        )
                    ),
                )
            )
        return parts

    def _what_is_special_then(self) -> list[tuple[str, str]]:
        """In another tense than the present."""
        if special := SPECIAL_THEN.get((self.tense, self.base)):
            return [(tr("What is special"), tr(special))]
        b, regular = self.bare, self.regular
        if self.tense == PERFECT:
            done, usual = b[0].split()[-1], regular[0].split()[-1]
            if not self.is_irregular:
                return [
                    (
                        tr("The accent"),
                        tr("It is {done}, with an accent, so that the i is heard.", done=done),
                    )
                ]
            return [
                (
                    tr("The participle is special"),
                    tr("It is {done}, not {usual}.", done=done, usual=usual),
                )
            ]
        if self.tense == FUTURE:
            stem = b[0][:-1]
            why = tr(
                "The endings are added to {stem}, not to {base}. All six forms use it.",
                stem=stem,
                base=self.base,
            )
            return [(tr("Another stem"), why)]
        if not self.is_irregular:
            if b[2].endswith("yó"):
                why = tr(
                    "Between two vowels the i becomes y: {b2}, {b5}. The others keep it: {b0}.",
                    b2=b[2],
                    b5=b[5],
                    b0=b[0],
                )
            else:
                why = tr(
                    "Only yo is written differently, {b0}, to keep the sound of {base}.",
                    b0=b[0],
                    base=self.base,
                )
            return [(tr("Only the spelling"), why)]
        if b[0] == regular[0]:
            why = tr(
                "Only él and ellos change their vowel: {b2}, {b5}. The others: {b0}, {b1}.",
                b2=b[2],
                b5=b[5],
                b0=b[0],
                b1=b[1],
            )
            return [(tr("The vowel changes"), why)]
        stem = b[0][:-1]
        why = tr(
            "The stem is {stem}-, and yo and él have no accent: {b0}, {b2}. The stress is on the stem there.",
            stem=stem,
            b0=b[0],
            b2=b[2],
        )
        if b[5].endswith("jeron"):
            why += tr(" After j, ellos has -eron: {b5}.", b5=b[5])
        if self.base == "hacer":
            why += tr(" Hizo has a z to keep the sound.")
        return [(tr("A stem of its own"), why)]

    def _special_yo(self) -> str:
        yo, rest = self.bare[0], ", ".join(self.bare[1:3])
        if yo.endswith("zco"):
            why = tr(
                "Most verbs in -cer and -cir do this: a z slips in before the c, and the c is pronounced k"
            )
        elif self.stem.endswith("g") and yo.endswith("jo"):
            why = tr("This is only spelling: before o, the ch sound of Bach is written j, not g")
        elif self.stem.endswith("gu"):
            why = tr(
                "This is only spelling: the u keeps the g hard before e and i, and before o it goes"
            )
        else:
            why = tr(
                "A small group of very common verbs has -go here: tengo, vengo, hago, pongo, salgo"
            )
        return tr(
            "It is {yo}, not {stem}o. {why}. The other forms do not have this: {rest}.",
            yo=yo,
            stem=self.stem,
            why=why,
            rest=rest,
        )


def _unlike(text: str, usual: str) -> list[tuple[str, str]]:
    """The text in pieces: "odd" where it differs from the usual one, else "stem"."""
    if text == usual:
        return [(text, "stem")]
    most = min(len(text), len(usual))
    start = next((i for i in range(most) if text[i] != usual[i]), most)
    end = next((i for i in range(most - start) if text[-1 - i] != usual[-1 - i]), most - start)
    parts = [
        (text[:start], "stem"),
        (text[start : len(text) - end], "odd"),
        (text[len(text) - end :], "stem"),
    ]
    return [p for p in parts if p[0]]


def find_form(text: str, forms: Sequence[str]) -> tuple[int, int, int] | None:
    """(person, start, end) of the form in the text."""
    for person, form in enumerate(forms):
        if m := re.search(rf"(?<!\w){re.escape(form)}(?!\w)", text, re.IGNORECASE):
            return person, m.start(), m.end()
    return None


def make_verb(
    infinitive: str, forms: Sequence[str], others: Mapping[str, Sequence[str]] | None = None
) -> Verb | None:
    """For a verb from elsewhere. None if the forms do not look like a present tense. Of the other
    tenses, those that do not look right are left out."""
    verb = Verb(infinitive, tuple(forms))
    if verb.group not in ENDINGS or not verb.stem or not _whole(verb):
        return None
    tenses = {t: Verb(infinitive, tuple(f), tense=t) for t, f in (others or {}).items()}
    good = {t: v for t, v in tenses.items() if t in TENSES and t != PRESENT and _whole(v)}
    return replace(verb, others=good)


def other_tenses(
    infinitive: str, participle: str, past: Sequence[str], future: str
) -> dict[str, tuple[str, ...]]:
    """From what can not be told by the infinitive. The future is that of yo. A tense whose part
    is missing is left out."""
    verb = Verb(infinitive, ())
    if verb.group not in ENDINGS:
        return {}
    tenses: dict[str, Sequence[str]] = {}
    if participle:
        tenses[PERFECT] = [f"{have} {participle.split()[-1]}" for have in HAVE]
    if len(past) == len(PEOPLE):
        tenses[PAST] = [f.split()[-1] for f in past]
    if verb.base not in ("prever", "entrever"):
        group = "ar" if verb.group == "ar" else "er"
        tenses[IMPERFECT] = [verb.stem + e for e in OTHER_ENDINGS[IMPERFECT, group]]
    if future.endswith("é"):
        stem = future.split()[-1][:-1]
        tenses[FUTURE] = [stem + e for e in OTHER_ENDINGS[FUTURE, "ar"]]
    if verb.reflexive:
        for tense, forms in tenses.items():
            tenses[tense] = [f"{me} {f}" for me, f in zip(REFLEXIVE, forms, strict=True)]
    return {tense: tuple(forms) for tense, forms in tenses.items()}


def _whole(verb: Verb) -> bool:
    if len(verb.forms) != len(PEOPLE) or not all(verb.forms):
        return False
    if verb.reflexive and not all(" " in f for f in verb.forms):
        return False
    with suppress(IndexError, ValueError):
        return all("".join(t for t, _ in verb.pieces(i)) == f for i, f in enumerate(verb.forms))
    return False


def _read(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE))


def load_verbs(folder: Path) -> dict[str, Verb]:
    people = ("yo", "tu", "el", "nosotros", "vosotros", "ellos")
    forms = {
        (r["verb"], r["tense"]): tuple(r[p] for p in people)
        for r in _read(folder / "verb_forms.tsv")
    }
    forms["hay", PRESENT] = ("hay",)
    forms |= {("hay", tense): (form,) for tense, form in HAY.items()}
    sentences: dict[tuple[str, str], list[Sentence]] = {key: [] for key in forms}
    present = [{**r, "tense": PRESENT} for r in _read(folder / "verb_sentences.tsv")]
    matching = [
        {**r, "tense": PRESENT, "swap": "", "rule": "agreement"}
        for r in _read(folder / "agreement_sentences.tsv")
    ]
    for r in present + matching + _read(folder / "tense_sentences.tsv"):
        key = r["verb"], r["tense"]
        found = find_form(r["es"], forms[key])
        if found is None:
            raise ValueError(f"no form of {key} in {r['es']!r}")
        person = found[0]
        if r["swap"] == "" and len(forms[key]) > 2 and forms[key][person] == forms[key][2]:
            person = 2  # yo is the same in the imperfect, and marked with "yo" in the file
        sentences[key].append(
            Sentence(
                verb=r["verb"],
                form=forms[key][person],
                person=person,
                phrase=Phrase(r["es"], r["de"], r["en"]),
                simple=r["swap"] == "y",
                also=(r["also"],) if r["also"] else (),
                tense=r["tense"],
                rule=r.get("rule") or "",
                noun=r.get("noun") or "",
                match=r.get("match") or "",
                shown=r.get("shown") or "",
            )
        )
    tables = {key: Verb(key[0], forms[key], tuple(sentences[key]), tense=key[1]) for key in forms}
    verbs = {name: verb for (name, tense), verb in tables.items() if tense == PRESENT}
    alike: dict[str, list[str]] = {}
    for v in verbs.values():
        alike.setdefault(v.pattern if v.infinitive != "hay" else "hay", []).append(v.infinitive)
    return {
        name: replace(
            v,
            same=tuple([o for o in alike[v.pattern if name != "hay" else "hay"] if o != name][:4]),
            others={t: tables[name, t] for t in TENSES if t != PRESENT},
        )
        for name, v in verbs.items()
    }
