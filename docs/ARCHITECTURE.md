# 现有架构

当前架构分为两层：Python 需求编译器，以及它生成的 React + Express + SQLite 应用。
默认模式是一个 Agent 完成全部业务代码，并在同一会话中继续修复。

## 编译器主流程

主流程由 [main.py](../main.py) 和 [pipeline.py](../arcgen/pipeline.py) 编排。
下图展示正常执行路径；依赖安装在后台进行，测试生成与业务代码生成并行。

```mermaid
flowchart TD
    IN["输入目录<br/>requirements.yaml + 参考截图"]
    ENTRY["main.py → pipeline.py<br/>初始化模板、编排流程"]

    subgraph SPEC["1. 需求理解与契约"]
        REQ["requirements.py<br/>加载需求树与场景"]
        VIS["vision.py<br/>提取截图事实并缓存"]
        SP["spec.py<br/>生成全局 Spec"]
        VALID["确定性校验与修复<br/>contract / navigation / page_contract<br/>spec_doctor / bindings"]
        CONTRACT["spec.json<br/>表结构、种子数据、模块归属<br/>页面、API、UI 绑定、URL 状态"]
    end

    subgraph GEN["2. 应用生成与测试生成并行"]
        SCAF["scaffold.py + template/<br/>生成固定基础设施与业务占位文件"]
        MODE{"ARC_SINGLE_AGENT"}
        SOLO["默认 = 1：agent.build<br/>一个会话编写所有模块<br/>推理强度 low"]
        MULTI["设为 0：codegen.py<br/>并行生成模块 + 编译修复"]
        TESTGEN["acceptance.py + source_locators.py<br/>从需求与截图生成 Playwright 测试<br/>显式来源 ID 精确定位，保留普通定位器语义"]
        NORM["写入时规范化<br/>imports：导入路径、补缺失导入<br/>forms：noValidate、密码框 role=textbox<br/>esbuild 语法检查"]
    end

    subgraph VERIFY["3. 验证与修复"]
        BUILD["checks.py<br/>构建 + 启动冒烟检查"]
        TEST["acceptance.run<br/>新数据库执行 UI 测试<br/>每步操作前检查重名冲突"]
        EVIDENCE["失败证据<br/>失败步骤、页面快照、API 错误<br/>补充静态检查与浏览器检查"]
        FIX["agent.run + agent_tools.py<br/>读取、搜索、编辑业务代码"]
        STOP["结束修复<br/>通过 / 停滞 / 预算或时间限制等<br/>必要时恢复最佳版本"]
    end

    OUT["最终构建与冒烟检查<br/>输出可部署应用"]
    LOG[".arcgen/<br/>Spec、测试、执行证据<br/>trace.jsonl、report.json"]

    IN --> ENTRY --> REQ
    REQ --> VIS
    REQ --> SP
    VIS --> SP
    SP --> VALID --> CONTRACT
    CONTRACT --> SCAF --> MODE
    MODE --> SOLO
    MODE --> MULTI
    REQ --> TESTGEN
    VIS --> TESTGEN
    SOLO --> NORM
    MULTI --> NORM
    FIX -->|"写入修改，重建并复测"| NORM
    NORM --> BUILD
    BUILD --> TEST
    TESTGEN --> TEST
    TEST -->|"存在失败且仍可修复"| EVIDENCE
    EVIDENCE --> FIX
    TEST -->|"通过或满足停止条件"| STOP
    STOP --> OUT
    OUT --> LOG
    SOLO -. "保留会话上下文" .-> FIX
```

所有模型调用统一经过 [llm.py](../arcgen/llm.py)，负责流式响应、重试、用量统计和调用记录；
[config.py](../arcgen/config.py) 管理模型、推理强度、并发、时间及预算配置。
构建和修复在网络等待、限流等待之后，以及每次内部重试和兼容回退之前重新检查动态阶段时限。
实际发出请求时才计算读取空闲超时；窗口已关闭时记为 deadline，不计作断流或触发断流退避。
已发出的完整回复仍可使用，本地确认断网的时间仍由共享时钟扣除。这不会强制取消正在等待或传输的请求。
默认不生成 spec（`ARC_SPEC=0`）：截图识别之后直接进入单 Agent 会话。会话自己设计表结构和种子数据，拥有 `frontend/src`、`frontend/public`、`backend/src` 下除模板库和 `free_scaffold.owned` 以外的全部文件，还有一个 `shell` 工具（应用根目录里的 bash，可以构建、起服务器、curl；没有密钥，不能访问 `.arcgen`，不能装新 npm 包，命令返回时其进程组一并停止）。验收测试只放在内存里，只在列出和运行时写到磁盘，和 shell 命令共用一把锁。下面关于 spec、模块拆分和绑定的描述只在 `ARC_SPEC=1` 时成立。
推理模式默认使用 low。验收单元含 1-3 个场景，且每个场景都有一个带 ID 的完整 Given/When/Then 步骤时，首稿关闭推理，最多输出 8192 tokens。整项需求最多 40 个场景时，4-8 个场景的单元也可用这个模式，条件是每个场景都符合上述结构，且所有 Given、When、Then 原文合计最多 4096 个字符。测试正文须引用对应步骤并包含等待执行的断言。首稿达到输出上限时，编译器对标记完整的前段做类型检查、断言检查和 Playwright 列表核对，然后只把剩余场景交给推理重试。最终缺失的场景计入覆盖报告。写代码和修复的会话可用 `ARC_AGENT_REASONING=high` 改回 high（平台拒绝时自动退回 low），
其余调用由 `ARC_REASONING` 控制。时间不再是调度依据：各阶段按预算和步数停下，720 分钟只是安全上限（`ARC_DEADLINE_MIN`），写代码阶段到上限前 30 分钟才停。单 Agent 按固定顺序写文件：先 Layout，再渲染在首页上的模块，之后按 spec 顺序逐个模块写完路由、页面和组件。
单 Agent 的首轮输入完整保留需求，但每份需求、截图事实和公共约束只展开一次，再附上文件归属和组件挂载索引。
构建和验收提示保留源文件中的直接依赖。修复报告在前置需求和下游需求都有失败场景时列出可对照的场景 ID。
以源场景数 N 计，N ≤ 40 时，任务目标为 `0.12 + 0.04 × N` 元，构建最多 `0.02 + 0.035 × N` 元，修复最多 `0.01 + 0.025 × N` 元。N ≥ 64 时任务目标为 `0.90 + 0.04 × N` 元，构建和修复每场景分别最多 0.05 和 0.035 元。41-63 个场景的任务按规模在两档之间线性过渡。
修复开始时，从目标中扣除已上报的前置阶段用量，再按首轮未通过的源场景数收紧预算。前置阶段已花超时，小任务为修复预留 `0.04 + 0.008 × N` 元，仍受修复上限约束。大任务预留 0.60 元。前置调用和缺少用量的回包会使实际账单超过目标。
修复中若连续五轮只读相同文件或做相同搜索，且每轮参数、结果和代码版本都一致，就结束模型循环。连续三轮工具调用参数均无法解析也会结束循环。已改动的代码仍须经过全量自测。
会话历史过长时保留原始指令、工作状态检查点和最近六轮对话；更早的完整对话归档到不可覆盖的 spill 文件，随时可回读。
压缩前按实际归档路径检查新请求是否更短；文件名冲突后重新检查，未采用的压缩不写归档，也不改变会话。
检查点包含文件清单、占位文件、全量测试成绩、失败组和证据路径，`remember` 工具保存的决策、失败尝试和下一步也会保留。
进入修复阶段时明确报告构建停止原因和未完成文件。上下文超限时允许一次进一步压缩后的重试；输出截断时最多连续恢复三次，
只执行参数完整的工具调用。连续重复相同调用会收到提示，相同内容的写入不会触发重建。检查点不额外调用模型生成摘要。
日志和报告在执行过程中持续写入。没有可执行测试时会跳过修复；编译中途失败时保留部分应用，入口仍返回 0。
作者校验在 trace 中记录实际检查阶段、受检候选的哈希、已分配场景 ID 和清洗后的原因。
它覆盖安全子集和部分草稿恢复中的拒绝信息，每个写作单元最多 32 条不同记录，并明确记录达到上限。
这些是历史候选的校验记录，最终缺失情况仍以生成报告为准；后续修正成功不会被误算成缺失。
日志写入失败不改变校验或兄弟用例的保留，记录不增加模型请求，也不会进入应用会话。
测试作者的断言检查会保留已读取普通值的同步断言，例如 `expect(await row.count()).toBe(1)`。
这依赖同一 TypeScript 绑定器确认 Page/Locator、fixture 导入及已解析的读取结果；只确认断言存在，不证明业务结果覆盖。
Locator、`poll`、`resolves/rejects` 等异步断言仍需等待；不会执行的已知短路分支和循环不提供同步断言证据。
首次校验等待已有的解析器安装 future，避免依赖尚未就绪时误删合法测试。实际 matcher、期望值及测试计分不变。
测试作者若在已确认的 Playwright `dispatchEvent` 字面参数中放入函数，事件会在序列化时失败，无法到达应用。
编译器按具体调用传递简单 helper 的 Page/Locator 参数证据，只要求受影响场景修正，保留其他已验证声明。
普通数据、自定义同名方法、对象句柄、未调用函数、明确不执行的分支及捕获错误的流程不因相似文字被拒绝。
展开实参、未知条件、动态载荷等不作推断；这是有限的作者诊断，不是完整的 JavaScript 执行或序列化证明。
检查不替作者改动作或期望值；粘贴错误的局部重试可取得已有 `pasteExternalText` helper，但仍由作者遵守源场景。
测试作者重复写 `end-test` 注释时，截断恢复最多检查八个原始前缀候选。TypeScript 只认可真实顶层声明结束后、
下一声明前的同 ID 单行注释；前置标记、字符串和块注释中的同形文字不证明完成。保留的声明必须唯一且符合分配顺序，
语法不可验证或真正重复的声明仍被拒绝。恢复沿用原有来源、独立编译和 Playwright 列表检查，不改断言，也不把列出视为通过。
空 seed 数组可以是完整的启动数据。显式写入它会在编译器会话内记录与需求、文件字节绑定的处理决定，
即使它与默认 `[]` 相同，也不再被当作未处理的 starter；单纯读取、浏览和同字节 shell 命令不会取得这个决定。
决定随构建/修复交接及完整测试快照传递，新编译重新确认，持久报告不保存它。确认不改变源码 revision 或测试缓存，
不代表数据覆盖已验证，也不豁免来源规定的记录或其他 starter。

共享路由的 `useSearchParams()` 在 URL 查询字符串不变时保留对象身份，避免依赖它的 effect 因自己的结果或无关渲染而重跑。
它是查询快照；修改查询时先 `new URLSearchParams(params)`，再用 `navigate` 应用新 URL。
同文档片段链接交给浏览器处理，以保留目标滚动、`hashchange` 和历史行为；这项处理不改变跨页面的客户端导航。

构建时的 `jsx-spacing` 保留 JSX 换行两侧词语之间的分隔，但不会仅因空的原生图标节点而在值的首尾补空格。
可选图标的短路表达式仍可能渲染数字 `0` 或 `NaN`；转换只求值一次，仅为这种实际文字补必要分隔，
元素本身仍是原父级的直接子节点，不增加 Fragment 或数组，以保留 React 的节点身份与焦点。
多个相邻未知条件继续沿用此前的间距行为。显式空格、SVG 文字、未知组件、展开属性、`children`、
`dangerouslySetInnerHTML`、`ref` 和 `contentEditable` 等可能提供文字的节点不视为空装饰。
这是对渲染子树的有限判断，不证明任意事件处理器永远不会改写 DOM。转换只作用于构建产物，
解析失败保留原文，重复转换不增加分隔；不改模型源文件或验收文字断言。

默认模式把需求原文写进只读的 `frontend/src/lib/source-copy.ts`。测试编译器从同一份需求独立解析 ID，
将明确的父子区域展开成带范围的精确定位器。TypeScript 绑定器区分 fixture Page、已持有的 Locator 和无法确认的对象，
支持页面别名、生命周期回调及标准 Page 类型的辅助函数参数。带 `@` 的 ID 已包含父区域，只能从确认的 Page 开始；
已有容器上的裸 ID 保留该容器，不重复套入父区域。普通 `getByRole` 调用仅在接收者可确认时增加角色、名称和调用位置的观察注解，
即使目录只有一个同名记录也不推断其需求 ID；显式 `bySource` 才保留来源 ID。两类实际观察都保存在现有 `verified_source` 字段，
角色和名称观察本身不证明需求覆盖。自定义方法和未知接收者保持原调用。绑定记录校验源码哈希，并将 UTF-16 位置转换为 Python 的 Unicode 位置。
这不根据应用实现重写测试或放宽断言。Chromium 在生产构建中记录已成功的操作、可见性断言、
原始 `textContent` 和标识符边界。修复保留完整自测通过数最高的版本。通过数相同时，优先保留实测首页入口问题较少的版本，
再比较已验证记录。流程改变或断言前的步骤失败都可能造成记录缺失。因记录缺失触发的回滚可在 `agent.json` 的 `history[].lost_source` 定位。
对于需求明确要求访客从首页在具名导航、菜单、对话框或工具栏执行的首个操作，`entry.py` 提取其名称、范围和明确的角色。
构建检查和完整自测结束时，Chromium 以新访客身份在该范围内检查精确名称和唯一可见匹配项。入口结果与自测通过数分别记录。浏览器不可用、超时或返回无效结果时标记为未验证。全量自测已通过时，单凭检查不可用不会启动新的模型修复。
快照按字节保存可编辑源码与静态资源。通过数相同且候选版本的首页入口未能验证时，交付前优先恢复已实测入口通过的版本。

`scenario_checks.py` 从需求描述和场景的 When/Then 提取可确定的浏览器断言。构建会话和测试作者都能看到这些断言，
Chromium 验收会额外执行一次。它可以检查容器内的角色和完整格式文本，也可以在同一个输入框中连续选择两次候选。
对于明确的反馈文案，测试夹具在页面跳转或刷新前也会观察。能确定触发按钮时，点击前已经可见的文案不能证明提交成功。
无范围的可见提示若按精确文本命中两个元素，会向修复会话报告匹配数。原文明确要求多处展示或指定位置时保留各处反馈。若需求同时给出表头、完整的结果标识符和数量，
并明确要求标识符可独立识别，夹具按表头找到结果表，再逐行检查单元格的 DOM 原文与可见文字。失败报告包含实际单元格原文。
需求列出集合的全部成员时，测试作者还可以用 `expectRecordSet` 指定集合、记录和标识字段。它逐条读取可见字段，
校验成员和每个成员的出现次数。顺序有要求时另写断言。数字、带标点的名称以及其他区域里出现的同名记录都按所选字段和范围处理。
导航后的页面用需求声明的标题、区域或其他可观察状态识别。单凭返回某处的叙述不会生成一个必需的标题。
通过的断言进入修复检查点，断言失败会保留当时的页面快照。无法从原文确定的条件仍由生成的测试覆盖。

重名诊断集中在 `name_hazards.cjs`，验收夹具和 `browse` 共用。同区域的链接/按钮及页眉与正文的重名候选保留大小写，
排除 CSS 隐藏和 `aria-hidden` 控件，再用 Playwright 的公开精确角色定位确认。正文、ARIA 标签和引用文本
只是候选提示，不代替可访问名称计算。同区域的链接/按钮通过一次定位查询核对双方当前的实际名称、角色及最近区域，
外层祖先同时包含两者不代表它们属于同一区域。需求声明的独立作用域仍可豁免两处合法操作；真正的全局歧义仍会失败。
重复命名区域也先核对精确角色、实际名称和可见匹配，再按最近命名容器分组，保留大小写差异。
需求允许的重复纯文本片段仍可豁免，但必须使用确认后的实际名称，不能依赖已被覆盖的 ARIA 标签。
一次候选确认不可用不会清除其他已观察到的诊断。这是有限的冲突检测，不代表完整无障碍审计。

`expectTextToken` 在同一次采样中检查可见容器的 DOM 原文和 `innerText`，隐藏子元素不能单独提供标识符。
`expectExactText` 保留 DOM 原文的逐字比较，再比较归一化空白后的渲染文本；不会放松原始空格、换行、大小写或标点。
不提供 `innerText` 的 SVG 等节点沿用原始比较。两者仍不证明文字未被透明度、裁剪或伪元素影响。

修复会话在同一版源码上再次请求全量测试时，直接返回上次完整运行的成绩和证据路径。
模型提示中的重复种子 JSON 共用一份原文，各场景保留自己的数据集名和引用。需求解析、种子合并和验收定位仍读原始数据。
每次推理按实际调用阶段记账，因此并行写测试时的 token 可与构建分开核对。运行末尾日志和
`report.json` 的 `usage.tokens_by_phase` 分列缓存命中、未命中、缓存信息未知的输入以及输出，其中推理 token 已包含在输出中。
若一个场景在同版全量中失败、随后单跑通过，工具会提示检查执行顺序。修复会话可以用
`replay_tests(first, second)` 指定两个场景的先后，也可以连续指定同一个场景。两次共用新启动的服务和数据库，
分别打开独立的浏览器上下文。第一步失败就停止，每一步的报告单独保存。只有全量结果可以建立最佳版本。
Playwright 报告器会把能归因的失败动作或断言、目标定位器以及所属步骤写入诊断和运行日志。
若自测在非原生控件上调用 `selectOption`，报告附上该步骤的需求原文，并区分控件类型错误与选值、保存行为。
只有核对适用需求和实际 UI 后才考虑改实现或争议测试；诊断不会重写测试，也不会把失败计为通过。
作者草稿中的标签选择允许有限的原生/弹层分支：当场等待同一字段与 `select` 标签交集的数量，
原生分支直接执行选择，相反分支也等待同一标签的实际选择。旧计数、`trial` 点击、空分支和藏在循环中的动作不作证明。
这只确认简单选择结构，不证明选项归属或业务结果；实际定位器、断言和原生标签要求均不变。无法确认的写法请求已有
`chooseOptionByLabel` helper，反馈区分存在后备路径和能证明字段类型这两件事。
对原文明确要求刷新的场景，夹具用主文档的 Navigation Timing 核实实际刷新。原文要求某个状态在刷新前后
都成立时，测试作者可以用 `expectAcrossReload` 在两处执行同一组断言，两个时点都满足才记录这项状态证据。
源码变动、回滚、执行 shell、只跑部分场景或运行器出错后，下一次全量请求会实际执行。
怀疑结果不稳定时可用 `run_tests(fresh=true)` 强制重跑。
构建会话和修复会话的前台耗时分别写入 `report.json` 的 `stages.modules.timing` 和 `stages.agent.timing`。
`seconds_by_activity` 记录首 token 等待、后续输出、其余模型请求、限速与退避、全量测试、选定测试和工具耗时。
初次全量测试单独记入 `stages.acceptance_initial`。

### 会话 hook

[hooks.py](../arcgen/hooks.py) 是进程内的 hook 引擎，事件模型取自 Claude Code、pi、Gemini CLI 和 opencode 的共同部分；
[hook_rules.py](../arcgen/hook_rules.py) 是内置规则。每个 hook 声明事件、名字、匹配的工具、适用阶段（build/repair）和次数上限，
返回 `Effect`：`block`（拦截工具调用，或停止前要求继续）、`args`（改写参数，后面的 hook 看到改写后的值）、
`result`（替换结果，同样链式传递）、`note`（追加说明，一个回合的说明合并成一条消息）。普通 hook 出错只记录、跳过；
gate 出错按拦截处理。每次生效都写进 trace（`hook` 事件），次数进 `build.json` 和 `agent.json` 的 `hooks`。
路径权限、编译器文件还原、写入规范化和 interop 规则是不变量，留在工具里，hook 关不掉。

| 事件 | hook | 阶段 | 作用 |
|---|---|---|---|
| before_model | budget_notice | 两者，1 次 | 预算用到 75% 时提醒先补缺失功能或最大失败组 |
| before_model | names_baseline | 两者（无 spec） | 阶段开始时记下已经存在的声明角色/名称（只观察） |
| before_model | dialog_feedback | 两者（无 spec），每阶段最多 4 条反馈、2 条记录提示 | 复用 JSX 扫描，按已发送的诊断去重；后续修改可使用剩余额度，移动行号不会重复发送。结束前的提示共用额度 |
| before_tool | shell_policy（gate） | 两者 | 拒绝 `.arcgen`、`/proc`、新 npm 包、watch/dev 服务器 |
| before_tool | tests_after_build | build | 构建阶段不跑 UI 测试 |
| after_tool | track_build / track_full_run | — | 记录最近一次成功构建和全量测试（只观察） |
| after_tool | repeated_call | 两者 | 相同调用、源码没变时第 3/5/8 次提醒 |
| after_tool | file_size | 两者 | 文件超过 400 行时提醒拆分（每个文件一次） |
| after_tool | edited_routes | 两者 | 后端写入后，报告读取流程步骤时写库或遇到已有记录就一律返回 409 的具体 SQL 位置 |
| turn_end | kept_names | 两者（无 spec） | 本轮有改动时重新扫描 JSX；原来存在的声明名称被改没了，就列出名称和需求原文，要求放回，自己测试拼法不同时去 dispute |
| turn_end | build_reminder | build（无 spec） | 距上次成功构建已写 8 次文件时提醒构建 |
| turn_end | auto_test | repair | 有未测试的改动且 10 步没跑全量时自动跑一次 |
| before_stop | placeholders_left | build，3 次 | 还有占位文件时不许结束 |
| before_stop | build_passes | build（无 spec），2 次 | `npm run build` 失败时不许结束，附错误尾部 |
| before_stop | app_starts | build（无 spec），2 次 | 构建后起服务器，首页不可用时不许结束 |
| before_stop | declared_pairs | 两者（无 spec） | 角色、名称与页面标题问题提示一次。最后一轮改动引入的弹窗报错问题也有一次独立提示机会 |
| before_stop | route_semantics | 两者，各 1 次 | 复核账号范围、重复写入和流程步骤变更，可保留需求明确要求的行为 |
| before_stop | source_coverage | build（无 spec），1 次 | 检查种子前提中的记录以及 JSX 可见文案和需求之间的大小写差异。仅在源码中搜不到的文本由 check() 提示在页面上核对 |
| before_stop | describe_without_acting | repair，2 次 | 只描述不调用工具时要求动手 |
| before_stop | failures_remain | repair，1 次 | 还有失败且预算剩一半以上时，要求继续修或说明原因 |

`track_build` 仅认可真实退出码为 0 的根目录 `npm run build`，可带 `2>&1`
以及限定的字面量 grep、head/tail 输出过滤。复合命令、变量替换、文件参数和其他
重定向不提供此证据；管道沿用 shell 的 `pipefail`。这只更新构建提醒计数，
所有 shell 调用仍会清除 browse 就绪记录，结束时的构建、启动与测试检查照常执行。

## 生成应用的运行架构

应用基础设施来自 [scaffold.py](../arcgen/scaffold.py) 和 [template/](../arcgen/template/)。
蓝色节点是编译器生成或模板提供的基础设施，橙色节点是模型可编辑的业务代码。

```mermaid
flowchart LR
    USER["浏览器"]
    DEPLOY["deploy.sh<br/>安装依赖 → 构建 → 启动"]

    subgraph FE["前端：React + TypeScript + Vite"]
        APP["App.tsx + router<br/>页面路由与组件挂载"]
        LAYOUT["Layout<br/>共享布局与导航"]
        PAGE["业务 Pages / Widgets<br/>表单、列表、卡片及其操作"]
        API["api.ts<br/>统一请求 + useDataVersion"]
        APP --> LAYOUT
        APP --> PAGE
        LAYOUT --> API
        PAGE --> API
        API -. "写入成功后通知重新取数" .-> PAGE
        API -. "同步共享数据" .-> LAYOUT
    end

    subgraph BE["后端：Node.js + Express"]
        SERVER["server.ts / app.ts<br/>监听 PORT、托管前端静态文件"]
        REGISTER["register.ts<br/>注册业务 API"]
        ROUTES["routes/*.ts<br/>各模块业务逻辑"]
        INIT["数据库初始化<br/>schema.sql + seed.json"]
        SERVER --> REGISTER --> ROUTES
        SERVER --> INIT
    end

    DB[("SQLite<br/>DATABASE_URL")]

    USER --> APP
    API -->|"同源 HTTP /api + Cookie"| SERVER
    DEPLOY --> SERVER
    SERVER -. "提供构建后的前端资源" .-> USER
    ROUTES --> DB
    INIT --> DB

    classDef compiler fill:#e8f0fe,stroke:#4285f4,color:#174174;
    classDef model fill:#fff3e0,stroke:#ef8c00,color:#763f00;
    class APP,API,SERVER,REGISTER,SESSION,INIT,DEPLOY compiler;
    class LAYOUT,PAGE,ROUTES model;
```

## 关键边界

- **Spec 是跨模块契约**：共享状态通过声明的 URL 参数传递，数据变化通过 `useDataVersion()` 通知。
- **文件归属明确**：模型只能编辑模块所属的页面、组件和后端路由；编译器拥有的文件不能被模型修改。
- **时钟绑定有来源**：只提取明确的共享或应用时钟声明，时间值和固定模式来自同一绑定。记录时间、局部期限、服务计划启动和无关的固定金额不能覆盖全应用 `Date`；非法日期或偏移不写入运行配置。普通自然语言需求仍完整提供给模型，提取器不补造业务时间规则。
- **密码格式固定**：共享校验函数只验证 `hashPassword` 生成的完整 scrypt 格式；损坏、截短或多余字段均拒绝，正常种子账户和应用自己的账户流程保持原有行为。
- **测试与实现分别生成**：修复 Agent 看不到测试源码，只能读取失败证据；自生成测试通过不等于隐藏测试通过。
- **测试文案和代码分开检查**：作者限制通过现有 TypeScript 解析器检查实际调用、属性访问和测试控制，普通字符串、注释、正则及模板静态文字保持原样。模板插值仍是代码；局部恢复按完整模块的位置归属移除测试，共享违规代码不能随某个测试一起丢掉。保留及合并后的模块重新检查。解析错误拒绝；依赖尚不可用时仍用原有保守文本检查，不视为已取得语法证据。这些检查不是执行沙箱。
- **自生成测试按最严格的评测写法定位**：需求写了 `"Name"(role=x)` 就只按这个角色找；原文名字用精确字符串，
  不用正则；`.or()` 只用在需求允许两种角色的地方。测试每做一步操作前都会检查页面上的重名冲突
  （同名链接和按钮、字段标签与区域同名、同名条目或区域），这类冲突在评测里会触发严格模式错误。
- **能确定的事交给代码**：写入和构建共用语法解析，只给真实表单补 `noValidate`、给可确认的密码框补 `role="textbox"`，保留显式属性、展开覆盖和打印的代码示例。解析器尚未安装时保持源码，由构建时补齐表单属性。导入修正区分实际模块和文字示例，补导入时检查引用位置的绑定和应用声明，保留普通脚本、局部变量及不确定的写入（Vite 构建不做类型检查，漏导入会让页面运行时白屏）；写入后立即报告语法错误。
- **全量测试决定最佳快照**：选定测试只提供诊断信息，预算、时间和停滞条件控制修复退出，必要时恢复最佳版本。
  构建、启动和测试运行器错误不计作业务修复停滞，仍受总步数、预算和时间限制。
- **输出可独立部署**：输出根目录包含 `package.json`、`deploy.sh`、`frontend/` 和 `backend/`；应用启动时自行初始化数据库并加载种子数据。
