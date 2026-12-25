# WeiW Reader 的 Canvas 设计

[使用说明](README.md#多文件工作台) · [接口定义](frontend/canvas.d.ts) · [适配器与版本协议](docs/canvas.md) · [设计问答](docs/design.md) · [开发清单](TODO.md)

本文跟踪多文件工作台的可用功能和设计取舍。修改动作时，请同时更新对应的接口、写入范围、持久化行为和测试。文末单独列出设想，避免把计划当作已有功能。

## 从一个讲解场景开始

打开 [brief.md](examples/workspace/brief.md) 的副本。讲到“先看分歧”时，用黄色高亮“预测极差”，选中“样品 B”加一条蓝色文字批注“先请听众猜一猜”。再依次选中实验限制和结论，分别点 **隐藏**。讲到相应位置时，点 **揭示下一处**，最后点 **全部显示**。

重新打开文件，颜色和笔记会回来，正文仍是原来的 Markdown。临时遮盖已经清空。若要把选中的建议真正从简报里删掉，使用 **编辑选区 → 删除选区**。**删除线**只留下一个标记。

![左侧标注和遮盖简报，右侧先采用文字批注，再核对隐藏建议](docs/assets/canvas-actions.png)

*工作台实拍。示例数据和 Codex 回复均为演示内容。*

## 已实现的三类动作

| 用户想做什么 | 浏览器接口 | 作用范围与寿命 |
| --- | --- | --- |
| 修改正文 | `replace`、`insertBefore`、`insertAfter`、`delete`、`move`、`replaceAll` | 一份文件。接受后写磁盘、备份并生成正文版本 |
| 留下阅读笔记 | `highlight`、`underline`、`strikeThrough`、`annotate`、`highlightAll`、`markAll`、`listAnnotations`、`updateAnnotation`、`removeAnnotation` | 同目录的独立批注文件。保存后重开自动加载，不生成正文版本 |
| 控制显示 | `find`、`makeVisible`、`hide`、`show`、`revealNext`、`showAll`、`hiddenRanges`、`clearFocus` | 当前浏览器中该文件的当前版本。切换标签保留，刷新、关闭、正文换版后清空 |

普通提问、后台修订和动作建议是三个不同入口。所有工具栏操作都能在没有模型的情况下使用。原来的 JSON 讲稿工作台继续使用自己的批注和版本机制，本页新增的工具栏适用于多文件工作台。

### 如何让 Agent 参与

| 入口 | 示例输入 | 工作台行为 |
| --- | --- | --- |
| 提问 | 这句结论有哪些前提？ | 只回答。继续追问或采用回答需要用户另行操作 |
| 修订 | 用两句话重写，保留数字 | 按 `Revise:` 协议提交一个替换提案。可用范围为选区、允许的附近上下文或主动勾选的全文 |
| 动作 | 用紫色下划线标记选区，批注“待复核” | 异步返回一条带参数的动作建议。点 **采用动作** 后才执行。即使确认设置是“无需确认”，这一步仍保留 |

[动作模板](prompts/workspace_action.md)可在 **提示词 → 画布动作建议** 修改。请求只发送本轮授权的文字、偏好和可用动作名。模型看不到批注簿、隐藏列表、DOM 节点、写入路径或任意文件句柄。为批注而主动输入的文字会随指令发送。传给模型的正文可能包括原文中与批注重复的字句。

模型返回的示例如下。

```json
{
  "answer": "建议标出这句，复核实验条件。",
  "canvasAction": {"op":"underline","text":"待复核","color":"purple","query":""}
}
```

1. [模型协议](workspace_model.py)按请求构造允许列表。可建议 `find`、`makeVisible`、`showAll`、`revealNext`、下方的按短语批注，或返回 `none`。精确选区另外允许 `highlight`、`underline`、`strike`、`note`、`hide`、`show`、`replace`、`insertBefore`、`insertAfter` 和 `delete`。勾选全文后可建议 `replaceAll`。移动目前由用户在源码中指定目标。
2. [本机服务](workspace.py)校验动作名、参数和原始范围。只接受四个字符串字段。单处操作的坐标来自提交时保存的选区。用户此时可以选别处、切换文件、继续提问。对原文的非重叠修改可以换算偏移，遇到重叠或无法验证的版本就拒绝执行。
3. [界面](frontend/canvas_tools.js)在回答下显示操作、颜色和内容。采用写入建议时，服务从已记录的建议中重新取得参数，检查文件、打开编号和正文版本。批注另查批注版本。已采用的写入建议在重开后禁用。处于核对阶段的建议，放弃后可以重新采用。定位和显示动作可以重复执行。
4. 服务端检查正文锁和确认策略。默认选区内自动写入，移动、全部替换和整篇改写需确认。可改为每次确认或无需确认。无论策略如何，其他引用文件都只读。批注与显示操作不占用正文写锁。

### 为什么“把所有 abelian group 用绿色高亮”不需要先选字

过去 `highlight` 只能接收一段已选原文。勾选「全文」会扩大模型可读的上下文，仍然没有办法表示“对每处匹配分别做标记”。现在模型只需提出一条按短语执行的建议。

```json
{"canvasAction":{"op":"highlightAll","query":"abelian group","color":"green","text":""},"answer":"建议用绿色高亮这个术语。"}
```

- **查找由本机执行。** `highlightAll`、`underlineAll`、`strikeAll` 和 `noteAll` 共用查询规则。最后一种必须提供笔记。工作台只在发起请求的文件中查找，引用文件不参与。用户只给出当前视窗时，模型仍可建议这个动作。只有点 **采用动作** 才会保存。
- **范围可以核对。** 按字面找不重叠的子串，忽略大小写。英文复数里的同一短语也会命中。Markdown 和 HTML 使用源码，包含链接和标签。PDF 根据已核对的页边界逐页查找，允许词间的空格变成换行或多个空白。缺少页码映射时按提取文本匹配，保留原始空白。不会自动扩展同义词或做 OCR。
- **数量由工作台计算。** 聊天卡片显示匹配数和可确认的页码。零处时没有采用按钮。收到回复和采用时都检查发起时的正文版本，采用时再查一遍。正文已变化就要求重新请求。相同位置、样式、颜色和笔记的有效标记会被跳过。新标记一次写入同一个批注文件，超过容量时整批取消。批注簿仍支持逐条修改和删除。

### 可直接调用的接口

[Canvas](frontend/canvas.d.ts) 负责读取选区、可见区域、全文与位置。[FileCanvas](frontend/canvas.d.ts) 增加 `canDisplay` 和 `decorate`，由[文本视图](frontend/text_canvas.js)和 [PDF 视图](frontend/pdf_canvas.js)分别把范围映射到网页文字和 PDF 页内坐标。[CanvasActions](frontend/canvas_actions.js) 把这些视图能力和本机保存服务组合起来。可在文件工作台的浏览器控制台试用。

```js
// 打开示例 brief.md 的副本。这里不改正文。
const a = window.canvasActions
const home = a.getLocation()
const [term] = a.find('预测极差')
await a.makeVisible(term)
await a.highlight(term, 'yellow', '解释最大值和最小值之差')
await a.hide(a.find('我们建议先测样品 B')[0])
console.log(await a.read('visible', 'text'))
a.revealNext()
if (home) await a.makeVisible(home)
a.clearFocus()
```

- `Canvas.getSelection()` 捕获富文本或普通文字及其来源。文字可以引用，即使无法改写。`canvasActions.getSelection()` 取工作台保留的**精确范围**，无对应范围时为 `null`。也可用 `range(start,end)` 从当前原始正文创建范围。范围包含文件、适配器、版本和本次打开编号。位置由适配器解释，PDF 还可带页码和页内位置。
- 切换标签、视图、保存正文或关闭后，旧动作对象失效。重新取得 `window.canvasActions`，未打开文件时为 `null`。存在草稿时请先保存或放弃。范围按 Unicode 码点计算，左闭右开，换行统一为 LF。浏览器内部的 UTF-16 偏移需要转换。
- `find(text)` 在**原始正文**按大小写精确匹配，返回不重叠的全部范围。`makeVisible(text | range | location)` 滚动到文字的第一处、特定范围或指定位置，解除重叠遮盖。无法显示的源码命中会切换到源码视图。查找栏可前后跳转。
- `hide(range)` 只接受能在阅读视图准确绘出的范围。重复或重叠遮盖会拒绝。遮盖保留排版，`show(range)` 解除与之交叠的整块遮盖，`revealNext()` 按添加顺序逐一显示。`read('visible', 'text')` 略过遮盖文字。**这项功能用于演示，不能保密或脱敏。** 剪贴板、源码、完整文档、显式选区、附近上下文和引用文件仍可能包含被遮住的内容。
- 标记方法接收 `(range, color?, note?)`，文字批注使用 `annotate(range, note, color?)`。颜色可选 `yellow`、`green`、`blue`、`pink`、`purple`、`orange`。鼠标移到标记可读笔记。**批注簿**支持定位、改样式、改文字和删除。批注文字按纯文本显示。
- 查找栏的 **全部高亮** 和 `await a.highlightAll("ABC", "green")` 均按 `find` 的大小写和空白精确匹配。通用接口为 `await a.markAll(query, kind, color, note)`，`kind` 可选 `highlight`、`underline`、`strike` 或 `note`。两个方法都返回 `{count, added}`，分别为命中数和新增批注数。
- `replace(range, text)`、`insertBefore(range, text)`、`insertAfter(range, text)` 和 `delete(range)` 作用于选区。源码视图可用 `move(range, destination)`，位置按移动前的正文计算。界面要求目标文字唯一，移动到它前面。`replace('document', text)` 和 `replaceAll(query, text)` 明确授权处理本文件全文。返回的 Promise 完成表示请求已受理，仍可能等待核对。

### 保存与恢复

| 文件 | 阅读和映射 | 正文写入 | 批注文件 |
| --- | --- | --- | --- |
| `brief.md`、`memo.txt` | 可见文字标记，源码可精确选取 | 原文件 | `brief.md.weiw.json`、`memo.txt.weiw.json` |
| `report.html` | 受限预览。标签、属性等在源码中定位 | 预览局部插入及替换转义为文本。源码与全文按原始 HTML 写入 | `report.html.weiw.json` |
| `paper.pdf` | PDF.js 绘制页面，PyMuPDF 提供字符坐标。选区修订要求文字层与正文的字符顺序可核对 | 另存重排 PDF，原件不变。继续从原件打开 | `paper.pdf.weiw.json` |

**PDF 批注定位**　两端对齐的英文行里，浏览器可能把整行排得一样宽，却把行中的单词画偏。工作台按需读取 PDF 的字符边界，按行合并选中字符的矩形，再根据页面旋转和显示尺寸绘制。缩放时复用相对坐标，已有批注无需迁移。整页文字顺序不同的情况下，只有在两份文字中都能唯一定位、且不与其他匹配重叠的完整行才能提供额外的绘制坐标。这样的定位只供显示，不授予修订权限。详见[坐标回归测试](tests/pdf_browser.py)。

标记在阅读视图绘制。源码里选中标签或 Markdown 分隔符仍可加批注，无法画出时请从批注簿定位到源码。纯图像 PDF 和重排后的“原件对照”只读。重排暂不保留原版式、图表或扫描图像。

**正文**使用 [SQLite 版本和恢复副本](docs/canvas.md#文件保存和恢复副本)。[本机编辑器](canvas_edits.py)把局部编辑编译成一次受检查的替换。前插、后插在审批时保护整个选区，历史只记实际插入点，原来的批注和回答仍能指回原文。**全部替换是字面替换**，也会命中 HTML 标签、属性、Markdown 链接和长词中的子串。例如 `ABC` 也会命中 `ABCD`，不会跨文件或修改图片中的字。

**批注**在第一次保存时创建同目录 [JSON 文件](annotations.py)。其顶层字段为 `format = weiw-reader.annotations`、`version = 1`、`items`。每条包含 `id, kind, color, note, start, end, quote, textHash`。摘要针对规范化正文。每份最多 2,000 条、8 MiB，每条笔记最多 8,000 个字符，选区最多 100,000 个字符。明文中包含引文和笔记。备份或移动文档时一起复制，改名时保留完整文件名加 `.weiw.json`。分享前检查是否包含私人内容。

- 精确修改会平移未受影响的范围。移动整段会带走段内批注，跨越切口的标记失去定位。全部替换按每个命中计算偏移。手动保存时，仅在引文前后版本都唯一且一侧完整不变时才重新定位。
- 原文被改、定位冲突或缺少可验证历史时，保留原引文并标记“失去定位”。精确恢复原文版本可以让旧锚点重新有效。恢复正文不会撤销笔记内容的改动，也不会找回已删除的批注。
- 保存前核对源文件、批注版本和磁盘副本，临时文件写完才替换。外部修改、无效格式或只读目录会阻止覆盖。正文、批注与对话分开保存，无法组成一次跨文件事务。正文已保存而批注迁移失败时会显示警告，请保留两份文件再重开。

## 待实现与探索

| 阶段 | 方向 | 需要解决的问题 |
| --- | --- | --- |
| 近期 | 手动重新挂接失去定位的批注，批注独立撤销与导出 | 保留原引文，避免重名段落误配，明确删除后如何恢复 |
| 近期 | 逐条勾选全文命中，支持限定可见文字、整词、排除代码及链接 | 明确用户给的是一个选区、一个样例，还是全文修改授权 |
| 近期 | 正文、批注和建议采用状态的崩溃恢复 | 程序在两次写入之间退出，重开后如何避免重复执行 |
| 探索 | 可保存的演示步骤、分组显示、后退、聚焦、滚动、淡入淡出与时间轴 | 演示步骤跨版本如何重新定位，如何提供减少动画选项 |
| 探索 | 图表、区域批注、原生 PDF 注释、OCR 和讲稿适配器 | 各格式应声明支持的范围与导出能力，不能错误承诺无损写回 |
| 探索 | 跨设备合并、可选的 Agent 批注上下文和多步动作预览 | 决定哪些私人笔记可发送，如何处理冲突、授权和整组撤销 |

## 验证入口

[批注存储](tests/test_annotations.py) · [正文操作](tests/test_canvas_edits.py) · [异步建议与审批](tests/test_actions.py) · [浏览器交互与 PDF 缩放](tests/actions_browser.py)。浏览器使用临时文件和模拟 Codex 回复，运行方式见[适配器文档](docs/canvas.md)。
