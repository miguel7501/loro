# Attribution

| What | Source | Licence |
|---|---|---|
| Reference voice `es_ES-sharvard-medium` (downloaded by `loro setup`) | [Piper voices](https://huggingface.co/rhasspy/piper-voices), trained on the [Sharvard corpus](https://datashare.ed.ac.uk/handle/10283/574) | CC BY 3.0 |
| Studio recordings, also of single words cut out of them (downloaded by `loro setup`) | [Sharvard corpus](https://zenodo.org/records/3547446), V. Aubanel, M. L. García Lecumberri, M. Cooke | CC BY 4.0 |
| 58 of its sentences in `recordings.tsv`, translated for this project; cuts in `studio_words.tsv` | the same | CC BY 4.0 |
| Recordings, also of single words cut out of them (downloaded by `loro setup`, not part of the repository) | arh, for the [Tatoeba Project](https://tatoeba.org/en/user/profile/arh) | [CC BY-NC-ND 3.0](https://creativecommons.org/licenses/by-nc-nd/3.0/) |
| Sentences and most translations in `recordings.tsv`, some translations changed | [Tatoeba](https://tatoeba.org) | [CC BY 2.0 FR](https://creativecommons.org/licenses/by/2.0/fr/) |
| Verb forms in `verb_forms.tsv` | [Wiktionary](https://en.wiktionary.org), through [kaikki.org](https://kaikki.org/dictionary/Spanish/) | CC BY-SA |

The vocabulary deck, example sentences, grammar rules, sound units and minimal pairs were written for this project.
`tools/check_deck.py` compares the deck with these sources, but copies nothing from them:

| What | Source | Licence |
|---|---|---|
| Words, genders, meanings | [Wiktionary](https://en.wiktionary.org) extract from [kaikki.org](https://kaikki.org/dictionary/Spanish/) | CC BY-SA |
| Lemma frequency | [doozan/spanish_data](https://github.com/doozan/spanish_data) | CC BY-SA |
