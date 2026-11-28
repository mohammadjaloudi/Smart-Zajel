# Smart Zajel | Data Structures Tutor

Smart Zajel generates explanations, C++ examples, code walkthroughs, and guided homework hints using a local CPU model, Gemini, or OpenAI. The course is Data Structures (10636210) with Dr. Ashraf Armoush. The original Introduction and Linked Lists PDFs are bundled under `slides/`.

## Set up on Windows

1. Extract the ZIP and open the `smart-zajel-ai` folder in PowerShell. Install Python 3.10 or later if needed.
2. Run these commands to create and open your local configuration.

   ```powershell
   if (!(Test-Path .env)) { Copy-Item .env.example .env }
   notepad .env
   ```

3. For the CPU model, set `AI_PROVIDER=local`. The initial setup downloads approximately 1.6 GB into `.local-model`. Run the commands below from the project folder, or skip the download if the assets are already installed. [Qwen3-VL-2B model card](https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct-GGUF) · [llama.cpp runtime](https://github.com/ggml-org/llama.cpp/releases/tag/b12823)

   ```powershell
   py -3 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   .\.venv\Scripts\python.exe setup_local_model.py
   ```

4. Double-click `run.bat`. Keep the command window open and open [Smart Zajel](http://127.0.0.1:8000) in your browser.
5. Sign up for a local account and accept the rules and terms. Sign in with that account on subsequent visits. Click **Test model connection** for a small generation test. The first CPU request also loads the model into memory.

`.env` belongs beside `app.py`. The launcher creates it from `.env.example` when it is missing. Restart the app after editing the file. Set `ZAJEL_PYTHON` to the full Python executable path if the launcher cannot find your installation.

On macOS or Linux, use `cp -n .env.example .env`, enter your key in `.env`, and run `./run.sh`.

To use a cloud provider, set `AI_PROVIDER=gemini` with `GEMINI_API_KEY`, or `AI_PROVIDER=openai` with `OPENAI_API_KEY`. [Google AI Studio API keys](https://aistudio.google.com/api-keys) · [OpenAI API keys](https://platform.openai.com/api-keys)

## Connection errors

Click **Test model connection** to see whether the issue is with the key, model access, or quota. For Gemini, check key restrictions and project usage in Google AI Studio. For OpenAI, check the organization and project that issued the key. [Google AI Studio usage](https://aistudio.google.com/usage) · [OpenAI API Billing](https://platform.openai.com/settings/organization/billing/overview) · [OpenAI API Limits](https://platform.openai.com/settings/organization/limits)

## Try the tutor

| Prompt | What to try |
|---|---|
| Hi. | Greet the tutor without starting a lecture search. |
| Explain recursion. | A brief explanation linked to the selected chapter’s factorial or linked-list example. |
| Code. | Ask after discussing a lecture topic to look up a published C++ example for that topic. |
| Linked list code. | Look up a published example directly in Chapter 2. |
| Linked list. | A short definition and example from Chapter 2, available without a model call. |
| Explain why a linked list cannot access its kth node in constant time. Show a small C++ example. | A generated explanation, example code, and linked citations when supported. |
| Show me another example. | A follow-up using the previous turns in the same chat. |
| Explain PDF page 28 of Chapter 2. | The model receives the original diagram page. |
| Explain dynamic programming using Fibonacci. | Chapter 1 mentions dynamic programming but does not teach it. The tutor reports that the available material is insufficient. |
| اشرح الفرق بين array و linked list مع مثال بسيط | An explanation in Arabic with the course's English terminology. |
| Give me a hint for counting matching nodes. | The model generates a guided hint and a second request reviews it under the homework policy. |

The **Lecture scope** selector narrows slide context. **New chat** starts an independent conversation. The protected exercise tracks permitted disclosures by local account across chats. The instructor view additionally requires the configured instructor token and can add a clarification, set the maximum hint level, and display aggregate demo evidence.

## How it works

- Local mode runs a quantized Qwen3-VL-2B-Instruct model through llama.cpp using CPU threads. The runtime starts on demand and receives requests over a private loopback connection. PDF pages are rendered to images locally for visual questions. Gemini and OpenAI remain selectable with their own model settings. Protected homework uses a separate model call to review each generated hint.
- For lectures, the server supplies relevant passages alongside the conversation. A PDF-page question can include the corresponding original page as a file input. The server checks the cited source IDs and makes a separate call to assess whether the sources support the explanation. Physical PDF page numbers may differ from printed slide numbers.
- Code requests search the indexed lecture text for a matching C++ example and cite the PDF pages it came from. Short requests such as `code` use the current topic. When the page text lacks a recoverable example, the app can link to the lecture material.
- Greetings and introductory questions about recursion or linked lists can use local replies. Questions with insufficient coverage receive a short scope notice. During a provider outage, the tutor can show a matching passage or the requested PDF page. Protected homework continues to require review. Setup errors and failures without a matching passage keep the question ready to retry.
- The API key stays on the server. The selected provider receives the question, recent turns, and relevant slide content. Homework review also receives the demo reference answer and earlier disclosed hints. The app stores the last five successful turns per session and the homework disclosure ledger in a local SQLite database. Use demo identities and content authorized for the selected provider. [Gemini API terms](https://aistudio.google.com/docs/terms) · [OpenAI API data controls](https://developers.openai.com/api/docs/guides/your-data)

## Verification

After running the launcher once, run `.\.venv\Scripts\python.exe benchmark.py` on Windows or `.venv/bin/python benchmark.py` on macOS/Linux. These checks simulate both providers and cover their request formats, model replies, follow-ups, PDF attachments, homework review, and errors. Use **Test model connection** to verify your key against the live provider.

For frontend integration, `POST /api/chat` takes `message` and optional `student_id`, `session_id`, `activity` (`course` or `homework`), and `document` (`ch01` or `ch02`). The response includes `reply`, `model`, `basis`, and validated `sources`. Scope notices use `out_of_scope` or `clarification_needed` for `basis` and have an empty `sources` list. Source-only replies during an outage use the `lecture_sources` route. The `model` value is null for local replies. Errors return a `detail.code` and `detail.message`. Interactive API documentation is available at [localhost:8000/docs](http://127.0.0.1:8000/docs).

[Gemini API key setup](https://aistudio.google.com/docs/api-key) · [Gemini structured output](https://aistudio.google.com/docs/structured-output) · [OpenAI Responses API](https://developers.openai.com/api/reference/resources/responses/methods/create)
