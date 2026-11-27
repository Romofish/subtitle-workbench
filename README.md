# 泰语字幕工作台

**当前重点是 AI 泰译中质量。** 从同版泰语原声转写，回听确认人名、说话人和时间，再用核过的泰语做简体中文译稿。使用 Subtitle Edit（SE）听校、微调、排版和输出。

原片泰文字幕和画面字帮助核查。**英文字幕限音频仍无法识别和译后双向质检时的逐段参考，禁止作为转写、翻译、补词或时轴的数据源。**

## 开始一条字幕任务

1. 提供本机视频或音频完整路径。需要定剪时，先确定字幕对应的视频版本。
2. 按 [SE 主流程实施计划](docs/se-workflow-plan.md) 从原声生成带时码的泰文，补全已确认的说话人和受话人，再做中文初译。LenaMiu 素材先查 [两份人物小传、关系小传与中文圈用语](docs/lenamiu-translation-reference.md)。
3. 用同版原片回放并核对译稿。日常交付简体中文 SRT 和存疑时码，用户可在 SE 导入微调。排版和压制按 [操作手册](docs/bilibili-subtitle-guide.md)，交付字幕或成片时随附 [B 站投稿选项](docs/bilibili-posting-rules.md)。

## 当前验证与工具

- Windows 已实测 SE 播放、波形、泰语原声转写、ASS 与书签恢复，以及 AAC 短样片输出。2026-11-26 至 27 日《The Styler Show》实战已有全片中文初译、烧录和重点段落修订。工程及局部语言复核有记录，全片逐句听校仍待完成。详情见 [实测记录](docs/se-workflow-plan.md#9-执行记录)。
- Windows 桌面及开始菜单 `Subtitle Workflow` 组可直达 SE 和独立下载器。Windows 可直接运行 `youtube_download.ps1` 或 `youtube_download.cmd`。Mac 使用 `youtube_download.command`，SE 和下载入口以 Mac 本机核验为准。
- [独立下载器](docs/downloader.md)保留原片、来源记录及可用参考字幕。新下载按节目日期与同日序号归档，并单独保存 `cover.jpg`。
- 交接前查看[文档索引](docs/README.md)、[Windows](docs/windows-setup.md)、[Mac](docs/mac-setup.md)及[同步要求](docs/se-workflow-plan.md#cross-platform-sync)。同步时检查已修改及未跟踪文件，下载核心、整理模块和平台入口成套交接。用户素材、本机运行环境及 `output/` 单独保全。

## 历史项目取回

Studio 已退役。源码、旧运行入口、项目库、人工稿和本地备份保留供取回。Windows 备份位置为 `output/se-handoff/20261025-212630-P0/`。旧项目的恢复、导出及技术资料查阅见 [退役资料](docs/retired/README.md)。
