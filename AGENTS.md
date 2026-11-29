# 项目工作约定

- 官方英文活动名可以直接保留。翻译 LenaMiu 素材时保留原声支持的暧昧与亲昵，避免用「闺蜜」或擅加的恋爱判断给两人定性。[站子的感情措辞约定](docs/subtitle-workflow.md#relationship-tone)

- 日常制作从[字幕制作流程](docs/subtitle-workflow.md)开始。以同版泰语原声确定对白、说话人和时轴。原片泰文辅助辨音与查专名。英文轨只在原声仍无法识别或独立初译后的双向质检时逐段只读对照。严禁用英文生成转写、译文、补词或时轴。只有英文支持的猜测在复核清单留时码和依据。
- 用户直接委托翻译时，Codex 按[单人本地泰译中](docs/independent-thai-translation.md)完成原声取证、初译、补漏及字幕交付，模型可下载到本机。用户只要预处理或指定其他主译时，按该次委托范围交接。
- 每期在 `中文字幕制作/字幕校对/` 只放当前整片 ASS、SRT 和对应书签。`最终交付/` 只放本次投稿成片与投稿选项。平台参考轨、泰文识别稿、听辨短片、截图、测试与旧版统一进 `工作稿/`。每批遇到值得复用的经验就记入该期 `工作稿/制作笔记.md`，交付时把核实且跨片适用的做法更新到工作流、知识库或实测记录。[目录与制作笔记](docs/subtitle-workflow.md#production-layout)
- 重 BGM、嘈杂或轻声抢话较多时先覆盖人声分离，配对同版原片分批听写，按实际时码落盘。长片按场景和话轮切工作片，合稿回到整片时轴。支持独立 Agent 时可分批派发。超时缩批续跑，合稿核对重叠区和跨界话轮。说话人与受话人核实后再交翻译，按实际发言和中文语意断句，保留真实重复。[长片切段与回并](docs/long-video-workflow.md)
- 站子的称呼、昵称图标、人物分色和 Logo 属于日常工作流。做 LenaMiu 素材先查[人物与互称](docs/knowledge/lenamiu.md)。初译按[昵称写法](docs/subtitle-workflow.md#nickname-style)回听语气。只给 Lena、Miu、Lumi 设专属字幕色，工作人员和画外音统一白字。排版按[人物分色](docs/subtitle-workflow.md#speaker-style)核对姓名、颜色和深底。其他专名、民俗与梗按片查[翻译知识库](docs/knowledge/README.md)。单期时码和修订记在该片工作稿或案例里。
- 用户在聊天中委托新增知识或术语时，走[工作台 AI 收录接口](docs/local-studio.md#ai-收录知识与术语)。核对分类、同名条目、来源和适用范围后，通过现有知识库或本期术语接口保存。
- 横版 1080p 默认对白用 60 号微软雅黑，位置沿用《Girls Night Out》生日 Vlog 投稿成片的底部居中设置（`Alignment=2`、`MarginV=62`）。黑框按用户的单片指令保留或去掉，保留时用较透的黑框。全片改用可爱字体时按该片指令执行。[对白样式](docs/subtitle-workflow.md#speaker-style)
- 在 SE 听校、排版和输出。成片默认从原片一次合成定稿字幕和[站子 Logo](assets/branding/tes-ai-cinema.png)，Logo 全程固定在左侧靠上，遇左上原台标就在它下方留一条窄缝。长顶注按语意换行以避让 Logo。无额外要求时只输出投稿成片，不额外压制无损母带。每次交付字幕或成片时附[B 站投稿选项](docs/bilibili-posting-rules.md)。[实测记录](docs/workflow-validation.md)分别说明平台、工程结果、逐句听校范围和成片验收范围。
- 保留工作区已有修改和新文件。跨平台交接核对内容差异及未跟踪文件，下载核心、整理模块与平台入口成套同步。原媒体、人工稿、`.workbench-data/` 与源码快照分别保全。
- [退役资料](docs/retired/README.md)用于查历史决定、保存及取回旧项目。旧计划不生成日常制作待办。
- 中文描述层级、继承或派生关系使用“母节点/女节点”等称谓。英文固定代码标识符 `parent`、`child`、`parent_ids` 等保持原样。
