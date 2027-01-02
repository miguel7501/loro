"""Extra instructions for small models on this machine, which need more help than Claude. They
come after the instructions in ask.py and translate.py. tools/compare_models.py shows whether a
change here helps."""

from loro.core.in_german import told

# The jobs, as Call.job
QUESTION, CORRECT, TRANSLATE = "question", "correct", "translate"
NEW_WORD, NEW_SENTENCE, CHANGE = "new word", "new sentence", "change"
EXPLAIN, WISH = "explain", "wish"
MEMORY = "memory aid"  # without any: they are about other things

CHECK = "CHECK:"  # a line for the model itself, which the learner does not see

_BASICS = """\
Basics to rely on. Do not say anything that contradicts them:
- estar: where someone or something is, and how they are at the moment. ser: who or what they are, \
origin, job, character, time.
- gustar, doler, encantar and faltar: the thing is the subject and the verb agrees with it, the \
person is me, te, le, nos, os, les. German gefallen and wehtun work the same way. Never call the thing the object.
- tener, not ser or estar, with hambre, sed, frío, calor, sueño, miedo, prisa, razón and age. \
German mostly has haben there, too.
- Irregular verbs: estar (estoy, estás, está, estamos, estáis, están), ser, ir, dar, tener, venir, \
hacer, poner, salir, decir, saber, ver. In the yo form only soy, estoy, voy and doy end in -oy.
- A feminine noun that begins with a stressed a sound has el and un directly before it, only in \
the singular. It stays feminine: its adjectives, esta, and las in the plural.
- A pronoun follows the noun of its own language: lo and la the Spanish noun, ihn, sie and es the \
German one. They often differ, and that is right.
- para: purpose, goal, recipient, deadline. por: cause, exchange, way through, por teléfono. \
Transport is en: en tren.
- Sounds in Spain: z, and c before e and i, is English th in think, never a d. j, and g before e and \
i, is German ch in Bach. ll and y are like German j. h is silent. b and v sound the same. ñ is nj."""

_QUESTION = f"""


Most important for you:
- Your first line begins with {CHECK} and is hidden from the learner. In English and in at most 30 \
words, say what the facts and the card tell about the word in question. End it with CARD RIGHT, \
CARD WRONG or, if they do not doubt the card, NO DOUBT. The facts win against the learner. Then \
begin a new line with the answer, and make it fit the check.
- After CARD RIGHT, the answer begins with "The card is right" or "Die Karte stimmt" and the \
reason. Never write "you are right" then.
- Examples are other sentences than the one on the card. Never write a second translation of the \
card's own sentence.
- If the card is NOT ANSWERED YET and they want a hint, pass on exactly the ready one. Without a \
ready one, give one or two sentences on what to think about, and no example sentences. Unless they \
ask for the solution, never write the solution, any form of it, how it is spelled or \
a line with ADD.
- Write correct German: der, die, das as in the facts, Annas Haus without an apostrophe.
- At most three sentences before the examples. Better one true sentence than three doubtful ones: \
no comparisons, exceptions or rules that are not in the facts or the basics below. Describe a sound \
only with the words of the list below.

{_BASICS}"""

_CORRECT = """


Most important for you:
- check: name the Spanish noun or verb with its German meaning from the facts. If the card names a \
German noun in brackets, that noun is meant, and its gender decides: der ihn, die sie, das es. The \
facts win against the learner.
- After check comes one more field, card: "right", "unclear" or "wrong". Then reply.
- right: the reply begins with "Die Karte ist richtig" or "The card is right" and says why. No other \
field follows.
- unclear: give the translation again with a short remark in brackets.
- wrong: give the field with the mistake as one correct text in its own language. Always give it, \
a reply alone changes nothing. Never write an explanation into de or en, they are translations.
- The note is in English and says only what the facts support.
- Talk to the learner directly, as "du" or "you". Do not mention rules that are not needed here.

Examples:
Card "Lo leo. = Ich lese ihn. (das Buch)", learner: "Stimmt das?"
{"check": "el libro is das Buch, which is neuter, so it has to be es.", "card": "wrong", "reply": \
"Nein, das Buch ist sächlich, also heißt es im Deutschen es.", "de": "Ich lese es. (das Buch)"}
Card "La leo. = Ich lese ihn. (der Roman)", learner: "la is feminine, so it must be sie"
{"check": "la novela is der Roman, which is masculine, so ihn is right.", "card": "right", "reply": \
"The card is right: la follows the Spanish la novela, ihn follows the German der Roman."}"""

_WISH = f"""{_CORRECT}
Card "el coche = das Auto = the car", learner: "Schreib noch Wagen dazu"
{{"check": "el coche is das Auto or der Wagen, both are right.", "card": "wish", "reply": "Ich habe \
der Wagen ergänzt.", "de": "das Auto, der Wagen"}}

- card can also be "wish": the learner does not doubt the card but wants something added or put \
differently. Give the changed field with its complete new text. en, de and note are different \
fields: another English translation goes into en.
- A field holds only its final text. If a sentence in it is wrong, leave it out and write a new one \
from the facts. Never put remarks to yourself into it."""

_SENTENCE_NOTE = """\
- note: one short sentence, never empty. Either name the verb form, like "Viajamos is the nosotros \
form of viajar.", or, if German says it differently, translate word for word, like "Word for word: \
I have twenty years." Nothing else: no rules, exceptions, endings, accents or other words."""

_WORD_NOTE = """\
- note: one short sentence, never empty: a frequent expression with the word and its translation, \
like "Often in viajar en tren, to travel by train." Translate the expression exactly. Nothing \
else: no related words, rules, spelling, irregular forms, gender, origins or diminutives."""

_ALSO = """\
- also: only the same sentence without yo, tú, nosotros or vosotros, in another natural word \
order, or with another word that means exactly the same and is as common. Every noun stays as it is: \
"Mi hermana lee" never becomes "Ella lee", and los perros never las perras or el perro. Every word \
such as mucho stays, nothing is added, and irse does not become ir. One or two are enough, or none."""

_TRANSLATE = f"""


Most important for you:
- german: every noun begins with a capital letter, also if the learner did not write it like that.
- Copy the kind of sentence: a German question is a Spanish question with ¿ and ?, in all fields.
- ihr is always vosotros (tenéis, podéis, venís), never ustedes. du is always tú.
- gestern, letzte Woche, letztes Jahr: German uses the Perfekt, Spanish the pretérito indefinido. \
"Ich habe gestern Brot gekauft" is "Ayer compré pan", never "he comprado".
{_ALSO}
{_SENTENCE_NOTE}
- The note of an entry of new, and the note for a single word, is of this kind instead:
{_WORD_NOTE}
- words: nouns always with el or la: el gato, not gato.
- The six forms are yo, tú, él, nosotros, vosotros, ellos. The vosotros forms end in -áis, -éis or \
-ís: habláis, perdéis, dormís.

{_BASICS}"""

_WORD = f"""


Most important for you:
{_WORD_NOTE}
- The six forms are yo, tú, él, nosotros, vosotros, ellos. The vosotros forms end in -áis, -éis or \
-ís.
- The example sentence contains the word itself or one of its forms."""

_SENTENCE = f"""


Most important for you:
{_SENTENCE_NOTE}
{_ALSO}"""

_CHANGE = f"""


Most important for you:
- reply is never empty. If they ask something, answer it there and give no other field.
- Give only fields whose text is different now.
- A question about the card is not a wish: the card stays as it is.
{_ALSO}
- The note, if it changes, is one short sentence without rules or names of tenses."""

_EXPLAIN = f"""


{_BASICS}"""

_SMALL = {
    EXPLAIN: _EXPLAIN,
    QUESTION: _QUESTION,
    CORRECT: _CORRECT,
    WISH: _WISH,
    TRANSLATE: _TRANSLATE,
    NEW_WORD: _WORD,
    NEW_SENTENCE: _SENTENCE,
    CHANGE: _CHANGE,
}
# What only one family of models needs. The key is a part of the model's name
_FAMILIES: dict[str, dict[str, str]] = {"gemma": {}, "qwen": {}}


def tips(model: str, job: str) -> str:
    """To be put after the instructions for this job."""
    own = next((t for name, t in _FAMILIES.items() if name in model.lower()), {})
    return told(_SMALL.get(job, "") + own.get(job, ""))
