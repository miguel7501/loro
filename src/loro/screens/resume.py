"""Opens an exercise again where it was left. A card that is gone by now is left out."""

from loro.core.db import Item
from loro.core.grammar import Aim
from loro.core.place import Place
from loro.core.quiz import PairQuiz
from loro.core.study import Study
from loro.screens.dictation import Dictation
from loro.screens.grammar import GrammarScreen
from loro.screens.hear import HearDifference
from loro.screens.listen_repeat import ListenRepeat
from loro.screens.playback import PlaybackScreen
from loro.screens.review import Review
from loro.services import Services


def items_left(services: Services, place: Place) -> list[Item]:
    """Of listen and repeat."""
    return [services.db.item(i) for i in place.card.get("items", ())]


def quiz_left(study: Study, place: Place) -> PairQuiz | None:
    """With the pair that was asked."""
    for unit in study.units:
        quiz = PairQuiz(unit.pairs)
        if quiz.ask_again(place.card):
            return quiz
    return None


def aims_left(study: Study, place: Place) -> list[Aim]:
    aims = [Aim(*a) for a in place.todo]
    return [a for a in aims if (w := study.find(a.es)) and (a.rule or w.verb)]


def words_left(services: Services, place: Place) -> list[int]:
    there = set(services.db.item_ids().values())
    return [i for i in place.todo if i in there]


def drill_left(services: Services, study: Study, place: Place):
    """The session of a fixed list. None if nothing of it is left."""
    if place.kind == "grammar":
        aims = aims_left(study, place)
        return study.grammar(aims=aims) if aims else None
    items = words_left(services, place)
    if not items:
        return None
    return study.dictation(items) if place.kind == "dictation" else study.drill(items)


def screen_for(services: Services, study: Study, place: Place) -> PlaybackScreen | None:
    """For all tabs but Today, which has its plan."""
    screen: PlaybackScreen | None = None
    if place.tab == "review":
        screen = Review(services, study.review(), listening=study.listening())
    elif place.tab == "dictation":
        screen = Dictation(services, study.dictation())
    elif place.tab == "grammar":
        screen = GrammarScreen(services, study.grammar(rule=place.choice))
    elif place.tab == "sounds" and place.kind == "listen":
        if items := items_left(services, place):
            screen = ListenRepeat(services, items)
            screen.index = min(place.card["index"], len(items) - 1)
    elif place.tab == "sounds":
        quiz = quiz_left(study, place) or PairQuiz(study.units[int(place.choice)].pairs)
        screen = HearDifference(services, quiz)
    elif session := drill_left(services, study, place):
        kinds = {"grammar": GrammarScreen, "dictation": Dictation}
        screen = kinds.get(place.kind, Review)(services, session)
    if screen:
        screen.came_from(place.tab, place.choice)
        screen.go_on_with(place.card)
    return screen
