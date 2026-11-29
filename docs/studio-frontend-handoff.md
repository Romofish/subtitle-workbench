# Claude 前端重构交接 · Studio 泰译中工作台

2026-11-30。**这是一套已有后端和实际项目的字幕制作工具。** 用户日常在 Studio 里找素材、回听泰语、核对说话人和三稿，在 Subtitle Edit（SE）里检查成熟 ASS 的图层和动效。重构时最重要的三个操作是快速回到同版原声、看清眼前读的是哪份证据、知道一次修改或发送会影响什么。[现行整合方案](studio-implementation-plan.md)

## 可直接发给 Claude 的委托

> 请按本文重构现有 React 前端。先打开当前工作区，走一次「素材 → 逐句听校 → 精翻与切片 → 三稿 → SE 导出」，也查看无项目时的知识库和设置。你可以重新设计导航、页面布局、信息密度、组件边界，以及哪些操作适合放在独立页面或抽屉。优先让听校人员同时看见原片、当前句和待办，能按原片时码返回证据。沿用现有后端接口、稿件版本、保存与冲突处理、发送前预览及旧项目兼容。复杂花字交给 Codex 制作、SE 微调。交付可运行的前端，用文末场景验收，并说明哪些操作用的模拟服务、哪些已在浏览器走通。

当前工作区有尚未提交的新组件和后端模块。直接使用这里的源码，或使用同次交接包的 `frontend/`。包内 `api/openapi.json` 可离线查看请求与返回模型；在完整工程可访问运行中服务的 `/openapi.json`。原始 v3 保存在[历史规格](retired/studio-implementation-v3.md)，其中的两稿、混元和 1080p 单画幅已由整合方案更新。

## 从哪里进入

应用是 React 19、TypeScript 和 Vite，入口为 [main.tsx](../frontend/src/main.tsx)，工作区、当前项目与播放器状态由 [App.tsx](../frontend/src/App.tsx) 管理。源码路径在下表按 `frontend/src/` 书写。菜单名是当前界面上的文字，可用于重构前对照。

| 入口 | 主要任务 | 当前实现 |
| --- | --- | --- |
| 左栏「素材与预处理」 · `/` | 下载、选本机视频、核对原片音轨、决定从字幕或从原声起稿。看预处理任务状态，完成后打开项目 | `Studio.tsx`、`SourceCaptions.tsx`、`Asr.tsx` |
| 左栏「项目库」与最近项目 · `/` | 搜索、按来源筛选，扫描单期或下载总目录，预览后勾选导入；同版复用、移除和恢复。只有原片或参考轨的项目也能打开 | `ProjectLibrary.tsx` 的 `ProjectLibrary`、`ImportProjectFolder`、`ArchiveReferences` |
| 打开项目 · `/` | 原片、逐句编辑和审阅队列；项目操作衔接 Gemini、三稿及导出。当前无单独的项目 URL | `App.tsx` 的 `review` 视图及下节组件 |
| 左栏「知识与术语」 · `/knowledge` | 未开项目也能搜改知识库和专用术语、用 AI 辅助收录；已开项目可维护本期词、标签和背景 | `KnowledgeGlossary.tsx`、`KnowledgeIntake.tsx` |
| 左栏「服务与设置」 · `/settings` | 配置 Gemini、千问模型与地域，分别保存和测试，查看本地语音识别状态，备份数据库 | `ServiceSettings.tsx`、`Asr.tsx` |
| 左栏工具与项目弹窗 | 模型与 Dot 巡查、月度盲评、本地语音识别任务、恢复项目包；项目内还有导入已有字幕、修订历史、拆合句、关联媒体和外部字幕回导 | `ModelWatch.tsx`、`MonthlyBench.tsx`、`Asr.tsx`、`App.tsx`、`ui.tsx` |

`/` 共享 `intake`、`library`、`review` 三种工作状态。`/knowledge` 和 `/settings` 可直接打开。刷新、浏览器前进后退和返回最近项目都应恢复正确上下文。右上角的保存反馈指向当前项目。素材来源、项目、当前选中话轮和正在播放的时间分别有各自的状态。

公共控件、焦点管理、网络错误和时码格式在 `ui.tsx`。整体布局在 `styles.css` 和 `studio.css`；项目库、来源选择、逐句参考、三稿及设置分别还有 `project-library.css`、`source-captions.css`、`cue-references.css`、`production-review.css`、`configuration.css`。可以统一视觉样式，同时让泰文附标、长中文、人名、毫秒时码和重叠话轮在窄窗仍然可读。

## 制作页面里的模块

| 模块与源码 | 用户看到、操作什么 | 交给下一步的状态或产物 |
| --- | --- | --- |
| 素材、字幕分流 · `Studio.tsx`、`SourceCaptions.tsx` | 选音轨、发现内封或随片字幕、上传 SRT/VTT、登记发布方；区分官方泰文、仅外语、普通/自动和无轨 | 同版官方泰文可直接建待听校稿；也可勾选参考轨后独立听写。没选付费翻译时保留跳过 |
| 播放与听校 · `App.tsx`、`ListeningTrack.tsx` | 全片连续播放、点句循环、调整余量、0.8×、原声/人声/A/B、截原画帧。编辑起止、泰文、中文、说话人、受话人、抢话、听不清及置信度 | 保存带修订号的话轮。多音轨时使用选定音轨的预览；同一时刻可出现两条抢话字幕 |
| 官方字幕逐句审核 · `CaptionSources.tsx`、`CueReferences.tsx` | 核对出处与同版，按时段看重叠、跨句和缺口；选确认、按原声修正或存疑。反向查「官方有字、工作稿缺话轮」 | 原字幕、可编辑泰文与本句审核结论各自保存；修正可撤销，时码或证据变化后提示重核 |
| 初翻、复识与辨人 · `ReviewAssist.tsx`、`Studio.tsx`、`Voices.tsx` | 模型下拉、按需初翻或补译、旧混元稿查阅；原声或分轨上用 RNN-T/多引擎复查；登记样音、试听候选、批认匿名组，改人物特色 | 明确区分机器稿、人工中文及匹配建议。人工确认后回填；整组只填空白说话人，可撤销 |
| 队列与修订 · `App.tsx` | 搜泰文、中文及人物；筛待辨人、抢话、官方泰文待核、特别审查与风险；批选、拆合句、历史和撤销 | 按稳定话轮 ID 回到当前句。页码、排序和当前播放高亮均可变化 |
| 切点、取证与交接 · `GeminiHandoff.tsx` | Codex 提议自然边界，导出材料、导回切点 JSON，查看边界原帧；逐段编辑起点与前后余量，选择画面、人声、泰文参考、术语和具体样音 | 保存切点快照，生成带校验值的 ZIP。当前切点表提供原帧检查；若增加切点前后连续试听，可复用原片播放器和原片毫秒值 |
| 精翻运行 · `GeminiApiPanel.tsx` | 手动包与 API 两入口；核对批次、实际附件和提示词，再确认发送。看进度、暂停/续跑、补导指定片号、查校验失败回稿 | 场景编号、发送批次、运行和整片版本分别展示。两入口能补同一包的缺段。手动方式可无 Key 使用 |
| 三稿与特别审查 · `GeminiReviewDiff.tsx`、`StudioCodexRun.tsx` | 导入旧 TSV/SRT 或选择已收齐的版本；先独译、再合稿。默认看建议和疑点，展开各稿；按原片区间筛差异，选具体话轮写问题、出专项包或直连 | 留存各稿、人工中文、原因、问题、回件和采用结果。回件按原问题及版本挂回，避免相邻话轮和抢话错配 |
| 花字与 SE · `StudioTypesetting.tsx`、`GeminiReviewDiff.tsx` 的 `StationExport` | 合稿版中查画面字、点时码看原片/帧、记位置，按范围取原帧制 ASS、存外部 ASS、检查 4 秒试烧。项目「导出字幕」选画幅、黑框、人工文件、书签及可选的定向合入基线 | 交付整片 ASS 和对白/歌词 SRT，各配自己的书签。成熟动效和手工避让在 SE 调整，整片投稿压制由脚本承担 |
| 站子知识、临时词与 AI 收录 · `KnowledgeGlossary.tsx`、`KnowledgeIntake.tsx` | 总库按词、分类和标签搜，可看出处；本期词表支持 Tab 粘贴和升格。文字、麦克风或音频文件可生成草稿，联网查证由用户选择 | 用户核对后保存总库，或先填入本期词表再保存。本期覆写与同名消歧要在初翻、Gemini 与 Codex 取到同一规则 |
| 服务与模型验证 · `ServiceSettings.tsx`、`ModelWatch.tsx`、`MonthlyBench.tsx` | 设置页显示密钥状态、可选模型，测试与保存是两个操作。周巡查可导入报告；月评导入同条件样片结果、盲评、揭盲并记录采用理由 | 保留设置、项目实选模型与月评结论三种记录。实际测算从样片结果进入评审页面 |

## 重构中容易损坏的交互

1. **切句前保存。** 编辑器用本地草稿和约 650 ms 防抖，切句、切项目及开始依赖当前稿的任务前等待保存。保存期间继续打字，要补发后续修改。`409` 时保留本地文字并显示服务器版本。后台任务轮询、导出后的重新读取、晚到的旧项目响应都可能和打字同时发生。[保存逻辑](../frontend/src/App.tsx)
2. **播放头和编辑行可分开。** 全片播放跨句只移动高亮；主动选句才进入该句循环。将“正在播”与“正在改”各自标清，能从听校、参考轨、三稿和花字清单按同一个原片时码定位。保持键盘操作，包括 Ctrl/Cmd+S、Ctrl/Cmd+Enter、上下句、空格和 L。文本输入保留常规键位，弹窗支持 Escape、Tab 焦点循环及关闭后恢复焦点。[弹窗与时间码](../frontend/src/ui.tsx)
3. **使用正确的身份和时间单位。** `project_id`、`segment_id`、`track_id`、`package_id`、`job_id`、稿件/制版版本 ID 各有用途。句级写入带 `base_revision`，整项目操作和知识库分别用接口指定的版本字段。切片相对时码转原片时码时要计入前余量。三稿按后端提供的时间区间组展示，SE 书签按各自成品的行序和时码定位。[项目类型](../frontend/src/types.ts)
4. **分别展示三个判断。** “官方发布”描述出处，“已确认同版”描述原片版本，“本句已回听”描述审查结果。保存参考轨、确认人物、审阅中文和采纳模型建议也各有独立操作。无 Key、空项目、仅外语、无画面、缺人声或 A/B 的项目应显示当前可做的下一步。
5. **把实际发送内容摆在操作前。** 初翻、常规 Gemini、Codex 独译、三稿合并、特别审查读取的材料各不相同。保留后端返回的发送预览和显式操作。特别审查需要三稿和人工问题；普通精翻与独译遵守各自的材料隔离。浏览器通过本机后端配置密钥，后续只显示配置状态。

## 接口定位

以下列出能从界面走通的代表操作。完整路径、参数、上传类型和响应以当前 FastAPI OpenAPI 为准。`ui.tsx` 的 `api()` 已补 `/api` 前缀；媒体、Blob 下载、FormData 上传沿用相应组件的处理。

| 功能 | 代表接口 | 实现文件（均在 `backend/app/`） |
| --- | --- | --- |
| 查项目、文件夹扫描、编辑与冲突 | `POST /api/projects/folders/scan`、`PATCH /api/projects/{pid}/segments/{sid}`、`POST /api/projects/{pid}/undo` | `project_folders.py`、`main.py`、`store.py` |
| 素材起稿与官方审核 | `GET /api/studio/sources/{sid}/captions`、`POST /api/studio/sources/{sid}/caption-project`、`PUT /api/studio/projects/{pid}/segments/{sid}/reference-audit/{track_id}` | `studio.py`、`studio_source_captions.py`、`studio_caption_origin.py`、`studio_official_refs.py` |
| 初翻、声音和知识 | `GET /api/studio/draft-models`、`POST /api/studio/projects/{pid}/voice-match-clusters`、`POST /api/studio/kb/ai/draft`、`POST /api/studio/kb/entries` | `studio_drafts.py`、`studio_compare.py`、`studio_voices.py`、`studio_kb_ai.py`、`studio_kb_sync.py` |
| 切点、出包和实际发送 | `PUT /api/studio/projects/{pid}/gemini/plan`、`POST /api/studio/projects/{pid}/gemini/packages`、`POST /api/studio/projects/{pid}/gemini/api/preview`、`POST /api/studio/projects/{pid}/gemini/api/jobs` | `studio_scene_planner.py`、`studio_gemini.py`、`studio_gemini_v4.py`、`studio_gemini_api.py` |
| 回稿、复查、制版和交付 | `POST /api/studio/projects/{pid}/gemini/import-review`、`POST /api/studio/projects/{pid}/codex/reviews/{version_id}/advance`、`POST /api/studio/projects/{pid}/gemini/special-review-pack`、`POST /api/studio/projects/{pid}/export-station-kit` | `studio_review_diff.py`、`studio_codex_review.py`、`studio_typesetting.py`、`studio_export.py` |
| 服务设置与月评 | `PUT /api/studio/gemini/settings`、`PUT /api/studio/draft-settings`、`GET /api/studio/model-watch/monthly` | `studio_gemini_api.py`、`studio_drafts.py`、`studio_watch.py`、`studio_monthly.py` |

## 重构验收

在独立测试项目中操作。视觉和导航可重新设计，以下任务应有可观察的结果。

| 操作 | 通过的现象 |
| --- | --- |
| 从项目库导入有轨、无轨两期，再隐藏和恢复其中一期 | 同版重复导入可识别，原片关联与参考轨仍在；无对白稿项目有可用入口 |
| 先加入英文，再加入同版官方泰文，建稿后修正一个否定词并撤销 | 英文只读；官方原句保留，修正落在工作稿；撤销后恢复原句和待核标记 |
| 播放跨越两句，一边改字一边切句；另开一个窗口改同一句 | 连播保持编辑框，切句前保存；发生版本冲突时可看见两个版本，本地文字可取回 |
| 无 Key 打开旧项目；换音轨、选择跳过初翻、试听匿名组并撤销批认 | 打开项目不触发付费任务；回放选定的音轨；已有人名不被整组覆盖 |
| 搜「Miu 小传」，给 `น้องลูมี่` 存本期覆写；用 AI 生成一项草稿 | 能查出处；本期写法进入新生成材料，其他项目仍取总站写法；AI 草稿须经过保存才生效 |
| 改一处自然切点和余量，查实际发送清单，手动导一段再续补 | 正文唯一归属，原片与片内零点清楚；已完成片段可取回，续跑只补缺段。常规精翻发送预览符合证据范围 |
| 导入含拆合句、缺泰文和抢话的稿件，完成独译/合稿和一项特别审查 | 三稿可展开，原声时码可定位；中文旧稿显示缺泰文；问题回到原话轮，采纳可撤销，人工手修得到保留 |
| 用横版、竖版和一份 SE 手修 ASS/SRT 导出，在 SE 打开试烧和书签 | ASS 保留图层、样式和手工位置，两份书签分别定位本文件行；长顶注与站标的距离可在重点镜头检查 |
| 直接打开设置或知识页、刷新、浏览器后退；导入月评并揭盲 | 页面、项目上下文、未保存编辑和盲评结果各自保持，候选与正式采用可区分 |

在仓库根目录运行前端构建。Vite 的开发代理默认指向 8765，这台 Windows 实例曾使用 18765；启动前核对后端实际端口。生产界面通常从 `start.cmd` 启动的本机服务打开。[Vite 配置](../frontend/vite.config.ts) · [Studio 操作手册](local-studio.md)

```powershell
npm.cmd run build --prefix frontend
$env:PYTHONPATH = 'backend'
.\.venv\Scripts\python.exe -m pytest backend/tests tests/test_thai_review_export.py -q
```

媒体回归需让该终端能找到 FFmpeg 和 FFprobe。重点回归文件包括 `test_project_folders.py`、`test_caption_provenance.py`、`test_studio_official_refs.py`、`test_studio_official_handoff.py`、`test_studio_gemini_v4.py`、`test_studio_kb_ai.py`、`test_service_settings.py`、`test_studio_production_integration.py` 和 `test_studio_production_review.py`。工程测试、浏览器实操、云端调用、真人听校和 SE 成片检查分别记录范围。[既有实测记录](workflow-validation.md)
