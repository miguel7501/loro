"""Real voices: understand sentences that a native speaker recorded. The user grades themselves."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from loro.audio.recordings import Recording
from loro.core import srs
from loro.core.content import Word
from loro.core.db import Database
from loro.core.dictation import Sentences

GAP = 5  # other sentences before one comes back


@dataclass(frozen=True)
class Heard:
    recording: Recording
    state_json: str | None  # None for a new one


class ListeningSession:
    """Due sentences and new ones in turn. New ones have at most one word that the user has not
    started, and those without any come first."""

    def __init__(
        self,
        db: Database,
        recordings: Sequence[Recording],
        words: Sequence[Word],
        sentences: Sentences,
        clock: Callable[[], datetime],
    ) -> None:
        self._db, self._clock, self._sentences = db, clock, sentences
        self._words = {w.es: w for w in words}
        self._recordings = {r.audio_id: r for r in recordings}
        self._new_next = True

    def _fresh(self) -> list[Recording]:
        heard = self._db.listening()
        unknown = self._sentences.unknown_counts(self._db.started_words())
        new = [
            r
            for r in self._recordings.values()
            if r.audio_id not in heard and r.phrase.es in unknown
        ]
        return sorted(new, key=lambda r: unknown[r.phrase.es])  # else in the order of the file

    def _due(self) -> list[int]:
        due = self._db.listening_due(self._clock())
        return [i for i in due if i in self._recordings]

    def counts(self) -> tuple[int, int, int]:
        """(due, new ones that fit the user's words, heard so far)"""
        heard = self._db.listening().keys() & self._recordings.keys()
        return len(self._due()), len(self._fresh()), len(heard)

    def next(self) -> Heard | None:
        states = self._db.listening()
        recent = self._db.last_listened(GAP)
        due = [i for i in self._due() if i not in recent]
        fresh = self._fresh()
        if fresh and (self._new_next or not due):
            return Heard(fresh[0], None)
        # With nothing else to do, the one heard the longest ago
        oldest = [i for i in self._db.listened_order() if i in self._recordings]
        for audio_id in [*due, *oldest]:
            return Heard(self._recordings[audio_id], states[audio_id])
        return None

    @staticmethod
    def noted(heard: Heard) -> dict:
        """To play it again later, see again()."""
        return {"audio": heard.recording.audio_id}

    def again(self, noted: Mapping) -> Heard | None:
        recording = self._recordings.get(noted.get("audio", -1))
        if recording is None:
            return None
        return Heard(recording, self._db.listening().get(recording.audio_id))

    def rate(self, heard: Heard, rating: int) -> None:
        now = self._clock()
        state = heard.state_json or srs.new_card(now).state_json
        card = srs.review(state, rating, now)
        audio_id = heard.recording.audio_id
        self._db.save_listening(audio_id, now, rating, card.state_json, card.due)
        self._new_next = heard.state_json is not None

    def new_words(self, heard: Heard) -> list[Word]:
        """Words of the sentence that the user has not started, to be explained."""
        es = heard.recording.phrase.es
        names = self._sentences.unknown_words(es, self._db.started_words())
        return [self._words[name] for name in names if name in self._words]
