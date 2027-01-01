# Yijuce · 一句测

Test Xiaoyi on a HarmonyOS phone with one sentence. Yijuce controls the device via USB or a pinned HDC network target, checks the reply or screen, and saves a report with evidence and timings.

[中文](README.md) · [User guide](docs/guide.en.md) · [API reference (Chinese)](API接入与使用.md) · [Examples](examples)

> Draw a blue paper boat on the left. Once the image appears, send a follow-up asking for a horizontal flip. Check that the boat moved to the right and stayed blue.

![The Chinese workbench showing two prompts and their checks](docs/workbench.png)

*This preview used a live model and a simulated device connection. Previewing a plan sends no messages to the phone.*

For a [single Word translation](docs/guide.md#验证文档翻译), supply a small synthetic DOCX with `--document`. Xiaoyi receives the file. The configured model checks the source and the locally recognized translation. See [adaptive follow-ups](docs/agent-loop.md) and [blind scoring](docs/guide.md#独立复核一批任务).

## Run a device test

On a Mac with [uv](https://docs.astral.sh/uv/), run the commands below. You can also double-click `启动测试台.command` in the extracted folder.

```sh
git clone https://github.com/zishuo-xu/yijuce.git
cd yijuce
uv run --frozen bench.py web
```

1. **Choose one model.** In the [workbench](http://127.0.0.1:18763/), open 模型与 API. Use an existing OpenCode Go login or supply a multimodal Chat Completions endpoint, model ID and key. Click 测试连接 to check planning and image understanding before applying changes.
2. **Preview a goal.** Try “把‘会议改到周五下午三点’翻译成英文，核对日期和时间”. Click 预览计划 to see the messages and checks. No phone is required at this stage.
3. **Run the test.** Install HDC from DevEco Studio and authorize USB debugging. Connect one unlocked phone, open Xiaoyi and leave the message field empty. Click 运行测试 and download the report when it finishes.

The Chinese UI targets Xiaoyi. Tests include multi-turn questions, editing a generated image by text and checking whether the calculator or clock came to the foreground. Advanced navigation requires the [optional RPC component](tools/来源与许可.md). Visual checks send test images to the selected model only when enabled. Tested on Apple Silicon and one HarmonyOS 7.0 device.

To test the native text field, try “在小艺翻译里，把‘Meet me by the north gate at noon.’译成简体中文，核对地点和时间。” A paste can trigger translation immediately and counts as one submission. See the [field checks and limits](docs/guide.en.md#translate-in-a-native-text-field).

Real runs may overwrite the clipboard, create messages and spend image credits. Configured providers receive the data needed for evaluation. Use dedicated test images and [review reports for sensitive content](SECURITY.md) before sharing.

[Contributing](CONTRIBUTING.md) · [Architecture (Chinese)](底层架构.md)

Independent project, unaffiliated with Huawei. The project license is pending. The [proposed Apache-2.0 text](LICENSE.proposed) has not been adopted.
