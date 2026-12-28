"""What changes in the instructions for a language model if the interface is German: notes and
explanations are to be written in German. The instructions themselves stay English, so that there
is only one set of them to test."""

from loro.core.language import GERMAN, current

INSTEAD = {
    "note: in English,": "note: in German,",
    "note is in English": "note is in German",
    "note is written in English": "note is written in German",
    "one short English sentence": "one short German sentence",
    "one or two short English sentences": "one or two short German sentences",
    "- note: one short sentence, never empty": "- note: one short German sentence, never empty",
    # Examples count for more than rules
    "Regular -ar verb. The noun is el viaje, the trip. To travel by something is viajar en: "
    "viajar en tren.": "Regelmäßiges Verb auf -ar. Das Nomen ist el viaje, die Reise. Mit dem "
    "Verkehrsmittel steht en: viajar en tren.",
    "Regular -ar verb. The noun is el viaje, the trip. By train is en tren: viajar en tren.": (
        "Regelmäßiges Verb auf -ar. Das Nomen ist el viaje, die Reise. Mit dem Zug ist en tren: "
        "viajar en tren."
    ),
    "Tengo is the yo form of tener. Hunger is something you have, as in German.": (
        "Tengo ist die yo-Form von tener. Hunger hat man, wie im Deutschen."
    ),
    "Viajamos is the nosotros form of viajar. After verbs of movement, nach is a.": (
        "Viajamos ist die nosotros-Form von viajar. Nach Verben der Bewegung ist nach a."
    ),
    "Feminine, unlike in German. The ll sounds like an English y. Also a tap or a wrench.": (
        "Weiblich, anders als im Deutschen. Das ll klingt wie ein deutsches j. Auch ein "
        "Wasserhahn oder ein Schraubenschlüssel."
    ),
    "Feminine, unlike in German. The ll sounds like an English y.": (
        "Weiblich, anders als im Deutschen. Das ll klingt wie ein deutsches j."
    ),
    "Viajamos is the nosotros form of viajar.": "Viajamos ist die nosotros-Form von viajar.",
    "Word for word: I have twenty years.": "Wörtlich: Ich habe zwanzig Jahre.",
    "Often in viajar en tren, to travel by train.": "Oft in viajar en tren, mit dem Zug reisen.",
    '"Caso" is a case or matter. Cheese is "queso", with the "k" sound of "que".': (
        '"Caso" ist ein Fall oder eine Angelegenheit. Käse ist "queso", mit dem k-Laut von "que".'
    ),
    '"Viven" is the form for they. For we, verbs in -ir end in "-imos".': (
        '"Viven" ist die Form für sie (mehrere). Bei wir enden Verben auf -ir auf "-imos".'
    ),
    '"Mano" is feminine although it ends in -o, so it takes "la".': (
        '"Mano" ist weiblich, obwohl es auf -o endet, also steht "la" davor.'
    ),
}


def told(instructions: str) -> str:
    """The instructions for the language of the interface."""
    if current() == GERMAN:
        for english, german in INSTEAD.items():
            instructions = instructions.replace(english, german)
    return instructions


def note_language() -> str:
    """For the end of the instructions for a translation. The last thing there is a list of Spanish
    words, and after that Gemma wrote some notes in Spanish instead of German."""
    if current() != GERMAN:
        return ""
    return (
        "\n\nDie Notiz (note) ist immer auf Deutsch, jeder Satz davon, zum Beispiel: "
        '"Vamos ist die nosotros-Form von ir. Abends heißt por la noche."'
    )
