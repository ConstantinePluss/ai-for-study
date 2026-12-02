# Third-party licenses

The ИИ Репетитор / ai-for-study license ([LICENSE](LICENSE)) covers only the original code and
assets of this repository. Everything listed below belongs to other authors and is governed
by its own license. The licenses below do **not** give you any rights to the ИИ Репетитор software,
and the ИИ Репетитор license does **not** change your rights to the components below.

Repository: <https://github.com/ConstantinePluss/ai-for-study>

## 1. AI models

None of these models is stored in this repository. They are downloaded to your computer or
reached over the internet when you use the program. By downloading or using a model you accept
its license. Always check the original license text: it is the only authoritative source.

| Model | Author | Used for | License | Where it comes from |
| --- | --- | --- | --- | --- |
| Nemotron 3.5 ASR Streaming 0.6B (INT8, ONNX conversion for sherpa-onnx) | NVIDIA | Speech recognition (microphone input), runs on your computer | OpenMDW License Agreement v1.1 | Downloaded on first launch from the k2-fsa / sherpa-onnx releases on GitHub. Original: <https://huggingface.co/nvidia/nemotron-3.5-asr-streaming-0.6b> |
| Supertonic 3 (INT8, ONNX conversion for sherpa-onnx) | Supertone Inc. | Speech synthesis (reading answers aloud), runs on your computer | BigScience Open RAIL-M License (the sample code of the project is MIT) | Downloaded on first launch from the k2-fsa / sherpa-onnx releases on GitHub. Original: <https://huggingface.co/Supertone/supertonic-3> |
| Language model for the answers | The model's author and the operator of the AI service | Writing explanations, plans and answers | The license of the model's author and the terms of the AI service | Not included. Reached over the internet through the developer's AI service with a tester key issued by the developer. |

Important conditions that come with these models (read the full licenses):

- **Supertonic 3 (Open RAIL-M).** The license contains use-based restrictions. Among other things,
  you must not use the voice to impersonate a person without consent, must not present
  generated speech as human-made without saying that it is machine-generated, and must not use it to
  harass, defame or deceive. If you pass the weights on to others, you must pass these restrictions on.
  Supertone Inc. has announced that the open-source Supertonic project is discontinued, so there
  is no official support for it.
- **Nemotron 3.5 ASR (OpenMDW-1.1).** Keep the license and the attribution of NVIDIA when you
  redistribute the model files.
- **Language model.** The text you type, and files and images you attach, are sent to the developer's AI service
  to produce answers. The terms of the model's author and of the service apply to that data.
- Models can make mistakes. Recognition, synthesis and answers are not guaranteed to be correct.

The model sizes and URLs are set in `config/config.yaml` (`models.asr.download`, `models.tts.download`).

## 2. Libraries installed during setup

Installed from PyPI into the program's own folder by `scripts/setup_env.py`
(list: [requirements.txt](requirements.txt)). They are not copied into this repository.
Licenses are given as published by the authors; the full texts are installed together with each package.

| Package | License |
| --- | --- |
| fastapi | MIT |
| uvicorn | BSD-3-Clause |
| websockets | BSD-3-Clause |
| pydantic | MIT |
| httpx | BSD-3-Clause |
| python-multipart | Apache-2.0 |
| pillow | MIT-CMU (HPND) |
| numpy | BSD-3-Clause |
| PyYAML | MIT |
| sherpa-onnx | Apache-2.0 |
| onnxruntime | MIT |
| pypdf | BSD-3-Clause |

Tools downloaded by the installers:

| Tool | License | Source |
| --- | --- | --- |
| uv (Python manager) | MIT or Apache-2.0 | <https://github.com/astral-sh/uv> |
| Python 3.12 | Python Software Foundation License | <https://www.python.org> |
| Microsoft Visual C++ Redistributable (Windows, if missing; installed by you) | Microsoft license terms | <https://aka.ms/vs/17/release/vc_redist.x64.exe> |

## 3. Files copied into `static/vendor/`

These files are part of this repository but are **not** covered by the ИИ Репетитор license.

### marked v18.0.10 (`marked.umd.js`) - MIT

Copyright (c) 2018-2026, MarkedJS. Copyright (c) 2011-2018, Christopher Jeffrey.
<https://github.com/markedjs/marked>

### KaTeX 0.16.47 (`katex.min.js`, `katex.min.css`, `fonts/`) - MIT

Copyright (c) 2013-2020 Khan Academy and other contributors. <https://github.com/KaTeX/KaTeX>
The KaTeX fonts are distributed with KaTeX under the license given in its repository.

### DOMPurify 3.4.14 (`purify.min.js`) - Apache-2.0 or MPL-2.0

(c) Cure53 and other contributors. This program uses DOMPurify under the Apache License 2.0.
<https://github.com/cure53/DOMPurify>. The Apache License 2.0 text:
<https://www.apache.org/licenses/LICENSE-2.0>

### MIT License (applies to marked and KaTeX, with the copyright lines above)

Permission is hereby granted, free of charge, to any person obtaining a copy of this software
and associated documentation files (the "Software"), to deal in the Software without restriction,
including without limitation the rights to use, copy, modify, merge, publish, distribute,
sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or
substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING
BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND
NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM,
DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
