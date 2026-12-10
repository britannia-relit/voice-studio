<p align="center">
  <img src="docs/img/banner.jpg" alt="Britannia Relit Voice Studio: every line of The Black Gate, spoken" width="100%">
</p>

<p align="center">
  <b>Every line of Ultima VII: The Black Gate, spoken,<br>made on your own computer from your own copy of the game.</b>
</p>

<p align="center">
  <a href="#in-three-steps">Quick start</a> ·
  <a href="#the-cast">The cast</a> ·
  <a href="#what-you-need">What you need</a> ·
  <a href="#make-the-voices">Make the voices</a> ·
  <a href="#voice-studio">Voice Studio</a> ·
  <a href="#when-something-goes-wrong">Help</a> ·
  <a href="https://github.com/britannia-relit/britannia-relit">The game</a> ·
  <a href="https://britannia-relit.pages.dev">Website</a>
</p>

<p align="center">
  <img alt="28,500 lines" src="https://img.shields.io/badge/lines-28%2C500-e9a449?style=flat-square">
  <img alt="278 voices" src="https://img.shields.io/badge/voices-278-e9a449?style=flat-square">
  <img alt="Windows, Linux, macOS" src="https://img.shields.io/badge/runs%20on-Windows%20%C2%B7%20Linux%20%C2%B7%20macOS-2f2a23?style=flat-square">
  <img alt="License: GPL-2.0-or-later" src="https://img.shields.io/badge/license-GPL--2.0--or--later-2f2a23?style=flat-square">
  <img alt="Status: alpha" src="https://img.shields.io/badge/status-alpha-b5462f?style=flat-square">
</p>

---

This makes the voice pack for [Britannia Relit](https://github.com/britannia-relit/britannia-relit), the relit Ultima VII
([website](https://britannia-relit.pages.dev)):
about 28,500 lines, from Iolo's first "Avatar!" to the last shopkeeper's
"Good day."

It comes with the whole cast already worked out. Each of the 277 characters, the
narrator and four generic townsfolk has a voice description and a finished
**audition**: a short sample of that voice, made and checked by ear. The
generator clones each audition for every line that character speaks, so your
pack sounds like ours. If you would rather hear someone differently, Voice Studio
lets you recast any character.

> [!NOTE]
> **This is an alpha release.** It has been used and tested mostly on **Linux** with an NVIDIA card. The Windows
> setup has had far less testing, and it has not been run on a Mac yet, so reports from those systems are especially
> welcome.

> [!IMPORTANT]
> Nothing from the game is in this repository: no dialogue, no audio made from it.
> The lines are read from your copy when you run it. The pack you make speaks the
> game's script, so keep it for your own game rather than sharing it.

## In three steps

```sh
./setup.sh                                       # once: a private Python and the voice tools
./voices extract  --game "/path/to/ULTIMA7"      # read the lines from your copy of the game
./voices generate --to   "/path/to/voice-pack"   # speak them (stop and resume any time)
```

Then point Britannia Relit at the pack folder (its first-start screen asks), and
play. On Windows, run `setup.ps1` and write `.\voices`. The details are below.

## The cast

<p align="center">
  <img src="docs/img/companions.png" alt="The companions' voices: Iolo, Shamino, Dupre, Spark, Jaana, Sentri, Julia and the Narrator" width="100%">
</p>

**Hear the auditions:**
[Iolo](data/auditions/1_b017818922.flac) ·
[Shamino](data/auditions/3_c17b321a93.flac) ·
[Dupre](data/auditions/4_0893b1c618.flac) ·
[Spark](data/auditions/2_6782d63e70.flac) ·
[Jaana](data/auditions/5_8fe68c9393.flac) ·
[Sentri](data/auditions/7_57e1e78719.flac) ·
[Julia](data/auditions/8_7c33bfd1ec.flac) ·
[the Narrator](data/auditions/narrator_d947cd5192.flac)
<sub>(FLAC: on the file's page, choose **View raw** to play it)</sub>

Every other voice is in [`data/auditions`](data/auditions), and what each one
was designed from is in [`data/cast.json`](data/cast.json). Each audition reads
a line written for its character, never the game's own text.

## How it works

```mermaid
flowchart LR
    game["Your copy of<br/><b>The Black Gate</b>"] -- "extract" --> lines["28,500 lines,<br/>with who says each"]
    cast["<b>The cast</b><br/>278 auditions"] --> tts
    lines --> tts["<b>Qwen3-TTS</b><br/>speaks each line<br/>in its character's voice"]
    tts --> check{"<b>Whisper</b><br/>heard it right?"}
    check -- "no: again,<br/>up to 3 tries" --> tts
    check -- "yes" --> pack["<b>Voice pack</b><br/>one .ogg per page"]
    pack --> relit["<b>Britannia Relit</b><br/>plays it as you talk"]

    classDef gold fill:#2f2a23,stroke:#e9a449,color:#ece4d4
    classDef plain fill:#1b1814,stroke:#5a5146,color:#ece4d4
    class tts,pack gold
    class game,lines,cast,check,relit plain
```

## What you need

- **Ultima VII: The Black Gate**, from GOG or the original disks. The Forge of
  Virtue add-on is fine.
- **[Britannia Relit](https://github.com/britannia-relit/britannia-relit)** to play the voices in.
- **A graphics card that can run the voice models:**

  | Hardware | |
  |---|---|
  | **NVIDIA, 8 GB or more** | ✅ Works. RTX 30 series and newer are fastest; an RTX 2070 works too. |
  | **NVIDIA, 6 GB** | ⚠️ Probably works, slowly. Close everything else that uses the card. |
  | **Apple Silicon** (M1 or newer, 16 GB) | 🧪 Experimental. It should work, but it hasn't been tested on a Mac yet; expect it to be slow. |
  | **No GPU** | 🐢 Works, but takes weeks. |

- **About 20 GB of disk space**: the Python setup (7 GB), the voice models
  (6 GB, downloaded on first use, and 6 GB more if you design new voices in
  Voice Studio), the generated lines (about 5 GB) and the finished pack (650 MB).
- **Time.** It stops and resumes whenever you like, and the game picks up new
  lines while it runs. Companions come first, then the rest of Britannia town by
  town.

  | Graphics card | The whole game |
  |---|---|
  | RTX 5090 | about 18 hours |
  | RTX 2070 | about 3 days |

## Install

Download this repository (green **Code** button, **Download ZIP**, then unpack it),
or `git clone` it. Put it somewhere with the disk space to spare.

<details open>
<summary><b>Windows</b></summary>

Right-click `setup.ps1`, then **Run with PowerShell**. If Windows refuses to run
scripts, open PowerShell in the folder and run:

```powershell
powershell -ExecutionPolicy Bypass -File setup.ps1
```
</details>

<details open>
<summary><b>Linux and macOS</b></summary>

In a terminal, in the folder:

```sh
./setup.sh
```
</details>

The setup installs [uv](https://docs.astral.sh/uv/), a small Python installer,
then a private Python with everything else in the `.venv` folder. Nothing else
on your system changes; deleting the folder removes it all. At the end it
prints what it found, for example:

```
Runs on: NVIDIA GeForce RTX 2070 · float16 · 8 GB (7.1 free) · batch 2 · check with whisper-small.en
```

## Make the voices

The commands below are for Linux and macOS. On Windows, write `.\voices`
instead of `./voices`, and Windows paths such as `"C:\GOG Games\Ultima 7"`.

**1. Read the game.** Point it at your Black Gate folder: the one with the
`STATIC` folder inside.

```sh
./voices extract --game "/path/to/ULTIMA7"
```

**2. Generate.** Choose a folder for the voice pack and start:

```sh
./voices generate --to "/path/to/voice-pack"
```

The first run downloads the voice models (about 6 GB). Then it works through
every line, and every few minutes copies the new ones into the pack folder.
Whisper, a speech recognition model, listens to every line, and any line it
can't follow is made again, up to three times.

> [!TIP]
> To stop, press **Ctrl+C**. Run the same command again to carry on from where
> it stopped: finished lines are kept.

**3. Tell the game where the voices are.** When Britannia Relit starts for the
first time it asks where things are: choose your pack folder for Voices. To
change it later, pick **FOLDERS** in the game's main menu, or set
`config/audio/speech/voiceover_path` in `exult.cfg`.

You can start playing as soon as the first lines are in. A running game
picks up new ones without a restart.

<details>
<summary><b>With narration</b></summary>

The game's text isn't only quotes: `"I'll speak to thee no more, Avatar!" He
ignores you.` By default only the quoted speech is voiced. To have the narrator
read the rest too:

```sh
./voices generate --narration --to "/path/to/voice-pack"
```

This adds about 15% more to make.
</details>

<details>
<summary><b>Every command</b></summary>

| Command | What it does |
|---|---|
| `./voices check` | What this computer can do, and how far along it is |
| `./voices extract --game "…"` | Read every line from the game |
| `./voices generate --to "…"` | Speak every line not made yet, keeping the pack up to date |
| `./voices generate --voices 1,3,4` | Only Iolo, Shamino and Dupre (the ids are in Voice Studio) |
| `./voices generate --batch 4` | More lines at once (the default fits your card) |
| `./voices pack --to "…"` | Rebuild the pack from what is made so far |
| `./voices all --game "…" --to "…"` | Extract (if needed), generate and pack in one go |
| `./voices studio` | Open Voice Studio |
| `./voices build` | Rebuild the job after editing `work/cast.json` by hand |
| `./voices --work "…" <command>` | Keep the work files somewhere else |
</details>

## Voice Studio

```sh
./voices studio
```

On Windows you can double-click `Voice Studio.cmd` instead. Voice Studio opens
in your browser (http://127.0.0.1:7860). It runs on your computer only, and
closes when you close its window or press Ctrl+C.

<table>
  <tr>
    <td width="50%"><img src="docs/img/studio-cast.png" alt="The Cast page: every character, how their voice sounds and how many of their lines are made"></td>
    <td width="50%"><img src="docs/img/studio-voice.png" alt="Iolo's voice: his description, the sample line, his audition and its gender check"></td>
  </tr>
  <tr>
    <td><b>Cast.</b> Every character with a voice, how many of their lines are
    made, and a gender check of each voice.</td>
    <td><b>Voice.</b> Hear a character's audition and the description it was
    designed from.</td>
  </tr>
  <tr>
    <td><img src="docs/img/studio-new-voice.png" alt="Designing a new voice for Iolo: the description, the sample line, and three candidates with their gender checks"></td>
    <td><img src="docs/img/studio-lines.png" alt="Iolo's lines, each with what Whisper heard"></td>
  </tr>
  <tr>
    <td><b>New voice.</b> Recast a character. Write a description ("A weary
    blacksmith in his fifties, gruff but kind, with a Northern English accent")
    and a sample line in character. The studio designs several candidates,
    checks each for gender (the voice designer often turns a man's description
    into a woman), and you keep the one you like.</td>
    <td><b>Lines.</b> Every line the character speaks, and what Whisper heard.
    Click one to hear it, make a few new takes, and keep the best. One-word lines
    ("Ale!", "Mmmm...") sometimes come out silent: give the line a longer
    sentence to be said in, and the studio cuts the line out of it.</td>
  </tr>
</table>

**Try a line** says any text in a character's voice, and **Generate** starts
and stops the generator and builds the pack. The studio and the generator share
the graphics card, so the studio waits while the generator runs.

## When something goes wrong

<details>
<summary><b>"Out of memory"</b></summary>

Other programs are using the graphics card. Close games, 3D or video software
and browser tabs playing video, and try again. On a small card, `--batch 1` uses
the least memory.
</details>

<details>
<summary><b>"Could not find the game"</b></summary>

Point `--game` at the folder that contains `STATIC`, which in turn contains
`USECODE`, `INITGAME.DAT` and `TEXT.FLX`.
</details>

<details>
<summary><b>A line sounds wrong</b></summary>

Open the character in Voice Studio, find the line under **Lines**, and make new
takes. **Whisper unsure** lists the lines Whisper struggled with, which is a
good place to start.
</details>

<details>
<summary><b>It's slow on a Mac</b></summary>

Expected for now. Leave it running overnight; it resumes where it stopped.
</details>

<details>
<summary><b>I changed <code>work/cast.json</code> by hand</b></summary>

Run `./voices build` so the job picks it up.
</details>

## Under the hood

- **Lines.** `extract` reads the game's conversation code (`USECODE`) and finds
  every page of text, with who says it. Each clip is named after where its text
  sits in that code (`0401_019a_2.ogg`), which is how the game finds it. Barks,
  the lines that float over people's heads, are named after their text
  (`bark_8d1e5a20@m0.ogg`).
- **Voices.** [Qwen3-TTS](https://github.com/QwenLM/Qwen3-TTS) designs a voice
  from a description (the auditions in `data/auditions`), then clones it for
  every line. [Whisper](https://github.com/openai/whisper) checks each line, and
  [CLAP](https://github.com/LAION-AI/CLAP) helps the studio check each voice's
  gender.
- **The cast.** [`data/cast.json`](data/cast.json) has each voice's description
  and the sample line its audition reads. An audition's file name ends in a short
  hash of the two, so editing a description means a new voice. Your own copy of
  the cast is `work/cast.json`.

## License

GPL-2.0-or-later, like Exult, whose usecode opcode table this uses
([`data/u7opcodes.data`](data/u7opcodes.data)). The models it downloads come under their own licences:
[Qwen3-TTS](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base) under Apache 2.0, and
[Whisper](https://github.com/openai/whisper) under MIT. The banner shows Britannia Relit.
Ultima VII is a trademark of Electronic Arts; this project is not affiliated with
EA or Origin Systems.
