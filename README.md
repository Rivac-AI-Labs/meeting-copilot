# Meeting Copilot

**Live meeting transcription with a "What do I say next?" button.**

> ### ✅ Works with your Claude Pro plan
> **No other subscription to buy. No API key. No API bill.** If you already have Claude Pro (or Max), you have
> everything you need. Speech-to-text is free and runs on your own PC.
> Answers count towards your plan's normal usage limits.

Built by [**Rivac AI Labs**](https://rivaclabs.com/), which builds AI-powered GTM systems for B2B teams.

![Meeting Copilot: chat history, live transcript, and the answer to "What do I say next?"](docs/screenshot.png)

[Features](#features) · [Run it locally](#run-it-locally) · [How to use](#how-to-use) ·
[Privacy](#where-your-data-goes) · [Rivac AI Labs](#about-rivac-ai-labs)

## Features

**Live in the meeting**
- Transcribes both sides as you talk: the others (your speakers or headphones) and you (your mic)
- Works with any meeting app, because it listens to the PC's audio. No bot joins the call
- **What do I say next?** gives only the words to say (Ctrl+Enter)
- Answer length follows the question: one line for small talk, a few paragraphs for "walk me through…"
- Answers usually complete in about 2 to 3 seconds
- **What do they mean?**, **Questions to ask**, **Summarize**, or type any question of your own
- Auto scroll for the transcript and answers

**Your notes**
- Unlimited **modes** (interview, sales call, standup…), each with its own system prompt and notes
- Upload PDF, Word, PowerPoint, Excel, OpenDocument, RTF, HTML, text files, images and scanned pages
- View, edit, switch off or delete any note

**After the meeting**
- **Meeting summary** on demand: overview, discussion points, decisions, action items, pending and backlog,
  with a styled HTML download
- Chat history: reopen any meeting and continue with everything remembered

**Speech recognition**
- Runs locally with NVIDIA Parakeet, which does well with Indian and other English accents
- Echo removal, so the other side picked up by your mic isn't counted as you
- Editable corrections for tech terms (LLM, RAG, FastAPI, LangGraph…)

**Private by design**
- Audio is never saved or uploaded
- The app is only reachable from your own computer

## Run it locally

### 1. Requirements

- Windows 10 or 11 (meeting audio is captured with WASAPI loopback)
- [Python](https://www.python.org/downloads/) 3.10 or newer, with **Add Python to PATH** ticked during install
- [Git](https://git-scm.com/downloads), or use **Code → Download ZIP** on GitHub instead
- A Claude Pro (or Max) plan and [Claude Code](https://claude.com/claude-code), which is included with it
- About 2 GB of free disk space

### 2. Sign in to Claude (once)

```
claude auth login
claude auth status
```

Sign in with your claude.ai account. No API key is needed.

### 3. Download and start

```
git clone https://github.com/Rivac-AI-Labs/meeting-copilot.git
cd meeting-copilot
.\start.bat
```

The first start creates a virtual environment, installs the packages and downloads the speech model
(about 650 MB), so it takes a few minutes. The app then opens at http://127.0.0.1:8765/.
Keep the black window open. Next time, just double-click `start.bat`.

### Options

| Command | Effect |
|---|---|
| `.\start.bat --speech base.en` | The older Whisper model, less accurate (`small.en` is more accurate but slow) |
| `.\start.bat --speech base --language ""` | Multilingual Whisper, auto-detects the language |
| `.\start.bat --port 9000` | Use another port |

### If something goes wrong

| Problem | Fix |
|---|---|
| "Claude CLI not found" or not signed in | Install Claude Code, then run `claude auth login` |
| "Port 8765 is busy" | The app is already running, or use `--port` |
| Nothing from the other side appears | Set **Meeting audio** to the device you actually hear them through |
| Your voice is missed | Pick the right **Mic**, and speak closer to it |

## How to use

### Before the meeting: Modes & notes

![Modes & notes: one system prompt and any number of uploaded notes per mode](docs/modes-and-notes.png)

- A **mode** is one kind of meeting. Each has **one system prompt** and **any number of notes**.
- Upload your files. The text is extracted and saved; you can view and edit it.
- Images and scanned PDF pages are read by Claude, so uploading them uses your plan.
- Untick a note to leave it out, or untick **Use notes** to answer from the system prompt alone.

### During the meeting

1. Pick the mode, **Meeting audio** (what you hear the others through) and **Mic**.
2. Press **Start listening**.
3. Press **What do I say next?** (or Ctrl+Enter while the app window is focused).

Use headphones if you can, so your mic doesn't pick up the other side. The app drops lines where your mic
only re-heard them, but with speakers some of their words can still end up in your lines.

### Chats and meeting summary

Every meeting is a chat in the left list. It keeps the transcript, your typed questions, Claude's replies
and the mode. Open an old chat to continue it: Claude gets that chat's history (very long ones are trimmed to
the most recent part). Chats do not see each other. **+ New chat** starts blank; switching chats stops
listening. **Reset…** can also delete all history, or all modes and notes.

After you stop listening, press **📋 Meeting summary** under the open chat, then **Generate summary**.
Nothing is generated until you press the button. The summary is saved with the chat, and you can **Copy** it or
**Download** it as a nicely styled HTML page (dark theme, colored sections, print-ready).

![The downloadable meeting summary page](docs/summary-page.png)

### Better transcription

- Speak at a normal volume, close to the mic. A headset mic is clearer than a laptop's built-in one.
- Add words that are often misheard to `FIXES` at the top of `audio.py`.
- No speech recogniser is perfect: expect an odd wrong word, especially for names and rare terms.

## Where your data goes

- Audio is transcribed on your PC and is not saved or uploaded.
- When you press an answer or summary button, the transcript is sent to Claude; answers also include the mode's
  prompt and enabled notes.
- Modes, notes and chat history are saved in `data/`, which Git ignores.
- Answers count against your Claude plan's usage limits; large notes use more.

**Use it responsibly:** tell the people in the meeting that you are transcribing it. Many places and companies
require consent, and some interviews do not allow assistance tools.

## How it works

| File | Job |
|---|---|
| `app.py` | Local web server and chat handling |
| `audio.py` | Audio capture, speech detection and transcription |
| `brain.py` | Prompts, and answers through the Claude Code CLI |
| `store.py`, `chats.py` | Modes, notes and chat history |
| `extract.py` | Text from uploaded files |
| `index.html` | The whole user interface |

Issues and pull requests are welcome.

## About Rivac AI Labs

[**Rivac AI Labs**](https://rivaclabs.com/) builds AI-powered go-to-market (GTM) systems for B2B teams: prospecting and qualification, outreach and
follow-up, CRM and sales workflows, and pipeline reporting. Founded by Rohan Vinay Chaudhary and based
in Mumbai, India, working with teams in the United States and worldwide.

**What we do:** AI-powered GTM systems · AI agents and workflow automation · AI search optimization (AEO/GEO) ·
CRM/ERP integration · data intelligence · managed AI support · custom software

**Want something like this built for your business?**
[**Book a free GTM strategy call**](https://rivaclabs.com/contact) or write to [hello@rivaclabs.com](mailto:hello@rivaclabs.com).

[Website](https://rivaclabs.com/) ·
[LinkedIn](https://www.linkedin.com/company/rivac-ai-labs/) ·
[X](https://x.com/RivacAI_Labs) ·
[Instagram](https://www.instagram.com/rivaclabs/) ·
[GitHub](https://github.com/Rivac-AI-Labs)

More open source from us: [aeo-audit-toolkit](https://github.com/Rivac-AI-Labs/aeo-audit-toolkit)

## License

[MIT](LICENSE). The speech model, [NVIDIA Parakeet TDT 0.6b v2](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2),
is downloaded on first start and has its own license (CC BY 4.0). This project is not affiliated with Anthropic
or NVIDIA.
