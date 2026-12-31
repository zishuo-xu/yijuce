# 参与开发

从一条可复现的自然语言用例开始。优先提交最小的目标、期望、实际结果与脱敏的控件结构。不要提交联网密钥、真实用户对话或完整相册。

## 代码边界

| 文件 | 维护职责 |
| --- | --- |
| batches.py、client.py | 批量预检、串行队列、停止接续、CLI 与导出 |
| conversation.py | 操作者明确选择的原生会话准备。不得通过生成计划开启 |
| learning.py、recheck.py | 有界本地统计，证据复验与独立标注 |
| batch.js | 批次管理、证据复验与学习界面 |
| cloud.py | 规划动作、参数约束、自定义 Chat Completions 请求和语义判定 |
| engine.py | 执行计划、串行使用设备、停止、去重、计时和分轮验收 |
| surface.py、navigator.py | 从控件树提取可逆入口，逐步决策、回退和复验路径 |
| device.py | HDC、控件树、具体应用的语义控件和新回复提取 |
| link.py | 可选的单次 Hypium 通道、握手、检查与回收 |
| quality.py | 通用图像特征和变换判据 |
| cases.py、reporting.py | 可移植的测试目标与独立 HTML 证据 |
| server.py、bench.py、client.py | 本地 HTTP、网页入口、命令行与 JUnit |

同一能力可换说法或输入时，优先增补 examples 下的 JSON 文件。避免按“翻译、摘要、计算”等业务名创建专门控制函数。新控件通过当前窗口的资源 ID、可见文字和边界定位，禁止依赖某个设备的固定坐标。添加付费操作或多轮追问前，覆盖重复请求、取消、草稿冲突和旧结果误识别。

## 自定义适配器

Runner 可注入 driver_factory、planner_fn、decision_fn、judge_fn 和 analyze_fn。实现在 Python 侧显式注册，网页不会加载任意脚本。适配其他应用时还需指定 app_name 和对应的规划函数，默认仅使用小艺。可执行动作应能由 validate 完整检查。

- driver_factory(log, check) 构造设备对象。connect、warmup、close 管理连接，link 表示是否使用高速会话。chat(quick)、page 和 navigate 提供当前观察。attach、fill、send 分别执行附图、输入和发送取回。send 返回新观察、结果对象、等待时长和费用说明。测试替身见 tests/test_agent.py 的 Stub。
- planner_fn(task, api) 返回包含 steps 的对象。支持固定回归输入时，增加可选关键字参数 inputs，执行器会核对所有 type 的内容。计划必须以打开目标应用开始，以验收动作结束。输入和提交之间不得插入其他操作。第二次及以后的输入还需给出用户明确要求追问的原文依据。
- decision_fn(payload) 只给当前候选排序。返回 `{"order":["入口甲","入口乙"]}`，或用 `{"choice":"stop"}` 结束。也支持从传入的短编号中选一个。排序必须是当前候选的完整排列。请勿在适配器中加入按测试题名、验收文字、答案或坐标拼接的路径。
- 动态导航的回归用例在 `tests/test_discovery.py`。增加角色时测试同名控件、消息里伪造的控件、窗口切换、重叠页面、回退和取消。若提取标签的规则变化，检查上云字段和日志内容。
- judge_fn(task, history, turn, mode, criterion, api) 验收文字。analyze_fn(src, dst, mode) 验收图片。返回包含 status 和 reason 的对象。证据不足选 review。
- 将移动端副作用与纯函数分开。新能力至少提供成功、失败和证据缺失三类回放，真实设备测试应单独显式发起。

## 提交前检查

```sh
uv run --frozen python -m unittest discover -s tests -v
node --check app.js
node --check batch.js
node --check recording.js
node --check workbench.js
uv run --frozen python tools/build_demo.py
ruff check *.py tests/*.py tools/*.py
ruff format --check *.py tests/*.py tools/*.py
```

examples/demo.html 由 tools/build_demo.py 和 tools/demo.template.html 生成，仅使用本地判据和合成样例。图像质量测试使用合成色块，模型测试使用本地模拟服务。测试不需要商业 API。报告和样图不属于源码。分享打包时请使用文件白名单，检查压缩包，不要直接压缩本机工作目录。

`localvision.py` 负责可选的本机视觉推理生命周期。测试不需要安装真实模型。涉及此模块的改动须覆盖本机认证、加载未完成、主动释放和不切换外部渠道的行为。

`connection.probe` 只在显式测试连接时调用，使用合成色卡。模型切换必须同时覆盖候选配置不落地、凭据隔离和失效预览。`interaction.Exchange` 持有一次提交的状态，遇到不确定的观察时不能重新使用同一条输入。

## 扩展验收能力

添加前台目标时先在 `foreground.APPS` 登记可信的本地映射，再验证焦点与交互窗口的正、负和缺证样本。应用内操作需要额外的验收器，不能通过扩充名称注册表获得。智能体对话适配在 `agentui.py`。录屏仅声明操作意图、原话和证据类型，约束见 `recording.py`。复验逻辑在 `recheck.py`，不能靠原始的 pass 字段重新判通过。

修改批量规划时，确认重复目标只合并模型工作，实际执行次数、顺序、出图预算和明细不变。替换模型后旧请求不应污染新缓存。调整报告时同时检查单条 HTML、批次模板、API 返回、命令行导出和手机宽度布局。
