# Loro: offline Spanish trainer (TUI)

Working title, "loro" = parrot. This is the build spec for Claude Code.

## 1. Goal

A keyboard-driven terminal app that teaches Castilian Spanish from zero, written and spoken, to one user. After the initial downloads, it runs entirely offline.

**User:** native German speaker, very good English, zero Spanish. The UI is in English. Glosses are shown in both German and English.

### v1 scope

1. Sounds and letters
2. Hear the difference (minimal pairs)
3. Listen and repeat, with optional judgement
4. Vocabulary with spaced repetition
5. Dictation
6. Grammar: the present tense, with rules and exercises (M4.1, added at the user's request)

v1 needs **no local LLM and no speech-to-text**. Do not add either before M6. The exceptions, both at the user's request: `Ctrl+N` has Claude Code translate their own sentences (M4.1), and `a` asks a model about a card (M4.2).

### Not in v1

Grammar beyond the present tense, free sentence building, dialogues, free writing, live chat. Section 10 outlines them so the v1 design does not block them.

## 2. Principles

1. **Code grades, the LLM explains.** Anything with a known answer is checked deterministically.
2. **Never silently correct.** Store and show exactly what the user typed. Every deviation is visible.
3. **Judgement is opt-in.** In listen-and-repeat, nothing is analysed, scored or logged as an error until the user presses the judge key.
4. **Prefer "not sure" to a wrong flag.** A false pronunciation error is worse than a missed one.
5. **Castilian only.** *Distinción* (θ/s), *vosotros*, Spain vocabulary (*coche, ordenador, móvil, zumo, patata*). Watch for Latin American entries in frequency lists.
6. **Offline at runtime.** Only the `loro setup` command may use the network, and, at the user's request, `Ctrl+N`: it sends the typed German sentence to Claude. Questions about a card (M4.2) go to the llama.cpp server of this machine, or to Claude if the user switches to it with `Ctrl+T`. Any local server binds to 127.0.0.1.

## 3. Environment

- Omarchy (Arch) Linux, PipeWire, Neovim
- AMD Ryzen AI 9 HX 370, Radeon 890M, 64 GB unified memory
- llama.cpp and Ollama already installed (unused in v1)
- Python 3.11, pinned and managed with `uv`. Do not use the system Python.
- Type hints everywhere; `basedpyright` and `ruff` must pass, configured as described in `CLAUDE.md`
- PyTorch, if used, must be the CPU build. Do not pull CUDA packages.

| Purpose | Choice |
|---|---|
| TUI | Textual |
| Storage | SQLite via stdlib `sqlite3` |
| Scheduling | `fsrs` (py-fsrs) |
| Reference voice | Piper, `es_ES` sharvard medium (male and female) |
| Expected phonemes | `espeak-ng`, voice `es` |
| Phoneme recogniser | see spike A |
| Audio I/O | `sounddevice`, 16 kHz mono recording |

Check current package names, APIs and licences before pinning them. Do not rely on memory.

## 4. Phase 0: spikes (do these first)

Throwaway scripts in `spikes/`, with results written to `spikes/RESULTS.md`. **Stop and report to the user after this phase.**

### Spike A: can we detect Spanish sound errors?

Candidate models, all on Hugging Face:

- `Cnam-LMSSC/wav2vec2-spanish-phonemizer`: MIT, reports 2.94% phoneme error rate, but on read audiobook Spanish. The full phoneme inventory is undocumented.
- `mouthful/wav2vec2-large-lv60-spanish-phone`: IPA vocabulary inherited from its multilingual base. Tuned partly on Latin American speech, so check θ carefully.
- `facebook/wav2vec2-xlsr-53-espeak-cv-ft`: multilingual baseline.

Steps:

1. Dump each vocabulary. Check for θ, s, ɾ, r, ɲ, x, β, ð, ɣ, ʝ/ʎ, and for German-type errors: ʁ, z, v, ts, ə.
2. Collect at least 10 native Castilian recordings per word for *pero/perro*, *caro/carro*, *casa/caza*, *pena/peña*. TTS clips are useful for smoke tests but do not count as evidence.
3. Score each clip against both words of its pair (section 7).
4. Have the user record the same words, plus deliberate errors: throat *r*, voiced initial *s*, German *ts* for *z*.

**Pass:** at least 90% of native clips preferred the correct word, per pair. Report results per sound, since a model may work for *ñ* and fail for *rr*.
**Fail:** disable judgement for that sound and keep record-and-compare. Do not ship an unreliable judge.

### Spike B: is the reference voice good enough?

Generate 20 single words and 20 short phrases with Piper, both speakers, at normal and slow speed. Include the pairs above. The user listens and decides. Isolated words are often weak in TTS. If they are, prefer native recordings linked from Wiktionary (Spain-tagged) and fall back to Piper.

### Spike C: Haru on the 890M (optional, for M8)

Run `speech talk haru-4b:q8_0 --live` using speech.cpp's Linux Vulkan build, with wired headphones. Each step must stay under 133 ms. Record p50/p99 step times and the user's opinion of the Spanish accent.

## 5. Structure

```
loro/
  pyproject.toml
  SPEC.md
  spikes/
  data/                 # checked-in, human-reviewable
    starter_words.tsv
    phrases.tsv
    sounds.toml
    minimal_pairs.tsv
    verb_forms.tsv      # M4.1, from Wiktionary
    verb_sentences.tsv  # M4.1, exercises are made from these
    grammar.toml        # M4.1, the rules in teaching order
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
      verbs.py          # M4.1: verb forms and what is special about them
      grammar.py        # M4.1: rules, exercises, checking
      vocabulary.py     # M4.1: finds the deck words of a sentence
      translate.py      # M4.1: own sentences, through Claude Code
      ask.py            # M4.2: questions about a card, to llama.cpp or Claude Code
    audio/
      io.py             # record, play
      tts.py            # Piper + file cache
    pron/
      g2p.py            # text -> expected phonemes
      recogniser.py     # audio -> CTC log-probabilities
      judge.py          # scoring and flags
    setup.py            # downloads and data import
  tests/
```

- `core`, `audio` and `pron` must not import Textual.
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

`starter_words.tsv` holds the first 500 or so items: frequent words plus set phrases (*buenos días, por favor, no entiendo*). Columns: `es, pos, gender, de, en, note, example_es, example_de, example_en, tags`.

- Draft the deck, then check every Spanish word and gender automatically against the Wiktionary extract. List all mismatches for the user.
- Nouns always include the article: *la mesa*, and *el agua (f.)*.
- Use `note` where German and English diverge or mislead:
  - *once* = 11, not English "once"
  - *carta* = letter or menu, not German *Karte* in general
  - *saber/conocer* = *wissen/kennen*, where English has only "know"
  - *ser/estar*: neither language separates them
  - *tú/vosotros* = *du/ihr*
- The full deck should reach about 3000 words (user's decision, 2026-12-24). Extend it by lemma frequency after M3, in batches, each checked with `tools/check_deck.py`.
- No topic is prioritised yet. `tags` allows topic ordering later.

### Schema (minimum)

```sql
item(id, es, pos, gender, de, en, note, tags, freq_rank)
example(id, item_id, es, de, en, source)
card(id, item_id, kind, fsrs_state_json, due, suspended)
  -- kind: recognise | produce | dictate
review(id, card_id, ts, rating, answer_raw, correct, duration_ms)
take(id, item_id, ts, wav_path, judged, result_json)
error(id, ts, source, category, item_id, expected, actual, detail_json)
  -- category: accent | spelling | wrong_word | article | form | sound:<phoneme>

-- M4.1
rule(id, started, fsrs_state_json, due)
rule_answer(id, ts, rule, item_id, kind, sentence, answer_raw, correct, duration_ms)
  -- item_id: the verb; kind: gap | swap | negate | future | translate
own_sentence(item_id, created, also_json)
own_word(item_id, created, forms_json)
own_sentence_word(sentence_id, item_id)
word_result(id, ts, item_id, correct)  -- every word of an answer
dictated(id, ts, text)
```

- Use `PRAGMA user_version` for migrations, with a backup before each one.
- `answer_raw` is stored byte for byte.
- Each card kind is scheduled separately.
- Keep the last 5 takes per item; delete older WAV files.

## 7. Pronunciation judge

Input is a recording plus its **known** target text. Free speech is not judged.

1. Get expected phonemes from `espeak-ng` for the whole phrase, so linking and soft *b/d/g* are included. Map symbols to the model's inventory. Test this mapping thoroughly.
2. Trim silence. If the clip is too short, clipped or too quiet, return `retry` with the reason.
3. Run the recogniser to get CTC log-probabilities.
4. **Match check:** if greedy output is far from the target (start with phoneme distance above 0.6), return `retry`: "That didn't sound like this phrase."
5. For each phoneme, compute the CTC log-likelihood of the target and of variants with that phoneme swapped for a likely confusion or dropped. Batch these.
6. Flag a sound when a variant beats the target by more than a per-sound threshold.
7. Set thresholds from native recordings so that no more than about 5% of correct sounds are flagged. Keep them in a data file, not in code.

Starting confusion list, limited to symbols the model has:

| Target | Likely German-speaker errors |
|---|---|
| r (*rr*) | ɾ, ʁ |
| ɾ | ʁ, r, l |
| θ | ts, s |
| s | z, ʃ |
| b/β | v |
| ɲ | n |
| x | ç, h |
| a, e, o (unstressed) | ə |
| final d/ð | t |

*b* and *β* are variants of one Spanish sound, so never report them as errors against each other. The same applies to *d/ð* and *g/ɣ*. Aspirated *p/t/k* and missing word linking are probably not detectable this way: teach them, but do not judge them unless spike A proves otherwise.

Result: a number from 0 to 100 for each judged sound, or `retry` with the reason. (User's decision, 2026-12-24; this replaces the earlier `ok` / `flags` / `unsure` categories.)

- **Calibrated:** the number is the estimated probability that the intended sound was said rather than a listed confusion. Of all sounds scored near 80, about 80% should be right. Fit the mapping from log-likelihood margin to probability per sound, on native clips plus known errors, and check it on held-out clips.
- Do not show raw model scores as if they were calibrated. A sound without enough data to calibrate gets no number and is shown as "not scored".
- List the lowest numbers first. The per-sound threshold from step 7 decides which sounds also get a tip and an `error` entry, at most 2 per take.
- Each tip is fixed text from `sounds.toml`, for example: "*rr* 23: sounded like a single tap. Keep the tongue tip loose and push more air."

## 8. Screens

Tabs: `Today | Sounds | Review | Dictation | Errors`

### Listen and repeat (shared component)

Used by Sounds and Review, and the centre of the app.

```
┌ Listen and repeat ────────────────── 4/12 ┐
│                                           │
│   el perro                                │
│   der Hund · the dog                      │
│                                           │
│   Takes: ● ● ○        last: not judged    │
├───────────────────────────────────────────┤
│ space play  s slow  r record  c compare   │
│ j judge     v voice n next    ? help      │
└───────────────────────────────────────────┘
```

| Key | Action |
|---|---|
| `space` | play the reference, any number of times |
| `s` | play it slowly |
| `r` | start or stop recording (stops automatically after 10 s) |
| `c` | play the reference, then the latest take |
| `Shift+C` | the same with the reference at normal speed |
| `p` | play only the latest take; during a recording, stop it first |
| `j` | judge the latest take |
| `v` | switch male/female voice |
| `n` | next item, always allowed |

- Playback and recording never overlap.
- Skipping without recording or judging has no penalty.
- Only a judged take may write to `error`.
- There is no attempt limit and no automatic judgement.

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

**Hear the difference:** play a sentence that fits both words of a pair, with one of them at random, and let the user press `1` or `2`. Normal speed, since slow single words were too easy (user's decision, 2026-12-24). Track accuracy per contrast. There is only one voice, because the user rejected the female one.

### Review

- **Recognise:** Spanish text and audio; reveal German and English; self-grade with `1` to `4`.
- **Produce:** both glosses shown; type the Spanish, including the article. Audio plays after the answer. `p` (or `Enter`) opens listen and repeat, for a new word already before its meaning is shown.
- Unlock `produce` and `dictate` after the first successful `recognise`.
- If the user types a different valid word with the same meaning, say "also correct, looking for ..." and allow another try without penalty.

- At least 10 other questions come between two questions about the same word, whatever their kind: review, dictation and grammar count together (user's request, 2026-12-25; before, the first typed question followed a new word almost at once). Only with too few words does a word come back earlier, the one asked the longest ago first, and a note says so. Drills of chosen mistakes and grammar rules about one or two verbs have to repeat. There is one learning step of 10 minutes. `+` adds 5 new words beyond the daily limit.
- Every deck entry has an explanation of one to three lines (about 130 characters) in `note`: use, forms, opposites and traps for German speakers.
- Colours follow the user's Neovim theme, Shades of Purple (`screens/theme.py`): Spanish yellow, examples green, mistakes pink.
- About 80% of the questions about known words are typed (user's decision, 2026-12-24): typed cards go first, extra practice favours them, and a right typed answer also counts for the meaning card of that word.
- `c` during a recording starts the reference at once and keeps recording for another half second, so that a word still being said is not cut off.
- 8 new words a day are the start, not a limit (user's request: 15 words were too few). When nothing is due and at least 90% of the last 20 answers were right, more new words come in, one after every two other questions. `auto_new_words = false` turns that off.
- Every right translation into Spanish in a row halves the chance that extra practice asks for the meaning of that word; from three in a row, translating also postpones the scheduled meaning question. A mistake resets this (user's request).
- **Rest** (user's request, `core/rest.py`): after 3 right answers in a row, of any kind, a word is left out until tomorrow. Back again, 2 right answers in a row give it a rest of 2 days, then 4, 8 and so on up to 64. A mistake ends the rest and starts from the beginning. This applies to Review, Dictation and, where the rule has other verbs, Grammar. FSRS still decides when a card is due; a due card waits for the end of the rest.
- When all known words rest, new ones come up, whatever the daily amount. While more than 20 reviews are due, new words wait, except on demand with `+`.
- The session never runs dry (user's decision, 2026-12-24). When nothing is due, it goes on with known words that do not rest as extra practice. Words with mistakes among their last 8 answers come up more often. A right answer before the due date does not change the schedule; a wrong one does.

### Dictation

Audio only, unlimited replays (`Ctrl+Space`) and normal speed (`Ctrl+S`). The user types, submits, and sees a character diff. Start with words; once a word went well, sentences with it follow, each time the one not heard for the longest (user's request: fewer repeats). They come from all word cards and grammar exercises, have up to 8 words and at most one that the user has not started, which is explained after the answer. The example of the word itself is always allowed. Words that sound like another one (*sí/si, tú/tu, hay/ahí*) are only dictated in a sentence. Slow by default, like everything else (user's decision). A missing space is a mistake and is shown as ␣, except after a comma; punctuation is ignored. `x` plays the example sentence after an answer in Review and Dictation (`Shift+X` at normal speed), and switches between word and sentence in listen and repeat, so that sentences can be heard and practised before they are dictated (user's request).

### Real voices

User's request (2026-12-25): a real person instead of the computer voice wherever there is a recording. The source is the Sharvard corpus (studio quality, CC BY 4.0): a man, on whom the computer voice was trained, and a woman say the same 700 sentences. `loro setup` downloads it and keeps only what is needed. The user rated the voices with single words (1 good to 3 bad): man 1.0, woman 1.3, computer 2.0; for sentences man 1.0, woman 1.2, computer 1.1. The speaker *arh* from Tatoeba was tried and removed (user's decision): poor sound.

- **Playback** (`PlaybackScreen.voice`): any text is said by the first of man, woman and computer who has it (user's decision). People speak at normal speed first, the computer slowly; `s` plays the other speed. `v` repeats what was heard last with the next voice, and shows its name.
- **Idle:** silence keeps the headset awake, with a buffer of half a second to save CPU. After 30 seconds without focus the app releases output and microphone, and opens them again on focus. In tmux this needs `focus-events on`.
- **Sentences:** 58 Sharvard sentences suit the deck and were translated for this project (`data/studio_sentences.tsv`). The computer says the example sentences on the word cards.
- **Dictation and grammar** prefer recorded sentences.
- **Listen and understand** (`core/listening.py`, `screens/voices.py`): hear a recording, think of the meaning, `Enter` shows text and translations, grade with `1` to `4`. Part of Today, and mixed into Review after every fourth word. Due ones and new ones in turn. A new sentence has at most one word that the user has not started, which is explained; those without any come first. The schedule is FSRS in its own tables. The answers do not count for the words.
- **Single words** (user's request) are cut out of the 700 sentences, with their article. `tools/cut_words.py` finds the place by lining the recording up with the computer voice, whose word times are known, and keeps a cut only if voxtype hears exactly that word. `data/studio_words.tsv` holds the times. Words that are not in the corpus, or without a good cut, are spoken by the computer.
- `tools/check_recordings.py` lets voxtype (Whisper) transcribe every recording and compares the result with the text.

### Today

A plan of 72 exercises: 40 of review, 10 of grammar, 8 of dictation, 6 of listen and understand (if any fit), 4 of listen and repeat, 4 of minimal pairs from the weakest sound unit (user's request: counted, not timed, because quick exercises such as minimal pairs came up too often). All kinds are shuffled (user's decision, 2026-12-24): short turns of 1 to 4 questions in random order, never the same kind twice in a row while others are left, spread so that every kind lasts until near the end. The microphone stays open meanwhile, so that switching causes no delay. Progress is saved per day. In no-mic mode, Today leaves out listen and repeat, which stays open for later that day. The user can skip or stop at any point. Default is 8 new words per day, configurable; days without the app add none (user's decision). New words are mixed in between due reviews, one after every two others.

### Grammar

Milestone M4.1, built before M5 at the user's request (2026-12-25): verbs first, without an LLM.

- **Verb cards:** every verb card shows the six present-tense forms with endings and irregular parts in colour, what is irregular and why, and example sentences. Irregular ones have a red label `irregular` in the title from the start (user's request). Regular verbs get no explanation, and what holds for all verbs is only in the grammar rules (user's request). Forms come from Wiktionary (`tools/make_verb_forms.py` writes `data/verb_forms.tsv`). The text is put together by `core/verbs.py`. A card that is too long for the screen first gets wider, with its text in two or three columns (`screens/columns.py`), and only then scrolls; the status line stays visible.
- **Rules:** `data/grammar.toml`, 11 rules in a fixed order. A rule is shown first, then used. One new rule a day, once at least 70% of the last 8 answers to the latest one were right; `+` brings the next one at once.
- **Exercises:** made from `data/verb_sentences.tsv`: fill the gap, change the person, say no, future with *ir a*, translate. The first four right answers of a rule are the easier kinds. Only sentences marked `swap` may be changed automatically.
- **Grading:** a fitting subject pronoun is optional. A wrong verb form is its own category (`form`) and gets an explanation. Words not started yet are translated below the sentence.
- **Schedule:** one FSRS card per rule. Rules with mistakes come up more often, with other sentences. Words met in own sentences and in grammar exercises come before other new words, then the first six verbs of the current rule. Review and Today show how many of each kind are waiting (user's request).
- **Next:** el/la and un/una, plurals, adjective endings; later *gustar*, object pronouns, past tenses.

### Own sentences

Part of M4.1, user's request (2026-12-25). `Ctrl+N` on any screen: type a German word or sentence, Claude Code translates it, the user sees the result and saves or discards it. A single word or expression gets a word card with an example, and forms for a verb, or is moved to the front if it is in the deck; a sentence gets a sentence card (user's request).

- **Card:** German and English are shown, the user types the Spanish. The translator also returns other right answers, which all count. The typed card is due at once, the meaning a day later. The sentence is then part of Review, Dictation (up to 8 words) and listen and repeat. It does not count towards the new words of the day.
- **Translator:** `core/translate.py`. `ClaudeCode` runs `claude --print` without tools, sessions or user settings and with a JSON schema. A local model replaces it later by offering the same `translate()`. `translate_model` in the config chooses the model.
- **Vocabulary:** the translator also returns the words of the sentence. Those missing from the deck are added with meaning, note and, for verbs, the six forms (checked for plausibility only). Deleting a sentence deletes its words that were never started.
- **Tab "Mine":** all own sentences; practise them or delete one.

### Questions about a card

Milestone M4.2, user's request (2026-12-25). `a` on any card (`Ctrl+A` while typing an answer) opens a box below it, so that the card stays visible. `Enter` sends, follow-ups remember the talk until the card changes, `Esc` closes the box and stops the answer. Nothing is saved, and no answer changes a schedule.

- **What is sent** (`card()` of each screen, `core/ask.py`): the card as text, what happened on it so far, the started words, and instructions. A card that is not answered yet is marked, so that the model gives a hint only. In dictation and listening it does not even get the text.
- **Models:** the one that is loaded or asleep on the llama.cpp router (`127.0.0.1:9931`), so that a question never pushes out a model in use; with none, `llama_model` from the settings. `Ctrl+T` switches to Claude Code and back. Never automatically, since that sends the card to Anthropic. Without thinking: the first words come after 1 to 2 s instead of 12 s, and the answer was not better with it.
- **Box:** only the question line at first (user's request). It grows when a question is sent.
- **Examples** come as a Markdown list, `- Spanish = translation`, shown in colour. `Ctrl+P` plays one after the other, `Ctrl+S` the same one at the other speed (user's request).
- **New cards:** `Ctrl+N` adds the example that was played last, or else the word or sentence that the model suggests with a line `ADD: estar`, which is not shown, or else a new word in quotation marks in the question. A deck word goes before the other new words. Otherwise the model writes a card of the right kind, which the user sees before a second `Ctrl+N` saves it.
- **Help for the small model:** examples of good answers in the instructions, a reminder with the language next to each question, and checked facts from the vocabulary (forms, explanation) about words in quotation marks. Before that it answered English questions in German and called *estoy* regular.
- **Known limits** (2026-12-25, 8 questions): Claude made no mistake that I noticed. Qwen4-35B-A3B at 3 bits is now right about most rules, but its hints for open cards are weak and sometimes wrong.

### Errors

In a sentence, whether translated, dictated or in a grammar exercise, each mistake counts for the word it was made with (user's request): that word is listed here if it was started, and comes up more often in Review. A wrong article counts for its noun. The word asked for is not set back if it was right itself. `core/vocabulary.py` compares the sentences word by word.

Grouped by category with counts and recent examples. `Enter` practises that group. A mistake is fixed after two right typed answers. Two errors of the same kind on one item add an extra drill, a step of 4 exercises in Today.

### Input

On terminals that are taller than wide, such as a phone, the key bar has two lines (`screens/key_bar.py`).

**No-mic mode** (`m` on the start screen, or `loro --no-mic`; user's request): the microphone is never opened and recording is hidden. With `PULSE_SERVER` set, sound goes to that PulseAudio server, so that Loro can run over SSH with the sound on a phone.

Single-letter shortcuts work only when no text field has focus. Text screens use `Ctrl` or `Alt` shortcuts. A German layout can type accents with dead keys; also provide `Alt+n` for ñ and helpers for ¿ and ¡. Check that all shortcuts work in the user's terminal.

## 9. Grading typed answers

Pure functions in `grading.py`.

1. Apply Unicode NFC to both strings and trim outer whitespace. Case and final punctuation are ignored but shown.
2. Compare the strings character by character. **Never strip accents before deciding correctness.**
3. Classify:

| Case | Example | Result | FSRS |
|---|---|---|---|
| exact | *está* | correct | Good |
| accent only | *esta* for *está* | "accent missing" | Hard |
| ñ/n | *ano* for *año* | spelling error | Again |
| wrong or missing article | *el mesa* | article error | Again |
| small edit distance | *mercdo* | spelling error | Again |
| otherwise | *casa* for *mesa* | wrong word | Again |

Config `strict_accents = true` changes accent-only errors to Again. All errors go in the error log and show expected and actual text together.

## 10. Milestones

Finish, test and demo each milestone before starting the next.

| | Deliverable | Done when |
|---|---|---|
| M0 | Spikes A and B | `RESULTS.md` written, user has decided |
| M1 | Skeleton, setup, DB, TTS cache, audio I/O | user can play, record and compare one phrase |
| M2 | Listen and repeat, Sounds, minimal pairs (no judge) | sound units 1 to 4 usable |
| M3 | Starter deck, Review, FSRS | a full review session survives restart |
| M4 | Dictation, grading, Errors, Today | 20-minute session works end to end |
| M4.1 | Grammar: present tense on the verb cards, 11 rules with exercises, own sentences (section 8) | each rule can be learned, practised and repeated, and Today includes grammar |
| M4.2 | Questions about a card to a language model (section 8) | every kind of card can be asked about, and words from the answers can be added |
| M5 | Judge for the sounds that passed spike A | false-flag target met on held-out native clips |

**v1 is complete after M5.**

### Later

- **M6 More grammar:** the present tense is done in M4.1. Next: the topics under "Next" in section 8, and free sentence building.
  Adds the LLM: Qwen4-35B-A3B Q4 on llama.cpp with Vulkan (needs a build from 3 December 2026 or later), through the OpenAI-compatible API.
- **M7 Writing and translation:** edit in Neovim through `$EDITOR`. Raw text goes to a local LanguageTool server first. The LLM then returns JSON errors with an exact quote, minimal fix and reason. Reject any error whose quote is not in the original text.
- **M8 Speaking:** scripted dialogues, then live chat with Haru-4B if spike C passed. Pause the LLM meanwhile, since both share the GPU. Otherwise use speech recognition (Whisper on the NPU through FastFlowLM, or Parakeet v3 on CPU), then Qwen, then Piper.

Until M6, apart from the translator of M4.1 and the questions of M4.2, do not add LLM abstractions, plugin systems or empty modules.

## 11. Tests

- `grading.py`: table-driven tests for every row above, plus NFC/NFD input, ¿¡ and capital letters
- `g2p.py`: fixed expectations for all minimal pairs and sound-unit words
- `judge.py`: synthetic CTC matrices for a correct sound, substitution, dropped sound, silence and wrong phrase
- `srs.py`: state survives saving and loading
- TUI: Textual pilot tests for the listen-and-repeat keys; confirm that recording alone writes no error
- Offline: the test suite passes with network access blocked
- Slow tests using real models are marked and excluded by default

## 12. Known risks

| Risk | Response |
|---|---|
| Judge is unreliable on learner speech; published figures cover native readers | spike A, per-sound enablement, calibrated numbers, "not scored" |
| Recogniser cannot represent German-type errors | try the multilingual models; otherwise compare only |
| Piper mispronounces isolated words | native recordings where available |
| German glosses missing for some words | draft them, mark as unreviewed, show the list to the user |
| Laptop microphone noise | level meter and `retry`; suggest a headset |

## 13. Working agreement

- Start with phase 0 only, then stop for the user's decision.
- Ask before adding a dependency not listed here or changing anything in section 2.
- Report test results honestly, including failed spikes.
- Do not push, publish or upload anything. Recordings never leave the machine.
