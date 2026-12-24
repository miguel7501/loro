# Phase 0 results

Date: 2026-12-24. Status: spike B decided. Spike A done, including user recordings.

## Spike B: reference voice

Piper 1.9.2, `es_ES-sharvard-medium`, 20 words and 20 phrases, both speakers, two speeds.
User ratings: 30 good, 10 usable, 0 bad. Nine of the ten "usable" items are single words.

**User's decision:** male voice only (the female voice is not good enough), and slow (`length_scale` 1.5) as the default speed.

Consequences for the build: `space` plays slow; `s` should switch to normal speed; the `v` voice key and
"vary the voice" in Hear the difference have no second voice to use.

## Spike A: detecting sound errors

### Method

- Native clips from Common Voice 22 (CC0) and MSWC (CC BY 4.0, single words cut out of Common Voice sentences).
  Only speakers who tagged their accent as north or central Spain; Andalusia and the Canaries are
  excluded because many speakers there do not separate θ and s.
- *pero* and *casa* capped at 80 clips per set. "Other" archives were read until 4 more *carro* clips were found.
- Each clip is scored against both words of its pair by CTC log-likelihood. *sentence* scores the full sentence with
  only the pair word swapped; *isolated* scores the cut-out word.
- "Pass" here needs 90% for **each word** of the pair. This is stricter than pooling the pair, where a model that
  always answers *casa* could look good.

### Vocabulary

All three have θ s ɾ r ɲ x β ð ɣ ʝ ʎ. `mouthfool` and `facebook` also have ʁ z v ts ə ʃ ç h.
`cnam` lacks ʁ z v ts ə ç h, so it cannot represent most German-type errors.

### Scores

#### cnam

| set | pair | word: correct/clips (speakers) | word: correct/clips (speakers) | worst word | pass |
|---|---|---|---|---|---|
| isolated | pero/perro | pero: 80/80 (10) | perro: 26/45 (14) | 58% | no |
| isolated | caro/carro | caro: 7/7 (3) | carro: 3/5 (5) | 60% | no |
| isolated | casa/caza | casa: 78/80 (21) | caza: 8/22 (14) | 36% | no |
| isolated | pena/peña | pena: 13/13 (4) | peña: 2/9 (4) | 22% | no |
| sentence | pero/perro | pero: 80/80 (71) | perro: 28/30 (22) | 93% | yes |
| sentence | caro/carro | caro: 12/12 (9) | carro: 8/11 (11) | 73% | no |
| sentence | casa/caza | casa: 73/80 (56) | caza: 34/44 (29) | 77% | no |
| sentence | pena/peña | pena: 22/22 (11) | peña: 21/25 (13) | 84% | no |

Native clips where an error variant beat the target (threshold 0):

- isolated: caro→r 0/7, caro→l 0/7, carro→ɾ 2/5, casa→ʃ 0/80, casa→θ 2/80, caza→ts 0/22, caza→s 14/22, pena→ɲ 0/13, pero→r 0/80, pero→l 4/80, perro→ɾ 19/45, peña→n 7/9
- sentence: pero→r 0/80, pero→l 0/80, casa→ʃ 0/80, casa→θ 7/80, carro→ɾ 3/11, caza→ts 0/44, caza→s 10/44, perro→ɾ 2/30, caro→r 0/12, caro→l 0/12, peña→n 4/25, pena→ɲ 0/22

#### mouthfool

| set | pair | word: correct/clips (speakers) | word: correct/clips (speakers) | worst word | pass |
|---|---|---|---|---|---|
| isolated | pero/perro | pero: 80/80 (10) | perro: 37/45 (14) | 82% | no |
| isolated | caro/carro | caro: 7/7 (3) | carro: 3/5 (5) | 60% | no |
| isolated | casa/caza | casa: 80/80 (21) | caza: 0/22 (14) | 0% | no |
| isolated | pena/peña | pena: 13/13 (4) | peña: 8/9 (4) | 89% | no |
| sentence | pero/perro | pero: 79/80 (71) | perro: 28/30 (22) | 93% | yes |
| sentence | caro/carro | caro: 12/12 (9) | carro: 10/11 (11) | 91% | yes |
| sentence | casa/caza | casa: 80/80 (56) | caza: 0/44 (29) | 0% | no |
| sentence | pena/peña | pena: 22/22 (11) | peña: 23/25 (13) | 92% | yes |

Native clips where an error variant beat the target (threshold 0):

- isolated: caro→ʁ 0/7, caro→r 0/7, caro→l 0/7, carro→ɾ 2/5, carro→ʁ 0/5, casa→z 0/80, casa→ʃ 0/80, casa→θ 0/80, caza→ts 0/22, caza→s 22/22, pena→ɲ 0/13, pero→ʁ 0/80, pero→r 0/80, pero→l 4/80, perro→ɾ 8/45, perro→ʁ 0/45, peña→n 1/9
- sentence: pero→ʁ 0/80, pero→r 1/80, pero→l 0/80, casa→z 0/80, casa→ʃ 0/80, casa→θ 0/80, carro→ɾ 1/11, carro→ʁ 0/11, caza→ts 1/44, caza→s 44/44, perro→ɾ 2/30, perro→ʁ 0/30, caro→ʁ 0/12, caro→r 0/12, caro→l 0/12, peña→n 2/25, pena→ɲ 0/22

#### facebook

| set | pair | word: correct/clips (speakers) | word: correct/clips (speakers) | worst word | pass |
|---|---|---|---|---|---|
| isolated | pero/perro | pero: 50/80 (10) | perro: 45/45 (14) | 62% | no |
| isolated | caro/carro | caro: 3/7 (3) | carro: 5/5 (5) | 43% | no |
| isolated | casa/caza | casa: 79/80 (21) | caza: 13/22 (14) | 59% | no |
| isolated | pena/peña | pena: 13/13 (4) | peña: 9/9 (4) | 100% | yes |
| sentence | pero/perro | pero: 79/80 (71) | perro: 26/30 (22) | 87% | no |
| sentence | caro/carro | caro: 11/12 (9) | carro: 9/11 (11) | 82% | no |
| sentence | casa/caza | casa: 79/80 (56) | caza: 40/44 (29) | 91% | yes |
| sentence | pena/peña | pena: 22/22 (11) | peña: 24/25 (13) | 96% | yes |

Native clips where an error variant beat the target (threshold 0):

- isolated: caro→ʁ 0/7, caro→r 4/7, caro→l 0/7, carro→ɾ 0/5, carro→ʁ 0/5, casa→z 0/80, casa→ʃ 7/80, casa→θ 1/80, caza→ts 1/22, caza→s 9/22, pena→ɲ 0/13, pero→ʁ 1/80, pero→r 30/80, pero→l 12/80, perro→ɾ 0/45, perro→ʁ 0/45, peña→n 0/9
- sentence: pero→ʁ 0/80, pero→r 1/80, pero→l 0/80, casa→z 0/80, casa→ʃ 0/80, casa→θ 1/80, carro→ɾ 2/11, carro→ʁ 0/11, caza→ts 1/44, caza→s 4/44, perro→ɾ 4/30, perro→ʁ 0/30, caro→ʁ 0/12, caro→r 1/12, caro→l 0/12, peña→n 1/25, pena→ɲ 0/22

### Separability (AUC; 1.0 = perfect, 0.5 = chance)

```
cnam       isolated  pero/perro 0.85  caro/carro 1.00  casa/caza 0.80  pena/peña 0.78
cnam       sentence  pero/perro 0.97  caro/carro 1.00  casa/caza 0.96  pena/peña 1.00
mouthfool  isolated  pero/perro 0.99  caro/carro 1.00  casa/caza 0.79  pena/peña 1.00
mouthfool  sentence  pero/perro 1.00  caro/carro 1.00  casa/caza 0.97  pena/peña 1.00
facebook   isolated  pero/perro 0.96  caro/carro 1.00  casa/caza 0.81  pena/peña 1.00
facebook   sentence  pero/perro 1.00  caro/carro 0.95  casa/caza 0.98  pena/peña 1.00
```

### Reading

| Contrast | In a sentence | Single word cut-outs |
|---|---|---|
| r / ɾ (*pero/perro, caro/carro*) | `mouthfool` passes both pairs | no model passes |
| θ / s (*casa/caza*) | `facebook` passes | no model passes |
| ɲ / n (*pena/peña*) | `mouthfool` and `facebook` pass | `facebook` passes |

- `mouthfool` never chooses θ (0/66 *caza* clips). It must not be used for θ.
- `cnam` passes only *pero/perro* in sentences and is often blank on single words.
- At threshold 0, passing all three contrasts needs two models, about 2.5 GB on disk.
- In sentences, `facebook` separates every pair with AUC 0.95 or better, so one model with tuned per-sound
  thresholds (spec section 7, step 7) may be enough. AUC uses the same clips it would be tuned on, so this must be
  confirmed on held-out clips in M5.
- Cut-outs of *casa/caza* stay weak at any threshold (AUC about 0.8): judge θ in phrases, not bare words.

### Limits of this evidence

- Common Voice is in the training data of `mouthfool` and `facebook`, so their scores may be optimistic.
- *carro* has only 11 sentence clips and 5 cut-outs; *caro* 12 and 7. One clip moves those rates by 8 to 20 points.
- MSWC cut-outs are clipped from running speech; a learner's carefully spoken single word may score differently.
- Accents are self-reported.
- Detection of German-type errors rests on one speaker, 3 takes per error.

### User recordings (single words, 3 takes each, threshold 0)

The "correct" *caza* takes are excluded: the user said them wrongly by mistake.

| Deliberate error | `facebook` | `mouthfool` | `cnam` |
|---|---|---|---|
| buzzing *s* (z) in *casa* | 3/3 | 0/3 | no symbol |
| *ts* in *caza* | 3/3 | 3/3 | 0/3 |
| *s* in *caza* | 3/3 | 3/3 (but it always prefers s) | 3/3 |
| *n* in *peña* | 3/3 | 3/3 | 3/3 |
| throat *r*, only ʁ as variant | 4/12 | 0/12 | no symbol |
| throat *r*, variants ʁ x ɣ | **8/12** | 11/12 | not run |

Throat *r* follow-up (`throat_r.py`; up to 30 native clips per word and set). False alarms at threshold 0:
`facebook` 0/155 native and 0/12 correct user takes; `mouthfool` 3/155 native and 3/12 correct user takes.
The spec's confusion list (section 7) should therefore gain x and ɣ for r and ɾ. This was chosen after seeing the
user's takes, so the detection rate is optimistic; the native false-alarm rate is not affected by that.

Correct attempts that `facebook` did not accept:
- *peña* 0/3, heard as "penja". All three models preferred n. Possibly a real n + j instead of ñ; not confirmed by a human.
- *pero* and *caro* 0/3 each, heard with rr. Not trustworthy: it does the same to 34 of 87 native single-word clips.

### Speed

Recording to verdict for a 3-second clip (model plus 12 scored variants), median of 10 after warm-up:

| Model | CPU, 12 threads | Radeon 890M, fp32 | Radeon 890M, fp16 |
|---|---|---|---|
| `facebook` | 333 ms | 202 ms | **57 ms** |
| `mouthfool` | 362 ms | 201 ms | 56 ms |
| `cnam` | 120 ms | 76 ms | 22 ms |

- The GPU needs ROCm (`torch 2.16.0+rocm10.2`); PyTorch has no usable desktop Vulkan backend.
- The first GPU run took about 15 s (load plus kernel compilation), and a new clip length can cost up to about 1 s once.
  The app should warm up in the background and pad clips to a few fixed lengths.
- The ROCm environment takes 20 GB on disk, against 1.5 GB for the CPU one.
- fp16 shifts `facebook` log-probabilities by up to 0.39, so thresholds must be tuned in the precision that ships.

### Recommendation

Use `facebook` alone, on short phrases, with tuned per-sound thresholds. Run it on the GPU in fp16 and fall back to the CPU.

## Other findings

- `mouthful/...` on Hugging Face now redirects to `mouthfool/...` (uploaded 2026-12-18). Pinned by commit; safetensors only.
- `piper-tts` is GPL-3.0-or-later. That matters only if the app is ever distributed.
- `espeak-ng --ipa=3 --sep` does not separate phonemes; use `--ipa --sep=_`.
- Spike C (optional) was not run.
