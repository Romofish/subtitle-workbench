# 泰语字幕工作台

本站从同版泰语原声制作简体中文字幕，在 Subtitle Edit（SE）听校和排版。初译保留昵称语气，字幕按已确认的人物分色，出成片时全程带站子 Logo。[字幕制作流程](docs/subtitle-workflow.md)

| 现在要做什么 | 从哪里开始 |
| --- | --- |
| 开始一条字幕任务 | 提供本机视频、音频或素材目录，并说明使用哪版剪辑。按委托范围做本地听译、仅预处理，或与指定主译交接。对白、人物与时轴以同版泰语原声为准。[字幕制作流程](docs/subtitle-workflow.md) |
| 用 Studio 听写、辨人及核对三稿 | Windows 双击 [start.cmd](start.cmd)，在[Studio 本机工作台](docs/local-studio.md)关联下载原片。可先生成辅助辨人的中文机器初稿，再逐句回听。Codex/Claude 可拟自然切点、独译和合稿，Gemini 可经音画包或 API 精翻，定稿交 SE 听校和排版。 |
| 查人名、剧情、称呼、习俗或梗 | [泰译中知识库](docs/knowledge/README.md)按场景查词，附出处和使用条件。 |
| 导入、改字或输出成片 | 用[SE 操作手册](docs/bilibili-subtitle-guide.md)在同版视频上回放，中文 SRT 供校读，ASS 保留样式与位置。交付时附[B 站投稿选项](docs/bilibili-posting-rules.md)。 |
| 取得原片与来源记录 | [独立下载器](docs/downloader.md)将 YouTube 和 CH3+ 素材按片目归档，含来源及可取得的封面与参考轨。X 视频另有独立入口。 |
| 查看 Studio 方案或维护前端 | [现行整合方案](docs/studio-implementation-plan.md)说明从建项到交付的分工。[Codex/Claude 前端交接](docs/studio-frontend-handoff.md)列出页面、源码、接口与验收场景。 |
| 判断某个环节是否跑通过 | 查[工作流实测记录](docs/workflow-validation.md)，按平台、素材、验证方式和覆盖范围阅读。 |

[文档索引](docs/README.md)另列平台交接、系列制作约定、单期案例和历史档案。
