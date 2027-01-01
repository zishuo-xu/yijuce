# User guide

[Quick start](../README.en.md) · [Security](../SECURITY.md)

## Use one multimodal model

Start the workbench with `uv run --frozen bench.py web` on a Mac. Open [the local UI](http://127.0.0.1:18763/) and choose 模型与 API. Use a local OpenCode Go login or enter a compatible Chat Completions URL, model ID and key. The UI retains settings for this server process. Set `XY_MODEL_URL`, `XY_MODEL_ID` and `XY_MODEL_KEY` at startup for a persistent environment configuration.

**测试连接** checks the proposed configuration before applying it. It plans a translation and reads two small, freshly generated color cards. This can use up to two billed model calls. No phone, personal picture or historical message is required. A working connection can still fail planning or image recognition. The CLI equivalent is `uv run --frozen bench.py check-model`. It returns 0 on success, 2 for limited capabilities and 3 for a connection or configuration failure.

Click 应用配置 to apply the chosen model. It plans tasks, selects among eligible live controls and checks results. Sending test pictures to it requires a separate opt-in. A failed request never switches providers. Some fully specified commands bind locally. Eligible batch candidates share one approval request for up to five goals. Conditional follow-ups are limited to one exact match among the user's own quoted alternatives. The first turn must be observed and verified. An unmatched reply stops the run. Read the [Execution loop design](agent-loop.md) in Chinese. A preview is valid for ten minutes in the same server process. If the editor, model or plan changes, preview again. A lost submission response triggers a read-only lookup before any new attempt.

For a question about an attached picture, enable image evaluation to let the selected model compare the actual reply with the test picture. A recheck requires both text and picture permissions and an intact image bound to that turn. Unmatched evidence is held for review. Literal string checks never need an upload.

## Run a real test

Install HDC from DevEco Studio and set `HDC_PATH` or add `hdc` to PATH. Connect a single unlocked, authorized test device and leave the assistant composer empty.

```sh
uv run --frozen bench.py doctor
uv run --frozen bench.py run "打开小艺，把‘周五下午三点’翻译成英文，检查时间是否正确。"
uv run --frozen bench.py test --case examples/controls.json --execute --junit results.xml
```

Save a completed run with 固定本次实际输入 to retain the original prompts for regression. A plan with changed or missing prompts is rejected before any UI gesture. See the [fixture example](../examples/fixed-input.json). The app still locates live controls on every run.

Without --execute the CLI only asks for a plan. Real runs may change the device clipboard, create chat messages and consume credits. Use dedicated, non-sensitive fixtures. A semantic check sends the current run's prompt and answer to the selected model. Visual comparison is opt-in. HTML reports and machine-readable logs live under reports/. The optional pinned RPC extension is installed separately via tools/install_rpc.py.

Tested on one Apple Silicon Mac and one HarmonyOS 7.0 device. UI selectors, visible reply cards and gallery integration are app-version dependent. The CLI returns 0 for pass, 1 for assertion failure, 2 for review and 3 for errors or a stopped run. See [the Chinese guide](../README.md) for scope, examples and security details.

This public repository contains a release candidate. The project license is pending. The [proposed Apache-2.0 text](../LICENSE.proposed) awaits approval by the rights holder.

## Batch, evidence and adaptive polling

Open **批量测试** in the local app to enter one intent per line, choose saved cases or import a UTF-8 file. Set separate limits for total submissions and image outputs. Plans can be proposed concurrently. Device work always stays serial. A device error halts the queue. Resume only includes never-started items.

```sh
python bench.py test --suite examples/general.json
python bench.py test --suite examples/general.json --execute --csv report.csv --junit report.xml
python bench.py recheck --labeled --output local.json
```

A saved case cannot opt into context clearing or history deletion. These native actions are disabled by default. They run once per case before the first turn if selected. The destructive option requires separate run-time confirmation. Only the controls were located on a physical device. Completion signals and confirmation dialogs have been tested with mock UI trees only. Use dedicated test accounts.

**本地学习** controls a bounded local cache of successful UI attribute types and wait-time samples. It never contains the actual messages, photos or coordinates. Clearing it does not remove evidence or labels. Review and recheck under **复验与独立标注**. Saved evidence rechecks use local rules by default. `--semantic` and `--visual` explicitly enable text or image evaluation with the configured model. Check agreement and coverage together. The window observer can verify launches of Calculator and Clock and check the return to Xiaoyi. Content or changes inside other apps remain outside the supported scope.

For optional on-demand local inference on Apple Silicon, use a trusted MLX-VLM environment at `.local-vision/env/bin/python` and model files at `.local-vision/model/`. Select the local back end in the model dialog and separately opt into visual evaluation. A short-lived authenticated server binds to loopback and exits after comparison. The source package omits weights and environments.

## Reports, demonstrations, and capabilities

A completed batch writes a standalone report to `reports/batches/<id>/report.html`. It includes actual test messages and observations but omits images. Single-run reports may embed test images. Add `--html output.html` to an authorized execution to save an extra copy. Existing HTML files are never overwritten. An identical planning request can share one model result. Each physical execution is still counted and checked separately. To disable USB reuse within a batch, set `XY_DISABLE_REUSE=1`.

```sh
python bench.py learn examples/recording.json --out learned-suite.json
python bench.py test --case examples/context-image.json
```

The first command turns simulated observations into cases. The second previews a two-turn generation and editing goal. A real execution would consume image credits. The adapter waits for the first image, sends a follow-up in the same conversation, and compares the two previews without selecting the first result. Both this specialist and foreground verification require the optional Hypium extension.

Full recording uploads require a separate service that accepts inline video data and explicit per-file consent. Keep recordings and messages free of confidential content. A demo never grants device permission. The engine verifies the new response and does not treat a demo answer as ground truth. See [architecture](../底层架构.md) and [API documentation](../API接入与使用.md).

## Inspect a Xiaoyi assistant

Try “进入「小艺翻译」智能体，确认「文本翻译」和「同声传译」是否同屏，再返回普通对话。” Start from the main chat with an empty editor. The preview permits zero messages and zero images. The engine looks for a unique entry in the live drawer. It verifies the title and all requested controls twice on the same page, then confirms the return. An intermediate chat title alone cannot pass. The report describes only the controls that were checked.

## Translate in a native text field

Try “在小艺翻译里，把‘Meet me by the north gate at noon.’译成简体中文，核对地点和时间。” Preview the [example](../examples/native-translation.json) with `python bench.py test --case examples/native-translation.json`. Use a single quoted line of up to 360 characters. Start in the empty main chat with RPC and clipboard input enabled.

The engine looks for the named feature and verifies that the field is empty and focused, source detection is automatic, and the current target language matches the request. It leaves language settings unchanged. A mixed-purpose card, overlapping action or conflicting return label stops the interaction. A paste can start translation immediately, so it consumes one submission from the batch limit and is never retried. Read-only checks can run with a zero limit.

The report shows the input, stable output and return path. The engine checks the original text and two consecutive readings from the output area, then verifies the return to the parent page and main chat. The configured model receives the task, source and translation for evaluation. Missing evidence prevents a pass. This feature covers native text translation only.

## Goal-directed discovery

Ask for observable controls in one sentence. The plan specifies the evidence to collect. The executor reads the actual hierarchy before choosing a reversible next step, checks it again before tapping, and can backtrack. An unfamiliar subpage can work as long as its controls have recognizable navigation roles and labels. Discovery currently requires the Xiaoyi adapter and Hypium RPC.

```sh
python bench.py test --suite examples/discovery.json
python bench.py run "在小艺里自己找到「照片」和「文件」，核对是否同屏，回到对话。不发消息。" --execute
```

The demo suite has a zero submission budget. A separate, explicit follow-up question can run after a successful search and a verified return. For ambiguous choices, the text endpoint receives the requested labels, filtered navigation names, their abstract roles and minimal search state. No full hierarchy, screenshot or tap coordinates are sent for this decision. Current labels and the resulting route may appear in local reports. Two stable observations on the same surface and a verified return are required. When a named page is requested, only that landing page can supply the evidence. A deeper page or a separate check after returning cannot complete the group. Missing evidence produces review. A failed recovery stops the queue. A completed route can leave an in-memory next-step hint when local learning is enabled. Later runs always acquire their own evidence.

## Local screen checks and latency measurements

On macOS with Swift and Vision available, run `uv run --frozen python tools/build_reader.py` in the repository root. A synthetic Chinese label checks the actual reader before it is enabled. Refresh the workbench. This optional component is independent of the image evaluation model. Use the supplied [read-only example](../examples/screen.json) with a supported device and Hypium RPC. The Chinese phrase “用屏幕识别核对本轮回复” additionally compares the visible body of the last text reply against the current turn's UI data.

An unnamed control can receive a locally recognized label. A fresh window, role, bounds and identity check still controls every action. OCR supplies no tap coordinates. Unsupported surfaces and conflicting evidence require review. The temporary screenshot stays on the phone and Mac. Only the region of interest reaches the local Vision helper. Filtered navigation labels may be passed to the configured text planner and saved in reports. Use `XY_DISABLE_OCR=1` to disable screen reading.

Reports include per-run `sensing` counters for full layouts, focused queries, window checks and local recognition. These overlap execution stages. A shared USB connection does not share evidence between cases. Set `XY_DISABLE_FAST_OBSERVE=1` to disable the editor shortcut and short-lived layout reuse. See [the API notes](../API接入与使用.md) for the field definitions.

## Compare completed batches

Select 同题对比 in a completed batch to compare with the latest earlier batch in the recent 100 that has matching goals in the same order, inputs, sample configuration, budgets and conversation options. Download a self-contained HTML report, or run `python comparison.py before.json after.json --html diff.html` locally on two exported batch files. The pass denominator includes skipped jobs. Interaction latency compares only matched observations with confirmed and equal send counts. Missing durations remain unknown.

## Streaming replies and serial device access

The driver can bind a new streaming card to the current question before that question scrolls off-screen. It still needs a stable, complete and visible answer. Unverified output is never resent automatically. In batches, one independent final text judgement may run while the next case uses the phone. Checks that gate a follow-up, image operation or app handoff remain synchronous. Use `XY_DISABLE_PARALLEL_GRADE=1` to disable overlap. Compare elapsed batch seconds directly because case durations may overlap.

## Verifying a long reply

For a bound text card the driver can look for the question above or the completion marker below. It only scrolls in the verified message region, at most three times. The full accessibility text must agree at both ends. It never stitches fragments together or resends an uncertain submission. The time spent scrolling is included in phone interaction. An explicit screen-reading check still needs matching visual evidence.

The comparison panel offers earlier matching batches as baselines. A validated continuation can only fill untouched, skipped items. Earlier errors remain visible. Combined execution times exclude the idle interval before a continuation.

## Test a follow-up edit

Try “在小艺普通对话中生成一幅不对称的插画，等出图后直接发文字要求上下翻转刚才的图，核对细节。” Review the proposed two sends, two possible image charges and zero attachments. Each turn can use credits. You can also name a specific Xiaoyi assistant in the task. The driver waits for a stable first result and checks its origin again before entering a text-only follow-up. It does not open the image or select anything from the gallery. Shared detail and transformation fidelity are assessed separately on the chat previews. The underlying server implementation cannot be established from these observations.

## Measuring speed and first decisions in 0.8.0

The batch view and comparison export show the median, nearest-rank P95, slowest interaction, count strictly below four seconds, and first-decision coverage. Interaction adds the time spent on input, gestures, screen evidence, focus checks and return across all turns in a task. It excludes setup, blocking navigation-model time, response latency and grading. Batch wall time includes those stages and any overlap. Measure independent planning previews separately.

Coverage counts confirmed pass or fail decisions over all requested tasks. For accuracy, compare each original verdict with an independent reference. A correctly rejected negative test counts as a correct decision. Missing evidence remains unresolved. A local strict-format failure can end grading early. Valid formatting alone never establishes correctness.

In a serial batch, the configured text model may rank a following navigation task's filtered controls during the current text response. The UI, target, navigation memory and candidate list must still match. The tool rechecks the active window and obtains fresh evidence. Set `XY_DISABLE_LOOKAHEAD=1` before launch to turn this off. Full-screen data stays local during screen checks. If a reply moves, one more capture of the same identifiable reply may be used before the first verdict. A conflicting reading requires review.

An isolated, explicit output instruction in a single question must survive planning. A missing instruction allows one more plan before execution. If it is still absent, the tool stops. Only a few unambiguous data types support local rejection. A correctly formatted answer still needs a content check.

Batch planning uses up to five parallel requests on OpenCode Go and three on other remote providers. Use `XY_PLAN_WORKERS` to select one to six. Local MLX stays serial. `XY_DISABLE_TOOLBAR=1` disables the short-lived handoff of a public navigation precondition, and `XY_DISABLE_FRAME=1` disables the one-frame OCR transport. Each handoff requires two matching projections, an unchanged connection and a fresh foreground check. It never establishes a successful result. The phone runs one action at a time.

## Optional hybrid decisions in 0.9

In 模型与 API, open 高级设置 and under 动态决策与首判, select 仅选路 · OpenCode Go for navigation alone or 选路与短答首判 · OpenCode Go to include short-answer grading. Saving probes one public fixture. A restart restores the default single-model policy. A separate TypeSafe connection needs its own credential. Changing the text backend clears the previous decision layer unless you explicitly choose one at the same time.

With navigation only, Jev receives only projected navigation data. It does not see text answers. Local rules and the configured text model handle all text checks, including parallel batch assessments.

The planner still owns free-form tasks. Jev ranks the live, prefiltered route candidates or assesses a short reply using three typed choices in one request. Ambiguity passes to the configured text model. A service error stops the affected decision path. Local evidence is required for device state and media. The decision service receives candidate labels or the current case's text, never device screenshots.

Check the run log, batch report, or comparison for usage. Go list cost, allowance consumption, incremental charge, and assistant credits are separate quantities. Missing receipts remain unknown. Include a cold preview separately when adding up planning and execution costs. See [API notes](../API接入与使用.md#混合决策).

### Reading latency numbers

For eligible text responses, the built-in OpenCode Go grader may start while the phone confirms a completed reply. The next observation and final receipt must identify the same prompt, reply and card. Discarded requests still count and may consume allowance. Use `XY_DISABLE_EARLY_GRADE=1` to defer transmission to the grader until the receipt is final. Separate switches disable compact verdicts (`XY_DISABLE_BRIEF_VERDICT=1`), the read-only focus query (`XY_DISABLE_FIELD_PROBE=1`) and Go connection reuse (`XY_DISABLE_HTTP_REUSE=1`).

Read `evidence_overlap` as time shared by verification and evidence collection for the same task. `grade_overlap` measures time shared by the last check and the next task. The batch duration already reflects concurrency. Include a separate cold preview when comparing whole runs.
