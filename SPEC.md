# Loro: offline Spanish trainer (TUI)

"loro" = parrot. This is the build spec for Claude Code. `README.md` is for users.

**State (2026-12-28):** M0 to M4.4 are done, and v1 is complete. The interface is there in English and German, and the language model can be chosen in the settings. Next: more words, then M4.5.

## 1. Goal

A keyboard-driven terminal app that teaches Castilian Spanish from zero, written and spoken, to one user. After the initial downloads, it runs offline, apart from a language model on the internet if the user sets one up.

**User:** native German speaker, very good English, zero Spanish. The UI is in English or German. Glosses are shown in both languages. Others should be able to use it, too, also with 8 GB of RAM.

### v1 scope

1. Sounds and letters
2. Hear the difference (minimal pairs)
3. Listen and repeat: the user hears themselves next to the example. Nothing is scored (user's decision, 2026-12-25: hearing a good example and repeating it is enough)
4. Vocabulary with spaced repetition
5. Dictation
6. Grammar, with rules and exercises: the present tense (M4.1), object pronouns, past and future (M4.3), all at the user's request

v1 needs **no language model and no speech-to-text**. A model is optional, and everything it does was added at the user's request: `o` translates their own words and sentences (M4.1), `a` answers questions about a card and corrects it (M4.2), and mistakes are explained (section 9).

### Not in v1

Further grammar (section 8), free sentence building, dialogues, free writing, live chat. Section 10 outlines them so the v1 design does not block them.

## 2. Principles

1. **Code grades, the LLM explains.** Anything with a known answer is checked deterministically.
2. **Never silently correct.** Store and show exactly what the user typed. Every deviation is visible.
3. **No pronunciation scores.** Recordings are only for the user's own ears.
4. **Castilian only.** *Distinción* (θ/s), *vosotros*, Spain vocabulary (*coche, ordenador, móvil, zumo, patata*). Watch for Latin American entries in frequency lists.
5. **Offline at runtime.** Only the `loro setup` command may use the network. Own sentences (M4.1) and questions about a card (M4.2) go to the language model that the settings name (M4.2), or to the next one if the user switches with `Ctrl+T`. Any local server binds to 127.0.0.1.

## 3. Environment

- Linux with PipeWire, developed on Arch
- A laptop with integrated AMD graphics; the measurements here and in `spikes/RESULTS.md` are from it
- llama.cpp or Ollama for the optional language model
- Python 3.11, pinned and managed with `uv`. Do not use the system Python.
- Type hints everywhere; `basedpyright` and `ruff` must pass, configured in `pyproject.toml` (basedpyright in basic mode)

| Purpose | Choice |
|---|---|
| TUI | Textual |
| Storage | SQLite via stdlib `sqlite3` |
| Scheduling | `fsrs` (py-fsrs) |
| Reference voice | Piper, `es_ES` sharvard medium (male and female) |
| Recordings of real speakers | Sharvard corpus; first choice wherever there is one |
| Audio I/O | `sounddevice`, 16 kHz mono recording |
| Language models | none needed; Ollama, llama.cpp, any OpenAI API, or Claude Code (M4.2) |

Check current package names, APIs and licences before pinning them. Do not rely on memory.

## 4. Phase 0: spikes (do these first)

Throwaway scripts in `spikes/`, with results written to `spikes/RESULTS.md`. **Stop and report to the user after this phase.**

Spike A, detecting sound errors, was for the pronunciation scores, which the user dropped. Its results are in `RESULTS.md`.

### Spike B: is the reference voice good enough?

Generate 20 single words and 20 short phrases with Piper, both speakers, at normal and slow speed. Include the pairs above. The user listens and decides. Isolated words are often weak in TTS. If they are, prefer native recordings linked from Wiktionary (Spain-tagged) and fall back to Piper.

### Spike C: Haru on integrated graphics (optional, for M8)

Run `speech talk haru-4b:q8_0 --live` using speech.cpp's Linux Vulkan build, with wired headphones. Each step must stay under 133 ms. Record p50/p99 step times and the user's opinion of the Spanish accent.

## 5. Structure

```
loro/
  pyproject.toml
  README.md             # for users: features, setup, models
  SPEC.md
  docs/                 # pictures for the README, from tools/screenshots.py
  tools/                # checks, model tests, scripts for the data
  spikes/
  data/                 # checked-in, human-reviewable
    starter_words.tsv
    sounds.toml
    minimal_pairs.tsv
    verb_forms.tsv      # M4.1, from Wiktionary
    verb_sentences.tsv  # M4.1, exercises are made from these
    pronoun_sentences.tsv  # M4.3
    tense_sentences.tsv    # M4.3, past and future
    studio_*.tsv        # real recordings: sentences, words cut out of them
    config.toml         # example settings, written at the first start
    grammar.toml        # M4.1, the rules in teaching order
    de/                 # the German interface: texts, word notes, lessons
  src/loro/
    app.py              # Textual app
    screens/            # one file per screen, no business logic
    core/
      db.py             # schema, migrations, queries
      srs.py            # py-fsrs wrapper
      grading.py        # typed-answer comparison (pure functions)
      session.py        # picks the next question
      study.py          # daily plan, ties the sessions together
      dictation.py
      listening.py      # listen and understand: picks the next recording
      quiz.py           # hear the difference
      rest.py           # how long a word is left out
      content.py        # reads the data files
      corrections.py    # the user's changes to the cards of the deck
      subjects.py       # pronouns that a sentence leaves out
      verbs.py          # M4.1: verb forms and what is special about them
      grammar.py        # M4.1: rules, exercises, checking
      pronouns.py       # M4.3: which object pronoun, and why
      vocabulary.py     # M4.1: finds the deck words of a sentence
      translate.py      # M4.1: own sentences: prompt and checks
      ask.py            # M4.2: questions and cards: prompts and checks
      explain.py        # explained mistakes
      memory_aid.py     # Eselsbrücken for words
      tips.py           # extra instructions for small models
      providers.py      # Ollama, llama.cpp, OpenAI API, Claude Code
      skills.py         # M4.4: mistakes by skill
      stats.py          # accuracy next to the targets, and the report
      language.py       # language of the interface
      in_german.py      # what changes in the instructions for models
    audio/
      io.py             # record, play
      tts.py            # Piper + file cache
    setup.py            # downloads and data import
  tests/
```

- `core` and `audio` must not import Textual.
- Load models lazily in a worker thread. The UI must never block.
- User data goes in `$XDG_DATA_HOME/loro/`, config in `$XDG_CONFIG_HOME/loro/config.toml`.

## 6. Data

### Content sources

| Data | Source | Licence to respect |
|---|---|---|
| Definitions, IPA, forms, audio links | Wiktionary extract, kaikki.org | CC BY-SA |
| Example sentences | Tatoeba (es-de and es-en pairs) | CC BY, check audio separately |
| Lemma frequency | `doozan/spanish_data` | CC BY-SA |

Keep attribution in `data/ATTRIBUTION.md`.

### Starter deck

`starter_words.tsv` holds the deck: frequent words plus set phrases (*buenos días, por favor, no entiendo*). Columns: `es, pos, gender, de, en, note, example_es, example_de, example_en, tags`.

- Draft the deck, then check every Spanish word and gender automatically against the Wiktionary extract. List all mismatches for the user.
- Nouns always include the article: *la mesa*, and *el agua (f.)*.
- Use `note` where German and English diverge or mislead:
  - *once* = 11, not English "once"
  - *carta* = letter or menu, not German *Karte* in general
  - *saber/conocer* = *wissen/kennen*, where English has only "know"
  - *ser/estar*: neither language separates them
  - *tú/vosotros* = *du/ihr*
- The full deck should reach about 2000 words (user's decision, 2026-12-28; 3000 before). The 2000 most common words are 90 % of running text, the next 1000 only add 3 %. Extended in batches of about 500, each checked with `tools/check_deck.py`:
  1. The most useful ones missing from the 1500 most common. Done, 1027 entries.
     - Then the useful words of the studio sentences, whatever their rank (user's request, 2026-12-28): 346, among them much of batch 3 such as clothes, kitchen and animals. Done, 1373 entries. Each has a real recording: the word itself, or its example is a studio sentence.
  2. The best of the next 1000, without politics and news.
  3. Everyday topics whatever their rank: food, home, body, clothes, travel, weather, work.
- The order in the file is the order of learning. `tools/sort_deck.py` sorts it by how common the words are, with a slight boost for those with a real recording: their rank counts 20% less, or 10% less if only the example was recorded (user's request, 2026-12-28). The first 50 words and entries without a frequency, such as phrases, keep their place. The German of a word that means the same as an earlier one names that one: *sich erinnern (≠ recordar)*.
- **Time to the first word of an answer:** under a second with Gemma 26B on the user's machine (user's wish, 2026-12-28). So a model never gets the whole vocabulary: for a translation the basic words and up to 20 that fit the German text, for a question the 60 newest. What changes from request to request comes last (`Call.last`), and llama.cpp reads the rest while the user types (`read_ahead`), if a model is loaded.
- No topic is prioritised yet. `tags` allows topic ordering later.

### Schema (minimum)

```sql
item(id, es, pos, gender, de, en, note, tags, freq_rank)
example(id, item_id, es, de, en, source)
card(id, item_id, kind, fsrs_state_json, due, suspended)
  -- kind: recognise | produce | dictate
review(id, card_id, ts, rating, answer_raw, correct, duration_ms)
take(id, item_id, ts, wav_path)
error(id, ts, source, category, item_id, expected, actual, detail_json)
  -- category: accent | spelling | wrong_word | article | form | agreement | small_word

-- M4.1
rule(id, started, fsrs_state_json, due)
rule_answer(id, ts, rule, item_id, kind, sentence, answer_raw, correct, duration_ms)
  -- item_id: the verb; kind: gap | swap | negate | future | translate
own_sentence(item_id, created, also_json)
own_word(item_id, created, forms_json)
own_sentence_word(sentence_id, item_id)
unwanted_word(item_id, created)  # no card, the user said no
memory_aid(id, item_id, language, text, created)  # the latest counts, "" means none
word_result(id, ts, item_id, correct)  -- every word of an answer
dictated(id, ts, text)

plan(day, step, answered, state)  -- Today; answered: from all tabs, can be more than planned
pair_answer(id, ts, contrast, target, chosen)  -- hear the difference
listening(audio_id, fsrs_state_json, due)
listening_answer(id, ts, rating, audio_id)
wanted_word(item_id, created)  -- asked for, comes before other new ones
correction(es, field, value, original, ts)  -- field: de | en | note
```

- Use `PRAGMA user_version` for migrations, with a backup before each one.
- `answer_raw` is stored byte for byte.
- Each card kind is scheduled separately.
- Keep the last 5 takes per item; delete older WAV files.

## 7. (Pronunciation scores: dropped by the user, 2026-12-25)

## 8. Screens

Tabs: `Today | Sounds | Review | Dictation | Errors | Grammar | Mine | Stats`

`c` on the start screen goes on where the user left off, also after Loro was closed (user's request, 2026-12-30; `core/place.py`, `screens/resume.py`). A line at the bottom says from where the exercise was started and on which card, such as *Today › Review · ver*, and a click on it does the same. It never gives an answer away: for dictation it only says *a word to type*. If the card was answered already, it says *after ver* and the next one comes. In Sounds `c` stays hear the difference, so there only the click works. The place is saved with every card and forgotten when an exercise is over.

### Keys

As in vim (user's request, 2026-12-26; `screens/keys.py`). **Typing is a mode:** while the field has the focus, letters are typed. `Esc` ends that, single letters are then keys, another `Esc` closes a window that is on top of something else (ask, new card, earlier card) and quits on the start screen, but never leaves an exercise (user's request, 2026-12-28; for a second after `Esc` has closed a window, nothing quits), and `i` types on without selecting what is there. While typing, `Ctrl` and the letter do the same for the most useful keys.

| Key | While typing | Action |
|---|---|---|
| `Enter` | the same | the main step: check, show, start, next |
| `n` | | next; in Today the same as `Enter` |
| `i`, `Esc` | | type, stop typing; then `Esc` closes a window on top, or quits on the start screen |
| `q` | | back, close, quit. The ask window also has a ✕ to click |
| `j` `k`, `gg` `G` | arrows | scroll, or move in a list; in Today `j` `k` and the arrows mark a kind |
| `Ctrl+D` `Ctrl+U` | `PgDn` `PgUp` | half a page; on the start screen the text beside the list, in the ask window the answer |
| `h` `l`, `←` `→` | | previous card, next (as `n`); on the start screen the tabs, where the numbers work too |
| `p` or `space`, `P` | `Ctrl+P`, `Ctrl+S` | play, at the other speed |
| `x` `X` | | example, on verb cards one after the other (`x` on the start screen: explanations on or off) |
| `e` `E` | | another memory aid from the local model, one from Claude; in the ask window `e` corrects the card, `Ctrl+E` |
| `c` `C` | | compare with the own recording; in Sounds, hear the difference |
| `r`, `m` | | record or stop, play the own recording |
| `v` | | other voice |
| `s` | | practise saying it; in Today skip the marked kind, or take that back |
| `1` to `4` | | rate |
| `t` `T` | | next and previous tense; in Stats the period; in the ask window `t` is the next model, `Ctrl+T` |
| `K` | `Ctrl+K` | grammar rule |
| `+` | `+` | more new words, next rule |
| `a` | `Ctrl+A` | ask |
| `o` | `Ctrl+O`, `Ctrl+N` | add an own word or sentence; in the ask window `o` adds what the model suggests, if anything, and `Ctrl+N` always an own one |
| `dd` | | delete, discard |
| `y` `Y` | | in Stats, copy the report; with the hard words |
| `M` | | microphone on or off, on the start screen |
| `x` | | explanations of mistakes on or off, on the start screen |
| `L` | | English or German interface, on the start screen |
| `?` | | list of all keys |

**Going back** (user's request, 2026-12-26; `screens/past.py`): `h` shows the cards finished since the app was started, up to 100, of all kinds and across the turns of Today. They can be read, heard, practised and asked about, but not answered or rated again, so nothing counts twice. `l` goes forward and after the last one, like `q` at any point, to the current card, which has not changed. A list of sounds, outside Today, goes back within the list.

With the mouse over an example or its translation, the Spanish that a click says is underlined (`screens/static.py`); otherwise it looks like any other text. `Ctrl`+click says it at the other speed (user's request).

In the ask window, once Esc has ended typing, every key that means nothing there works on the card below (user's request, 2026-12-26; `AskScreen.on_key`). The window stays open for playing, voices, tenses and recording, and closes when the card moves on, as with `n`, `h` or a rating. `Enter` belongs to the card while the question line is empty.

Shift always means the other speed for sounds. While typing that is `Ctrl+S`, as terminals do not reliably tell `Ctrl+Shift+P` from `Ctrl+P`. The key bar shows only the most useful keys that work in the current mode, and on a narrow terminal as many as fit, always with `?` and `q`. A German layout can type accents with dead keys; `Alt+n`, `Alt+?` and `Alt+!` type ñ, ¿ and ¡. A click on any Spanish example says it, and so does one on the word that is asked for its meaning (user's request, 2026-12-30), on cards, in lessons, answers and previews (`spoken()` in `screens/speaking.py`). A click on a line of a table of verb forms says that form with its pronoun, the first one if there are several: *él tiene* (user's request, 2026-12-26). Text that can be clicked looks like any other text (user's request).

### Language of the interface

English or German (user's request, 2026-12-27). `L` on the start screen switches: the app restarts within a second and remembers the choice in `$XDG_DATA_HOME/loro/language`. Before that, `language` in the settings counts (`en` or `de`), then the language of the system.

- The English texts are in the code and are the keys of `data/de/interface.toml`: `tr()` where a text is shown, `later()` for constants, names of keys without either. A test fails if a translation is missing, left over, or has other placeholders.
- Word notes are in `data/de/words.tsv`, the lessons in `data/de/grammar.toml` and `data/de/sounds.toml`. Corrections of a note are kept apart for each language.
- Cards show the German and the English translation in both languages.
- Models get the same English instructions, but are told to write notes and explanations in German. `tools/check_llm.py --german` checks that, with tasks of its own as a learner asks who only knows German; there the German itself is checked too: no English in it, du and not Sie, and with `--judge` its grammar. Questions are answered in the language they are asked in. Notes of own cards stay in the language they were written in. The instructions for a translation end with a list of Spanish words, after which Gemma wrote some notes in Spanish; so a reminder in German follows it, and Spanish sentences that still come are left out (`without_spanish()`, 2026-12-28).

### Listen and repeat (shared component)

Used by Sounds and Review, and the centre of the app.

```
┌ Listen and repeat ────────────────── 4/12 ┐
│                                           │
│   el perro                                │
│   der Hund · the dog                      │
│                                           │
│   Takes: ● ● ○                            │
├───────────────────────────────────────────┤
│ p/P play  r record  c/C compare  m me     │
│ ⏎ next  x/X sentence  ? keys  q back      │
└───────────────────────────────────────────┘
```

`r` stops automatically after 10 s. `c` and `m` during a recording stop it first. The next item is always allowed. The keys are listed under "Keys" above.

- Playback and recording never overlap.
- Skipping without recording has no penalty. There is no attempt limit.

### Sounds

Short units from `sounds.toml`, each with an explanation, a German or English comparison, 6 to 10 snippets, and minimal pairs where available. Order:

1. Pure vowels, no schwa
2. *s* always voiceless; *z/ce/ci* = θ, never *ts*
3. Tapped *r*
4. Rolled *rr*
5. *b/v*, silent *h*, *ñ*, *ll/y*, *j/ge/gi*
6. Unaspirated *p, t, k*
7. Soft *b/d/g*, final *d*
8. Stress, written accents, linking

**Hear the difference:** play a sentence that fits both words of a pair, with one of them at random, and let the user press `1` or `2`. Normal speed, since slow single words were too easy (user's decision, 2026-12-24). Track accuracy per contrast. Only the computer says these sentences, always with its male voice, because the user rejected its female one.

### Review

- **Recognise:** Spanish text and audio; reveal German and English; self-grade with `1` to `4`.
- **Produce:** both glosses shown; type the Spanish, including the article. Audio plays after the answer. `s` opens listen and repeat, for a new word already before its meaning is shown.
- Unlock `produce` and `dictate` after the first successful `recognise`.
- If the user types a different valid word with the same meaning, say "also correct, looking for ..." and allow another try without penalty.

- At least 10 other questions come between two questions about the same word, whatever their kind: review, dictation and grammar count together (user's request, 2026-12-25; before, the first typed question followed a new word almost at once). Only with too few words does a word come back earlier, the one asked the longest ago first, and a note says so. Drills of chosen mistakes and grammar rules about one or two verbs have to repeat. There is one learning step of 10 minutes. `+` adds 5 new words beyond the daily limit.
- Every deck entry has an explanation of one to three lines (about 130 characters) in `note`: use, forms, opposites and traps for German speakers.
- Colours come from the VS Code theme [Shades of Purple](https://github.com/ahmadawais/shades-of-purple-vscode) (`screens/theme.py`): Spanish yellow, examples green, mistakes pink.
- At least 80% of the questions about known words are typed (user's decision, 2026-12-24): typed cards go first, extra practice favours them, and a right typed answer also counts for the meaning card of that word.
- `c` during a recording starts the reference at once and keeps recording for another 0.2 seconds, so that a word still being said is not cut off.
- 8 new words a day are the start, not a limit (user's request: 15 words were too few). When nothing is due and at least 90% of the last 20 answers were right, more new words come in, one after every two other questions. `auto_new_words = false` turns that off.
- From three right translations into Spanish in a row, translating also postpones the scheduled meaning question. A mistake resets this (user's request).
- **Meaning:** Spanish to German is not asked while the latest translation into Spanish was right (user's decision, 2027-01-02, after 0 of 45 such questions went wrong). These cards do not count as waiting either, so they do not hold back new words. A mistake in typing brings them back.
- **Hard cards:** with 3 mistakes among the last 12 answers to a card, a mistake is followed by steps of 10 minutes, 1 hour and 4 hours instead of only 10 minutes, so it takes three right answers before the card waits for days again.
- **Rest** (user's request, `core/rest.py`): after 3 right answers in a row, of any kind, a word is left out until tomorrow. Back again, 2 right answers in a row give it a rest of 2 days, then 4, 8 and so on up to 64. A mistake ends the rest and starts from the beginning. This applies to Review, Dictation and, where the rule has other verbs, Grammar. FSRS still decides when a card is due; a due card waits for the end of the rest.
- When all known words rest, new ones come up, whatever the daily amount. While more than 20 reviews are due, new words wait, except on demand with `+`.
- The session never runs dry (user's decision, 2026-12-24). When nothing is due, it goes on with known words that do not rest as extra practice. Words with mistakes among their last 8 answers come up more often. A right answer before the due date does not change the schedule; a wrong one does.

### Dictation

Audio only, unlimited replays (`Ctrl+P`) and normal speed (`Ctrl+S`). The user types, submits, and sees a character diff. Start with words; once a word went well, sentences with it follow, each time the one not heard for the longest (user's request: fewer repeats). They come from all word cards and grammar exercises, have up to 8 words and at most one that the user has not started, which is explained after the answer. Such a new word, and the article before it, is no mistake if it is wrong (user's request, 2027-01-02; `forgive()` in `core/vocabulary.py`): the comparison shows its spelling, and only the words the user knows are graded. The example of the word itself is always allowed. Words that sound like another one (*sí/si, tú/tu, hay/ahí*) are only dictated in a sentence. Slow by default, like everything else (user's decision). A missing space is a mistake and is shown as ␣, except after a comma; punctuation is ignored. `e` plays the example sentence after an answer in Review and Dictation (`E` at the other speed), and switches between word and sentence in listen and repeat, so that sentences can be heard and practised before they are dictated (user's request).

### Real voices

User's request (2026-12-25): a real person instead of the computer voice wherever there is a recording. The source is the Sharvard corpus (studio quality, CC BY 4.0): a man, on whom the computer voice was trained, and a woman say the same 700 sentences. `loro setup` downloads it and keeps only what is needed. The user rated the voices with single words (1 good to 3 bad): man 1.0, woman 1.3, computer 2.0; for sentences man 1.0, woman 1.2, computer 1.1. The speaker *arh* from Tatoeba was tried and removed (user's decision): poor sound.

- **Playback** (`PlaybackScreen.voice`): any text is said by the first of man, woman and computer who has it (user's decision). People speak at normal speed first, the computer slowly; `P` plays the other speed. After an answer in Review, the word is said; its example only plays with `x`, even if only that was recorded (user's request, 2026-12-30). `v` repeats what was heard last with the next voice, and shows its name. When a word or sentence is practised aloud, the card lists its voices; `v` picks the next one, which `p`, `P`, `c` and `C` then use until the next card.
- **Idle:** silence keeps the headset awake, with a buffer of half a second to save CPU. After 30 seconds without focus the app releases output and microphone, and opens them again on focus. In tmux this needs `focus-events on`.
- **Sentences:** 455 of the 700 Sharvard sentences are translated for this project (`data/studio_sentences.tsv`). They are the examples on nearly all cards made from them, and on a few older ones where they teach as well as the old example. Listen and understand and dictation use those that fit the words the user knows. The computer says all other examples.
- **Dictation and grammar** prefer recorded sentences.
- **Listen and understand** (`core/listening.py`, `screens/voices.py`): hear a recording, think of the meaning, `Enter` shows text and translations, grade with `1` to `4`. Part of Today, and mixed into Review after every fourth word. Due ones and new ones in turn. A new sentence has at most one word that the user has not started, which is explained; those without any come first. The schedule is FSRS in its own tables. The answers do not count for the words.
- **Single words** (user's request) are cut out of the 700 sentences, with their article. `tools/cut_words.py` finds the place by lining the recording up with the computer voice, whose word times are known, and keeps a cut only if voxtype hears exactly that word. `data/studio_words.tsv` holds the times. Words that are not in the corpus, or without a good cut, are spoken by the computer.
- `tools/check_recordings.py` lets voxtype (Whisper) transcribe every recording and compares the result with the text.

### Today

A plan of 50 exercises (72 until 2027-01-02, which was hardly ever finished): 24 of review, 8 of grammar, 6 of dictation, 4 of listen and understand (if any fit), 4 of listen and repeat, 4 of minimal pairs from the unit with the sounds that are hardest to tell apart by the last 12 answers to each, and such sounds come more often within it (user's request: counted, not timed, because quick exercises such as minimal pairs came up too often). All kinds are shuffled (user's decision, 2026-12-24): short turns of 1 to 4 questions in random order, never the same kind twice in a row while others are left, spread so that every kind lasts until near the end. The microphone stays open meanwhile, so that switching causes no delay. Progress is saved per day. In no-mic mode, Today leaves out listen and repeat, which stays open for later that day. The user can skip or stop at any point. Default is 8 new words per day, configurable; days without the app add none (user's decision). New words are mixed in between due reviews, one after every two others.

**After the plan** (user's request, 2026-12-30): `Enter` goes on without an end instead of starting another round. The split is that of the plan, but mixed more finely: one exercise of a kind at a time, two of review, and never the same kind twice in a row while there are others. Kinds that are behind the split are more likely (`Study.pick_extra`). Kinds that were skipped today stay out. Mistakes that are repeated only then come up there and do not open the plan again.

**Choosing and skipping** (user's request, 2027-01-02): `▶` marks what comes next. The arrow keys, `j` `k` or a click mark another kind, `Enter` or `n` starts with it, and after its turn the shuffled order goes on. A kind that is done can be chosen, too: its turn is an extra one, and then the plan goes on. `s` leaves out the marked kind for today. A click on a skipped kind takes that back, and so does `s` or `Enter` once it is marked; what was done of it still counts. Kinds that have nothing to ask now, or need a microphone that is off, can not be marked.

**Exercises from all tabs count for today** (user's request, 2026-12-30). Each one adds 1 to its kind in `plan`, and what is above the planned number is extra, so both come from one query. An exercise from the Errors tab counts for the repeated mistakes while those are open, otherwise as what it is, such as review. Today shows how many extra ones there were, and so does the title while it goes on after the plan. Practising a card with `s`, grammar lessons and pairs that were passed over without an answer do not count.

### Grammar

Milestone M4.1, at the user's request (2026-12-25): verbs first, without an LLM.

- **Verb cards:** every verb card shows the six forms of the present tense with endings and irregular parts in colour, what is irregular and why, and example sentences. Irregular ones have a red label `irregular` in the title from the start (user's request). Regular verbs get no explanation, and what holds for all verbs is only in the grammar rules (user's request). Forms come from Wiktionary (`tools/make_verb_forms.py` writes `data/verb_forms.tsv`). The text is put together by `core/verbs.py`. A card that is too long for the screen first gets wider, with its text in two or three columns (`screens/columns.py`), and only then scrolls; the status line stays visible. The example of the word stands first among the others, which saves lines (user's request, 2026-12-26). `x` plays the examples one after the other, and so does `X` at the other speed; the other key repeats the last one at its speed. `◀ x` shows what `x` plays next (user's request, 2026-12-30); one for `X` was there, too, but confusing (2027-01-02).
- **Tenses (M4.3, user's request):** a verb card shows only tenses whose lesson was read: present, perfect, simple past, imperfect, future. Each table folds into one line with its name, the *yo* form and a red `irregular` where that applies. The present is open on every new card. `t` closes what is open and opens the next one, after the last the present again; with the mouse several can be open. While only the present was taught there is nothing to fold. The label in the title is about the present. A change that only keeps the sound (*busqué*, *leyó*) is explained but not called irregular. Questions to a model include all tenses that were taught, folded or not.
- **Rules:** `data/grammar.toml`, 26 rules in a fixed order: the present with the object pronouns *lo/la* and *me/te* right after the first rule, then *le*, *gustar*, the position of pronouns and two at once, then perfect, simple past, imperfect, the choice between the two, and future. A rule is shown first, then used. One new rule a day, once at least 70% of the last 8 answers to the latest one were right; `+` brings the next one at once. The personal *a* (user's request, 2026-12-26) comes before *ser*, with 25 sentences of its own: the learner writes the whole sentence and decides whether *a* is needed.
- **Exercises:** made from `data/verb_sentences.tsv`: fill the gap, change the person, say no, future with *ir a*, translate. From `data/pronoun_sentences.tsv` also: replace the noun by a pronoun. From `data/tense_sentences.tsv` also: change the tense, where a word for the time makes clear which one (*Hoy trabajo* → *Ayer trabajé*). Its column `rule` keeps a sentence for one rule, and `yo` in the column `swap` tells *yo* from *él* in the imperfect. The first four right answers of a rule are the easier kinds. Only sentences marked `swap` may be changed automatically.
- **Subject pronouns** that a sentence leaves out are shown in grey, and the computer voice says them (user's request, 2026-12-26; `subject_pronouns = false` turns it off). They are listed in `data/subjects.tsv`, suggested by `tools/subjects.py` and read by hand; the sentences themselves stay as they are, so that recordings and corrections still match. In the user's own sentences, which are not in the list, a typed subject is right if it fits the verb form (`with_any_subject()`, user's report, 2026-12-31): *yo dejo*, but not *tú dejo*. None with *hay*, *gustar*, commands and the third person, where it is unclear who is meant. The models write them in black.
- **Grading:** a fitting subject pronoun is optional. Between a question word and its verb it is a mistake (user's report, 2027-01-02): *¿Qué estudias tú?*, not *¿Qué tú estudias?* After *por qué* it can be said to stress the subject, so there it is only a small one (`question_before()` in `core/subjects.py`; the user's own sentences follow it, too). Otherwise it may stand at the start, right before or after the verb, or at the end, and the right answer is shown in the order that was typed: *¿Son ellos de aquí?* For a question without a question word, the other order is shown below with how it sounds, and both if no subject was typed (`other_orders()`, user's request). In the third person that needs an exercise that names it, as the verb does not tell *él* from *ella*, *usted* or a thing. Anywhere else it is a mistake (user's report, 2027-01-02). A wrong verb form is its own category (`form`) and gets an explanation, as does a wrong tense. A wrong or misplaced object pronoun is `small_word`. Both positions count where both are right (*lo quiero ver*, *quiero verlo*), and so does *le* for a man. Words not started yet are translated below the sentence.
- **Schedule:** one FSRS card per rule. Rules with mistakes come up more often, with other sentences. Words met in own sentences and in grammar exercises come before other new words (after an answer, the card lists those of its sentence that have no card yet, user's request, 2026-12-28), then the first six verbs of the current rule. Review and Today show how many of each kind are waiting (user's request).
- **Object pronouns** name the German noun behind the German sentence, "Ich schicke ihn morgen. (der Brief)" for *la carta* (user's request): *ihn* looks wrong if one thinks of *die Karte*.
- **Matching words** (user's request, 2027-01-02): after *ser* come the *-ar* verbs and then a lesson on *el/la*, plurals and adjective endings. Its exercises come from `data/agreement_sentences.tsv`: fill in the article or adjective that fits the noun, *Las casas son ___. (nuevo)*. A wrong form is an `article` or `agreement` mistake of that word, not of the verb, and the answer names the gender and number of the noun.
- **Next (M4.5):** un or el or nothing, place of adjectives.

### Own sentences

Part of M4.1, user's request (2026-12-25). `o` on any screen (`Ctrl+O` while typing): type a German word or sentence, a language model translates it, the user sees the result and saves or discards it. A single word or expression gets a word card with an example, and forms for a verb, or is moved to the front if it is in the deck; a sentence gets a sentence card (user's request).

- **Card:** German and English are shown, the user types the Spanish. The translator also returns other right answers, which all count. The typed card is due at once, the meaning a day later. The sentence is then part of Review, Dictation (up to 8 words) and listen and repeat. It does not count towards the new words of the day.
- **Verbs** get all their tenses at once: the model gives the present, the participle, the simple past and *yo* of the future, and the rest follows from rules (`other_tenses`).
- **Translator** (local at the user's request, 2026-12-26): the model that also answers questions, the first one in the settings; `Ctrl+T` switches to the next for all of them. `translate_german()` in `core/ask.py`, prompt and checks in `core/translate.py`. With Qwen4-35B-A3B the translation is there after 1 to 2 s, the details of its words after 7 to 24 s, so the translation is shown first. A forgotten example is asked for again, and verbs that are not in the infinitive are not added as words.
- **Vocabulary:** the translator also returns the words of the sentence. Those missing from the deck come with meaning, note and, for verbs, the six forms (checked for plausibility only). Deleting a sentence deletes its words that were never started.
- **Asked first** (user's request, 2026-12-26; `WordOffer` in `screens/new_card.py`): once a sentence is saved, each of its words that the user neither has nor asked for is shown as a card, whether the model wrote it or the deck has it. `y` or `Enter` takes it, `n` does not, the box below changes it, `q` leaves out the rest. Of a deck word only the texts can be changed. `n` on a deck word means never (table `unwanted_word`): it counts as known in dictation and listening, and comes back only if the user adds it with `o`.
- **Tab "Mine":** all own sentences; practise them or delete one.

### Questions about a card

Milestone M4.2, user's request (2026-12-25). `a` on any card (`Ctrl+A` while typing an answer) opens a box below it, so that the card stays visible. `Enter` sends, follow-ups remember the talk until the card changes, `q` closes the box and stops the answer. Opened again on the same card, also after going back to it with `h`, the box has the talk, a question that was not sent or not fully answered, and an unsaved card (user's request, 2026-12-26: closing by mistake loses nothing). Nothing is saved, and no answer changes a schedule.

- **What is sent** (`card()` of each screen, `core/ask.py`): the card as text, what happened on it so far, the started words, and instructions. A card that is not answered yet is marked, so that the model gives a hint only, see below. In dictation and listening it does not even get the text.
- **Hints for an open vocabulary card** (user's request, 2027-01-02: the model's own ones were far too easy; `core/hints.py`): Loro writes them and, if a question asks for nothing but a hint, answers it without the model, which mixed up hints and other questions. If more is said about the hint, the model passes it on. Each time the user asks, the next one comes. German to Spanish: a sentence with a gap for the word and its article, the meaning of that sentence, then first letter and length. Spanish to German: a sentence with the word, another one, then first letter and length of the translation. Sentences that the user had, with words that they know, come first; none has a relative of the word in it. Other questions about the card are answered as usual, and the solution is told if they ask for it. Dictation, grammar and listening still have hints of the model.
- **Models** (configurable at the user's request, 2026-12-27; `core/providers.py`): one table `[[providers]]` in `config.toml` for each, with `kind`, `url`, `model` and for `openai` a key. The first is used, `Ctrl+T` goes through them, never automatically. There is no default: with none, everything else works, and `a`, `o` and `x` show a warning that names the file. The first start writes an example, `data/config.toml`, with everything switched off. A model that is not on this machine is shown with its address.
  - `llama.cpp`: the model that is loaded or asleep on the router, so that a question never pushes out one in use; with none, `model`. That one is also a step of its own for `Ctrl+T` while another one is loaded, which it replaces.
  - `ollama`: always `model`, through Ollama's own API, because the one like OpenAI's can not set the context. Ollama often takes 4096 tokens and cuts off the rest silently; Loro asks for 16384.
  - `openai`: anything else with that format, such as LM Studio or a hosted service. Fields that a server refuses (400, 422) are left out. The key comes from an environment variable, or from the file if only the user can read it.
  - `claude`: the command of Claude Code. It sends the card to Anthropic.
- **Without thinking:** the first words come after 1 to 2 s instead of 12 s, and the answer was not better with it.
- **Box:** only the question line at first (user's request). It grows when a question is sent.
- **Examples** come as a Markdown list, `- Spanish = translation`, shown in colour. `Ctrl+P` plays one after the other, `Ctrl+S` the same one at the other speed, and a click (`Ctrl`+click: other speed) plays any of them, in older answers too (user's request).
- **New cards:** `Ctrl+O` adds the example that was played last, or else the word or sentence that the model suggests with a line `ADD: estar`, which is not shown, or else a new word in quotation marks in the question. A deck word goes before the other new words. Otherwise the model writes a card of the right kind. It gets the sentence in which the word stands, and is asked once more if its card is about another word (*estar* for *estas*); a second wrong card is not shown.
- **Preview** (user's request, 2026-12-26; `screens/new_card.py`): `Ctrl+O` shows the card with a pink border, `#FB94FF`, which only unsaved cards have, and a box below it to have it changed: "easier", "use my brother", "undo that", "as a sentence instead". The model sends back only the fields that change and a short reply; a question gets just a reply. A second `Ctrl+O` saves the card. `q` closes it without saving, and it is still there until the box for questions is closed. Cards of the deck were checked, so their text stays as it is, but they can be turned into a sentence card.
- **Wishes for a correction** (2026-12-26): a card can be changed although it is right, such as with a second translation. If a model claims a change that it did not make, it is asked once more, and then the window says so.
- **Height** (user's request, 2026-12-26): the box is as high as the talk, up to all of the space that the card leaves. Only then it scrolls.
- **Corrections** (user's request, 2026-12-26): `e` or `Ctrl+E` in the box has the model check the answered card, with what was said about it and what the dictionary says, and shows what it would change next to the old text. More can be said in the box below; `Ctrl+O` saves. Translations and notes can be corrected, Spanish text can not, as cards are recognised by it. Corrections are kept in the table `correction` and put on top of the deck files (`core/corrections.py`); going back to the first text ends one. The model is told to check first: the first complaint was about a card that was right, and it had simply agreed.
- **Three languages:** the model mixed them up, so texts are sent with the name of their language, and the instructions say how to keep them apart.
- **Help for the small model:** examples of good answers in the instructions, a reminder with the language next to each question, and checked facts from the vocabulary (forms, explanation) about words in quotation marks. Before that it answered English questions in German and called *estoy* regular.
- **Known limits** (2026-12-25, 8 questions): Claude made no mistake that I noticed. Qwen4-35B-A3B at 3 bits is now right about most rules, but its hints for open cards are weak and sometimes wrong.

### Errors

In a sentence, whether translated, dictated or in a grammar exercise, each mistake counts for the word it was made with (user's request): that word is listed here if it was started, and comes up more often in Review. A wrong article counts for its noun. The word asked for is not set back if it was right itself. `core/vocabulary.py` compares the sentences word by word.

**By skill** (M4.4, user's request, 2026-12-26; `core/skills.py`): each mistake is about one skill, and that decides the practice. No model is needed: the right answer and all forms are known.

- *Meaning, spelling, accents, gender and articles*: type the word (spelling includes swapped letters, *vaijar*).
- *Conjugation*: another form of the right verb, anywhere. Grammar exercises with that verb, tense and person, never the infinitive. It does not count against the word, neither in its schedule nor in how often it comes up.
- *Plurals and agreement*: the right noun or adjective with the wrong ending; the same goes for it. Practised in dictated sentences until M4.5 has exercises.
- *Small words*: object pronouns and the *a* before people with exercises of their rule, others in sentences.
- *Hearing*: another word in dictation. Practised in dictation.

A wrong sentence is named after its words, not after how many letters differ: *el* for *le* is another word, not a typo. If several kinds went wrong, all are told and saved.

The right stem with an ending that does not exist (*bailos*) is a mistake of conjugation, too; a missing, doubled or swapped letter is a typo. Where that is wrong, the learner can say so in the ask window: the model gets the saved mistakes of the card and may end its answer with `KIND 1: Spelling -> Conjugation` (user's request). It is told below the answer, and asking again changes it back.

The Errors tab is grouped by skill. "Repeated mistakes" in Today takes one skill at a time. Mistakes from before are sorted by what was typed when the app starts (`Study.sort_errors`).

Grouped by category with counts and recent examples. `Enter` practises that group. A mistake is fixed after two right typed answers. Two errors of the same kind on one item add an extra drill, a step of 4 exercises in Today.

### Stats

User's request (2027-01-02), to see how well it goes and to get feedback from other users (`core/stats.py`, `screens/stats.py`). Everything comes from answers that are saved anyway. Each row is a bar with a mark at the target and a verdict: `on target`, `hard`, `easy` or `too early to say`.

| Row | Answers | Target |
|---|---|---|
| Words typed, dictation | at least 12 hours after the previous answer to the same card, never the first one | 90%, what the scheduler aims for |
| Listen and understand | all, by the user's own rating (1 is wrong) | 90% |
| Grammar | the last 8 of each started rule | 70%, when the next rule comes |
| Hear the difference | the last 12 of each pair of sounds | 90% (user's decision) |

- **Verdict:** only from 20 answers on, for rules and sounds once the 8 or 12 are complete. The share may be off the target by what chance explains (one standard error, at least 3 points). A rule only has to reach its 70%, so it is never too easy.
- **Small mistakes** that count as right are shown below the row.
- **Also shown:** hard cards (3 mistakes among the last 12 answers) and their share of the typing mistakes, mistakes by skill, and the pace: words, days, exercises a day and the plan, finished plans, minutes a day. Minutes are the time between answers, without gaps of more than 3 minutes. Finished plans are measured by the plan of today, also for earlier days.
- **Period:** the last 14 days, with the change from the 14 days before if those had 20 answers. `t` switches to everything.
- **Report:** `y` copies it without the hard words, `Y` with them (user's decision). It is always in English, so that reports can be compared, and names rules by their id. It has numbers, the version, new words a day and whether accents are strict, and ends with two questions. Typed answers and the user's own words and sentences are never in it, hard words only from the deck. What was copied is also saved as `report.txt` in the data folder, as not every terminal lets programs copy. Loro sends nothing.

### Input

On terminals that are taller than wide, such as a phone, the key bar has two lines (`screens/key_bar.py`).

**No-mic mode** (`M` on the start screen, or `loro --no-mic`; user's request): the microphone is never opened and recording is hidden. With `PULSE_SERVER` set, sound goes to that PulseAudio server, so that Loro can run over SSH with the sound on a phone.


## 9. Grading typed answers

Pure functions in `grading.py`.

1. Apply Unicode NFC to both strings and trim outer whitespace. Case and final punctuation are ignored but shown.
2. Compare the strings character by character. **Never strip accents before deciding correctness.**
3. Classify:

| Case | Example | Result | FSRS |
|---|---|---|---|
| exact | *está* | correct | Good |
| accent only | *esta* for *está* | "accent missing" | Hard |
| another verb that is the same in German (Grammar only) | *aprendo español* for *estudio español* | "almost", names both verbs | Hard |
| subject between a question word and the verb (Grammar, own sentences) | *¿Qué tú estudias?* | says where it belongs | Again, Hard after *por qué* |
| ñ/n | *ano* for *año* | spelling error | Again |
| wrong or missing article | *el mesa* | article error | Again |
| small edit distance | *mercdo* | spelling error | Again |
| otherwise | *casa* for *mesa* | wrong word | Again |

**Checking the instructions** (user's request, 2026-12-26; `tools/check_llm.py`): after a change of what the models are told, it runs the tasks for which something else is sent than the last time, at least twice each, in about 2 minutes. Gemma on llama.cpp takes part (`--model NAME` for another one, such as `ollama/gemma4:26b`); `--claude` adds Claude after a change of the shared instructions, and `--judge` has Claude look for mistakes in the texts. `--full` runs every task, only when the user says so. `--pairs` runs tasks that exist both in English and in German, with the same card and the same checks, and compares the two (user's request, 2026-12-28). The mistakes in the second set stay hidden, as it must not be used for tuning.

**The same in German** (user's request, 2026-12-31): *Ich lerne Spanisch* is *aprendo* and *estudio*. In grammar translations, the other verb is as small a mistake as an accent: the rule counts as right, and the verb is saved under Meaning, to be practised. The rest has to be right, with the fitting form. The pairs are picked by hand in `data/grammar.toml` (`same_in_german`), each with the German that has to be in the sentence. Pairs whose difference matters, such as *conseguir* and *recibir*, are not in it.

**Explained mistakes** (user's request, 2026-12-26; `core/explain.py`): after a wrong answer in Review, Dictation and Grammar, the language model says in one or two sentences why, without being asked. Not for a wrong accent or letter, which the colours show, unless that makes another word (*el hambre* for *el hombre*), nor where a grammar rule has its own explanation. Three lines with a bar are kept free under the right answer from the start and never change their number, so nothing moves when the text comes. Going on stops the model. `x` on the start screen turns it on or off until the app ends; `explain_mistakes` in the settings says how it starts (on). The model is loaded when the first exercise is opened.

**Memory aids** (Eselsbrücken, user's request, 2026-12-29; `core/memory_aid.py`): each new word gets one, and each word that was not known or typed wrong. It stands below the note on the card, from then on whenever the card is shown.

- **Finding one:** the model has three ideas in one answer, Loro drops those whose German or English word does not sound like the Spanish one or is Spanish itself, and the model picks the best of the rest or none. If none is good, it tries once more, then never again on its own. Search starts with the question, for a new word also for the next two, so it is there with the answer. One search takes 3 to 5 s with Gemma 26B, two tries up to 20 s.
- **Tried and dropped:** JSON answers (worse ideas), thinking first (minutes), a single idea without a pick (every second one made no sense).
- **Never by Claude on its own** (user's request): only local or configured servers search without being asked. `e` finds another one with them, `E` asks Claude. The old one stays until there is a new one, and the model is told which ones were no good.
- **Feedback:** in the ask window the learner says what is wrong with it, or gives an own idea. For another one the answer ends with `AID: new`, and the search starts with what the learner said, because the ones that Gemma writes at once are bad. What the learner names (*with Picard and four lights*) has to be in the new one, and a word that they name need not sound like the Spanish one (2026-12-30). `AID: ...` saves an own idea, `AID: none` removes it.
- `memory_aids = false` in the settings turns the search off, `e`, `E` and the ask window still work. One for each language of the interface.

Config `strict_accents = true` changes accent-only errors to Again. All errors go in the error log and show expected and actual text together.

## 10. Milestones

Finish, test and demo each milestone before starting the next.

| | Deliverable | Done when |
|---|---|---|
| M0 | Spikes A and B | `RESULTS.md` written, user has decided |
| M1 | Skeleton, setup, DB, TTS cache, audio I/O | user can play, record and compare one phrase |
| M2 | Listen and repeat, Sounds, minimal pairs | sound units 1 to 4 usable |
| M3 | Starter deck, Review, FSRS | a full review session survives restart |
| M4 | Dictation, grading, Errors, Today | 20-minute session works end to end |
| M4.1 | Grammar: present tense on the verb cards, 11 rules with exercises, own sentences (section 8) | each rule can be learned, practised and repeated, and Today includes grammar |
| M4.2 | Questions about a card to a language model (section 8) | every kind of card can be asked about, and words from the answers can be added |
| M4.3 | Object pronouns, *gustar*, past and future, tenses on the verb cards (section 8) | each rule can be learned and practised, and cards show the unlocked tenses |
| M4.4 | Mistakes by skill, with fitting practice (section 8, Errors) | a verb form that was wrong brings conjugation practice |

All of them are done.

M5, pronunciation scores, was dropped by the user (2026-12-25). **v1 is complete.**

Added since, at the user's request: explained mistakes, own cards for words and corrections of cards, the German interface (section 8), and the choice of language models (M4.2).


### Later

- **M4.5** el/la and un/una, plurals, un or el or nothing, adjective endings and place.
- **M6 More grammar:** Next: the topics under "Next" in section 8, and free sentence building.
- **M7 Writing and translation:** edit in Neovim through `$EDITOR`. Raw text goes to a local LanguageTool server first. The LLM then returns JSON errors with an exact quote, minimal fix and reason. Reject any error whose quote is not in the original text.
- **M8 Speaking:** scripted dialogues, then live chat with Haru-4B if spike C passed. Pause the LLM meanwhile, since both share the GPU. Otherwise use speech recognition (Whisper on the NPU through FastFlowLM, or Parakeet v3 on CPU), then the language model, then Piper.

Do not add plugin systems or empty modules for any of this.

### Optional: a version for other people

User's idea (2026-12-26). Not a milestone. Parts are done; build the rest only when the user asks. It is here so that new code does not make it harder than necessary.

- **Any LLM source:** done (M4.2). Not tried: a hosted service.
- **Languages that the learner knows,** the native one first, with a level. They decide the language of translations, which comparisons are made, and what is expected in answers. Fixed to German and English now: the columns `de` and `en` in the data and the database, the prompts, and the word notes and lessons, which compare with German. The texts are the largest part of the work: write or generate them per language, and have them checked.
- **Interface language,** separate from that. English and German are done (section 8); another language needs a folder like `data/de` and its own version of `core/in_german.py`.
- **Installing.** `data/` is found relative to the repo now and has to be part of the package. The README is there (2026-12-27). Missing: a first start that offers the setup, and tests on macOS; only Linux is tried so far. No Windows version (user's decision, 2026-12-27): the README explains WSL, which is untested.
- **Small models** (tested 2026-12-26, 107 tasks each, twice; the README has the advice): the automatic checks pass for 97 % of the answers of Claude, 92 % of Gemma 4 26B, 88 % of E4B and 70 % of E2B. With Claude as a judge as well, E4B has 73 % and E2B 42 %, so E2B is not recommended. E4B gives in to wrong claims about a card and never changed the kind of a mistake when asked.
- **8 GB of RAM** (measured 2026-12-27, E4B without a graphics card, 16384 tokens): Ollama takes 6.8 GB, 5.8 without the image part; llama.cpp 7.8 GB, 5.6 with `--no-repack`. Half the context saves only 0.1 GB, so shorter instructions would save time and no memory. The README tells how to leave out the image part. Loro does not do that by itself (user's decision).
- **Licences.** Loro is under MIT (user's decision, 2026-12-27), apart from the data of others in `data/ATTRIBUTION.md`. Check before giving it out as one package: `piper-tts` is GPL, which would then apply to the whole package, the verb forms are CC BY-SA, and the attributions also have to be shown in the app.
- **Personal things:** A way to export and import progress.

## 11. Tests

- `grading.py`: table-driven tests for every row above, plus NFC/NFD input, ¿¡ and capital letters
- `srs.py`: state survives saving and loading
- TUI: Textual pilot tests for the listen-and-repeat keys; confirm that recording alone writes no error
- Offline: the test suite passes with network access blocked
- Slow tests using real models are marked and excluded by default

## 12. Known risks

| Risk | Response |
|---|---|
| Piper mispronounces isolated words | native recordings where available |
| German glosses missing for some words | draft them, mark as unreviewed, show the list to the user |
| Laptop microphone noise | level meter; suggest a headset |

## 13. Working agreement

- Start with phase 0 only, then stop for the user's decision.
- Ask before adding a dependency not listed here or changing anything in section 2.
- Report test results honestly, including failed spikes.
- Do not push, publish or upload anything. Recordings never leave the machine.
