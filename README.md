# Meeting Copilot

Live meeting transcription with a "What do I say next?" button, answered by your Claude subscription.

## Requirements

- Windows 10 or 11 (meeting audio is captured with WASAPI loopback)
- Python 3.10 or newer, added to PATH
- [Claude Code](https://claude.com/claude-code) installed and signed in with your claude.ai subscription
  (`claude auth login`). No API key is needed.

## Install

```
git clone https://github.com/RohanRVC/meeting-copilot.git
cd meeting-copilot
start.bat
```

The first start creates a virtual environment, installs the packages and downloads the speech model.

## Run

Double-click `start.bat`. The app opens at http://127.0.0.1:8765/. Keep the black window open.

## Before the meeting: Modes & notes

- A **mode** is one kind of meeting (sales call, interview, standup). Make as many as you like.
- Each mode has **one system prompt** and **any number of notes**.
- Upload PDF, Word (`.docx`, `.doc`), PowerPoint (`.pptx`), Excel (`.xlsx`, `.xls`), OpenDocument, RTF, HTML,
  text files or images. The text is extracted and saved; you can view and edit it.
- Images and scanned PDF pages are read by Claude, so uploading them uses your plan.
- Untick a note to leave it out, or untick **Use notes** to answer from the system prompt alone.

## During the meeting

1. Pick the mode, **Meeting audio** (what you hear the others through) and **Mic**.
2. Press **Start listening**.
3. Press **What do I say next?** (or Ctrl+Enter while the app window is focused).

Use headphones if you can, so your mic doesn't pick up the other side. The app drops lines where your mic
only re-heard them, but with speakers some of their words can still end up in your lines.

## Transcription

Speech is turned into text on this PC by NVIDIA Parakeet (English), which handles Indian and other accents
better than the older Whisper models and is faster. The first start downloads it (about 650 MB).

- Speak at a normal volume, close to the mic. A headset mic is clearer than the laptop's built-in one,
  and room noise, echo and distance are the main causes of wrong words.
- Lines are cut at pauses of about a second, so short pauses keep a sentence together.
- Common AI and tech terms that are easy to mishear (LLM, RAG, FastAPI, LangGraph, reranker, guardrails...)
  are corrected in `FIXES` at the top of `audio.py`; add your own there.
- No speech recogniser is perfect: expect an odd wrong word, especially for names and rare terms.

## Chats

Every meeting is a chat in the left list. It keeps the transcript, your typed questions, Claude's replies
and the mode. Open an old chat to continue it: Claude gets that chat's whole history (very long ones are
trimmed to the most recent part). Chats do not see each other. **+ New chat** starts blank; switching chats
stops listening. **Reset…** can also delete all history, or all modes and notes.

## Meeting summary

After you stop listening, press **📋 Meeting summary** under the open chat, then **Generate summary**. It
covers the whole transcript: overview, what was discussed, decisions, action items, and pending or backlog
points. Nothing is generated until you press the button. The summary is saved with the chat.

## Speed

An answer normally completes about 2 to 3 seconds after the click. The black window prints the timing
of every answer. A slow internet connection, a busy PC or the Opus model make it slower.

## Options

| Command | Effect |
|---|---|
| `start.bat --speech base.en` | The older Whisper model, less accurate (`small.en` is more accurate but slow) |
| `start.bat --speech base --language ""` | Multilingual Whisper, auto-detects the language |
| `start.bat --port 9000` | Use another port |

## Where your data goes

- Audio is transcribed on this PC and is not saved or uploaded.
- When you press an answer button, the transcript, the mode's prompt and its enabled notes are sent to Claude.
- Modes, notes and chat history are saved in `data/`. Files in `transcripts/` are from the older version.
- Answers count against your Claude plan's usage limits; large notes use more. No API key is used.

Tell the people in the meeting that you are transcribing it; many places and companies require it.

## License

[MIT](LICENSE). The speech model, [NVIDIA Parakeet TDT 0.6b v2](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2),
is downloaded on first start and has its own license (CC BY 4.0). This project is not affiliated with Anthropic
or NVIDIA.
