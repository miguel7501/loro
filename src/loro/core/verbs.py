"""Present tense: the forms of a verb, and an explanation of how they are made."""

import csv
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from loro.core.content import Phrase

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
BOOT = (0, 1, 2, 5)  # the forms whose stress falls on the stem

# What the general rules below do not explain
SPECIAL = {
    "ser": "This verb follows no pattern, so its six forms have to be learned one by one. It is "
    "worth it: ser is the most common verb of all. German sein and English to be are just as "
    "irregular (bin, bist, ist; am, are, is).",
    "estar": "Almost regular. Only yo is special: estoy, with -oy like soy, voy and doy. The stress "
    "is always on the ending, which is why estás, está and están need an accent.",
    "ir": "The forms look nothing like ir. Think of a verb var with the endings of -ar verbs: vas, "
    "va, vamos, vais, van. Only yo is special: voy, like soy, estoy and doy. Vais has no accent "
    "because it is a single syllable.",
    "dar": "The endings are those of any -ar verb. Only yo is special: doy, like soy, estoy and "
    "voy. Dais has no accent because it is a single syllable.",
    "ver": "Regular, except that yo keeps an e: veo, not vo. Veis has no accent because it is a "
    "single syllable.",
    "saber": "Only yo is irregular: sé, with an accent to tell it from the pronoun se. All other "
    "forms are regular.",
    "oír": "Yo gets a g: oigo. In tú, él and ellos, the i between two vowels becomes a y: oyes, "
    "oye, oyen. Oímos keeps its accent so that o and i stay two syllables: o-í-mos.",
    "hay": "Hay has only this one form. It comes from the verb haber and means both there is and "
    "there are, like German es gibt: hay un bar, hay dos bares. So there is nothing to "
    "conjugate.\n\nHay introduces something new: hay un banco en la plaza. For something already "
    "known, use estar: el banco está en la plaza. A good test: with un, dos, mucho or no article, "
    "use hay; with el, la or mi, use estar.",
}


@dataclass(frozen=True)
class Sentence:
    verb: str
    form: str  # as it appears in the text, in lower case
    person: int  # index into PEOPLE
    phrase: Phrase
    simple: bool  # any other person fits as well, without further changes
    also: tuple[str, ...] = ()  # other right answers


@dataclass(frozen=True)
class Verb:
    infinitive: str
    forms: tuple[str, ...]  # six, or a single one for hay
    sentences: tuple[Sentence, ...] = ()
    same: tuple[str, ...] = field(default=(), compare=False)  # verbs with the same pattern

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
        return tuple(f.split()[-1] for f in self.forms)

    @property
    def regular(self) -> tuple[str, ...]:
        """What the forms would be if nothing were special."""
        return tuple(self.stem + e for e in ENDINGS[self.group])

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
            start = 0
            while start < min(len(stem), len(self.stem)) and stem[start] == self.stem[start]:
                start += 1
            end = 0
            while (
                end < min(len(stem), len(self.stem)) - start
                and stem[-1 - end] == self.stem[-1 - end]
            ):
                end += 1
            parts = [
                (stem[:start], "stem"),
                (stem[start : len(stem) - end], "odd"),
                (stem[len(stem) - end :], "stem"),
                (ending, "ending"),
            ]
            return prefix + [p for p in parts if p[0]]
        return [*prefix, (bare, "odd")]

    def explanation(self) -> list[tuple[str, str]]:
        """(heading, text) pairs."""
        if self.infinitive == "hay":
            return [("Only one form", SPECIAL["hay"])]
        return [
            ("How it is built", self._how_built()),
            *self._what_is_special(),
            ("Who is it?", self._who()),
            ("Building sentences", self._sentences()),
        ]

    def _how_built(self) -> str:
        endings = ", ".join(f"-{e}" for e in ENDINGS[self.group])
        text = (
            f"Verbs ending in -{self.group} take the endings {endings}. Drop -{self.group} from "
            f"{self.base} and the stem is left: {self.stem}-. Then add the ending for the person."
        )
        if self.base in ("ser", "ir"):
            return SPECIAL[self.base]
        if self.bare == self.regular:
            text += (
                f" This verb is regular, so nothing else changes: {self.stem} + "
                f"{ENDINGS[self.group][0]} = {self.bare[0]}, {self.stem} + "
                f"{ENDINGS[self.group][3]} = {self.bare[3]}."
            )
        if self.group == "ir":
            text += (
                " The -ir endings are those of -er verbs, except for two: -imos and -ís instead of "
                "-emos and -éis."
            )
        if self.same:
            text += f" Conjugated the same way: {', '.join(self.same)}."
        return text

    def _what_is_special(self) -> list[tuple[str, str]]:
        parts = []
        b = self.bare
        if self.base in SPECIAL and self.base not in ("ser", "ir"):
            parts.append(("What is special", SPECIAL[self.base]))
        if self.change:
            old, new = self.change
            boot = [b[i] for i in BOOT if i or b[0] == self.expected_yo]
            parts.append(
                (
                    f"The vowel changes: {old} → {new}",
                    (
                        f"The {old} becomes {new} where the stress falls on the stem: "
                        f"{', '.join(boot)}. With nosotros and vosotros the stress is on the ending, so "
                        f"the {old} stays: {b[3]}, {b[4]}. German does something similar in ich gebe, du "
                        "gibst, only for other persons."
                    ),
                )
            )
        if self.base not in SPECIAL and b[0] != self.expected_yo:
            parts.append(("yo is special", self._special_yo()))
        odd = [f for f, r in zip(b, self.regular, strict=True) if f != r]
        if self.base not in SPECIAL and not self.change and "í" not in b[0] and len(odd) > 1:
            parts.append(("Irregular forms", f"These do not follow the rule: {', '.join(odd)}."))
        if "í" in b[0]:
            parts.append(
                (
                    "The accent",
                    (
                        f"The stress is on the i, not on the syllable before it: {b[0]}, {b[1]}, {b[2]}, "
                        f"{b[5]}. The accent shows that. {b[3].capitalize()} and {b[4]} do not need it."
                    ),
                )
            )
        if self.reflexive:
            parts.append(
                (
                    "me, te, se",
                    (
                        f"The -se at the end of {self.infinitive} means oneself. It moves in front of the "
                        "verb and changes with the person: me, te, se, nos, os, se. German has the same "
                        "in ich setze mich, du setzt dich, but not always for the same verbs. With no: "
                        f"no {self.forms[0]}. After another verb it stays at the end: quiero "
                        f"{self.base}me."
                    ),
                )
            )
        return parts

    def _special_yo(self) -> str:
        yo, rest = self.bare[0], ", ".join(self.bare[1:3])
        if yo.endswith("zco"):
            why = (
                "Most verbs in -cer and -cir do this: a z slips in before the c, and the c is "
                "pronounced k"
            )
        elif self.stem.endswith("g") and yo.endswith("jo"):
            why = "This is only spelling: before o, the ch sound of Bach is written j, not g"
        elif self.stem.endswith("gu"):
            why = (
                "This is only spelling: the u keeps the g hard before e and i, and before o it goes"
            )
        else:
            why = (
                "A small group of very common verbs has -go here: tengo, vengo, hago, pongo, salgo"
            )
        return f"It is {yo}, not {self.stem}o. {why}. The other forms do not have this: {rest}."

    def _who(self) -> str:
        b = self.forms
        return (
            f"The ending already says who it is, so Spanish usually leaves out yo, tú and the "
            f"others: {b[0]} is a complete I-form by itself. Say {PEOPLE[0][0]} {b[0]} only for contrast. "
            f"Usted, the polite Sie to one person, takes the same form as él: usted {b[2]}. "
            f"Ustedes, to several people, goes with ellos: ustedes {b[5]}. Vosotros is ihr, used all "
            "the time in Spain."
        )

    def _sentences(self) -> str:
        b = self.forms
        text = (
            f"No goes directly before the verb: no {b[0]}. A question keeps the same words, only the "
            f"voice goes up: ¿{b[1]}...? There is nothing like the English do. "
        )
        if self.infinitive in ("ser", "estar", "poder", "querer", "ir", "parecer", "nacer"):
            return text.strip()
        if self.reflexive:
            return text.strip()
        return text + (
            f"After another verb it stays {self.infinitive}: quiero {self.infinitive} (ich "
            f"will ...), voy a {self.infinitive} (ich werde ...). Unlike in German, the two verbs "
            "stay together."
        )


def find_form(text: str, forms: Sequence[str]) -> tuple[int, int, int] | None:
    """(person, start, end) of the form in the text."""
    for person, form in enumerate(forms):
        if m := re.search(rf"(?<!\w){re.escape(form)}(?!\w)", text, re.IGNORECASE):
            return person, m.start(), m.end()
    return None


def make_verb(infinitive: str, forms: Sequence[str]) -> Verb | None:
    """For a verb from elsewhere. None if the forms do not look like a present tense."""
    verb = Verb(infinitive, tuple(forms))
    if len(forms) != len(PEOPLE) or not all(forms) or verb.group not in ENDINGS or not verb.stem:
        return None
    if not all("".join(t for t, _ in verb.pieces(i)) == f for i, f in enumerate(forms)):
        return None
    return verb


def load_verbs(folder: Path) -> dict[str, Verb]:
    with (folder / "verb_forms.tsv").open(encoding="utf-8", newline="") as f:
        forms = {r[0]: tuple(r[1:]) for r in list(csv.reader(f, delimiter="\t"))[1:]}
    forms["hay"] = ("hay",)
    sentences: dict[str, list[Sentence]] = {v: [] for v in forms}
    with (folder / "verb_sentences.tsv").open(encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE):
            found = find_form(r["es"], forms[r["verb"]])
            if found is None:
                raise ValueError(f"no form of {r['verb']} in {r['es']!r}")
            sentences[r["verb"]].append(
                Sentence(
                    verb=r["verb"],
                    form=forms[r["verb"]][found[0]],
                    person=found[0],
                    phrase=Phrase(r["es"], r["de"], r["en"]),
                    simple=r["swap"] == "y",
                    also=(r["also"],) if r["also"] else (),
                )
            )
    verbs = {v: Verb(v, forms[v], tuple(sentences[v])) for v in forms}
    alike: dict[str, list[str]] = {}
    for v in verbs.values():
        alike.setdefault(v.pattern if v.infinitive != "hay" else "hay", []).append(v.infinitive)
    return {
        name: Verb(
            v.infinitive,
            v.forms,
            v.sentences,
            tuple([o for o in alike[v.pattern if name != "hay" else "hay"] if o != name][:4]),
        )
        for name, v in verbs.items()
    }
