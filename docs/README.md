# 工作文档索引

新素材从[字幕制作流程](subtitle-workflow.md)开始。有争议的译法回到同版原声，用[知识库](knowledge/README.md)核对背景。要了解某项能力在哪台机器、哪段素材上跑通过，查[实测记录](workflow-validation.md)。

## Studio 方案与前端交接

- [Studio 泰译中工作台 · 现行整合方案](studio-implementation-plan.md)汇总 P0 音画交接、P1 知识与辨人、P2 三稿和 SE 交付，附原始 v3 规格。
- [Claude 前端重构交接](studio-frontend-handoff.md)列出当前页面、模块、接口、状态与重构验收场景。
- [Studio 操作手册](local-studio.md)按实际入口说明建项、听校、知识收录、服务设置及出包。

## 现行操作

| 文档 | 用途 |
| --- | --- |
| [字幕制作流程](subtitle-workflow.md) | 原声听写与初译、[昵称图标](subtitle-workflow.md#nickname-style)、[人物分色](subtitle-workflow.md#speaker-style)、译注与花字、站子 Logo 和成片验收 |
| [长片切段与回并](long-video-workflow.md) | 按章节切听译片、记录原片时码、核对重叠区和合回整片 |
| [单人本地泰译中](independent-thai-translation.md) | Codex 独立从原片做校对稿、下载本地泰语模型、按缺译表重跑、逐句决定是否采用 |
| [初版工具调用与音画双向测试](agent-audio-visual-runbook.md) | 本机便携工具路径、BS-RoFormer 人声分离防坑写法、音画零偏移校验与内容双向质检 |
| [SE 操作手册](bilibili-subtitle-guide.md) | 打开同版素材、修改单句、保留书签和样式、试烧与验片 |
| [独立下载器](downloader.md) | 媒体与封面、目录命名、字幕来源清单及部分失败处理 |
| [Windows](windows-setup.md) · [Mac](mac-setup.md) | 平台入口、工具定位与跨机器交接 |
| [B 站投稿选项](bilibili-posting-rules.md) | 本账号的交付字段、简介和角标约定 |

## 翻译和系列资料

| 文档 | 适用范围 |
| --- | --- |
| [泰译中知识库](knowledge/README.md) | 按场景检索人物小传、故事背景、口语习惯、民俗和网络用语 |
| [LenaMiu 系列制作约定](profiles/lenamiu.md) | 该系列的标题关键词、分区建议与合集 |
| [《The Styler Show》年末特辑](cases/the-styler-show.md) | 找回该期稿件，核对出生星期、见面会、玩偶与字幕版本 |

## 查证与历史

[工作流实测记录](workflow-validation.md)给出操作、产物和验证范围。[合成样例](../examples/README.md)可用于测试播放、字形与时间码。[退役资料索引](retired/README.md)收录旧实施计划、Studio 快照和项目取回记录。
