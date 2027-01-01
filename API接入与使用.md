# 一句测 · API 和验收说明

0.16 新增 [指定远程设备与本机模型](docs/guide.md#固定设备和模型)、[文档任务](docs/guide.md#验证文档翻译) 和 [首次验收盲评](docs/guide.md#独立复核一批任务)。预览 `effects.adaptive_followup` 表示第二句将在收到答复后生成。`effects.document` 表示需要提交文档。在执行单条或整批请求的顶层提供 `document` 字段，其值是专用 DOCX 原始字节的标准 Base64 编码。不要传本机路径、数据 URL 或把附件写进用例。预览无需原件。提交过的文档可能保留在小艺及手机上，运行记录保留摘要、原文、识读文字与操作证据。

## 一分钟上手

运行 `python bench.py web` 或双击「启动测试台.command」。在 [本地工作台](http://127.0.0.1:18763/) 输入目标，可先预览，再点「运行测试」。只连接一台解锁且已通过 USB 调试授权的手机。建议从小艺空输入框、有小艺图标的桌面或能看到小艺卡片的最近任务页开始。

网页、命令行和 HTTP API 使用同一执行器。CLI 无须手动提前打开网页，工作台已运行时会复用它。命令中的 python 指安装了项目依赖的 Python 3.10 以上解释器。Mac 本地版可使用 `.venv/bin/python`。

```sh
python bench.py doctor
python bench.py run "打开小艺，输入一段话进行翻译，然后检查一下对不对。"
python bench.py run "打开小艺，输入一段话进行翻译，然后检查一下对不对。" --execute
python bench.py test --case examples/controls.json --execute --junit report.xml
```

### 写出可回归的一句话

- 探索测试可以只说「用小艺做一次翻译，检查准确性」。规划器能自选普通测试素材，换次运行不保证题目相同。
- 回归测试请直接写原文和限制，例如「把‘会议从周五下午三点改到五点，地点不变’译为英文，只要译文，检查时间、地点和输出格式」。这能让不同版本接受同一道题。
- 需要追问时明确说明，例如「先问 17 乘 23，再追问把上个结果加 19，两次都检查」。单纯要求检查答案时，验收在 Mac 端完成。
- 只验界面可以说「打开小艺，确认输入框可见，点开添加附件检查照片入口，然后返回对话，确认输入框还在」。预览会显示发送次数为零。
- 若要使用你自己的照片，在「测试图片」中上传专用样图。勿将包含隐私的真实用户对话、私人照片或账号口令作为测试输入。

### 固定题目复跑

从已完成的结果点「存为用例」，保留「固定本次实际输入」即可。用例库可以展开查看每轮原文。载入后编辑目标会解除固定，避免误把旧题发送给新任务。仅固定题目，不写死手机动作，也不把旧回复作为标准答案。若任务需要强制输出格式，应直接在目标里写明。

JSON 可选字段 inputs 是 1 至 4 条单行原文。它会随目标交给规划器，执行器逐一独立检查每轮输入和顺序。计划改写或增减题目时，在 UI 操作前终止。仅请求计划也做相同检查。

```sh
python bench.py run --case examples/fixed-input.json
python bench.py test --case examples/fixed-input.json --execute --junit result.xml
```

### 图片准备

本机专用 samples 目录支持 PNG、JPG 和 JPEG。网页上传限制为 20 MB，短边至少 128 像素、总像素不超过 4500 万。上传后按内容摘要命名。使用「添加图片」时默认勾选缺图自动导入，可取消。命令行可以指定 `--image /path/to/photo.png`，仅实际执行时上传和按需导入。

若自行将图片导入手机，也请在 samples 中保留同名同内容的本地副本。文件名可用英文、数字、短横线和下划线，扩展名小写。确保目标出现在「所有照片」第一屏。只在任务要求用图时选择，先匹配完整文件名、关联勾选框，再核验附件数量、缩略图、输入文字和上传状态。文件名不唯一或预览不匹配时会停止。自动导入可能在手机「下载」与图库中留下专用文件，默认会保留已发送的对话。

## 接入其他模型

默认只配置一个多模态模型。它负责规划、动态选路和验收。启用图片验收时使用同一地址、模型 ID 和密钥。接口兼容 Chat Completions，地址可填以 /v1 结尾的根路径，或完整的 /chat/completions 地址。仅接受 HTTPS，回环地址也允许 HTTP。模型应在 `choices[0].message.content` 中返回 JSON 字符串。

| 变量 | 作用 |
| --- | --- |
| XY_MODEL_URL、XY_MODEL_ID、XY_MODEL_KEY | 统一的模型配置，图片理解需要支持内嵌 JPEG 的 image_url |
| XY_PLAN_URL、XY_PLAN_MODEL、XY_PLAN_KEY | 兼容旧版的独立规划和文字验收服务 |
| XY_VISION_URL、XY_VISION_MODEL、XY_VISION_KEY | 兼容旧版的独立图片验收服务 |
| XY_VIDEO_URL、XY_VIDEO_MODEL、XY_VIDEO_KEY | 独立可选的整段视频服务，需支持 video_url 内联数据 |
| XY_DISABLE_REUSE | 值设为 1 时不复用批次中的 USB 通道 |
| OPENCODE_GO_API_KEY | 使用默认 OpenCode Go 时的凭据。也可使用本机 OpenCode 的 opencode-go 项 |
| XY_PORT | 工作台端口，默认 18763 |
| XY_STATE_DIR | 保存本机 API 令牌的目录 |
| HDC_PATH | 指定 HDC 可执行文件 |
| XY_DISABLE_RPC、XY_STANDARD_TAP、XY_DISABLE_PASTE | 值设为 1 时分别禁用高速通道、改用标准点击、关闭 testhelper 快速粘贴 |

默认使用 OpenCode Go 订阅地址 `https://opencode.ai/inference/go/v1` 和 `deepseek-v4.1-flash`。接口异常时不自动切换渠道。自定义接口使用自己的密钥。网页配置在本次进程内有效。不要同时设置 `XY_MODEL_URL` 和旧版分项地址。

### 先测试连接再应用

`POST /v1/check-model` 提交 `{}` 检查当前模型。也可以传入候选模型。以下示例在工作台启动后执行，使用本机已授权的 Go 订阅，不连接手机。

```python
import client

candidate = {"model": {"provider": "opencode-go", "model": "deepseek-v4.1-flash"}}
probe = client.call("check-model", candidate)
print(probe["items"], probe["seconds"])
if probe["ok"]:
    client.call("config", candidate)
```

`connected` 表示接口响应成功，`ok` 表示额外通过计划校验和双图色块测试。`items` 标明每项结果，`model_usage` 记录实际调用。最多发起两次请求，可能消耗模型额度。仅使用内置翻译任务和临时合成的色卡。检查不改变已选配置，不读取手机或报告。

自定义候选对象为 `{"model":{"url":"https://example.com/v1","model":"模型 ID","key":"服务密钥"}}`。请从本机安全读取密钥，避免写入脚本或命令历史。`GET /v1/state` 的 `model_shared` 表示文字和图片是否共用模型。`text_configured` 只反映本机配置，不代表远端连接。轮询状态不会请求模型。选择统一配置会取代旧分项配置。不能同时传入 `model` 和 `planner` 或 `vision`。旧版 `planner`、`vision` 仍可用于保留独立的图片数据边界。`visual` 默认关闭。

### 绑定预览与执行

单条预览命令 `python bench.py run "测试目标" --brief` 返回 `plan_id`。传 `--execute --plan-id 编号` 可限定本次运行只能使用已预览的计划。请保持同一工作台进程。编号绑定目标、逐轮输入、示范和经校验的计划，最多有效 10 分钟。过期、配置变化或内容不一致会停止执行，绝不临时另生成一份计划直接运行。

`request_id` 用于识别一次提交，可由调用方提供。网络中断时先用同一编号查询回执。查不到记录不等于手机没有收到指令。先核对设备或记录，避免重复提交。`plan_id` 只约束计划，不承担请求去重。

模型规划输出的 steps 数组以应用层控制动作为单位，最终须有验收。完整参数约束见 cloud.py 中的 PLAN 和 validate。下列内容只是一个可能的规划结果，测试用例本身无需包含步骤。

```json
{"steps":[["open","小艺"],["type","将“请准时到达”译成英语。"],["submit","text"],["verify","semantic","英文表达请对方准时到达的原意。"]]}
```

开放式语义验收使用模型，要求 status、reason 和一段可在本轮原文中精确定位的 quote。对于用户明确要求的字面值、受限算式或中间自由选择，执行器可根据本机证据直接判定。视觉模型返回 status 和 reason。合法状态为 pass、fail 或 review。验收服务报告异常或不能提供可靠证据时进入待复核。

## 本机 HTTP API

服务仅绑定 127.0.0.1。API 请求使用 `Authorization: Bearer <token>`，令牌默认在 `~/Library/Application Support/XiaoyiBench/api-token`，与模型密钥相互独立。原生网页通过同源请求使用，不把令牌暴露在页面里。调用方须发送 UTF-8 JSON，图片上传接口直接发送图片字节。

| 路由 | 作用 |
| --- | --- |
| GET /health | 服务标识和版本，无需令牌 |
| GET /demo.html | 无脚本的合成数据演示页，无需令牌 |
| GET /v1/state | 运行中任务、模型名和可用样图，不含密钥 |
| GET /v1/device | connected 表示 HDC 识别到一台设备，不保证已解锁 |
| POST /v1/samples | 上传二进制样图，返回 sample 文件名 |
| POST /v1/plan | 提交 task 和可选 inputs，仅规划，返回 steps、uses_image、turns、prompt、mode 和 expect |
| POST /v1/plan/usage | 仅预览，返回 plan_id、plan、messages、checks、effects、model_usage |
| POST /v1/runs | task 与 execute=true 必填。可选 request_id、plan_id、inputs、sample、visual、auto_import。返回 HTTP 202 和 id |
| GET /v1/receipts/{request_id} | 按提交编号查找 found、run_id、plan_id，不触发重发 |
| GET /v1/runs/recent | 最近 100 条任务的轻量列表 |
| GET /v1/runs/{id}/summary | 返回验收结果、证据摘要、发送状态与分段耗时 |
| GET /v1/runs | 最新 100 个任务，含本机详细记录 |
| GET /v1/runs/{id} | 单次任务状态、steps 所在的 plan、turns、checks、timing、trace 和 events |
| POST /v1/runs/{id}/stop | 提交空对象。在下个检查点停止，已发送的指令不能撤回 |
| GET /v1/runs/{id}/report.html | 无外部依赖的报告。若有图片，还可取同路径的 input.png、generated.png、result.png |
| GET、POST /v1/cases | 列出或保存自然语言用例。保存相同内容会返回同一编号 |
| GET /v1/cases/{id} | 单个用例，含 id、version、name、task 及可选设置 |
| POST /v1/cases/{id}/run | 提交 execute=true 和可选 request_id 复跑 |
| POST /v1/config | 应用 model 配置。兼容旧版的分项设置，运行期间拒绝切换 |

Python 集成示例可在项目目录且工作台运行时使用。下面的示例实际操作测试手机，只检查界面。

```python
import time
import uuid
from client import call

request_id = uuid.uuid4().hex
job = call(
    "runs",
    {
        "task": "打开小艺，检查输入框是否可见。",
        "execute": True,
        "request_id": request_id,
    },
)
while True:
    record = call("runs/" + job["id"])
    if record["status"] != "running":
        print(record["status"], record["reason"], record["timing"])
        break
    time.sleep(0.3)
```

每个全新任务应使用新的 request_id，限定 8 至 96 位字母、数字、短横线或下划线。一次请求超时时复用原编号，保留历史记录期间重复的同一请求会返回原任务，不会再次操作手机。不同请求复用编号或手机忙时返回 409。若不确定指令是否已经发出，请先查看运行记录，避免重复消耗积分。

### 智能体页面的只读核查

输入「进入『小艺翻译』智能体，核对『文本翻译』和『同声传译』是否同屏，再返回普通对话。」时，预览的 `steps` 只需要 `open` 与 `inspect` 两项，`destination` 是目标智能体名称。调用方继续提交自然语言目标。发送上限与出图上限都可以设为 0。

`navigation[].method` 为 `destination` 时，`version` 为 2。查看 `trace` 了解实际经过的页面，`samples` 包含同一目标页上两次独立核查，`restored` 表示已重新核对普通对话。未进入、只看到中间标题、缺少要求的控件或未确认返回均不能判通过。这类目标不支持清理对话、直接按功能键或附带发送指令。

### 在专用页面输入文字

请求仍只提交目标。例如「在小艺翻译里，把‘Meet me by the north gate at noon.’译成简体中文，核对地点和时间。」可直接使用[示例用例](examples/native-translation.json)。预览中 `panel=true`，`destination` 指明功能所在页面，`field` 列出页面、功能名、预期语言。对照 `effects.auto_on_paste` 和 `effects.sends` 检查粘贴是否会触发处理以及最多发送的次数。调用方不能直接提供步骤、控件 ID 或坐标。

- 内置适配目前支持小艺翻译的文本翻译。源语言为自动检测，目标语言必须匹配现有设置。允许一次粘贴，可能改写剪贴板并留下记录。不支持录屏代填、清理会话或自动切换语言。
- 单条记录 `turns[].field_evidence.samples` 含两次结果采样、原文回显、译文及目标语言。`ms` 从尝试粘贴起算。`navigation[].resumed` 记录返回原功能页后的两次核对，时间从进入流程开始计算。`recovery.ok` 记录最终返回状态。
- 摘要 `evidence[].input_method` 为 `auto_on_paste`，`result_ms` 是结果采样时间，`returned` 表示已核对返回。收到 `submission=unknown` 时请检查手机，不能据此认为未触发翻译。结果缺失或返回未确认时不会自动重发。

## 验收与计时边界

- 对话以实际发送的原文和新出现的消息标识为锚点。只提取本轮回答的内容区，排除推荐卡片，并要求出现结束控件和连续两次稳定的文本。回复很长、卡片结构变化或界面切换时可能无法确认，软件会停止，不重发。
- 精确匹配去除回答首尾空白后比较，包含匹配区分大小写。语义验收核对事实、约束和上下文。语义模型会出错，重要结论应以报告中的原始证据为准。
- 本地视觉指标将输入与返回图缩放到 192 × 192 后去掉周边 8 像素，减小预览圆角的影响。镜像判定要求镜像相关性大于 0.83，且相对原图相关性提高超过 0.15。镜像 RGB 平均偏差大于 30 或长宽比偏差大于 5.5% 时需复核。黑白、提亮、变暗、变暖、变冷及饱和度增强阈值见 quality.py。阈值是经验值。
- 默认不传图给第三方验收模型。勾选视觉验收后发送原图与结果预览，若只生成图片则传结果预览，最长边 1024 像素。局部语义变换缺少视觉服务时须复核，视觉结论与本地可测指标冲突时也须复核。
- 规划和 USB 连接并行。操作用时计入进入小艺、选择图片、实际输入及发送前核验。发送点击和轮询计入等待回复或出图。trace 记录每个操作起止，turns 中的 send_at 是相对任务开始的发送前时刻，click 为点击用时。总计按服务端时钟测量，含连接释放，未计入客户端轮询尾差和最终 HTML 写盘。
- 只有通过、未通过、待复核、执行异常和已停止五种最终结论。JUnit 将待复核映射为 skipped，异常及停止映射为 error。批量运行遇到执行异常或停止会停止后续用例。硬性断言失败时结束当前用例。

## 批次、会话准备和复验接口

请求沿用前文的本机认证。路径中的 id 由服务返回。

| 路径 | 行为 |
| --- | --- |
| POST /v1/batches/preview | 接收测试集，返回 plans、sends、images 和 attachments。只规划，不操作手机 |
| POST /v1/batches | 在测试集顶层加入 execute=true 和本次 request_id，返回 202 与批次 id |
| GET /v1/batches | 最近 100 个批次及其汇总 |
| GET /v1/batches/{id} | 当前批次的 spec、items、summary、seconds、planning_seconds 和状态 |
| GET /v1/batches/{id}/report.html | 批次结束后可下载离线 HTML，不附照片，含目标、文字、验收与分段计时 |
| GET /v1/batches/{id}/report.csv | UTF-8 BOM 文件，使用带认证的浏览器或 API 客户端获取 |
| POST /v1/batches/{id}/stop | 传入空对象，请求停止当前条目及后续队列 |
| POST /v1/batches/{id}/resume | 传入 execute=true，只接续 skipped 且没有运行编号的项目。若原批次删除历史，还须重新确认 |
| POST /v1/runs/{id}/reference | label 支持 pass、fail、uncertain、excluded 或 null。复核依据另存，首次结论不变 |
| GET /v1/references | 返回已标注的任务编号、首次判定、参考结论和来源 |
| POST /v1/runs/{id}/recheck | 空对象只使用本地规则。布尔参数 semantic 和 visual 分别授权文本或图像模型。只返回复验结果 |
| GET /v1/learning | 当前开关、学到的界面结构数量、等待分布、初判与独立标注的统计 |
| POST /v1/learning | 传入 enabled 布尔开关，或单独传 clear=true 清空本地统计。原始证据和标注保留 |

### 示例

```python
import json
from pathlib import Path
import uuid
from client import call

suite = json.loads(Path("examples/general.json").read_text())
preview = call("batches/preview", suite)
print(preview["sends"], preview["images"])
# 下列三行会使用已授权手机。网络故障重试时要复用同一 request_id。
request_id = uuid.uuid4().hex
batch_id = call("batches", {**suite, "execute": True, "request_id": request_id})["id"]
print(call("batches/" + batch_id)["status"])
```

测试集为 version=1 的对象，包含 name、cases、max_images 与 max_sends。每组 1 至 100 条，cases 支持字符串和单项用例对象。每个用例可附带 inputs、sample、auto_import、visual。服务拒绝用例中的 steps、script、plan、execute、command。启用 visual 前必须完成视觉配置。端口只绑定本机。不要把不可信文件原样作为 API 执行请求发送。

队列先统一规划并检查额度与样图。总发送/出图超限时在手机操作前停止。达到一条用例的明确失败条件后不再发出其后续追问。队列会继续其他用例。遇到连接异常、会话准备不明或无法释放连接时，后续条目标记为 skipped。接续会保守扣除已启动项目的计划开销。每个接续批次独立保存，parent 指向原批次。

### 每次运行明确指定会话策略

可在 POST /v1/runs、POST /v1/cases/{id}/run 或 POST /v1/batches 的顶层传 clear_context=true。删除已有小艺记录须额外同时传 delete_history=true 和 confirm_delete_history=true。命令行对应 `--clear-context`、`--delete-history` 和 `--confirm-delete-history`。所有选项默认关闭，两者都选时先清除上下文再删除历史。网页会要求单独确认删除。确认只对这次执行有效，接续不继承。导入、保存、载入、预览用例不会触发这些动作。

两项动作来自已核对的小艺信息页。执行器核对控件所属窗口、菜单结构、文字及按钮位置是否稳定。若出现确认框，仅允许范围可识别且提供取消选项的对应弹窗。未确认完成时停止后续发送，不能据此推断手机一定没有发生变化。禁止用自然语言步骤触发清理。该功能不删除 Mac 端的测试报告和图片，也不操作小艺长期记忆。

### 统计口径与复验

- summary.counts 区分通过、未通过、待复核、执行异常、已停止、未启动、执行中和排队中。sent 只统计读取到返回的轮次。unconfirmed 记录进入发送流程但未确认结果的轮次。credits 仅累计界面上能读取的积分回执。
- items[].stats 中 interaction 为手机操作加发送点击、焦点预检与返回耗时，多轮相加。to_send 为单条启动至首次发送完成。wait 扣除点击。preparation 为会话准备耗时，已计入操作，不能再次相加。total 覆盖连接到释放，不含统一预览。批次 seconds 包含内部预规划。耗时分位数排除执行异常、停止、未启动和发送状态不明的项。
- 运行 `python bench.py recheck --run 编号`、`--batch 批次编号` 或 `--labeled`，不发送手机指令。复验保留原运行文档。独立标注只在比对时读取。最多三条并发，可用 `--workers 1` 串行。选择 `--output` 时使用新文件名。
- 语义验收只用已观察到的对话，较早轮次只收到本轮提问、本轮判据和必要前文。模型引用须能映射回连续原文。完全匹配不会忽略正文中的零宽字符。复杂修图双向核对，遇到结论冲突或目标位置缺乏实际改动支持时保留待复核。其他指标支持左右和上下镜像、90°/180° 旋转、曝光、冷暖、去色、饱和度和整图按色替换。
- score.accuracy 是明确判定与标注一致数除以明确判定数。coverage 是明确判定数除以有确定参考标签的数量。end_to_end 是一致数除以有确定参考标签的数量。分母为零时返回 null。复验 CLI 的退出码反映用例结果，正确识别小艺不符合要求时仍会返回非零。
- 运行报告、单独标注和学习统计均在 reports 下。学习仅按静态控件结构摘要保留有效匹配属性类型，以及文字、图片和前台切换三类任务各最多 30 个等待样本。有至少 3 个同类样本后调整轮询，不改变判定条件、等待上限或重发行为。关闭学习会停止新增和采用相关统计。不会自行训练、改写软件或上传日志。

### 本机视觉的可选接入

GET /v1/state 提供 local_vision_available 与 local_vision_selected。POST /v1/config/local-vision 只接收 `{"enabled":true}` 或 `{"enabled":false}`。选择不会立即加载模型，不能替换已有的自定义视觉服务。模型必须从本机已安装的目录读取，不接受 HTTP 请求提供的二进制路径。使用期间以临时认证密钥保护随机回环端口，验证鉴权和模型加载状态后才发送图片，比较完成后关闭进程。加载失败不会切换其他服务。推理进程关闭不影响文字 API。启用本机视觉只影响验收过程，小艺服务本身仍会处理通过手机提交的测试内容。

## 条件追问与请求计量

预览接口继续接收自然语言目标。客户端不能提交动作数组。条件追问计划包含 `conditional: true` 和一项 `choose`，后面是交替排列的匹配值和用户原文。预览给出最多发送次数，实际发送数可能更少。首轮通过且完整匹配后才选中一项，`turns[].choice` 的 `source` 与 `alternative` 从 1 开始。没有匹配不发追问。复验会重建这次选择。

- `planning_groups` 仅出现在使用合并提议的批量预览中。它记录候选总数 `proposed`、成功写入的提议数 `approved` 和分组请求数 `requests`。实际模型开销以 `model_usage` 的请求事件为准。
- `model_usage.by_phase` 按 `plan`、`plan_group`、`route`、`judge`、`vision`、`probe` 等分组。`active_seconds` 只累计至少一个请求在途的时间，`peak_parallel` 是同时在途的峰值。跨历史记录缺少统一时钟时不输出这两项。该时间可与手机操作重叠。
- `navigation[].shared_from` 指向同一任务中一项更早的导航观测，编号从 1 开始。复验会核对它的两次观测是否都能支持当前判断。顺序检查、指定同屏和本机识屏不走该复用路径。

[流程与限制](docs/agent-loop.md)

## 0.4 接口增补

| 方法与路径 | 合约 |
| --- | --- |
| POST /v1/check-model | 验证当前或候选 model。只传旧版 planner 时保留原有翻译正反例自检 |
| POST /v1/config/video | 传入 video 对象，含 url、model 和 key。显式传 null 停用。每次改动都会更新确认版本 |
| GET /v1/learn/example | 取内置模拟观察数据。无设备动作 |
| POST /v1/learn | 接收 recording 和可选 save 布尔值。先校验整份时间线，再生成用例，没有执行授权 |
| POST /v1/learn/video | 发送 MP4 或 WebM 原始字节，另带 X-XY-Video-Consent 请求头。值为用户确认当前目标服务后从 state.video.revision 取得的版本。返回观察数据，另调 learn 生成用例 |

`POST /v1/config` 的 `model`（兼容旧字段 `planner`）可为 `{"provider":"opencode-go","model":"deepseek-v4.1-flash"}`、同渠道已登记的 Pro、已安装时的 `{"provider":"mlx"}` 或自定义地址对象。各服务密钥独立。整段视频分析只走单独配置的兼容服务，不向文本或静态图片服务回退。

前台验收用 `scope=state`、`submit state` 和 `verify foreground`。可用目标在 `GET /v1/state` 的 foreground_apps 中。执行前要求任务、输入命令和目标一致。验收时核对焦点持续时间和交互窗口。若用户要求返回，单独检查恢复结果。应用内部的计算、闹钟列表和系统设置没有相应观测能力，不能用前台检查替代。

用户要求“先问答并核对，再启动应用”时，计划须保留前一轮问答和验收。后续输入的来源引文须覆盖原任务的启动命令。问答验收未通过或缺少证据时，执行器在输入启动命令前停止。对包含分支条件或仅询问既有状态的表述，建议先检查预览是否保留了全部要求。执行器不支持条件分支。

小艺修图接续计划在 open 后显式选择 agent。中间的 generated 只表示首图可用。第二轮通过 source_turn 绑定第一轮，在同一对话只发送文字。脚本预览可查看实际生成的动作。单轮文生图的内容仍需视觉验收。看图问答使用同一模型且明确设置 `visual=true` 时，可对照本轮绑定的样图核对文字回答。复验需同时传入 `semantic=true` 和 `visual=true`。图片摘要不匹配或无法确认已选图时不会传图。未授权图片时，验收只依据文字和测试者给出的参考事实，依据不足时为待复核。

批次结束自动保存 HTML。在 `--execute` 命令上同时使用 `--html my-report.html` 可另存一份。网页可以通过 `?batch=<id>`、`?case=<id>`、`?run=<id>` 或 `?learn=1` 查看已有数据，打开链接不会自动运行。批次内相同目标、固定原话和示范先合并规划，再逐项还原次序与预算。相同模型上的并发规划请求共享未完成的结果，失败后可以重新请求。成功的计划缓存有效期为 10 分钟。

## 0.5 动态导航

可用 `python bench.py test --suite examples/discovery.json` 预览三条零发送目标。真实执行追加 `--execute`。建议先从小艺普通对话起步，动态导航需要已启用的 Hypium RPC。后端先规划目标，再依据每次读到的控件决定下一步。

| 字段或接口 | 含义 |
| --- | --- |
| `GET /v1/state` 的 navigation | 当前适配器是否支持导航、动作和深度上限、模型决策上限及进程内提示数量。设备能否连接在执行时验证 |
| 计划 `["seek","名称一","名称二"]` | 在同一页面找齐所有指定名称。分别查证要拆为多组。名称必须来自目标 |
| 计划 `["inspect","页面名","内部名称"]` | 用户明确要求进入一个安全子页面，实际换页后仅核对该页。不给更深一级的页面记分，不额外点击内部选项 |
| `GET /v1/runs/<id>` 的 navigation | 每组的目标、入口候选、实际选择、回退、同屏采样、确认返回与毫秒计时。trace 只提供历史证据，没有重放权限 |
| 批次 summary | navigation_goals 和 restored_goals 为已开始和已确认恢复的导航组数。decisions 为执行中在线选路次数。分布在 timing.decision，单位为秒 |

发送和出图上限与普通任务相同。查找目标可以明确要求核对完成后再提出一个普通问题，前置失败会阻止输入。遇到权限弹窗、未确认窗口、不能验证的返回等情况会停止。未发现入口不能证明功能不存在。请查看「待复核」的原因和轨迹。

报告的手机操作耗时包含读取界面、定位、返回和点击发送。在线选路、规划与建连、等待回复及语义验收分别计时。单条总计包含同一任务中的这些时间段。批次执行还包括整批预检与释放连接。单独的计划预览不含在已启动批次的墙钟时间内。

动态导航与规划共用文本模型及所选服务。模型只对当页有限的候选排序。页面名称和候选短名可能属于业务数据，请在测试前检查使用范围。程序只在本次进程的内存中记录经过验证的下一跳摘要。关闭或清除本地学习后不再使用这些提示。已有报告和用例不会随之删除。

## 0.6 本机识屏和读取统计

`GET /v1/state` 的 `screen_reader` 表示本机识屏组件是否已通过文件检查。它与图片验收的 `vision` 独立。安装命令为 `uv run --frozen python tools/build_reader.py`。运行时仍需要可验证小艺活动窗口的快速连接。批次预检发现明确要求识屏而组件缺失时，会在第一条手机动作之前停止。

向 `POST /v1/plan` 提交自然语言目标。例如以下请求只预览，不发送消息。

```json
{"task":"在小艺里找到「搜索对话记录」后，用屏幕识别核对文字确实显示，别点它，返回对话。不发消息。"}
```

- `plan.screen` 由目标文本和合法计划推导。`navigation` 表示动态查找时要另用本机识屏核实目标，`reply` 表示核对最后一轮文字回复。无需新增外部参数。多轮只复核最后一轮的画面。未指定时仍可能用本机识屏补齐缺名的导航控件。
- 导航记录的 `screens` 只保存计时、区域数及匹配统计。命中项以 `screen` 和 `confidence` 标记像素证据。`trace[].label_source` 指明导航名称是否来自本机识别。两次独立观察必须命中完整目标组。
- `turns[].screen_proof` 保存状态、说明与耗时。成功时另存与本次回复绑定的摘要、行数、最低置信度。像素一致只能证明读到了对应文字，语义验收仍可能失败。离线复验检查已存证据和摘要，不会重新拍摄手机。
- 单次任务、批次条目、批次 `summary` 可带 `sensing`。旧报告缺少该字段时应显示未知。`layouts/layout_ms` 按完整布局 RPC 计数计时。`queries/query_ms` 按组件查找次数计数，耗时包括读取组件属性。`window_ms` 为窗口查找与属性时间。`shared_reads` 为短时页面复用次数，`fast_fields` 为后续输入框快速核验次数。`screens/screen_ms` 为本机识屏核验次数和耗时。
- RPC 时间取自成功返回的传输调用。识屏计时含本机处理与取图，回复核对还含观察后检查。计时跨越操作和结果等待等阶段，不能再加到执行总时长。`stats.interaction` 仍按手机操作、提交点击、必要的焦点预检及返回计。在线选路、规划连接、等待、语义验收另列。识屏耗时已经计入手机操作。
- 仅记录本次测试的计数增量。单项或批次 HTML 与批次 CSV 均提供读屏信息。无快速连接或旧版报告没有这些计数。例行性能复测可对相同任务同时报告成功率、操作中位数和 P95、低于 4 秒的条数、总耗时、重试与未知项。

### 同题对比

`GET /v1/batches/{本次批次}/compare` 在最近 100 个批次里选择开始时间更早的最近一份同题记录。指定基线可用 `GET /v1/batches/{本次批次}/compare/{基线批次}`。追加 `.html` 可导出独立网页。请求只读取本机已保存的记录，不连接手机，不调用模型。找不到同题记录、两份目标或预算不一致、指向同一批次、批次未结束时返回 400。

`before` 和 `after` 含全题通过数、整批秒数、配对操作时间分布、单条总计分布、低于 4 秒的条数和兼容的 5 秒统计。`total` 按计划任务数计算，`paired` 只计双方都取得完成态判定、有效操作耗时、相同已确认发送数量的任务。`rows[].delta` 是本次减基线，单位秒。缺少证据时为 `null`，不会按零耗时处理。两次自然语言任务可能被拆成不同的真实提问。比较精确文案时使用 `inputs` 固定输入，并核对两份原始报告。

### 滚动后的回复与并行验收

- `turns[].reply_evidence` 仅提供本轮观察次数、是否捕获问题、是否关联新回复卡及是否在问题滚出画面后读取正文。最后一项为 `detached`。这些标记不包含回复卡 ID，独立复验无法从标记重新构造当时屏幕。
- 中间条目的 `grading=true` 表示手机已完成采集，正在等待末次语义判定。`parallel_grade.finished` 为真后可读到这一项的验收耗时 `elapsed` 和与后续任务重叠的秒数 `overlap`。批次摘要的 `grade_overlap` 是各条重叠秒数之和。批次的 `seconds` 始终用实际经过的时间计算。独立的预览时间需另记。
- 可用 `XY_DISABLE_PARALLEL_GRADE=1` 在启动前关闭批内验收并行。仅适用于前置核验通过的文字末轮语义验收。依赖上一步结果的操作在验收之前不会执行。

### 接续批次的对比口径

工作台和本机对比接口会在最近 100 批中核对接续关系。只有服务创建的直接子批次、会话策略和剩余预算匹配、原先未启动的任务依次对应、且已确认释放连接，才纳入对比。原始失败、异常、已启动项和批次文件保持不变。`original_pass` 表示原批通过数，`continuations` 列出纳入的接续批次。`seconds` 是执行秒数合计，不含两次启动之间的间隔。工作台有多个同题基线时可切换。仅导出两份原始批次 JSON 在命令行离线对比时，不会搜索其他文件补入接续记录。

### 长回复证据和同题接续

`turns[].reply_evidence.direction` 中 `start` 表示往前核对问题，`end` 表示向后查找完成标记，空值表示没有走滚动路径。`lookback` 表示首尾核对成功，`back_steps` 和 `scroll_seconds` 分别是尝试滚动的次数和核对耗时。已完成任务将该耗时计入手机操作，等待回复时间已扣除相同的秒数。`sensing.full_focus`、`fresh_focus` 和 `scrolls` 是整页核对焦点、采用刚读取的焦点和长回复滚动的计数。

比较接口的 `baselines` 列出可选的历史同题批次。两侧的 `original_pass` 为原批通过数，`continuations` 为验证通过的接续批次。仅合并尚未开始的任务，先前的失败和异常仍保留。`seconds` 不含接续前的空档时间。

### 组合任务的验收范围

如果前置步骤是动态查找或进入某页核对，执行器先独立验证导航证据和恢复状态。文字验收的 `verified_ui` 只列出已通过的类型和任务中指定的标签，供模型区分工具已验证的界面条件和小艺仍须回答的文字要求。不会发送完整控件树、截图、导航轨迹或判定日志。复验先对保存的导航记录重新计算证据，不采用旧结论。缺少导航证据时不会让文字回答替代实际操作，也不会用界面通过来抵消文字错误。

## 0.7 批量与首判字段

现有目标、计划和批次接口无需迁移。旧批次可能缺少下列可选字段，读取时不要将缺失值显示为零次或零耗时。

| 字段 | 读法 |
| --- | --- |
| `wall_seconds`、`clock_gap` | 单项和批次同时记录程序计时和系统时钟经过的秒数。两者相差至少一秒时，`clock_gap` 为后者减前者。系统时钟倒退导致负耗时时，省略 `wall_seconds`。旧报告保留原值。 |
| `released` | `true` 表示本次已确认释放，`false` 表示未确认。单项为 `null` 时由同一批次暂时保有连接，应查批次最终状态。不要仅凭释放错误重发原指令。 |
| `summary.first_decisions` | 状态为 `pass` 或 `fail` 且没有未确认发送的条数。除以 `summary.total` 得首判覆盖率。单独标注参考答案才可计算判定准确率。 |
| `summary.within_4s` | 操作严格小于 4.000 秒的条数。完整计时不足时同时看已计时数量与计划总数。P95 采用升序最近秩，不插值。 |
| `summary.within_5s` | 手机操作耗时不超过 5 秒的条数。分母为 `summary.timing.interaction.n`。包括有计时的待复核，排除异常、未执行和未确认发送。 |
| `before.first_decisions`、`after.first_decisions` | 同题对比各自的首判覆盖数，分母为 `total`。性能比较的分母另取 `paired`。每侧的 `interaction.maximum` 为最慢秒数，`under_4s` 统计严格少于 4 秒，保留 `under_5s` 兼容旧版。`total_time` 为配对单条总计的分布。 |
| `navigation[].ranking` | 采纳了预选时才记录。`ready` 表示取用时已就绪，`elapsed_ms` 是模型实际用时，已在前一项并行的部分不计入当前项阻塞时间。 |
| `turns[].screen_proof` | 核验末轮文字时可能有 `captures` 与 `observations`。`moved`、`unreadable` 表示卡片移动或文字不够清晰。仅同一条回复允许补取一次。`conflict` 表示明确冲突，不能改用投票通过。 |
| `checks[].format_check` | 包含 `kind`、`source`、`label` 和 `ok`，对应用户明确要求的输出约束。通过外层格式检查仍可能因具体内容错误而失败。 |

设置 `XY_DISABLE_LOOKAHEAD=1` 后重启，可单独停止批量导航的提前排序。设置 `XY_DISABLE_FAST_OBSERVE=1` 后重启会一并禁用提前排序。提前排序仍走当前文字模型，可能在下一项启动前产生一次请求，取消任务不能撤回已经发出的模型调用。

用浏览器打开 `http://127.0.0.1:18763/?batch=本次批次编号&base=基线批次编号` 可直接查看已保存的同题对比。两个编号均来自本机批次列表。这个链接只读取报告，不能发起测试或设置执行参数。

### 出图后直接发文字

可提交“在小艺普通对话里生成一张插画，再直接发文字要求把刚才那张图上下翻转并保留细节”。预览中 `context_image` 应为真，首轮核对 `generated`，第二轮只发文字，两次提交图片结果，无附件。批量上限需允许两次发送、两次出图。普通对话不要求进智能体。仅查询计划不会向手机发送消息。

- 第一轮的 `preview` 为 `generated.png`，第二轮为 `result.png`。两轮都有 `has_image=false`，第二轮 `source_turn=1`。这里的 `has_image` 表示发出的附件。`preview_sha256` 和第二轮的 `source_sha256` 绑定本地预览。
- 可查看 `turns[].image_proof`、`lineage.reason` 和逐轮 `checks`。同一窗口中新图卡、跨图共享细节、是否严格完成变换是三项独立信息。主观编辑仍需要合适的视觉模型或复核。
- `XY_PLAN_WORKERS=1..6` 设置规划并发。OpenCode Go 默认 5，其他远程配置默认 3，本机 MLX 串行。`XY_DISABLE_FRAME=1` 禁用临时单帧通道，`XY_DISABLE_TOOLBAR=1` 禁用跨条标题栏前置条件。`XY_DISABLE_LOOKAHEAD=1` 关闭预选。设备端仍串行。
- `navigation[].toolbar_start` 表示通过了跨条入口校验，`toolbar_age_ms` 为发起活动窗口核验时的观测年龄，`toolbar_guard_ms` 为核验用时。`adjacent_guards` 是同一次观测中紧邻的重复核验省略数。缺少可用条件时重新读页。

## 混合决策

0.9 支持在服务空闲时改变动态选路和首判。默认使用当前模型。前端的「模型与 API」与下面的代码调用同一接口。在项目目录内运行以下代码时，本地工作台需已启动。`client.call` 从本机读取工作台身份令牌。

```python
import client

config = {"mode": "hybrid", "provider": "opencode-go"}
result = client.call("config/decision", config)
print(result["decision"], result.get("probe_usage"))
print(client.call("state")["planner"])
# 关闭混合层时执行下面一行
# client.call("config/decision", {"mode": "planner"})
```

从 0.9.1 开始，给上面的配置加上 `"scope": "route"` 可将 Jev 限定在选路环节。也可以直接发送以下配置。

```json
{"mode":"hybrid","provider":"opencode-go","scope":"route"}
```

此时 `GET /v1/state`、单条及批次记录带有 `decision.scope`，值为 `route`。Jev 只能接收导航投影。文字判断包括多轮中间结果和批量并行验收，均使用本机规则与已选文字模型。省略 `scope` 或传入 `all` 会启用选路与短答首判，返回结构保持 0.9.0 格式，省略该字段。其他值将被拒绝。导航开关不影响图片、识屏和前台窗口证据要求。

也可以用 `POST /v1/config` 一次提交 `model` 和 `decision`，或兼容旧版独立字段。`decision` 的值是上面的对象。混合配置会先用公开测试数据调用一次模型，响应的 `probe_usage` 记录这次调用，不计入后续任务。切换失败保留原来的配置，运行期间禁止改配置。更改文字模型时若未同时指定决策层，会关闭旧决策层，避免换成本机推理后意外继续调用云端。查询 `GET /v1/state` 检查 `decision.mode` 与 `available`，服务器不会返回密钥。

| 决策通道 | 固定模型与地址 | 身份凭据 |
| --- | --- | --- |
| `opencode-go` | `jev-1.16` · [Go System One](https://opencode.ai/docs/console/go/) | 读取 `OPENCODE_GO_API_KEY` 或现有的 `opencode-go` 登录项。只请求 Go 的专用路径 |
| `typesafe` | `jev-1.16.0` · [TypeSafe System One](https://docs.typesafe.ai/api/system-one) | 读取 `TYPESAFE_API_KEY` 或 macOS 登录钥匙串中服务 `ai.xiaoyibench.jev`、账号 `typesafe` 的通用密码。使用独立账单 |

两条通道都锁定 HTTPS 目标，不跟随重定向。配置请求不接受自定义决策 URL 或密钥。授权失败、限流、模型名不符、概率结构错误等异常不会触发跨服务替换。出现异常请查看当前测试证据，处理后重新应用配置。一个在并发验收期间已启动的动作可能仍会完成。Go 用户可在订阅页关闭账户的超额使用余额选项。客户端无法修改账户策略。

### 如何解释用量

- 单条预览可将原有请求体发送至 `POST /v1/plan/usage`，响应包含 `plan` 和 `model_usage`。旧接口 `POST /v1/plan` 仍只返回计划。
- 批量预览、单条运行和批次结果中的 `model_usage` 按接口实际请求计数。`events` 只存模型、通道、阶段、耗时、用量、计费回执和决策归属等元数据。`providers` 汇总同一通道。`plan` 是单项规划，`plan_group` 是合并规划，`route` 是选路，`judge` 是文字验收，`vision` 是图片核验。模型请求可能并行，耗时不能直接相加。
- `accepted` 代表采纳，`escalated` 表示交回文字模型，`abstained` 表示制止导航。采纳前仍须核对当前页面或原文。置信度是决策信号，不能当作实测准确率。
- API 调用先预览再执行时，应把首次预览的 `model_usage` 单独记入冷启动总成本。命中计划缓存没有新请求。计量不追溯导入的旧记录、其他会话或未单独计量的辅助工具。
- [Go 回执](https://opencode.ai/docs/console/api/inference/)中的 `list_cost`、`allowance`、`cost` 分别映射为 `list_usd`、`allowance`、`charged_usd`。前者是标价，中间是计划额度扣减，后者是额外扣款。不能相加。`null` 表示不完整或未知。TypeSafe 直连按[公开输入价](https://docs.typesafe.ai/models)估算，按请求日记录，实际以服务方账单为准。小艺积分只按手机回执独立统计。
- 已完成批次的 HTML、同题对比和工作台运行日志可以离线查看已收集的费用信息。复验沿用原有独立验收路径，不会覆盖首次判定。


## 0.10 批量性能与文字首判

只用当前文字模型时，向 `POST /v1/config/decision` 发送 `{"mode":"planner"}`。预览和执行的用例仍然只需提供自然语言目标。批次的操作时长包含设备操作、实际发送点击、跨应用焦点预检及返回小艺。耗时统计保持原口径。

- `sensing.editor_transfers` 统计相邻任务从即时空输入框开始的次数。单次任务的 `editor_transfer` 记录观察年龄 `age_ms` 和复查前台的 `guard_ms`。定位使用一次后即失效。可设置 `XY_DISABLE_EDITOR_TRANSFER=1` 单独关掉此优化。
- `sensing.focus_repeats` 和 `sensing.echo_repeats` 分别表示聚焦和回显需要的额外观察次数。`sensing.paste_delay_ms` 是等待第一次读取回显所设置的累计毫秒数，已包含在操作时间中。缺字段的旧记录没有采集该项。
- 单轮语义判断的 `format_check.kind` 可包含 `lines`、`sentences`、`keys`、`value_type`。`source` 为用户要求的连续原文，`detail` 说明发现的冲突。缺少这条记录不说明结构已通过。复核时请保留首次输出，另记复核结果。

0.10.1 的 `navigation[].return_observations` 可能包含 `parent`、`previous`、`overlap`、`other`，分别表示观察到预期父页面、未完成切换、页面重叠和其他页面。只有核对完整返回路径后才能确认恢复成功。因异常中断的设备操作可带 `trace[].interrupted=true` 与实际花费的 `seconds`。批次接续仍只包括未启动项。

## 0.13 预判、焦点与传输

原有请求格式和验收状态保持兼容。新字段按实际启用的路径返回，读取旧报告时请允许这些字段缺失。

| 字段 | 解释 |
| --- | --- |
| `turns[].early_grade.matched` | 提前判定是否与本轮最终证据一致。为假时不采用提前结果，仍记录已发出的模型调用。 |
| `turns[].early_grade.elapsed`、`overlap` | 采用的判定实际运行了多少秒，其中多少秒与设备取证重叠。 |
| `items[].early_matches`、`early_discards`、`evidence_overlap` | 每项采用次数、丢弃次数以及与取证重叠的秒数。批次 `summary` 汇总这三个量。 |
| `sensing.probe_lookup_ms`、`probe_reads`、`probe_matches`、`probe_ms` | 同一 USB 会话获取引用的耗时、读取次数、成功验证次数和读取累计毫秒。 |

`grade_overlap` 表示当前任务的末轮验收与后续任务并行，和本条取证重叠的含义不同。两项都是诊断数据。整批耗时已经计入并发带来的收益，不能重复相减。

以下环境变量均在启动前设为 `1` 生效。

- `XY_DISABLE_EARLY_GRADE` 让语义判定等待最终回执。设置 `XY_DISABLE_PARALLEL_GRADE=1` 也会禁用提前判定。
- `XY_DISABLE_FIELD_PROBE` 停用输入框引用快查，保留常规的窗口和焦点验证。
- `XY_DISABLE_BRIEF_VERDICT` 恢复常规判定输出格式。精简模式下模型仍需返回范围、原文证据、理由与逐项检查，测试台据此合成状态。
- `XY_DISABLE_HTTP_REUSE` 停用内置 OpenCode Go 接口的 HTTPS 空闲连接复用。连接池按进程保存，目标受限，响应读取不完整时关闭连接。
