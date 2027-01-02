# Loro

Learn the Spanish of Spain in your terminal, for people who speak German or English. Loro (Spanish for parrot) plays you real speakers, lets you repeat after them, and plans what to practise each day. It runs on your own computer and needs no account.

| | |
|---|---|
| ![The start screen with the exercises of today](docs/today.png) | ![A card with the forms of an irregular verb](docs/verb.png) |
| ![A mistake with a short explanation](docs/mistake.png) | ![A question about a card and its answer](docs/ask.png) |

## Features

**A plan for every day.** *Today* mixes listening, vocabulary, grammar and dictation, about 8 new words included. Words you know well come up less and less, the ones you get wrong come back sooner. Days off don't pile up. Done for the day and still in the mood? Go on for as long as you like, with everything mixed.

**Hear it, say it, compare.** Click any Spanish example to hear it, at normal or slow speed. Record yourself and listen to both, one after the other. Many words and sentences are spoken by real people, the rest by a computer voice. There are lessons for the sounds German and English speakers find hard, and exercises to hear the difference between similar words. No microphone at hand? `M` switches those parts off.

**Vocabulary with context.** 1,373 common words and phrases, each with an example sentence, a note on how it is used, and translations in German and English. Verb cards show all forms and explain what is irregular about them. More words to come.

**An Eselsbrücke for new words.** That is German for a memory aid, literally a donkey bridge. Loro looks for one for each new word and for the ones you get wrong, tied to a German or English word you already know:

> **enviar** (to send): "Enviar" sounds like "envoy": an envoy is a person sent on a mission.
>
> **encontrar** (to find): "Encontrar" sounds like "encounter": you encounter something when you find it.

Don't like it? `e` finds another, `E` asks Claude. Or press `a` and say what you want in it, or give Loro your own idea, like this one for *ver* (to see):

> "Ver" sounds like "vier": Picard sieht vier Lichter.

(Picard sees four lights, however long Gul Madred tortures him to make him say five.)

The memory aids need a [language model](#add-a-language-model-optional), and now and then Loro finds nothing good.

**Grammar in small steps.** 25 short lessons with exercises: *ser* and *estar*, object pronouns, *me gusta*, and the present, past and future. New tenses appear on the verb cards once you have reached them.

**Mistakes that help.** Loro shows exactly which letters were wrong and keeps count of what you struggle with: words, spelling, articles, verb forms. Then you can practise just that.

**See how it goes.** The Stats tab compares your answers with what Loro aims for, so you see what is too hard or too easy. Want to tell us how Loro works for you? `y` there copies a short report without your answers, `Y` adds the words you find hard. Loro sends nothing by itself.

**Help from a language model, if you want.** Optional, can run on your own computer or use Claude:
- a short explanation when you make a mistake
- the memory aids described above
- `a`: ask anything about the card in front of you
- `o`: type a word or sentence in German and get a new card

**German or English interface.** `L` on the start screen switches.

## Install Loro

Made for Linux, and only tested there. On Windows, use [WSL](#on-windows). You need about 1.2 GB of disk space, and a terminal with 24-bit colour, which nearly all have.

1. **Install [uv](https://docs.astral.sh/uv/getting-started/installation/)**, which also gets the right Python version.
2. **Install PortAudio** for sound and **ffmpeg** for the real recordings:

   | System | Command |
   |---|---|
   | Arch | `sudo pacman -S portaudio ffmpeg` |
   | Debian, Ubuntu | `sudo apt install libportaudio2 ffmpeg` |
   | Fedora | `sudo dnf install portaudio ffmpeg-free` |

3. **Get Loro's folder** (clone or unpack it), open a terminal in it, and download the voices and recordings. That is about 340 MB to download, and about 630 MB on disk once the recordings are cut:

   ```sh
   uv run loro setup
   ```

4. **Start it:**

   ```sh
   uv run loro
   ```

Press `Enter` to begin, and `?` anywhere to see all keys. They follow vim, but the arrow keys, `Enter` and the mouse work too. Use `uv run loro --no-mic` to start without a microphone.

### On Windows

There is no Windows version, but Loro should run in WSL, the Linux that comes with Windows. We have not tried it ourselves.

1. **Install WSL** with Microsoft's [guide](https://learn.microsoft.com/en-us/windows/wsl/install). In short: open PowerShell as administrator, run `wsl --install`, and restart. You get Ubuntu.
2. **Open Ubuntu** from the start menu and follow the steps above for Ubuntu.
3. **Connect the sound,** as Ubuntu does not find Windows' speakers and microphone by itself:

   ```sh
   sudo apt install libasound2-plugins
   printf 'pcm.!default pulse\nctl.!default pulse\n' > ~/.asoundrc
   ```

   If the microphone does not work, use `uv run loro --no-mic`. Everything else still does.

**With 8 GB of RAM, use Loro without a language model on Windows.** Windows, WSL and the model together need more than that. Only a graphics card that holds the whole model changes this, or Claude, which runs elsewhere.

**With 16 GB or more,** install [Ollama for Windows](https://docs.ollama.com/windows) rather than the one for Linux: by default, WSL only gets half of your memory (`memory` in [its settings](https://learn.microsoft.com/en-us/windows/wsl/wsl-config) changes that). For Loro to reach it, WSL needs [mirrored networking](https://learn.microsoft.com/en-us/windows/wsl/networking) (Windows 11 22H2 or later). Put this into the file `.wslconfig` in your Windows user folder, then run `wsl --shutdown` and open Ubuntu again:

```ini
[wsl2]
networkingMode=mirrored
```

## Add a language model (optional)

Lessons, reviews and dictation all work without one. To get explanations, questions and your own cards, choose **one** of these. Ollama is the easiest.

The settings are in `~/.config/loro/config.toml`. Loro creates the file with examples when it first starts. Restart Loro after changing it.

### Which model?

| Your computer | Model | In our tests |
|---|---|---|
| 24 GB of RAM or more, or a graphics card with 20 GB | **Gemma 4 26B** | 92 % of answers passed |
| 8 to 16 GB of RAM (on Windows 16 GB), or a graphics card with 8 GB | **Gemma 4 E4B** | 88 % |
| No room for either | Claude, or no model | 97 % for Claude |

The tests are about 100 tasks from Loro itself, checked automatically. That finds wrong translations and forms, but not every false statement: when Claude also read E4B's answers, only 73 % were fully right. With the German interface it was only 56 % (79 % for the 26B). So **don't trust everything a small model says**. E4B is good at explaining a mistake, but often wrong when it answers questions, translates, or makes new cards, and it may teach you a false rule. We don't recommend Gemma 4 E2B, as more than half of its answers had a mistake.

Take the versions with `qat` in their name. They need less memory, and are the ones we tested.

### Ollama

1. Install it: [download](https://ollama.com/download), [Linux guide](https://docs.ollama.com/linux). On Arch, take the package for your graphics card: `ollama-cuda` (NVIDIA), `ollama-rocm` or `ollama-vulkan` (AMD).
2. Download a model:

   ```sh
   ollama pull gemma4:e4b-it-qat        # 6 GB
   ollama pull gemma4:26b-a4b-it-qat    # 16 GB
   ```

3. Name it in `config.toml`:

   ```toml
   [[providers]]
   kind = "ollama"
   model = "gemma4:e4b-it-qat"
   ```

### llama.cpp

1. Install it: [install guide](https://github.com/ggml-org/llama.cpp/blob/master/docs/install.md), or [build it](https://github.com/ggml-org/llama.cpp/blob/master/docs/build.md) for your graphics card. More options are in the [server guide](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md).
2. Start the server. The first time, it downloads the model:

   ```sh
   llama-server -hf google/gemma-4-E4B-it-qat-q4_0-gguf -hff gemma-4-E4B_q4_0-it.gguf --no-mmproj -c 16384 -np 1
   # or the large one
   llama-server -hf google/gemma-4-26B-A4B-it-qat-q4_0-gguf -hff gemma-4-26B_q4_0-it.gguf --no-mmproj -c 16384 -np 1
   ```

3. In `config.toml`:

   ```toml
   [[providers]]
   kind = "llama.cpp"
   ```

Loro uses whichever model the server has loaded.

### LM Studio and online services

Anything with an OpenAI-compatible API should work. We have not tried a real one yet. For LM Studio, follow its [server guide](https://lmstudio.ai/docs/developer/core/server) and set the context length to 16384.

```toml
[[providers]]
kind = "openai"
url = "http://127.0.0.1:1234/v1"
model = "name-of-the-model"
# api_key_env = "MY_KEY"    # for online services: an environment variable with your key
```

### Claude

The best answers, but it needs the internet and a Claude subscription, and sends the card and your question to Anthropic. [Install Claude Code](https://code.claude.com/docs/en/setup), run `claude` once to log in, then:

```toml
[[providers]]
kind = "claude"
```

### More than one

Add several `[[providers]]` blocks. Loro uses the first, and `Ctrl+T` switches to the next.

## Use your graphics card

A model is much faster on a graphics card, and its memory (VRAM) takes the load off your RAM. Even a card that only holds part of the model helps.

- **Ollama** does this by itself. While the model is loaded, `ollama ps` shows how much is on the card: `100% GPU` is best, `100% CPU` means the card isn't used. In that case, check that [your card is supported](https://docs.ollama.com/gpu) and its driver is installed.
- **llama.cpp** also does this by itself, but only if it was [built for your card](https://github.com/ggml-org/llama.cpp/blob/master/docs/build.md) (CUDA, Vulkan, ROCm or Metal). `llama-server --list-devices` has to show it. Keep `-c 16384` in the command, or llama.cpp may shrink the context to make the model fit, and Loro's instructions need the room.

Graphics built into the processor share the normal RAM. They can still be faster, but save no memory.

## With 8 GB of RAM

This is for Linux. [On Windows](#on-windows), 8 GB are not enough for a model.

Gemma 4 E4B fits, but it is tight. Loro itself takes 0.25 GB. Measured without a graphics card:

| Setup | Memory for the model |
|---|---|
| Ollama, as it comes | 6.8 GB |
| Ollama, without the image part | 5.8 GB |
| llama.cpp, as it comes | 7.8 GB |
| llama.cpp with `--no-repack` | 5.6 GB |

What helps, most important first:

1. **Use a graphics card if you have one,** even with only 4 GB. See above.
2. **Leave out what Loro doesn't need.** Either way saves at least 1 GB:
   - **Ollama:** make a copy of the model without the part for images. It shares its files with the original, so it takes no extra space.

     ```sh
     ollama show --modelfile gemma4:e4b-it-qat | awk '/^FROM/ && ++n == 2 {next} 1' > Modelfile
     ollama create gemma4-text -f Modelfile
     ```

     Then write `model = "gemma4-text"` in `config.toml`.
   - **llama.cpp:** add `--no-repack` to the command. By default it keeps a second copy of the model in memory to read faster.
3. **Close the browser** and other large programs while you learn. If the computer starts to swap, everything gets very slow.
4. **Free the memory afterwards:** `ollama stop gemma4-text`, or end `llama-server`. Ollama also does it by itself 10 minutes after the last answer.

A smaller context doesn't help: 8k instead of 16k saves only about 0.1 GB. If it still doesn't fit, use Loro without a model. `memory_aids = false` in `config.toml` turns the memory aids off. `explain_mistakes = false` there or `x` on the start screen turns the explanations off if they are too slow.

## Your data

Your progress and recordings stay on your computer, in `~/.local/share/loro`. Copy that folder to back them up. Loro only goes online for `loro setup`, and for Claude or an online service if you set one up.

## Development

[SPEC.md](SPEC.md) describes how everything works and why. `uv run python tools/check.py` runs the tests, linter and type checker, and `tools/screenshots.py` makes the pictures above.

## Credits

The colours come from [Shades of Purple](https://github.com/ahmadawais/shades-of-purple-vscode), a VS Code theme by Ahmad Awais.

## Licence

Loro is under the [MIT licence](LICENSE). That does not cover material from others: the voices, recordings, many example sentences and the verb forms keep their own licences (CC BY and CC BY-SA), which are listed in [data/ATTRIBUTION.md](data/ATTRIBUTION.md). The computer voice comes from [Piper](https://github.com/OHF-Voice/piper1-gpl), which is installed separately and is under the GPL.
