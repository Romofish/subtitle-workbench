# Subtitle Edit 听校、改稿与试烧

打开同版原片和当前工作稿。文字、时间用 UTF-8 SRT，人物、局部移位、译注和花字用 ASS。以下菜单按 Windows 上的 Subtitle Edit 5.3.0 记录。[字幕制作流程](subtitle-workflow.md) · [平台实测记录](workflow-validation.md)

## 改一个词或几句对白

1. 用 **File → Open** 载入字幕，再用 **Video → Open video** 打开原片。若只有片段，先确认片段起点与全片时码的换算。
2. 用 **Edit → Find** 搜索台词，或直接跳到片内时码。选中字幕按 **F5** 回放，再带上前后一两句确认是谁在接话。
3. 在 **Text** 框改字。调整时轴时同时听句首、句尾与下一位的开口。滚动稿带回的词只显示一次。人物确实复问、强调、唱歌时保留。调好后看一遍连续问答，确认读得完。
4. 存疑处用 **Ctrl+Shift+B** 加书签，记问题和时码。用 **File → Save as** 另存修订稿，重开核对。交接时，字幕与同名旁文件（例如 `review.ass.SE.bookmarks`）一起保留。SE 的自动字幕备份不含书签。

## 听写与复核的菜单

- **原声转写**　原声清晰时用 **Video → Speech to text**，选泰语，并保存首轮识别原稿。强 BGM、抢话、轻声较多时，先按[人声分离和分批听写](subtitle-workflow.md#translation-quality)准备配对音轨。
- **原片画面字**　用 **Video → OCR burned-in subtitle** 测一帧，选取原字区域。核对原帧、口型和完整话轮，分别判断对白和节目花字。[SE 的画面字幕 OCR](https://github.com/SubtitleEdit/subtitleedit/blob/v5.3.0/docs/features/video-ocr.md)
- **英文只读对照**　原声仍无法辨认，或已完成独立初译要做双向质检时，用 **File → Open original subtitle** 打开对应区间。条数不等可选 **Show all original lines**。只有英文支持的猜测连时码放进复核清单。
- **粘贴已有译稿**　用 **Translate → Auto-translate via copy/paste** 时，按该窗口格式以独占一行的 `(...)` 分隔条目，核对预览条数、文字和逐条对应关系再采用。中文要合并、拆条时，在另存的工作稿里按实际话轮校时。
- **说话人**　在 ASS 中核对 Actor、Style 和实际显示的姓名。说话人检测只能给换人候选，辨人以原声、画面和对话为依据。

## 排版、试烧与重导

1. 横版 1080p 对白 ASS 用 `PlayResY=1080`、60 号微软雅黑，底部居中，默认 `MarginV=62`。黑框按该片指令选用较透的深底或仅保留描边。按已核实的说话人套用[站子人物样式](subtitle-workflow.md#speaker-style)，回放一轮问答核对换色时机。原片已有泰文对白，优先把中文放在其上方并留空隙。先看最长两行和密集花字，过长按意思拆条，遮挡处单独移位。
2. 已查证的「＊注」放在对应话段的上方空白处，中文花字放在原字附近。注释、花字与对白同屏时用手机大小检查文字停留时间、行距和遮挡。[译注与花字检查](subtitle-workflow.md#translator-notes-and-screen-text)
3. 选中几条字幕，右键 **Selected lines → Generate video with burned-in subtitles**，确认 **Cut** 起止，生成短样。精确截段若出现音频前滚，改用 AAC 重编码后再核对声画起点与时长。从 **Video → Generate video with burned-in subtitles** 可导全片，检查选区裁剪已关闭。[SE 硬字幕导出](https://github.com/SubtitleEdit/subtitleedit/blob/v5.3.0/docs/features/burn-in.md)
4. 从同版原片一次合成定稿 ASS 和站子 Logo。先确认左侧靠边的 Logo 与原台标、顶注错开，并检查有昵称图标的字幕能否完整显示。按源片核实分辨率、帧率、色彩和原声音轨。用播放器关闭外挂字幕，抽看片头、中段、片尾、修订段及运动画面，检查字幕、Logo 和音画同步。需要改字时回到 ASS，从原片重导。[本账号的投稿与角标约定](bilibili-posting-rules.md)
