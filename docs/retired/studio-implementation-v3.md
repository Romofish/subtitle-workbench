# Studio 升级与最优泰译中工作流实施规格书（定稿 v3 · 供 Codex 实施）

> [!IMPORTANT]
> **已拍板的最终架构决策（2026-11-29）**
> 1. **核心范式**：以 **Gemini 原生音视频理解** 为精翻主力，以 **本机 Studio** 做可视化预处理、声纹/人员锚定、单一知识与术语总库管理、全片独立初翻对照、特别审查包回流，以及站子规范 ASS/SRT/SE 书签一键导出。
> 2. **知识库与术语表**：采用**单一总库 + 本期临时词**（不做复杂三层）。将 `docs/knowledge/lenamiu.md` 与 `docs/knowledge/thai-chinese.md` 一次性迁移进仓库内的 `docs/knowledge/knowledge-base.json` 作为唯一事实来源，在 Studio 单点可视化维护，每次保存自动同步渲染可读的 Markdown 文件（保留全部锚点）。声纹向量与原声 PCM 仍严格保存在本机 SQLite，不进 Git。
> 3. **质检闭环（不做回译）**：**不做**中文翻回泰/英的回译；**保留**「Gemini 全片精翻中文 vs Studio 前端独立初翻（Typhoon ASR + Qwen-MT / Hy-MT2）」全片逐句对照与全部差异，并支持人工勾选额外**「特别审查」**片段一键打包（原声 + 0.8x 慢放 + 人声 + 480p 短片 + 原画静帧 + 备注）交回 Gemini 精查。
> 4. **交付与推进**：在 Studio 内加入**站子 1080p 分色 ASS + SRT + `.SE.bookmarks` 一键导出**；按 **P0 → P1 → P2** 分阶段实施并逐阶段验收。

---

## 一、最优端到端工作流蓝图

```mermaid
flowchart TD
    S0["阶段 0 · Windows RTX 4070 预处理（可夜间排队）<br/>Studio 下载/导入原片 → 可选 BS-RoFormer 去配乐人声 → Nemotron 3 分人 + MossFormer2 抢话 A/B 轨<br/>→ Typhoon Whisper 整片泰文 + Hy-MT2 / Qwen-MT 全片独立初翻"]

    S1["阶段 1 · Studio 可视化人工锚定<br/>1. 声纹聚类一键批匹配 + 看画面确认说话人/受话人<br/>2. 登记清晰单人原声样本（本地隐私库）<br/>3. 在单一「知识与术语库」维护术语/小传/人声特色 + 填本期临时词<br/>4. 语义切点确认（约 2 分钟/段，含前后 2–5 秒上下文）"]

    S2["阶段 2 · 升级版 Gemini 音画交接包（v4）<br/>每段：480p 轻量看画片 ≤25MB + 无损 FLAC + 去配乐人声 + 抢话 A/B 轨 + 含说话人/受话人/双ASR的参考<br/>顶层：声纹参考音 voice_refs + 单一总库生效术语/小传/人声特色 + 站规提示词"]

    S3["阶段 3 · Gemini 多子 Agent 并行原生音画精翻<br/>隔离上下文（每 Agent 1–2 段），先听 3–6 秒声纹参考音再看画听音<br/>输出原片时码 TSV：说话人/受话人/听校泰文/直译锚点(C级)/自然中文/A-D置信度/花字/译注"]

    S4["阶段 4 · 全片独立对照与特别审查回流（无回译）<br/>回导 Gemini 全片精翻 → 逐句保留 Gemini 精翻 vs Studio 独立初翻全部差异 + 标红实质分歧<br/>→ 人工审阅并勾选额外「特别审查」片段 → 一键导出定向慢放/原帧包交回 Gemini 精查"]

    S5["阶段 5 · 站子标准交付与知识沉淀<br/>Studio 一键导出：1080p 分色 ASS（可选半透黑框）+ 中文 SRT + SE 书签（含 C/D 级、分歧与特别审查备注）<br/>→ Subtitle Edit 听校微调 → 原片一次压制投稿成片 + B 站投稿选项<br/>→ 本期有价值的临时词一键「收入站子总库」"]

    S0 --> S1 --> S2 --> S3 --> S4 --> S5
```

### 相对 Claude 计划与现行 Studio 的关键取舍依据
- **坚持 Studio 现有音频栈**：继续使用 `BS-RoFormer + Nemotron 3 + MossFormer2 + Typhoon Whisper Large v3 / RNN-T + 3D-Speaker ERes2Net + Qwen-MT(domains/terms/tm_list) / Hy-MT2`，不退回 Demucs / WhisperX / Pyannote，不放宽三目录与英文轨红线。
- **吸收的高价值经验**：`A/B/C/D` 置信分级与高风险分级、C 级/双关句保留直译锚点、泰语专属校验（佛历 `-543`、`ครับ/ค่ะ` 性别语气词错人预警、同音词预警）、声纹聚类批认与本地隐私隔离、Windows（RTX 4070 + 7900X）夜间串行队列 + MacBook Air（M4）轻量移动审阅分工、0.8 倍速精听与原画静帧核小字。

---

## 二、P0 · 升级 Gemini 音视频交接包（优先实施）

**阶段目标**：补齐现行 [studio_gemini.py](file:///e:/SideJob/subtitle-workbench/backend/app/studio_gemini.py) 仅导出纯音频 FLAC、丢弃画面/受话人/去配乐人声/抢话分轨/声纹参考音/知识库上下文的断层，直接放大 Gemini 音画精翻质量并压低台北场式的说话人错配率。

### 1. 严格保留的安全与防污染红线（不可回归）
参考现行测试 [test_studio_gemini.py](file:///e:/SideJob/subtitle-workbench/backend/tests/test_studio_gemini.py#L112-L201)：
- **严禁泄露**：任何 `zh_text`（人工或机器中文初翻）、`studio_turn_drafts` / `studio_glosses` 中文、未审阅（`review_status != "reviewed"`）的 `speaker` 与 `addressee`、匿名分段编号（`SPEAKER_00` 等）、`review_note`、内部原始 `segment_id`、以及视频/音频容器元数据（必须带 `-map_metadata -1 -map_metadata:s:v -1 -map_metadata:s:a -1 -map_chapters -1`）。
- **默认向后兼容**：`Plan` 的新增导出开关在后端 API 设明确字段（前端界面默认全部勾选为音画精翻包；当开关全关时，产物退化为纯音频盲译包，保持原有隔离约束）。

### 2. 具体文件改动

#### [MODIFY] [backend/app/studio_gemini_reference.py](file:///e:/SideJob/subtitle-workbench/backend/app/studio_gemini_reference.py)
- 新增 `confirmed_addressee(cue)`：沿用 `confirmed_speaker(cue)` 相同口径（仅 `review_status == "reviewed"`、`kind != "screen"`、非 `UNKNOWN` / `ANONYMOUS` / 疑点字样时返回受话人字符串，否则返回 `""`）。
- 新增 `export_audio_flags(cue)`：仅投影客观音频标记（`overlap`、`unclear`、`asr_repetition`、`asr_long_segment`、`asr_timing_repaired`、`homophone_watch`、`buddhist_era_year`），**严禁包含中文译文类标记**（如 `missing_translation`、`source_changed`）。

#### [MODIFY] [backend/app/studio_gemini.py](file:///e:/SideJob/subtitle-workbench/backend/app/studio_gemini.py)
- 升级 `PACKAGE_FORMAT_VERSION = 4`，新增 `VIDEO_FORMAT_VERSION = 1`。
- 扩展请求模型 `ExportRequest(Plan)`（保持 `/plan` 仍接收 `Plan`，`/packages` 接收 `ExportRequest`，未传新字段时使用合理默认或按需配置）：
  ```python
  class ExportOptions(BaseModel):
      include_video: bool = False       # 前端默认勾选 True；后端默认 False 保纯音频单测兼容
      include_vocals: bool = False      # 前端默认勾选 True
      include_overlaps: bool = False    # 前端默认勾选 True
      include_voice_refs: bool = False  # 前端默认勾选 True
      include_knowledge: bool = False   # 前端默认勾选 True
      include_addressee: bool = False   # 前端默认勾选 True
      include_alt_asr: bool = False     # 前端默认勾选 True
      episode_note: str = Field(default="", max_length=600)
  ```
- **480p 轻量看画片编码 `encode_video(source, clip_start, clip_end, target)`**：
  - 仅在 `source` 含视频流且 `include_video=True` 时生成 `P001/P001.mp4`，并像 `cached_audio` 一样在 `gemini-media-cache/` 按 `(VIDEO_FORMAT_VERSION, sha256, selected_audio_track, clip_start_ms, clip_end_ms)` 缓存。
  - FFmpeg 参数：精确输入寻址 `-ss {clip_start/1000:.3f} -i {path} -t {duration/1000:.3f}`、`-map 0:v:0 -map 0:{track}`、`-vf scale=-2:480`、`-c:v libx264 -preset veryfast -crf 28 -pix_fmt yuv420p`、`-af aresample=48000:async=1:first_pts=0,apad,atrim=end_sample={duration*48},asetpts=PTS-STARTPTS`、`-ac 2 -c:a aac -b:a 96k`、`-avoid_negative_ts make_zero -movflags +faststart`、清除全部 metadata 与 chapters。
  - 体积硬约束：**必须 `<= 25_000_000` 字节（25 MB）**；若 `crf 28` 超限自动以 `crf 30` 重压一次，仍超限则抛出 HTTP 422 提示缩短切点。
  - `ffprobe` 校验：视频流与音频流存在、`start_time` 均为 `0`（误差 `<= 0.05s`）、总时长误差 `<= 100ms`。
- **去配乐人声与抢话分轨打包**：
  - 若 `include_vocals=True` 且 `data_dir() / "projects" / pid / "vocals.flac"` 存在：裁切同区间 `P001/P001.vocals.flac`（0ms 起点，清除 metadata）。
  - 若 `include_overlaps=True`：扫描 `data_dir() / "projects" / pid / "voices/{start}-{end}/"` 中与 `[clip_start_ms, clip_end_ms]` 相交的目录，复制 `A.wav`、`B.wav`、`mix.wav` 至 `P001/overlaps/{start}-{end}/`，并在 `P001/P001_cues.json` 记录原片与片内毫秒对照。
- **声纹参考音导出 `voice_refs/`**：
  - 若 `include_voice_refs=True`：确定本片出场人物集合（已确认 `speaker`/`addressee` ∪ 项目 `kb_tags` 命中的核心常驻人物如 `Lena`、`Miu`），从 `studio_voice_samples` 为每位人物按「时长最接近 4.5 秒（3–6 秒优先）且最新」挑 1–2 条，将本地 PCM 编码为 16 kHz 单声道无元数据 FLAC 写入 `voice_refs/{safe_name}_01.flac`。
  - **隐私声明**：仅导出音频参考片段，**绝不导出特征向量**；并在 `使用说明.txt` 中注明仅限本次本地精翻使用，禁止对外分发。
- **生效术语与小传上下文 `context/`**：
  - 若 `include_knowledge=True`：调用统一知识库接口导出 `context/effective_glossary.tsv`（合并站子总库命中项目标签的词条 + 本期临时词，本期优先覆写）与 `context/cast_and_voice_profiles.md`（人物小传、人声特色、亲属/同音预警、工作人员表，并列出对应的 `voice_refs/` 文件名）。
- **升级 `P001/P001.srt`、`P001/P001_cues.json` 与 `P001/P001_提示词.txt`**：
  - `P001.srt`：启用 `include_addressee` 且同时确认说话人与受话人时写 `[Lena → Miu] ...`；仅说话人时写 `[Lena] ...`；有客观 `overlap` / `unclear` 时追加轻提示（不污染泰文正文，或放入 `P001_cues.json`）。
  - `P001_cues.json`：写入本段每条话轮的 `segment_id`（`T0001` 顺序号）、原片起止、片内起止、`owned`、`speaker`、`addressee`、`flags`、`overlap_dir`，以及当 `include_alt_asr=True` 时从 `studio_comparisons` 读取的**多引擎泰文候选（仅 `th`，严禁含 `zh`）**。
  - `P001_提示词.txt`：内置精炼站规与输出协议：
    - 先听 `voice_refs/` 标准原声，再结合 `P001.mp4` 画面与 `P001.flac` 原声独立听译，重 BGM/抢话处配听 `P001.vocals.flac` 与 `overlaps/`；
    - 严守站子感情措辞（保留原声暧昧与亲昵，不用「闺蜜」也不脑补恋情）、`Lalee❤️`/`Lalee💢`/`P'Na❤️` 写法、佛历 `-543` 换算、译注客观不直给嗑糖；
    - 输出 UTF-8 TSV 标准表头：`原片起点\t原片终点\t类别\t说话人\t受话人\t听校泰文\t直译锚点\t简体中文\t置信度\t疑点与依据`（其中 `类别` 为 `dialogue`/`song`/`screen`，`置信度` 为 `A`/`B`/`C`/`D`，`C`/`D` 级与双关/俚语必须在「直译锚点」列写直译，禁止用流畅中文掩盖不确定）；
    - 注明片内零点对应原片时码及负责区间，附 `episode_note`（若有，注明“仅作场景线索，不替代原声”）。
- `verified_files()` 与 `package_base_id()` 必须纳入全部新增选项与产出文件校验，确保重导与 ZIP 下载一致性。

#### [MODIFY] [backend/app/studio.py](file:///e:/SideJob/subtitle-workbench/backend/app/studio.py) & [frontend/src/App.tsx](file:///e:/SideJob/subtitle-workbench/frontend/src/App.tsx)
- 新增原画静帧抓取接口 `GET /api/studio/projects/{pid}/frame?ms=<int>`：用 FFmpeg 精确寻址抓取原片无损分辨率单帧 PNG 下载（用于快速核对招牌/奶茶杯/小字花字）。
- `App.tsx` 播放器倍速选项改为 `[0.5, 0.75, 0.8, 1, 1.25, 1.5]`；在播放器控制栏新增「截原画帧」按钮。

#### [MODIFY] [frontend/src/GeminiHandoff.tsx](file:///e:/SideJob/subtitle-workbench/frontend/src/GeminiHandoff.tsx) & [backend/app/studio_scene_planner.py](file:///e:/SideJob/subtitle-workbench/backend/app/studio_scene_planner.py)
- 前端交接弹窗新增勾选组（默认全选）：
  - `[x] 含 480p 轻量看画片（≤ 25 MB，推荐给 Gemini 音画精翻）`
  - `[x] 附带去配乐人声与抢话 A/B 分轨（如有）`
  - `[x] 附带人物声纹参考音与知识库小传/术语`
  - `[x] 保留已确认受话人与多引擎泰文对照`
  - 可选文本框：`本期场景简注（仅作参考线索）`
- 泛化手动导出切点按钮文案为「导出整片泰文清单（交 Gemini / Codex 定切点）」。

---

## 三、P1 · 单一站子知识与术语库 + 声纹聚类批认 + 泰语专属预警

**阶段目标**：解决“知识库与术语表割裂、只解析 3 条固定译名”以及“声纹只能逐句手动展开匹配”的两大效率瓶颈。

### 1. 单一站子知识与术语库（唯一维护源）

#### [NEW] `docs/knowledge/knowledge-base.json` & [NEW] `scripts/migrate_knowledge_base.py`
- 编写幂等迁移脚本，一次性把 [docs/knowledge/lenamiu.md](file:///e:/SideJob/subtitle-workbench/docs/knowledge/lenamiu.md) 与 [docs/knowledge/thai-chinese.md](file:///e:/SideJob/subtitle-workbench/docs/knowledge/thai-chinese.md) 中的**全部信息**迁入 `docs/knowledge/knowledge-base.json`（不丢失任何小传文字、用例时码与外链依据），并补入两条泰语护栏条目（`พ.ศ.` 佛历 − 543 换算、王室/政治/宗教及未公开亲属姓名敏感护栏）。
- JSON 顶层结构：
  ```json
  {
    "schema_version": 1,
    "updated_at": "2026-11-29T18:45:00+08:00",
    "entries": [
      {
        "id": "person-lena",
        "kind": "person",
        "doc": "lenamiu",
        "section": "Lena 小传",
        "tags": ["LenaMiu"],
        "source": "ลลินา ชูเอ็ทท์",
        "aliases": ["Lena", "ลีน่า", "Lalina", "Lorena", "蕾蕾", "老蕾", "🦋", "🦘"],
        "target": "Lena",
        "subtitle_style": "Lena",
        "voice_traits": "声线略低沉醇厚、语速偏稳；谈感受常自称 หนู，被唠叨时常翻头发轻哼 หึ（哼~）",
        "homophone_alert": "ลีน่า/Leena（与 Miu 妈妈 Leena Gigi 同音，须结合上下文辨别）",
        "note": "...",
        "links": [{"label": "MEGA Asia 人物报道", "url": "https://..."}],
        "updated_at": "2026-11-29T18:45:00+08:00"
      }
    ]
  }
  ```
- `kind` 固定四类：`person`（人物、小传、亲属、工作人员）、`term`（固定译名、昵称互称、作品/角色名）、`lore`（相识经过、应援色、单次造型署名、活动背景）、`slang`（泰语口语、民俗、网络用语、佛历等护栏）。

#### [NEW] `backend/app/studio_kb_sync.py` & [MODIFY] [backend/app/studio_knowledge.py](file:///e:/SideJob/subtitle-workbench/backend/app/studio_knowledge.py)
- **读写与自动同步**：
  - 写操作（CRUD、本期词升格总库）加线程锁原子写 `docs/knowledge/knowledge-base.json`（临时文件 + `os.replace`），随即确定性重渲染 `docs/knowledge/lenamiu.md` 与 `docs/knowledge/thai-chinese.md`，**严格保留全部既有锚点**：`#lena`, `#miu`, `#family`, `#relationship`, `#glossary`, `#staff`, `#forms-of-address`, `#speech`, `#culture`, `#internet`。
  - 读操作按文件 `(mtime_ns, size)` 缓存 `knowledge-base.json`（若测试环境下无 JSON 文件则优雅回退旧 Markdown 解析）。
- **保持与扩展 `studio_knowledge.py` 对外契约**：
  - `relevant_knowledge(project, text, *, match_targets=False, people=())`：
    - 按 `project.get("kb_tags", ["LenaMiu", "通用"])` 过滤总库条目（空则全量）；
    - 按 `source` 及全部 `aliases` 做归一化子串匹配，**同一 `id` 或同一归一化 `source` 自动去重**（确保既有单测 `test_episode_spelling_overrides_only_matching_global_term` 对 `น้องลูมี่` 返回单条 `["Lumi"]` 且项目覆写生效）；
    - `target` 非空的 `term` / `person` 条目均作为 `kind="term"` 参与初译 `terms` 注入；含小传/背景的条目作为 `kind="background"` 保留，每条带 `origin="docs/knowledge/{doc}.md#{section}"`（确保既有 `test_knowledge_uses_project_terms_and_existing_documents` 与 `Miu 小传` 搜索测试全部通过）。
- **新增路由（挂载至 `main.py`）**：
  - `GET /api/studio/kb/entries?q=&kind=&tag=`
  - `POST /api/studio/kb/entries`
  - `PUT /api/studio/kb/entries/{entry_id}`
  - `DELETE /api/studio/kb/entries/{entry_id}`
  - `POST /api/studio/projects/{pid}/glossary/promote`：将本项目 `glossary` 中某条临时词一键写入总库并从临时词去重（或保留标注）。
  - `PATCH /api/studio/projects/{pid}/meta`：保存项目的 `kb_tags` 与 `episode_note`。

#### [NEW] `frontend/src/KnowledgeGlossary.tsx` & [MODIFY] [frontend/src/App.tsx](file:///e:/SideJob/subtitle-workbench/frontend/src/App.tsx) & [frontend/src/ReviewAssist.tsx](file:///e:/SideJob/subtitle-workbench/frontend/src/ReviewAssist.tsx)
- 将原弹窗内单一 `<textarea>` 替换为统一「知识与术语库」可视化工作台：
  - **Tab 1 · 站子总库**：按类别（全部 / 人物与小传 / 译名与昵称 / 作品与背景 / 口语与民俗）和标签（`LenaMiu` / `通用`）筛选；卡片展示原词、别名、标准译名、字幕分色、人声特色、小传/使用条件与依据链接；支持直接在页面内新增、编辑、删除并即时落盘同步 MD。
  - **Tab 2 · 本期临时词**：展示当前项目 `glossary`（支持表格编辑、保留 Tab 批量粘贴入口），每条提供「收入站子总库」一键按钮；顶部可勾选本项目启用的总库标签（默认 `LenaMiu` + `通用`）。

### 2. 声纹聚类一键批认 & 人声特色联动

#### [MODIFY] [backend/app/studio_voices.py](file:///e:/SideJob/subtitle-workbench/backend/app/studio_voices.py)
- 保留单句匹配 `POST /api/studio/projects/{pid}/segments/{sid}/voice-match` 的默认参数 `include_same_media: bool = False`（**不破坏既有 `test_studio_voices.py` 与 `evaluate_voice_holdout.py` 跨片严格口径**）。当请求体显式传 `include_same_media: true` 时，查询语句排除的不再是整部 `media_sha`，而仅排除同一 `(media_sha, track)` 上与当前句时间区间重叠的样本（`NOT (media_sha=? AND track=? AND start_ms < ? AND end_ms > ?)`），从而支持本片前半段核实的新嘉宾/工作人员辅助后半段辨认。
- 新增 `POST /api/studio/projects/{pid}/voice-match-clusters`（请求体 `{"include_same_media": false}`）：
  - 遍历当前项目未删除话轮，筛选仅有单个匿名候选（`len(voice_evidence.candidates) == 1`）的聚类；
  - 对每个聚类选出最多 8 条最清晰单人非抢话句（2–15 秒、`not overlap`、`not unclear`、无 `stem`），提取 ERes2Net 向量，求 L2 归一化质心后调用现有 `match(centroid, references)`（保持保守阈值 `MIN_SCORE=0.65`, `MIN_MARGIN=0.10`）；
  - 返回列表：`cluster_id`、`total_cues`、`unassigned_cues`、`sampled_cues`、`candidate`、`score`、`sample_id`、`representative_cue_ids`、`reason`。
- 新增 `POST /api/studio/projects/{pid}/apply-cluster-speaker`（请求体 `{"cluster_id": "SPEAKER_00", "speaker": "Lena", "only_empty": true}`）：
  - 通过 `mutate_project(..., undoable=True)` 在单次可撤销事务中为该聚类下尚未人工填写说话人（或用户指定覆写未审句）的字幕写入 `speaker`，并将 `review_status` 设为 `"needs_review"`（**绝不自动标为 `"reviewed"`**）。

#### [MODIFY] [frontend/src/Voices.tsx](file:///e:/SideJob/subtitle-workbench/frontend/src/Voices.tsx) & [frontend/src/Studio.tsx](file:///e:/SideJob/subtitle-workbench/frontend/src/Studio.tsx)
- 在审阅工具栏/侧栏新增「按声音聚类一键批认」面板：点一次触发 `/voice-match-clusters`，列出每个 `SPEAKER_XX` 的建议人物、相似度、可试听代表句与原声参考音，支持单聚类「批量填入（待复核）」且可一键撤销。
- 在单句 `Voices.tsx` 中新增勾选框「参考本片前半段已登记样本（用于新嘉宾/工作人员）」；每个已登记人物旁展示并支持快捷编辑该人物在总库里的 `voice_traits`（人声特色）。

### 3. 泰语专属自动风险预警

#### [MODIFY] [backend/app/subtitles.py](file:///e:/SideJob/subtitle-workbench/backend/app/subtitles.py) & [frontend/src/App.tsx](file:///e:/SideJob/subtitle-workbench/frontend/src/App.tsx)
- 在 `refresh_risks(project)` 中新增三类风险标记并在前端 `riskLabels` 中汉化展示：
  - `thai_particle_gender_mismatch`（「语气词性别疑点」）：`speaker` 为 `Lena` / `Miu`（或总库中标注的女性常驻人物）且 `source_text` 出现 `ครับ`（提示复查是否错人或转述/玩梗）。
  - `buddhist_era_year`（「核对佛历年份」）：`source_text` 或 `zh_text` 出现 `พ.ศ.` 或 `25[0-9]{2}`（提示佛历 − 543 = 公历）。
  - `homophone_watch`（「高危同音词提示」）：`source_text` 命中总库中带有 `homophone_alert` 的关键词（如 `ลีน่า` 同句出现 `จีจี้`/`แม่`，或出现 `เหงา`/`หนาว`）。

---

## 四、P2 · Gemini 全片对照与特别审查回流 + 站子 ASS / SE 书签一键导出

**阶段目标**：不做回译，把 Gemini 精翻回稿接回 Studio 完成全片对照、人工特别审查回流与站子标准 SE 校对套件一键导出。

### 1. 数据模型扩展（向后兼容）

#### [MODIFY] [backend/app/store.py](file:///e:/SideJob/subtitle-workbench/backend/app/store.py) & [backend/app/main.py](file:///e:/SideJob/subtitle-workbench/backend/app/main.py) & [frontend/src/types.ts](file:///e:/SideJob/subtitle-workbench/frontend/src/types.ts)
- `ANNOTATION_DEFAULTS` 扩展（旧项目自动补默认值，不改旧版本号）：
  ```python
  ANNOTATION_DEFAULTS = {
      'speaker': '', 'addressee': '', 'overlap': False, 'unclear': False,
      'confidence_grade': '', 'special_review': False, 'special_review_note': '',
  }
  ```
- `PatchSegment` 与 `validate_segment_annotations` 放行：`confidence_grade: Literal['', 'A', 'B', 'C', 'D'] | None`、`special_review: StrictBool | None`、`special_review_note: StrictStr | None`（最大 500 字）。
- 项目文档允许可选顶层字段 `kb_tags: list[str]`、`episode_note: str`（更新 `validate_restore()` 校验规则确保备份恢复兼容）。

### 2. 全片精翻回稿对照与特别审查包回流（无回译）

#### [NEW] `backend/app/studio_review_diff.py`（路由挂载至 `main.py`）
- 本地 SQLite 表：`studio_gemini_reviews(pid TEXT, review_id TEXT, created TEXT, document TEXT, PRIMARY KEY(pid, review_id))`。
- **`POST /api/studio/projects/{pid}/gemini/import-review`**：
  - 接受上传的 Gemini 交付 TSV（兼容含或不含 `直译锚点`/`受话人`/`置信度` 列的站子 TSV）或 SRT；
  - 将每条 Gemini 回稿与 Studio 当前项目的话轮及前端独立初翻（优先 `qwen_plus` → `qwen` → `local` 的 `studio_turn_drafts`）按时间重叠逐条配对，**100% 保留全片并排对照记录与差异**，同时用确定性规则计算 `diff_flags`：
    - `negation_mismatch`：泰文含否定词（`ไม่`/`ไม่ได้`/`ไม่ใช่`/`อย่า`/`ไม่มี`/`ยังไม่`）与中文否定词极性不一致，或 Gemini 中文与独立初翻否定极性相反；
    - `number_or_year_mismatch`：阿拉伯数字或佛历年份不一致；
    - `speaker_conflict`：Gemini 说话人与 Studio 已确认说话人不一致；
    - `coverage_gap`：Studio 存在 `>= 1500ms` 且有泰文的话轮，但在 Gemini 回稿中无重叠条目；
    - `low_confidence`：Gemini 置信度为 `C` / `D` 或疑点非空；
    - `draft_divergence`：Gemini 中文与 Studio 独立初翻文本不同（用于直观展示差异，默认保留全量差异不折叠丢弃）。
- **`GET /api/studio/projects/{pid}/gemini/reviews` & `GET /api/studio/projects/{pid}/gemini/reviews/{review_id}`**：查看已导入的全片对照报告与差异筛选。
- **`POST /api/studio/projects/{pid}/gemini/reviews/{review_id}/apply`**：将 Gemini 精翻结果（中文、已核说话人/受话人、置信度、疑点）按单次可撤销事务合入项目（默认不覆盖已标记 `manual_zh=True` 的人工手修句，除非用户显式勾选覆盖）。
- **`POST /api/studio/projects/{pid}/gemini/special-review-pack`**：
  - 收集项目中所有 `special_review == True`（或用户传入 `segment_ids`）的话轮；
  - 在 `episode_directory / 中文字幕制作 / 工作稿 / Gemini特别审查 / {pack_id}`（无节目目录时落项目数据目录）生成定向复查包并支持 ZIP 下载：
    - 每条按 `R001`、`R002`… 编号，前后默认各扩展 `3000ms` 上下文，输出：
      - `R001/R001_orig.flac`（无损原声）
      - `R001/R001_08x.wav`（**FFmpeg `-af atempo=0.8` 0.8 倍速精听音频**）
      - `R001/R001_vocals.flac`（本项目有 `vocals.flac` 时生成）
      - `R001/R001_clip.mp4`（480p 轻量短片）
      - `R001/R001_frame.png`（目标句中点原画无损静帧）
    - 顶层 `特别审查清单.tsv`（原片起止、说话人、受话人、泰文、Gemini 当前中文、独立初翻中文、差异标记、用户的 `special_review_note`、各文件相对路径）+ `给Gemini的特别审查提示词.txt`。

#### [MODIFY] [frontend/src/App.tsx](file:///e:/SideJob/subtitle-workbench/frontend/src/App.tsx) & [NEW] `frontend/src/GeminiReviewDiff.tsx`
- 新增「Gemini 回稿对照」弹窗/视图：导入 TSV/SRT → 逐句并排查看「原片时码 | 说话人 | 泰文 | Studio 独立初翻 | Gemini 精翻 | 差异标记」；支持按「全部 / 仅实质分歧 / C-D 级 / 漏句空档 / 特别审查」筛选；每行可直接勾选**「特别审查」**并填写审查问题备注；一键「应用到当前项目」或「导出特别审查包给 Gemini」。
- 主编辑器中也开放 `置信度 (A/B/C/D)`、`[ ] 特别审查` 与 `特别审查备注` 编辑，并在队列筛选栏增加「特别审查」筛选项。

### 3. 站子 1080p 分色 ASS + SRT + `.SE.bookmarks` 一键导出

#### [NEW] `backend/app/studio_export.py` & [MODIFY] [backend/app/main.py](file:///e:/SideJob/subtitle-workbench/backend/app/main.py) & [frontend/src/App.tsx](file:///e:/SideJob/subtitle-workbench/frontend/src/App.tsx)
- 新增 `GET /api/studio/projects/{pid}/export-station-kit?black_box=true&include_draft_zh=false`：
  - 直接复用仓库模板 [assets/subtitles/speaker-styles-1080p.ass](file:///e:/SideJob/subtitle-workbench/assets/subtitles/speaker-styles-1080p.ass) 与 [scripts/export_thai_review.py](file:///e:/SideJob/subtitle-workbench/scripts/export_thai_review.py) 的样式与书签规范：
    - 人物分色：`Lena`（`&H00FFC7E7`）、`Miu`（`&H009DE0FF`）、`Lumi`（`&H00C8FFD8`）、`画外音`（`Offscreen`）、空/未确认（`Unconfirmed`）、其余工作人员/嘉宾（`Default` 白字）、画面花字（`OnScreenText`）、译注（`TranslatorNote`）。
    - **黑框开关**：`black_box=true` 保持模板约 37% 半透黑框（`BorderStyle=4`, `Shadow=7`）；`black_box=false` 按 `AGENTS.md` 规范将对白样式切换为 `BorderStyle=1`, `Shadow=0`, 保留 `Outline=2.8`。
    - 书签自动聚合：将每条存在 `special_review_note`、`confidence_grade in ("C", "D")`、`unclear`、`overlap`、泰语风险标记或关联最新回稿实质分歧的条目，写入同目录配套 `.ass.SE.bookmarks` 与 `.srt.SE.bookmarks`（UTF-8-SIG JSON）。
  - 返回 ZIP 包含 `{项目名}.zh-Hans.ass`、`{项目名}.zh-Hans.srt`、`{项目名}.zh-Hans.ass.SE.bookmarks`、`{项目名}.zh-Hans.srt.SE.bookmarks` 及版本 `manifest.json`。
- 在 `App.tsx`「导出与交付」弹窗顶部增加「一键导出站子 SE 校对套件（1080p 分色 ASS + SRT + 书签）」区块与「保留半透黑框 / 去掉黑框」勾选框。

### 4. 文档同步
- 更新 [docs/local-studio.md](file:///e:/SideJob/subtitle-workbench/docs/local-studio.md)、[docs/long-video-workflow.md](file:///e:/SideJob/subtitle-workbench/docs/long-video-workflow.md)、[docs/subtitle-workflow.md](file:///e:/SideJob/subtitle-workbench/docs/subtitle-workflow.md) 与 [docs/mac-setup.md](file:///e:/SideJob/subtitle-workbench/docs/mac-setup.md)（补充 Windows 夜间队列、Mac 轻量同步 / Tailscale 访问、单一知识库维护与特别审查回流说明）。

---

## 五、SQLite 与文件 Schema 变更清点

| 存储对象 | 变更摘要 | 兼容与隐私约束 |
| --- | --- | --- |
| `docs/knowledge/knowledge-base.json`（新增） | 单一站子知识与术语总库（唯一维护点），自动同步渲染 `lenamiu.md` 与 `thai-chinese.md` | 纳入 Git 版本管理，Windows/Mac/Gemini/Codex 共享 |
| `projects`（SQLite JSON） | 文档新增可选 `kb_tags`、`episode_note`；`segment` 新增可选 `confidence_grade`、`special_review`、`special_review_note` | `normalize_annotations()` 补默认值，完整兼容旧项目与项目包恢复 |
| `studio_voice_samples` | 表结构不变；按 `include_same_media` 参数控制是否放开同片非重叠区间 | 严禁进 Git 或公开项目包；仅本机使用与受控本地交接音频参考 |
| `studio_gemini_reviews`（P2 新增） | `pid`, `review_id`, `created`, `document`（存导入的 Gemini 回稿与全片独立初翻对照差异） | 不污染人工修订主稿，仅显式确认后可撤销合入 |

---

## 六、Verification Plan（Codex 每阶段必跑验收清单）

### 自动化回归与新增单测
每完成一个阶段（P0 / P1 / P2），均须运行全套后端与前端验证且零失败：
```powershell
$env:PYTHONPATH = 'backend'
$env:PYTHONUTF8 = '1'
.\.venv\Scripts\python.exe -c "import sys; sys.path.insert(0, 'scripts'); from windows_environment import configure_tools; configure_tools(); import pytest; raise SystemExit(pytest.main(['backend/tests', 'tests/test_thai_review_export.py', '-q']))"
cd frontend
npm.cmd run build
```

| 阶段 | 必补单测与断言 | 真片 / 工具手工验收点 |
| --- | --- | --- |
| **P0** | 更新/扩充 `backend/tests/test_studio_gemini.py`：验证纯音频默认兼容 + v4 音画模式生成 `P001.mp4`（480p、0ms、无元数据、`<= 25 MB`）、`P001.vocals.flac`、`overlaps/`、`voice_refs/`、`context/`、`[Speaker → Addressee]`、双 ASR 泰文候选，且**依然零泄露** `zh_text`/未审人名/匿名编号/容器元数据；验证 `GET /frame` 抓取静帧 PNG。 | 用真实视频切 1 段 2 分钟验证：`ffprobe` 校验 `P001.mp4` 体积 `<= 25 MB`、`start_time == 0`；验证播放器 `0.8×` 与「截原画帧」可用。 |
| **P1** | 新增 `backend/tests/test_studio_kb.py`，更新 `test_studio_context_drafts.py`、`test_studio_voices.py`：校验 `knowledge-base.json` 迁移零遗漏 + MD 重渲染保留全部 10 个 `<a id>` 锚点 + 术语 CRUD 与升格总库 + 聚类质心批匹配 + `include_same_media` 防重叠自匹配 + 3 类泰语风险标记。 | 浏览器打开 Studio：验证「知识与术语库」可视化增删改后 `lenamiu.md` 同步更新；用实片跑一次「聚类一键批认」并核对可撤销。 |
| **P2** | 新增 `backend/tests/test_studio_review_diff.py` 与 `test_studio_export.py`：校验 Gemini TSV/SRT 导入、全片初翻差异 100% 保留、5 类实质分歧命中、特别审查包生成 `0.8x` WAV + 480p 短片 + 原画帧、站子 ASS 分色/黑框切换 + `.SE.bookmarks` 合法 JSON。 | 将导出的 `.ass` + `.srt` + `.SE.bookmarks` 直接拖入本机 Subtitle Edit 5.3.0，确认 Lena 紫 / Miu 金棕 / Lumi 浅绿 / 白字、黑框切换与书签 `F5` 跳转正常。 |

---

## 七、可直接发给 Codex 的分阶段开工指令

> 请阅读仓库的 `AGENTS.md`、`docs/local-studio.md` 以及实施规格书 `C:\Users\flora\.gemini\antigravity\brain\5cd1e1a3-bd6d-4714-b75d-dfb478879602\implementation_plan.md`（v3 定稿）。
>
> 严格按规格书分三阶段实施：**先完成 P0 并跑通全部自动化测试 + 真片 2 分钟切片验收，汇报结果后再依次推进 P1 和 P2**。
> 执行约束：
> 1. **不做**回译功能（P2 只做「Gemini 全片精翻 vs Studio 独立初翻全片对照差异保留 + 特别审查包回流 + 站子 1080p 分色 ASS/SRT/SE 书签一键导出」）。
> 2. **P0 防污染红线不可破坏**：Gemini 交接包严禁泄露 `zh_text`、机器中文初翻、未审阅说话人/受话人、匿名聚类号、容器元数据或原始声纹向量。
> 3. **P1 知识库迁移必须零丢失**：迁移 `docs/knowledge/lenamiu.md` 与 `docs/knowledge/thai-chinese.md` 到 `docs/knowledge/knowledge-base.json` 时，保留全部小传内容、引用链接与现有 `<a id="...">` 锚点，确保既有单测与文档外链全部兼容。
> 4. 每阶段交付前必须执行规格书第六节的 `pytest` 与 `frontend npm run build`，并报告实测结果与未覆盖项。
