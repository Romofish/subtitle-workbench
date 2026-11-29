# 泰语字幕工作台

本站从同版泰语原声制作简体中文字幕，在 Subtitle Edit（SE）听校和排版。初译保留昵称语气，字幕按已确认的人物分色，出成片时全程带站子 Logo。[字幕制作流程](docs/subtitle-workflow.md)

| 现在要做什么 | 从哪里开始 |
| --- | --- |
| 下载原片、泰语听写、核实说话人 | 双击 [start.cmd](start.cmd)，进入 [Studio 本机工作台](docs/local-studio.md)。整片带中文初翻连续播放，点句循环核人、查术语。Codex 按内容定切点，Gemini 可用音画交接包或 API 精读，三稿合并后交 SE 排版和听校。 |
| 开始一条字幕任务 | 提供本机视频、音频或素材目录，并说明使用哪版剪辑。按[字幕制作流程](docs/subtitle-workflow.md)从原声转写，确认说话人和受话人，再做初译。 |
| 查人名、剧情、称呼、习俗或梗 | [泰译中知识库](docs/knowledge/README.md)按场景查词，附出处和使用条件。 |
| 导入、改字或输出成片 | 用[SE 操作手册](docs/bilibili-subtitle-guide.md)在同版视频上回放，中文 SRT 供校读，ASS 保留样式与位置。交付时附[B 站投稿选项](docs/bilibili-posting-rules.md)。 |
| 取得原片与来源记录 | [独立下载器](docs/downloader.md)按节目日期、同日序号和原标题建目录，单独保留封面与参考轨。 |
| 查看 Studio 整体方案或重构前端 | [现行整合方案](docs/studio-implementation-plan.md)汇总本轮取舍；[前端交接](docs/studio-frontend-handoff.md)列出页面、源码、接口与验收场景。 |
| 判断某个环节是否跑通过 | 查[工作流实测记录](docs/workflow-validation.md)，按平台、素材、验证方式和覆盖范围阅读。 |

[文档索引](docs/README.md)另列平台交接、系列制作约定、单期案例和历史档案。
