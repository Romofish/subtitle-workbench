# 项目工作约定

- 官方英文活动名可以直接保留。翻译 LenaMiu 素材时保留原声支持的暧昧与亲昵，避免用「闺蜜」或擅加的恋爱判断给两人定性。[站子的感情措辞约定](docs/subtitle-workflow.md#relationship-tone)

- 日常制作从[字幕制作流程](docs/subtitle-workflow.md)开始。以同版泰语原声确定对白、说话人和时轴。原片泰文辅助辨音与查专名。英文轨只在原声仍无法识别或独立初译后的双向质检时逐段只读对照。严禁用英文生成转写、译文、补词或时轴。只有英文支持的猜测在复核清单留时码和依据。
- Gemini/Antigravity 派发或 Codex/Claude 接手时按[两段接力与并行派单](docs/long-video-workflow.md#codex-dispatch)执行。先[复用同剧已核人物](docs/knowledge/README.md#cast-reuse)，仅查新增或有证据冲突的字段。文本筛查、画面精轴和必要的查证分开并行。先交终裁清单，Gemini 随到随听，合稿前核齐补充疑点。按职责读取[字幕制作流程](docs/subtitle-workflow.md)，合稿、排版或试烧时查[译注与排版](docs/subtitle-workflow.md#4-查证译注和花字按人物排版)及本期 `工作稿/制作笔记.md`，复用以往测试时查[工作流实测记录](docs/workflow-validation.md)。
- Codex/Claude 可以承担相同的制作职责。用户直接委托翻译时，按[单人本地泰译中](docs/independent-thai-translation.md)确认本次会话能否实际听音、看画，再完成原声取证、初译、补漏及字幕交付。用户只要预处理或指定其他主译时，按委托范围[切片交接](docs/long-video-workflow.md#manual-handoff)。只有实际从原声核实的区间标注为已听校。
- 知识库文件和项目本身的代码留在项目中。其余制作产物按对应原片的下载目录归档，交付链接也指向该目录。`中文字幕制作/字幕校对/` 只放当前整片 ASS、SRT 和对应书签，`最终交付/` 只放本次投稿成片和投稿选项，审阅表、差异清单、平台参考轨、识别稿、听辨短片、截图、测试和旧版放入 `工作稿/`。每批遇到值得复用的经验就记入该期 `工作稿/制作笔记.md`，交付时把核实且跨片适用的做法更新到工作流、知识库或实测记录。[目录与制作笔记](docs/subtitle-workflow.md#production-layout)
- 按实际音质分流。清晰片段可直接听译，重 BGM、嘈杂或轻声抢话处按需配对同版原声和分离人声。长片按完整话轮切片，先试一段，再分批派发、落盘或缩批续做。合稿统一到原片时轴，核对重叠区、跨界话轮和覆盖空档。正式译文核实说话人和受话人，按实际发言和中文语意断句，保留真实重复。[素材分流](docs/subtitle-workflow.md#translation-quality) · [长片切段与回并](docs/long-video-workflow.md)
- 站子的称呼、昵称图标、人物分色和 Logo 属于日常工作流。做 LenaMiu 素材先查[人物与互称](docs/knowledge/lenamiu.md)。初译按[昵称写法](docs/subtitle-workflow.md#nickname-style)回听语气。只给 Lena、Miu、Lumi 设专属字幕色，工作人员和画外音统一白字。排版按[人物分色](docs/subtitle-workflow.md#speaker-style)核对姓名、颜色和深底。其他专名、民俗与梗按片查[翻译知识库](docs/knowledge/README.md)。单期时码和修订记在该片工作稿或案例里。
- 用户在聊天中委托新增知识或术语时，走[工作台 AI 收录接口](docs/local-studio.md#ai-收录知识与术语)。核对分类、同名条目、来源和适用范围后，通过现有知识库或本期术语接口保存。
- 横版 1080p 默认对白用 60 号微软雅黑，位置沿用《Girls Night Out》生日 Vlog 投稿成片的底部居中设置（`Alignment=2`、`MarginV=62`）。黑框按用户的单片指令保留或去掉，保留时用较透的黑框。全片改用可爱字体时按该片指令执行。[对白样式](docs/subtitle-workflow.md#speaker-style)
- 在 SE 听校、排版和输出。横版 1080p 顶注用 `TranslatorNote` 的顶部居中位置（`Alignment=8`、`MarginV=82`），长注按语意换行，局部定位按镜头试烧核验。成片默认从原片一次合成定稿字幕和[站子 Logo](assets/branding/tes-ai-cinema.png)，Logo 全程固定在左侧靠上，遇左上原台标就在它下方留一条窄缝。无额外要求时只输出投稿成片，不额外压制无损母带。每次交付字幕或成片时附[B 站投稿选项](docs/bilibili-posting-rules.md)。[实测记录](docs/workflow-validation.md)分别说明平台、工程结果、逐句听校范围和成片验收范围。
- 负责交付的 Agent 在正式投稿成片压制、验收并归档后，给最外层片目下载目录的原名称加一次 `finished ` 前缀（含一个空格），交付时使用更名后的路径。任何 Agent 完成的成片都按同一规则处理。[成片完成标记](docs/subtitle-workflow.md#finished-folder)
- 保留工作区已有修改和新文件。跨平台交接核对内容差异及未跟踪文件，下载核心、整理模块与平台入口成套同步。原媒体、人工稿、`.workbench-data/` 与源码快照分别保全。
- [退役资料](docs/retired/README.md)用于查历史决定、保存及取回旧项目。旧计划不生成日常制作待办。
- 中文描述层级、继承或派生关系使用“母节点/女节点”等称谓。英文固定代码标识符 `parent`、`child`、`parent_ids` 等保持原样。
