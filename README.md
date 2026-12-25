# WeiW Reader

在文档里选一句话，向右侧的 Codex 提问。你可以继续追问，挑一句回答替换原文，或直接让模型修订。正文每次写入都留有版本，可以恢复。

[多文件工作台](#多文件工作台) · [查看并复制提示词](#助手设置与日志) · [DESIGN.md · 设计与路线图](DESIGN.md) · [快速启动](#快速启动) · [五页示例](#五页示例) · [全部操作案例](examples/README.md) · [打开自己的讲稿](#打开自己的讲稿) · [提示词与偏好](#调整提示词与偏好) · [架构说明](docs/architecture.md)

[可离线切换的交互架构图](docs/architecture.html) — 下载这个 HTML 文件，用浏览器打开，即可切换「提问与追问」「AI 修订」「用回答替换」「重启工作台」四种场景，查看各自的数据流。无需启动工作台或连接网络。

## 多文件工作台

主分支 `main` 已包含多文件工作台。可以同时打开 Markdown、HTML、TXT 和 PDF。右侧共用一栏对话，每次修订只写入一个文件。原有讲稿仍使用下方的[讲稿启动器](#快速启动)。

1. [下载主分支 ZIP](https://github.com/DBWangWei/weiw-reader/archive/refs/heads/main.zip)，解压整个目录。按[快速启动](#快速启动)安装 Python，模型问答另需本机 Codex。
2. macOS 双击 [open-workspace.command](open-workspace.command)，Windows 双击 [open-workspace.cmd](open-workspace.cmd)。点「打开文件」可多选，也可继续加文件。请保留终端窗口，用启动器自动打开的浏览器页面进入。首次连接需要一次性入口，直接输入端口地址可能无法登录。
3. **接受修订会直接写回文件并保留恢复副本。** 首次练习可把 [brief.md](examples/workspace/brief.md) 和 [evidence.html](examples/workspace/evidence.html) 复制到同一临时目录再打开。选中简报里的「我们建议先测样品 B，因为模型对它的预测分歧更大。」，点「引用文件」勾选预测记录，问「请核对两组的均值和极差，这个建议有依据吗？」
4. 选中回答的一句继续追问，或点「用完整回答替换原文」编辑后采用。也可重新选中原文，输入「用一句话说清理由，保留两组的数值」，点「修订」。默认只在本轮提供引用文件。开启持续会话后，旧引用可能仍在对话中，需要核对最新数据时请重新勾选。

如果更新后启动器提示旧版本仍在运行，先保存草稿并处理待确认的修改，在原终端按 `Ctrl+C` 停止服务，再双击启动器。[查看启动和重连方法](docs/canvas.md#启动和重连)。

![在 Markdown 简报中选中一句，引用 HTML 预测记录，再从回答选取片段追问](docs/assets/workspace.png)

*实际工作台截图，使用虚构示例数据和模拟的 Codex 回答。*

- **上下文**　有选区时附上附近文字，没选时取屏幕可见部分。普通提问可勾选「全文」。勾选的其他文件只读。开启持续会话后，之前发过的内容也可能进入上下文。使用编程工具执行「动作」时，工具可读取本文件已保存的完整源码或 PDF 提取正文。
- **确认**　默认「超出选区确认」。也可切到「每次修订确认」或「无需确认」，设置会保留。关闭确认后，文件和范围检查仍会执行。
- **源码**　Markdown 和 HTML 可在预览、源码两种视图提问。能准确对应源码的选区可修订。手动改源码后按 `⌘S` 或 `Ctrl+S` 保存。「版本历史」可恢复旧版。
- **关闭文件**　点标签旁的 **×**。未保存的草稿会先提示确认。有任务运行时请等它结束，待确认的修订请先接受或放弃。重开同一文件可以继续查看版本和聊天。

### 批注、逐步揭示和 Agent 动作

打开 [brief.md](examples/workspace/brief.md) 的副本，选中「预测极差」，挑一种颜色点 **高亮**。还可以加下划线、删除线或文字批注。在 **批注簿** 里可以定位、编辑和删除。标记自动存入同目录的 `brief.md.weiw.json`，下次打开简报时自动载入，Markdown 正文保持原样。

想先让听众猜答案，可以依次选中几处结论点 **隐藏**，讲解时点 **揭示下一处** 或 **全部显示**。遮盖只在这个页面的当前文档版本生效，不能用来脱敏。

选中一句话，输入「加一条蓝色批注，提醒我讲到这里先提问」，点 **动作**。检查右侧建议和笔记内容，再点 **采用动作**。也可以在工具栏直接操作，无需调用模型。

**按词义标红，试试这个例子**　打开 [primes.md](examples/workspace/primes.md) 的副本，在对话栏点 **设置**，开启 **Python**，保存设置。输入下列指令，点 **动作**。

> 自动把所有提到 prime (as in prime numbers) 的地方用红色 highlight

展开 **核对批注位置**。预期 5 个候选中标出 3 个，略过 `prime minister` 和 `prime ideal`。检查后点 **采用动作**。模型可能漏选或误选，请以实际列表为准。只要精确匹配时，可离线用 **查找 → 全部高亮**，大小写和空格须一致。

### 助手设置与日志

1. 点对话栏的 **日志**。宽屏上，正文、对话和日志会并排显示。窄屏上，日志在下方。点 **独立窗口 ↗** 可以把它拖到另一块屏幕，继续在主窗口选文、输入和提交。需要移回来时点 **放回工作台**。
2. 选 **只看提示词**，展开 **发送请求**，查看这一轮工作台送给 Codex CLI 的完整文本。点 **复制提示词** 可直接复制原文，保留换行，不加日志外壳。若浏览器拒绝访问剪贴板，按提示用 `⌘C` 或 `Ctrl+C` 复制已选中的全文。
3. 想检查一条回答经历了哪些步骤，点该消息旁的 **日志**。工具调用可能触发多轮请求，每轮都可以单独复制。切回 **全部事件** 可检查模型回复、工具代码、输出、耗时和采用记录。

![选中简报中的一句话，引用另一个文件提问，右侧展开本轮完整提示词，同时在对话栏准备追问](docs/assets/agent-log.png)

*工作台实拍。示例数据和回答为模拟内容，提示词由工作台实际生成。*

**手动查看日志文件**　点面板底部的 **本地日志 · agent.log** 展开完整路径，或点 **复制路径**。每个文件有一份独立的 UTF-8 文本日志。在编辑器里搜索 `[prompt]` 可找到各轮原文。默认路径如下，指定 `--data-dir` 时以所选目录为准。

| 系统 | 日志文件 |
| --- | --- |
| macOS | `~/Library/Application Support/WeiW Reader Standalone/files/<文档标识>/agent.log` |
| Windows | `%LOCALAPPDATA%\WeiW Reader Standalone\files\<文档标识>\agent.log` |

**隐私与范围**　日志为本机明文，可能包含正文、引用文件、偏好和工具输出，分享前请检查。提示词是工作台本轮写入 Codex CLI 标准输入的文本。持续会话由 Codex 自行接续的历史、模型内部推理和登录凭据不会随提示词导出。工作台会从 SQLite 中已有的事件重建日志，单独清空文本文件不会删除历史。未记录过的旧请求无法补回。

**设置** 按文件保存，四项默认关闭。

| 开关 | 开启后可以做什么 |
| --- | --- |
| 持续会话 | 重开文件后接着问「刚才标了几处？」。同文件按顺序处理，其他文件可并行。关闭或重置会话可从头开始，保留已有日志。 |
| Python | 用标准库做计算，或在「动作」里逐处调用 `highlight` 等单次操作。 |
| Bash | 使用内建命令、循环和重定向处理这次任务的临时文件。可单独开启。 |
| 自动采用批注 | 通过校验后立即保存批注。用简短的 `ok` 继续上个未执行动作时仍需确认。正文修改另行处理。 |

macOS 工具使用系统沙箱和 Xcode Command Line Tools。Windows 和 Linux 的可选隔离环境需要本机 Docker、Linux 容器及 Landlock。见[设置、范围与恢复](DESIGN.md#会话与沙箱)。工具输出可能随下一轮请求发给模型。「全文」加「动作」可提出正文差异，须核对后写回。关闭网页无需复制临时文件。

![彩色标记、临时遮盖与右侧可采用的动作建议](docs/assets/canvas-actions.png)

*示例使用虚构简报和模拟回答。上面的蓝色批注已经保存，下面的隐藏建议仍在等用户采用。*

[查看 DESIGN.md 中的可用接口、保存规则和后续设想](DESIGN.md)

### 阅读和编辑 PDF

先在仓库目录用启动工作台的 Python 执行 `python3 -m pip install -r requirements-pdf.txt`，Windows 可用 `py -3 -m pip install -r requirements-pdf.txt`。打开[两页 PDF 示例](examples/workspace/predictions.pdf)，可翻页、输入页码、缩放和适合宽度。试着选中第一页的「建议优先测量样品 B」，问「结合第二页表格，为什么建议先测 B？」

![工作台使用 PDF.js 展示原始图表，选中结论后在共享对话中追问](docs/assets/pdf-workspace.png)

*工作台实拍，使用虚构数据和模拟回答。原页中的图表由 PDF.js 显示。问答收到提取的文字，包括示例第二页表格中的数字，不会自动收到页面图像。*

在原页直接选取可精确定位的文字即可修订，也可以点「编辑正文」手动修改。首次保存后，同目录会生成 `文件名.revised.pdf`。点「原件对照」可回看原图和版式，点「重排稿」查看修订结果。**原 PDF 不变，重排稿只保留正文。** 纯图像 PDF 可以阅读，暂不做 OCR。

### Agent 可以改动什么

**修订**一次可以替换一处选区、连同附近上下文一起改，或在勾选「全文」后替换整篇。每次只写一份文件。**动作**还可以建议标记、定位、隐藏、插入、删除等。**查找 → 全部替换**在本机对原始全文做字面替换，包含标签和链接。移动选区仅在源码视图可用。直接采用回答、手动编辑和恢复旧版本都在本机完成。详见[动作与权限](docs/canvas.md#谁能决定写入范围)。

[启动命令、完整示例与限制](docs/canvas.md) · [Canvas 类型定义](frontend/canvas.d.ts) · [文本适配器](frontend/text_canvas.js) · [PDF 适配器](frontend/pdf_canvas.js) · [讲稿适配器](frontend/slide_canvas.js)

## 快速启动

1. [下载 ZIP](https://github.com/DBWangWei/weiw-reader/archive/refs/heads/main.zip)，**解压整个文件夹**。讲稿模式只用 Python 3.9 及以上版本的标准库。Windows 可从 [Python 官网](https://www.python.org/downloads/windows/) 安装，确保命令提示符中能运行 `py -3 --version` 或 `python --version`。
2. 要提问或让 AI 修订，请在同一台电脑上安装 [Codex CLI](https://developers.openai.com/codex/cli/)，运行 `codex login` [完成登录](https://developers.openai.com/codex/auth/)。Windows 请在**命令提示符**中运行 `codex login status` 确认，单独装在 WSL 中的 Codex 不会被 Windows 启动器调用。只读讲稿可跳过这一步。
3. 第一次使用，建议双击下表中的**五页示例**。浏览器会自动打开，使用期间请保留终端窗口。结束时在终端按 `Ctrl+C`。

| 系统 | 五页示例，独立保存练习记录 | 日常工作台，默认打开[三页术语练习](examples/demo.json) |
| --- | --- | --- |
| Windows | [examples/start-demo.cmd](examples/start-demo.cmd) | [start-reader.cmd](start-reader.cmd) |
| macOS | [examples/打开示例.command](examples/打开示例.command) | [启动工作台.command](启动工作台.command) |

Windows 也可以把自己的 JSON 或工作台 HTML 文件拖到 `start-reader.cmd` 上打开。若浏览器未自动打开，请参阅[命令行启动方式](#打开自己的讲稿)。

## 五页示例

**两块样品的平均合格概率都是 50%，只有一次测试机会，先测哪一块？** 这份教学讲稿用两个模型的预测，演示怎样把一段技术说明讲清楚。数据均为虚构。

[![五页幻灯片预览，依次展示选样问题、预测分歧、互信息、权重更新和实验目标](docs/assets/slide-overview.png)](examples/model-disagreement.pptx)

[下载 PowerPoint，含中文讲者备注](examples/model-disagreement.pptx) · [查看配套讲稿](examples/model-disagreement.json) · [逐步操作与预期结果](examples/README.md)

工作台打开与幻灯片备注相同的 **JSON 讲稿**，不会改写 PPTX。示例的历史、偏好和个人模板单独保存。以下截图来自一次实际操作，模型措辞可能有所不同。

### 1. 选中正文，按 Enter 提问

在第 2 页选中「乙的测试结果更有助于区分这两个模型。」输入下面的问题。

> 两块样品的平均合格概率都是 50%，为什么先测乙？请用两句话解释，保留 90% 和 10%。

对甲，两个模型都预测 50%。对乙，一个预测 90%，另一个预测 10%。因此乙的测试结果更能区分模型。此时正文仍是 **v0**。

![第 2 页原文和 Codex 对比两块样品的回答，右侧有用完整回答替换原文按钮](docs/assets/01-question.png)

### 2. 追问一句话，再用回答替换原文

在回答里选中「乙合格更支持模型一，不合格更支持模型二。」继续问。如果你的回答措辞不同，选中表达同一意思的部分即可。

> 起初两个模型的权重各占一半。如果乙合格，模型一的权重会变成多少？用一句口语化的讲稿解释原因。

点追问回答下的 **用完整回答替换原文**，先检查对话框中的「原文」，再编辑草稿并点 **确认替换**。第 2 页变为 **v1**，旧回答仍留在对话里。只想采用几个字时，选中所需片段，点「用选段替换原文」即可直接写回。

<details>
<summary>查看两张截图 · 引用回答追问、核对原文并编辑替换稿</summary>

![讲稿和回答中的引用同时高亮，输入框上方列出问题所对应的原文](docs/assets/02-follow-up.png)

![确认替换对话框，上方为最初选中的讲稿，下方为可编辑的回答草稿](docs/assets/03-replacement.png)

</details>

### 3. 点「修订」直接提交，等待时继续提问

在第 3 页选中「互信息衡量的是，观察测试结果后，我们对模型身份的不确定性平均减少了多少。」输入以下要求并点 **修订**。按钮自动加上 `Revise: ` 前缀并发送。

> 把这句话改成台上能直接说的问句。保留“互信息”和“平均”，说清楚要区分的是两个模型。

图中橙色句子正在修订。此时已经可以选中下方绿色的公式段，接着问「0.531 bit 是怎么得到的？请把二元熵的计算展开。」

![橙色表示正在修订的原句，绿色表示刚选中的公式段，右侧已输入下一条问题](docs/assets/04-concurrent-revision.png)

### 4. 看实际改动，决定是否保留

打开 **版本历史 → 查看改动**。这次模型把陈述句改成了「用互信息来衡量，一次测试平均能提供多少信息，帮我们区分这两个模型？」公式段保持原样。正文变为 **v2**，提问本身不增加版本。

![版本历史中的 v2 展示删除的陈述句和改写后的问句，下面可以恢复 v1](docs/assets/05-history.png)

可用右上角的箭头撤销、重做，或在旧版本旁点「恢复此版」。这些操作都会留下记录。多个任务同时运行时，按**实际写入顺序**撤销。

**修订范围**限于选中段落和衔接所需的同页同组相邻段落。重叠选区可提问，不能并行修订。当前不支持跨页批量写入。[查看「把所有页的互信息改成 MI」的处理结果](examples/README.md#跨页请求会怎样)。

## 打开自己的讲稿

在解压后的仓库根目录运行对应命令，将路径换成实际讲稿位置。路径中可以有中文和空格。

**Windows · PowerShell 或命令提示符**

```powershell
.\start-reader.cmd "D:\研究材料\汇报 讲稿.json"
```

**macOS · 终端**

```sh
python3 reader.py "/path/to/讲稿.json"
```

默认监听 `127.0.0.1:45683`，五页示例使用 `45685`。端口冲突时可在命令末尾加 `--port 45686`。加 `--no-open` 可在终端显示三分钟有效的一次性入口，例如 `.\examples\start-demo.cmd --no-open`。请勿转发入口链接。

**Codex 配置**　在本机 Codex CLI 0.179.0 上验证。仅载入默认 OpenAI 服务的模型、推理强度和凭据存储选项。自定义提供方或服务地址会提示切换配置。工作台优先使用环境变量 `CODEX_HOME` 指定的已有目录，须用绝对路径。未指定时，工作台在用户主目录下依次检查 `.codexpro`、`.codex-pro`、`.codex`，先找 `config.toml`，再按相同顺序找 `auth.json`，最后尝试已有的 `.codex` 目录。Windows 的主目录是 `%USERPROFILE%`。若已在终端里设置临时环境变量，请从同一终端启动工作台。

- **JSON 讲稿**按阅读顺序排列。每块文字有唯一的非纯数字 ID、正整数页码 `page`、显示名称 `label`、分组 `group` 和纯文本 `text`。页码按非递减顺序排列。参考[示例文件](examples/model-disagreement.json)。
- **旧版工作台 HTML** 需含 `readerBlocks` 数据。程序合并 `localSnapshot.blocks` 中的改动作为第 0 版，只导入可编辑文字，不执行输入脚本。图片、媒体、手写批注、旧聊天与历史仍留在原工作台。普通 HTML 文件请用[多文件工作台](#多文件工作台)打开。PPTX 仍需先转换。
- **续写与导出**请继续打开同一路径的原始文件。移动文件或更改源正文会建立独立历史。「导出文档 HTML」生成可离线阅读的静态正文，不含版本历史。

## 调整提示词与偏好

点击对话栏顶部的 **提示词**，选一个模式并保存。问答模板可以加「先用一句话讲直觉，再给一个可检验的例子」，修订模板可以加「保留每个数字和单位」。下一条请求使用新模板，已排队任务保留提交时的版本。「恢复仓库默认值」只清除当前模式的个人覆盖。

| 模板 | 加入请求的时机 |
| --- | --- |
| [common.md](prompts/common.md) | 所有模型请求 |
| [question.md](prompts/question.md) / [revision.md](prompts/revision.md) | 按提问或修订二选一 |
| [followup.md](prompts/followup.md) | 引用了旧回答时追加 |
| [preferences.md](prompts/preferences.md) | 解释已有偏好的优先级 |
| [preference_extraction.md](prompts/preference_extraction.md) | 开启自动学习后追加 |

模板是普通文本，不需要占位符。仓库文件提供默认值，个人覆盖保存在数据目录下的 `prompts/`，对共用该目录的讲稿生效。也可直接修改 Markdown 文件。输出格式和服务器写入权限由程序控制。

多文件工作台的通用、修订和动作模板分别是 [workspace_common.md](prompts/workspace_common.md)、[workspace_revision.md](prompts/workspace_revision.md) 和 [workspace_action.md](prompts/workspace_action.md)，其他模式与讲稿共用。

在讲稿模式点击 **偏好** 管理写作与术语规则。「以后请用简体中文回答」通常立即生效。「先讲直觉」等较弱信号，在同一文档里累计三次一致观察后生效。写作风格默认全局，术语默认仅限当前文档。优先级从高到低为本次明确要求、文档偏好、全局偏好、普通默认值。自动识别可能误判复杂的否定和引语。关闭自动学习后仍可使用、编辑和删除已有规则。

## 数据与备份

| 系统 | 默认数据目录 |
| --- | --- |
| Windows | `%LOCALAPPDATA%\WeiW Reader Standalone`（可粘贴到文件资源管理器地址栏） |
| macOS | `~/Library/Application Support/WeiW Reader Standalone/` |

五页示例使用其中的 `Demo/` 子目录。可用 `--data-dir` 指定独立目录。`preferences.json` 保存偏好与候选项，`prompts/` 保存个人模板，`documents/<文档标识>/` 保存 `history.sqlite3` 和正文副本 `latest.html`。多文件工作台把对话、确认策略和交互日志存入 `workspace.sqlite3`。每个文件的 `files/<文档标识>/` 下有版本库 `history.sqlite3`、写入前副本目录 `backups/` 以及可直接阅读的 [agent.log](#助手设置与日志)。两台电脑不会自动同步历史或偏好。

备份时请先关闭服务，保留源文件、旁边的 `*.weiw.json` 批注文件和整个数据目录。批注文件含明文引文和笔记。「导出全部记录」含私人聊天和旧版本，请谨慎分享。**本机 CLI 仍可能把内容发送到远端模型**，讲稿模式包含指令、选区、相关页、最近几轮对话、有效偏好和模板。文件工作台按[当前请求的范围](docs/canvas.md#模型能读到什么)提供内容。请勿把登录信息写入模板。

## 开发与验证

```sh
python3 -m unittest discover -v
```

Windows 可运行 `py -3 -m unittest discover -v`。[Windows 自动测试](https://github.com/DBWangWei/weiw-reader/actions/workflows/windows.yml)会在含中文和空格的路径运行两个启动器，检查重复打开、进程锁和模拟问答。测试使用临时目录和本地 HTTP 服务，不需要登录。用[五页演示](examples/README.md)可另外验证真实 Codex 配置。

## 设计问答

- [不会编程，怎样在开发前发现需求里的歧义？](docs/design.md) 从「选中一处 ABC，却要求修改所有页」出发，讨论功能交互、作用域、执行顺序、撤销与 Monad，并提供可复用的提问模板。
- [架构图与实现说明](docs/architecture.md) 追踪四种操作的数据流，查看模型真正收到的内容、并发冲突与跨会话偏好。
- [后续计划与已知限制](TODO.md) 包括批量修改、独立对话、计算验证和研究记忆。

## 许可证

WeiW Reader 的原创代码和文档采用 [MIT + NO CLAUDE License（MITNC-1.0）](LICENSE)。这是源码可见许可证。第三方组件沿用各自的许可证。

[第 2 条](https://github.com/the-shop/mitnc/blob/v1.0/LICENSE)将 Anthropic、其关联方及为其利益运行的系统（包括 Claude、Claude Code 和 ClaudeBot）排除在授权范围之外。独立用户为自身目的仍可自行选择工具，但这不会授予 Anthropic 保留本项目内容或将其用于训练、评估和蒸馏的权利。
