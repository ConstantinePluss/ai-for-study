<<<<<<< HEAD
# ai-for-study
=======
<div align="center">

<img src="static/brand/logo.png" alt="AI Tutor" width="128" height="128">

# AI Tutor

**A private tutor for schoolchildren: explains, gives practice, checks. Voice works on your own computer.**

**English** · <a href="docs/README.ru.md">Русский</a> · <a href="docs/README.bg.md">Български</a> · <a href="docs/README.de.md">Deutsch</a>

<img alt="status" src="https://img.shields.io/badge/beta-closed%20beta-orange?style=for-the-badge"> <img alt="platform" src="https://img.shields.io/badge/Windows%20%7C%20macOS%20%7C%20Linux-blue?style=for-the-badge"> <img alt="privacy" src="https://img.shields.io/badge/voice-100%25%20local-brightgreen?style=for-the-badge"> <img alt="license" src="https://img.shields.io/badge/license-non--commercial-lightgrey?style=for-the-badge">

<a href="#why"><b>Why</b></a> · <a href="#beta"><b>Beta</b></a> · <a href="#install"><b>Install</b></a> · <a href="#trouble"><b>Troubleshooting</b></a>

<br>

<a href="#beta"><img alt="Get a free tester key" src="https://img.shields.io/badge/✉️-Get%20a%20free%20tester%20key-2ea44f?style=for-the-badge"></a>

</div>

---

> [!IMPORTANT]
> **Closed beta. Testers wanted.** AI Tutor is in beta testing and works only with a **free tester key issued by the developer**.
> The number of testers is limited. To get a key, write to **kondev@duck.com** or on X: [@konstpluscode](https://x.com/konstpluscode). See [Join the beta](#beta).

A private tutoring program for schoolchildren. It does not hand out ready answers: it explains step by step, gives a similar task and checks the answer. Voice input and spoken answers work on your own computer.


<a id="why"></a>

## ✨ Why AI Tutor and not just a chat with an AI

- 🎓 **A tutor, not an answer machine.** A normal chat sends a finished solution that is simply copied. Here the AI works as a tutor: it explains one idea at a time, goes through the example step by step and leads the student to solve it on their own.
- 🏋️ **Practice built in.** After the explanation the program gives a similar task with different numbers and checks the student's answer. If it is wrong, the student gets a hint and another try instead of the solution. The full solution is shown only after the last attempt.
- 📚 **An interface made for studying.** Not just a chat window: a plan of steps, short blocks, formulas, photos of tasks and notebook pages, attached documents (txt, pdf, docx). There is also a free "Chat" mode.
- 🎤 **Voice instead of typing.** Speak the question and listen to the answer. This helps younger children and anyone for whom writing is hard.
- 🔒 **Privacy first.** Speech recognition and speech synthesis run **on your computer**. Your voice is never sent to any website. The program runs as a local server that is reachable only from your own computer. Chats and settings are stored on your computer, and the key is stored encrypted. By default the student's text is not written to the logs.
- 🔍 **Honest about what leaves your computer.** Only text goes to the AI: the questions and the dialog, the student's name if you enter it, and photos or documents if you attach them. The program does not automatically remove personal data from what you type or attach, so use a first name or a nickname and keep surnames, addresses and phone numbers out of questions and photos.
- 💻 **Runs on an ordinary computer.** The speech models are made for a normal processor. A graphics card is not needed.
- 💸 **No extra costs for testers.** The voice features are free. The AI itself costs money (tokens), and during the beta the developer pays for it.
- 🌱 **The product will keep growing.** If the project finds its audience, ready-made lessons and materials for school subjects in different languages will be added, part of them free and part by subscription.

<a id="beta"></a>

## 🧪 Join the beta

**You get**

- a free tester key: the developer pays for all AI usage during the test;
- personal help with installation and setup;
- a direct influence on the product: your remarks and ideas become part of the program and are implemented first.

**How the key works.** The developer acts as the AI provider. The program works only with the key issued by the developer. You cannot connect your own key or another provider. Without the key the voice and interface start, but the AI does not answer.

**We ask**

- a computer or laptop. Testing is focused on Windows 10/11; installers for macOS and Linux are included but less tested;
- a school student of any grade (minors need the consent of a parent);
- readiness to study with the program for 1-2 weeks;
- feedback: what you liked, what is inconvenient, what did not work, what is missing. A couple of messages are enough, no reports needed.

**What helps most:** flaws and awkward places the author no longer sees, ideas for improvement, features missing for you and your child, and the subjects and topics that need help first. Honest criticism matters more than praise.

**Where to write:** kondev@duck.com or X: [@konstpluscode](https://x.com/konstpluscode). Please tell us your country and language, the student's grade and your operating system. People from any country are welcome.

<a id="req"></a>

## 📋 Requirements

- Windows 10/11 (x64), macOS (Apple Silicon or Intel), or Linux (x64). No administrator rights needed.
- About 3 GB of free disk space: speech recognition model (~650 MB), speech synthesis, Python and libraries. The installer warns you if there is not enough space.
- Internet during installation and the first launch (Python, libraries and speech models are downloaded), and while you study (for the AI answers).
- The tester key from the developer (see [Join the beta](#beta)).
- A modern web browser: the interface opens in it.
- macOS and Linux: `curl` (or `wget`) and `tar` are required.

<a id="install"></a>

## 📦 Installation

There are two ways. **We recommend the first one: a single command in the terminal.** It needs no archive and is not blocked by Windows SmartScreen or macOS Gatekeeper (files downloaded in a browser get a "downloaded from the internet" mark, a command typed in the terminal does not). The second way (archive and double-click) is the fallback.

<a id="opt1"></a>

### ⚡ Option 1 (recommended): one command in the terminal

**Step 1. Open the terminal.**

| System | How to open |
| --- | --- |
| Windows 10/11 | Press `Win` + `X` and choose **Terminal** or **Windows PowerShell**. Or press `Win`, type `PowerShell` and press Enter. The line must start with `PS C:\...>`. If it starts with `C:\...>` without `PS`, this is the old Command Prompt: close it and open PowerShell. Do **not** run as administrator. |
| macOS | Press `Cmd` + `Space`, type `Terminal`, press Enter. Or Finder, Applications, Utilities, Terminal. |
| Linux | Press `Ctrl` + `Alt` + `T`, or find "Terminal" in the applications menu. |

**Step 2. Paste the command and press Enter.** Paste with `Ctrl` + `V` (Windows, Linux), `Cmd` + `V` (macOS), or a right click in the Windows terminal.

Windows (PowerShell):

```powershell
irm https://raw.githubusercontent.com/ConstantinePluss/ai-for-study/main/install/windows/install.ps1 | iex
```

macOS / Linux (Terminal):

```sh
curl -fsSL https://raw.githubusercontent.com/ConstantinePluss/ai-for-study/main/install/macos-linux/install.sh | sh
```

The code is downloaded from GitHub, branch `main`. The scripts are plain text and can be read before running.

**Step 3. Wait for the message "Done"** (the installer shows steps 1/3, 2/3, 3/3, it takes a few minutes) and answer `Y` to start the program.

If the command shows an error, see [Common installation errors](#errors).

<a id="opt2"></a>

### 🗂️ Option 2 (fallback): from the archive

1. Download the release archive from [Releases](https://github.com/ConstantinePluss/ai-for-study/releases) and unpack it.
2. Open the folder for your system and run the installer:
   - **Windows:** `install/windows/install.bat` (double-click). If Windows says "Windows protected your PC", click "More info", then "Run anyway".
   - **macOS:** `install/macos-linux/install.command` (double-click). If macOS refuses to open it, right-click and choose "Open", then confirm. Or in Terminal: `sh install/macos-linux/install.command`.
   - **Linux:** in a terminal, inside the unpacked folder: `sh install/macos-linux/install.sh`.
3. Wait for the completion message and answer whether to start the program.

The installer copies the files into the program folder, so the unpacked folder can be deleted afterwards.

What is where in the archive:

```text
install/windows/        install.bat, install.ps1, uninstall.bat
install/macos-linux/    install.sh, install.command, uninstall.sh, uninstall.command
docs/                   README translations (ru, bg, de)
app/ static/ prompts/ config/ scripts/   the program itself (do not change)
```

The installer creates a shortcut named "AI Tutor" (the name follows the installer language: Russian and Bulgarian "ИИ Репетитор", German "KI-Tutor"):

| System | Shortcuts | Installation folder |
| --- | --- | --- |
| Windows | desktop and Start menu | `%LOCALAPPDATA%\AITutor` (`C:\AITutor` if your user name contains non-Latin characters) |
| macOS | `~/Applications/<name>.app` and desktop | `~/AITutor` |
| Linux | applications menu and desktop | `~/.local/share/AITutor` |

Installer options are set with environment variables before running it:

| Variable | Meaning |
| --- | --- |
| `AITUTOR_DIR` | custom installation folder (Latin characters only in the path) |
| `AITUTOR_LANG` | installer message language: `ru`, `en`, `de`, `bg` (defaults to the system language) |
| `AITUTOR_NO_LAUNCH=1` | do not offer to start the program after installation |
| `AITUTOR_ALLOW_BUILD=1` | allow building libraries from source (Linux ARM64, needs a C++ compiler) |

Examples (the variable must be set **before** the command; on macOS/Linux it goes right before `sh`, after the pipe):

```powershell
$env:AITUTOR_DIR='D:\AITutor'; irm https://raw.githubusercontent.com/ConstantinePluss/ai-for-study/main/install/windows/install.ps1 | iex
```

```sh
curl -fsSL https://raw.githubusercontent.com/ConstantinePluss/ai-for-study/main/install/macos-linux/install.sh | AITUTOR_DIR="$HOME/AITutor2" sh
```

Windows: speech recognition needs the Microsoft Visual C++ Redistributable. If it is missing, the installer tells you and gives a link to the Microsoft website.

<a id="errors"></a>

### 🛠️ Common installation errors

| What you see | What to do |
| --- | --- |
| Windows: `'irm' is not recognized as an internal or external command` | You opened the old Command Prompt, not PowerShell. Open PowerShell (see Step 1): the line starts with `PS`. |
| Windows: "running scripts is disabled on this system" / `UnauthorizedAccess` | Run it through a separate PowerShell process: `powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://raw.githubusercontent.com/ConstantinePluss/ai-for-study/main/install/windows/install.ps1 | iex"` |
| Windows: "Could not create SSL/TLS secure channel" / "The underlying connection was closed" | Run `[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12`, then the install command again. Also check that the date and time on the computer are correct. |
| Windows: "Windows protected your PC" / "Windows Defender prevented ..." | This appears only for `install.bat` from the archive. Click "More info", then "Run anyway". Or use the terminal command (Option 1). |
| Windows: antivirus deletes or blocks the files | The scripts are unsigned plain text. Add the installation folder (`%LOCALAPPDATA%\AITutor`) to the antivirus exclusions, or use Option 1. |
| "The install path must contain only Latin characters" | Set a folder with Latin letters only, for example `AITUTOR_DIR` = `D:\AITutor` (see the examples above). |
| macOS: "cannot be opened because the developer cannot be verified" | Right-click `install.command`, choose "Open", then "Open" again. Or: System Settings, Privacy & Security, "Open Anyway". Or use the terminal command (Option 1). |
| macOS/Linux: `Permission denied` for `install.command` / `install.sh` | The file lost its execute bit. Run it with `sh`: `sh install/macos-linux/install.command`. |
| macOS/Linux: `curl: command not found` | Linux: `sudo apt install curl` (Debian/Ubuntu) or `sudo dnf install curl` (Fedora). Or use wget: `wget -qO- https://raw.githubusercontent.com/ConstantinePluss/ai-for-study/main/install/macos-linux/install.sh \| sh` |
| `curl: (6) Could not resolve host`, `(7) Failed to connect`, `(35)` or `(60)` SSL errors; "could not download" | No access to GitHub. Check the internet, VPN or proxy and the date and time, then repeat. |
| "the uv checksum does not match" | The download was altered or interrupted (proxy, antivirus, unstable network). Repeat; if it persists, try another network. |
| "the system ... is not supported" | Supported: Windows x64, macOS (Intel and Apple Silicon), Linux x64 and ARM64. |
| "Setup did not finish" | Run the installer again (it repairs what is missing) and read `logs/setup.log` in the installation folder. |

<a id="first"></a>

## 🚀 First launch

1. Open the "AI Tutor" shortcut (on the desktop or in the Start menu). No black console window appears: the program opens in your browser.
2. Enter the student's name (a first name or nickname is enough), choose the interface language and paste the tester key you received from the developer.
3. A window called "Component check" appears. It lists speech recognition (the microphone) and speech synthesis (the voice). The program works without them as a text chat, but you need them to talk to the tutor. Next to each one you will see a status: **downloaded** (green, nothing to do), **not downloaded** (you need step 4 or 5).
4. **Easiest way:** press **Download models** next to each missing item. The program picks the fastest source itself and shows progress. Models are large, so be patient. Only one model downloads at a time; the second button waits.
   - **Stop** pauses the download. Nothing is lost: the button changes to **Resume** and continues from the same place, even after you close the program.
5. **If the download is too slow, or you already have the models:** use "Set path to downloaded model" (see the next section).
6. When both items say **downloaded**, press **Start**.

You can return to the same buttons later: Settings (the gear icon at the top right) → speech recognition / speech synthesis.

The interface is available in English, Russian, German, Bulgarian, Spanish, French and Italian, and its title changes with the language ("AI Tutor", "ИИ Репетитор", "KI-Tutor", "Tutor IA", "Tuteur IA").

<a id="models"></a>

## 🎙️ Speech models: download separately and set the path

Use this if downloading inside the program is slow or keeps failing. You download the files yourself with a browser or a download manager and then tell the program where they are.

1. Download the models you need:
   - Speech recognition (Nemotron 3.5 ASR, int8): [Hugging Face](https://huggingface.co/csukuangfj2/sherpa-onnx-nemotron-3.5-asr-streaming-0.6b-560ms-int8-2026-06-11) or the [archive from GitHub](https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-nemotron-3.5-asr-streaming-0.6b-560ms-int8-2026-06-11.tar.bz2)
   - Speech synthesis (Supertonic 3 TTS, int8): [Hugging Face](https://huggingface.co/csukuangfj2/sherpa-onnx-supertonic-3-tts-int8-2026-05-11) or the [archive from GitHub](https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/sherpa-onnx-supertonic-3-tts-int8-2026-05-11.tar.bz2)
2. **Hugging Face:** open the link, click the **Files and versions** tab and download every file (the download arrow next to each name) into one new folder, for example `D:\models\asr`. Use a separate folder for each model.
   **GitHub:** download the `.tar.bz2` file and unpack it (7-Zip or WinRAR on Windows; double-click on macOS). You get a folder with the files inside.
3. Open the program, then Settings (gear icon) and find speech recognition or speech synthesis.
4. Press **Set path to downloaded model** and choose the folder from step 2 (the one that directly contains the files, not its parent). Do this once for each model.
5. If the program says the files were not found, you chose the wrong folder or some files are missing. Choose again or download the missing files. When it accepts the folder the status turns green: **downloaded**. Nothing is copied: the program reads the models from your folder, so do not delete or move it afterwards.

The folder must contain: `encoder.int8.onnx`, `decoder.int8.onnx`, `joiner.int8.onnx` and `tokens.txt` for recognition; the `.onnx` files, `tts.json`, `unicode_indexer.bin` and `voice.bin` for synthesis.

<a id="daily"></a>

## 📅 Daily use

Start the "AI Tutor" shortcut. Closing the browser tab stops the program after 10 seconds. The program listens only on `127.0.0.1` (your own computer), on a port chosen starting from 7860.

<a id="update"></a>

## 🔄 Updating

Download the new archive and run the installer again (or repeat the one-line command). The program code is replaced. Settings, chat history, the key and the downloaded models are kept. If the program is running, the installer closes it first.

<a id="uninstall"></a>

## 🗑️ Uninstalling

Close the program and run this from the installation folder (the same folder that contains `app/` and `scripts/`):

- **Windows:** `install\windows\uninstall.bat` (double-click)
- **macOS:** `install/macos-linux/uninstall.command` (double-click)
- **Linux:** `sh install/macos-linux/uninstall.sh`

The script asks for confirmation and offers to keep your history and settings. It removes the shortcuts, the program, Python and the models. Without questions: `--yes`; keep the data: `--keep-data` (for example `sh install/macos-linux/uninstall.sh --yes --keep-data`).

<a id="trouble"></a>

## 🩺 Troubleshooting

- **Installation errors:** see the table [Common installation errors](#errors) in the Installation section.
- **Logs:** the `logs/` folder inside the installation folder (`app.log`, `setup.log`). The settings have a button that opens the logs folder.
- **Installation did not finish:** run the installer again; it repairs missing components. The cause of the error is written to `logs/setup.log`.
- **Low disk space warning:** free up space (about 3 GB needed) or point `AITUTOR_DIR` to another drive.
- **Non-Latin path:** the installation path must not contain non-Latin characters, otherwise the speech libraries are unstable. Set `AITUTOR_DIR`, for example `D:\AITutor` (examples in the Installation section).
- **No AI answers:** check your internet connection and that the tester key is entered in the settings. If the key is rejected, write to the developer.
- **Microphone does not work:** allow microphone access for the program's page in your browser.
- **Antivirus or SmartScreen blocks the installation:** the scripts are plain text and can be read before running. Allow them manually as described above.
- **Linux ARM64:** prebuilt libraries may be unavailable. Repeat the installation with `AITUTOR_ALLOW_BUILD=1`.

<a id="source"></a>

## ⚙️ Running from source and configuration

The license forbids modifying the program code. Running the unmodified code from the repository and configuring it are allowed:

```text
python -m venv .venv
.venv/bin/pip install -r requirements.txt        (Windows: .venv\Scripts\pip)
.venv/bin/python scripts/start.py
```

Settings: `config/config.yaml`. Put personal values (for example, paths to your own models) in `config/config.local.yaml`: it is layered over the main file, is not tracked by git and is not overwritten on update. The AI service settings (provider, address, model) are read only from `config/config.yaml`; `config.local.yaml` cannot change them.

Models: `models.asr.dir` and `models.tts.dir` point to the model folders. An empty value means `models/asr/<folder>` and `models/tts/<folder>` inside the program folder. Models are downloaded only when the user presses the button; `models.auto_download: true` enables automatic download at startup.

The key is stored encrypted in `data/secrets`.

<a id="license"></a>

## 📄 License

See [LICENSE](LICENSE) (the English text is legally binding; translations are for convenience only): non-commercial use of the unmodified program. Commercial use, modification and any derivative products are prohibited. Unmodified copies and forks are allowed.
Models and libraries have their own licenses: [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).
>>>>>>> 4143c07 (Beta 1.0)
