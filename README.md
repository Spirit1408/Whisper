# Local Dictation (Whisper)

System-wide push-to-talk dictation for Windows. Hold a hotkey, speak and release. The text
appears in the editor and history. Use **Copy** to paste it yourself, or enable **Auto Paste**
for compatible Windows document fields. Speech recognition runs locally via
[faster-whisper](https://github.com/SYSTRAN/faster-whisper) on your GPU, optional text
cleanup via a local LLM in [LM Studio](https://lmstudio.ai/).

## Windows Release Candidate 1.0.0-rc.1

Откройте установленный ярлык или `LocalAIInput.exe` из папки поставки. Faster Whisper входит в программу и использует уже установленные локальные веса `large-v3-turbo`. Для Smart нужна текстовая модель в локальной LM Studio. Ниже приведены инструкции для запуска **из исходников**. [Первый запуск EXE, режимы, резервная копия и сборка](docs/RELEASE.md) · [Выпускные проверки, совместимость и ограничения](docs/M6-RESULTS.md)

## Документация проекта

Это руководство описывает работающий Local Dictation из исходников. Local AI Input
Workspace — утверждённая цель развития. M1b обозначает стабильную Raw-диктовку,
M1c — первый стабильный релиз с Raw и Smart. Исходная версия до изменений поведения сохранена в M0-A.

| Что нужно узнать | Документ |
|---|---|
| Возможности продукта, ограничения и границы версии | [Product Vision и спецификация](docs/PRODUCT_SPEC.md) |
| Текущий и целевой путь диктовки, данные и контракты | [Архитектура](docs/ARCHITECTURE.md) |
| Какие решения утверждены и что ещё проверить | [Решения](docs/DECISIONS.md) и [риски](docs/RISKS.md) |
| Порядок этапов и условия выпуска | [Roadmap](docs/ROADMAP.md) |
| Что предстоит делать и как принимать работу | [Backlog и пакеты M0](docs/BACKLOG.md) и [стратегия тестирования](docs/TESTING.md) |
| Как согласовывать и фиксировать изменения | [Правила для агентов](AGENTS.md) и [журнал изменений](CHANGELOG.md) |
| Как восстановить рабочую версию Raw и Smart до изменений M0-B | [Снимок M0-A, версии и процедура проверки](docs/BASELINE.md) |

Приёмка M0 и исходные измерения описаны в [результатах M0](docs/M0-RESULTS.md). Для M1a доступны [проверки и запуск в отдельном профиле](docs/TESTING.md).

## Features

- Push-to-Talk, Toggle-to-Talk and configurable global shortcuts for presets, selections, clipboard and commands.
- Russian + English with automatic language detection
- GPU transcription (CUDA, `large-v3-turbo` by default)
- Three-panel PySide6 workspace with an artifact library, version selector and text editor.
  Use **Ctrl+K** for commands, one-time preset selection and artifact search.
- Light, Dark and System themes. English, Russian, Ukrainian and Brazilian Portuguese interface.
  Settings stores your theme, language, panel visibility, geometry and overlay position.
- Microphone selector with a refresh button — switch the capture device on the fly;
  the choice persists and overrides `audio.device` from `config.yaml`
- Optional punctuation and filler-word cleanup via LM Studio. The **Models** page can start the local server and load a downloaded model via the existing CLI.
- "Start with Windows" checkbox (managed via the HKCU Run registry key)
- Closing the window hides the app to tray; it keeps working. Quit via tray menu
- Tray icon with state indication (blue = idle, red = recording, orange = processing)
- History and preferences persist in SQLite. Select Original or a preset result in the editor. Full-text search includes all saved versions. Pages contain up to 50 artifacts.
- **Artifact Only** is the default. **Auto Paste · verified fields** addresses a verified document range. **Dictate into the focused field** delivers voice to compatible browser and desktop editors. Only an explicit **Copy** replaces the clipboard.

## Requirements

- Windows 10/11
- NVIDIA GPU with CUDA support (tested target: RTX 4070 SUPER)
- Python 3.11+
- (Optional) LM Studio running a local server on `localhost:1234`

## Setup

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Prepare the Whisper snapshot locally. Set `model.name` to a complete local model directory or a model already in the Hugging Face cache. A missing snapshot or tokenizer produces a startup notice.

## Run

- **`run.bat`** — double-click, runs with a console window (good for debugging)
- **`run_hidden.vbs`** — double-click, runs without a console; technical events go to `app-technical.log`
- Manual: `.venv\Scripts\python.exe src\main.py`

Autostart with Windows is toggled by the "Start with Windows" checkbox in the app
window. The source launcher registers `run_hidden.vbs`. The packaged app registers the quoted path of its EXE.

Wait for Ready, hold `Ctrl+Win`, speak and release. The window shows the result, save status and Copy action. If hidden, it also sends a tray notification. Cancel dictation stops capture or discards an outstanding backend response. Release the hotkey before recording again. The default capture limit is 120 seconds at 16 kHz.

### Workspace

Open **Artifacts** to browse or search for words in a dictation and its current preset results. The star marks a favorite. **Move to trash** hides an entry from the library and search. Open **Trash** to restore it, delete it permanently or empty the trash. The initial trash retention is 30 days. Ordinary history has no age or count limit by default. When you set an age limit, favorites remain in the library and restored entries receive a fresh retention period.

Use **Copy** or **Export text** for the text currently in the editor. Export creates a new local UTF-8 text file. **Settings** controls appearance, delivery, microphone, sounds, notifications and the floating indicator. The indicator follows the chosen screen and corner and shows the incoming microphone level while listening. Close the window to keep dictating from the tray.

### Input workspace

Open **Input workspace** for the manual editor, clipboard processing, application profiles and global shortcuts. **Preview result** saves the artifact and opens the result for review. Voice, typed text, a verified selection and an explicit clipboard read use the same preset and queue. A waiting task keeps its original input.

Hold **Ctrl+Win** for Push-to-Talk. Press **Ctrl+Alt+F7** to start or stop Toggle-to-Talk. In a compatible document, **Ctrl+Alt+F8** processes the selection, **Ctrl+Alt+F9** processes plain clipboard text, and **Ctrl+Alt+F10** opens the global Command Palette. Shortcuts can be reassigned or cleared. Preset shortcuts record while held. The shortcuts dialog reports Windows registration errors and can restore the previous assignments.

App profiles match the full executable path at command time. Set a preset and a delivery mode for an app or add executable names to the exclusion list. A one-time preset takes precedence over the app profile. A selection or clipboard Quick Action can choose preview, save only or verified delivery. If the recipient changes, use Copy on the saved artifact. [Windows compatibility and acceptance report](docs/M5-RESULTS.md)

### Delivering a dictation

For voice in a browser or message draft, choose **Settings → Delivery → Dictate into the focused field**. Place the caret or select text, then dictate. A saved result is dispatched once while Windows still identifies the original editable field. Changing tabs, clicking or typing during processing can leave the result in history for Copy. This mode preserves the clipboard. You send the message yourself. [Multiline behavior and compatibility](docs/RELEASE.md#голосовой-ввод-в-браузере-или-мессенджере)

Choose **Auto Paste · verified fields** for addressed delivery to the verified packaged Windows Notepad document (`RichEditD2DPT`). Each dictation checks the active process, window, field, range and clipboard sequence. Single-line text can be inserted or replace the verified selection. A failed check leaves the result available for Copy.

**Delivery confirmed** means the exact text was read back from the addressed range. After **Paste dispatched** or **Delivery unknown**, check the original field before pasting manually. Restarting never resends. Choose **Artifact Only** to turn off recipient inspection. Use **Copy** on the current editor text, including edits or an unsaved result. See the [Windows test matrix and release check](docs/TESTING.md).

The default database is `%LOCALAPPDATA%/LocalAIInputWorkspace/artifacts.sqlite3`. On first launch the app imports the old `history.json` and known preferences from `state.json`, leaving both files in place. Legacy cards contain the known text, with an unknown Original. On a write error, unsaved text stays available for Copy until Quit. To use an isolated profile, run `.venv\Scripts\python.exe src\main.py --profile-dir <test-directory>`. The database, legacy inputs and log for that session belong to that directory.

## LM Studio (optional, for post-processing only)

Raw works independently of LM Studio. Enable **LM Studio post-processing** to request Smart. The app checks the local service at startup. If a previously selected Smart model is unavailable, the checkbox keeps your choice. You can uncheck it to switch explicitly to Raw.

Click **Load model** on the Models page to check the local service. With the CLI on the default loopback endpoint the app can start the server and load a downloaded model. Use the dropdown when several models are available. Smart reads the saved Original and saves the completed correction before Auto Paste. On a timeout, unavailable model or invalid response, **Smart fallback** shows the reason and leaves the Original in the editor for manual Copy. If saving a valid correction fails, Copy can recover it from a RAM card until Quit.

Switching models issues no unload command. If there is insufficient memory, choose a smaller local model or manage the shared service yourself. Inference accepts a loopback endpoint and disables HTTP redirects and environment proxies.

**Diagnostics** shows local model files, resident and ready instances, available system RAM, the app working set and GPU 0 memory. It refreshes every five seconds while visible. A missing counter is shown as unavailable. The measured default for mixed presets is Qwen2.5 14B. For models advertising an off switch for reasoning, text processing requests disable thinking. The saved model selection and per-preset overrides take precedence.

While one dictation is processing, record one more or run a preset on another saved entry. **Cancel queued** discards the waiting operation. **Cancel dictation** stops the current capture or cancels the active processing attempt. Accepted work runs in order. After a restart, interrupted jobs are visible in the history of saved entries.

### Resource policies

Choose a resource policy on the Models page, then restart. A saved selection overrides `resource_policy` in `config.yaml`. The file also sets `lm_service`. You can choose a complete local Whisper snapshot for the next launch on the same page.

| Policy | Behaviour |
|---|---|
| `balanced` (default) | Warm the configured Whisper backend at startup. Reuse a ready LLM. Use the model selector or refresh to request a load. |
| `performance` | With `dedicated` service and an active Smart preset, preload its model after Whisper is ready. With a shared service, model loads remain explicit. |
| `economy` | Use CPU int8 Whisper and load the LLM on request. On the target machine this saved about 1.2 GiB of GPU memory and increased transcription latency. |

The default `shared` service accepts an unambiguous ready instance. Choose `dedicated` for an initially empty local service. The app loads a session-specific ID with 4096 tokens of context, full GPU offload and one prediction slot. Set `dedicated_idle_seconds` to a positive integer for server-managed expiry of that new instance. With the default empty TTL, release it in LM Studio before using a new dedicated session. Results and reproduction commands are in the [M3 benchmark report](docs/M3-BENCHMARK.md).

### Presets and saved results

Choose **Active preset** for future sessions or **Next operation** for a single dictation or **Run preset**. Raw keeps the source. Smart Strict corrects punctuation and checks the words, numbers and question boundaries. Natural smooths spoken phrasing and Professional changes the register. Prompt Engineer rewrites a request, Translator translates, Formatter structures text, Task Extractor lists tasks, and Summarizer condenses the source.

Select Translator and open **Configure** to choose the target language (initially English). Each model-based preset can inherit the global model and timeout or use a loaded LM Studio model key and a timeout of 1–300 seconds. Refresh the model list after changing loaded instances. **New** opens the custom instruction editor. **Export JSON** writes the active custom definition to a new local file. **Import JSON** creates a separate custom preset.

Open a history card and select Original or a saved preset result next to **Run preset**. Reprocessing always saves to the card. **Save edit** updates the selected result. Editing Original creates a Raw result and leaves Original available. Choose **Discard edit** to reload a saved version. A failed or cancelled repeat preserves earlier results. A failed specialized dictation leaves the source available for manual recovery and skips Auto Paste.

Before upgrading SQLite v1 or v2 to v3, the app saves a verified copy beside the database (`artifacts.sqlite3.v1-*` or `artifacts.sqlite3.v2-*`). To return to M3, run checkpoint `15267af` with a separate profile containing a copy of the v2 backup named `artifacts.sqlite3`. Keep the v3 profile for newer entries and edits. [M4 screenshots and acceptance checks](docs/TESTING.md#приёмка-m4)

## Configuration

Edit `config.yaml`:

- `hotkey` — push-to-talk combo, e.g. `ctrl+windows`, `ctrl+alt`, `f9`
- `model.name` — `large-v3-turbo` (fast) or `large-v3` (max accuracy)
- `language` — `auto`, `ru` or `en` (fixing the language is slightly faster/more accurate)
- `postprocess.base_url` — loopback LM Studio endpoint for model-based presets
- `postprocess.timeout_seconds` — global response timeout, inherited by presets unless overridden
- `delivery.excluded_processes` — additional executable filenames to exclude from Auto Paste, for example `["notepad.exe"]`.

## Notes

- Protected and elevated windows are ineligible for external capture and automatic delivery. A shortcut may also be reserved by Windows or intercepted by another app.
- If CUDA DLLs are not found, make sure `nvidia-cublas-cu12` and `nvidia-cudnn-cu12`
  are installed in the same virtualenv (they are in `requirements.txt`).
