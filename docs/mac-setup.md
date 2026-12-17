# Mac 上使用 Subtitle Edit 和下载器

Apple Silicon Mac 曾安装 Subtitle Edit 5.3.0 arm64。可以先在“应用程序”或项目 `tools/mac-apps/` 查找 `Subtitle Edit.app`。仓库保存了安装包的版本、架构与校验值。[安装包清单](../tools/mac-apps/manifest.json)

## 启动和工作稿

打开 SE，载入同版视频与 UTF-8 SRT。需要保留样式或 Actor 时使用 ASS。接收带书签的工作稿时，把字幕及其 `.SE.bookmarks` 旁文件放在同一目录，重新打开核对。换机后在 SE 里重新选择字体、播放器和识别引擎，先用一段真实素材回放、另存并检查结果。[字幕工作流](subtitle-workflow.md)

Windows 的 cuBLAS 配置依赖 NVIDIA GPU。Mac 需要在 SE 中选择本机可用的引擎。现有记录尚未验证 Mac 上的整套 SE 原声识别、听校和烧录。[验证记录](workflow-validation.md)

## 下载原片

从仓库根目录运行。下例中的 `VIDEO_ID` 替换为实际视频 ID。

```bash
./youtube_download.command --check
./youtube_download.command --simulate 'https://www.youtube.com/watch?v=VIDEO_ID'
./youtube_download.command 'https://www.youtube.com/watch?v=VIDEO_ID'
```

入口使用 Python 3.10+，可从 Homebrew 或系统全局安装查找。需要指定时，用 `DOWNLOADER_PYTHON` 设置解释器的完整路径。`--check` 检查本地依赖，`--simulate` 请求视频元数据并预览节目目录。依赖、实际下载归档规则及返回结果见[独立下载器](downloader.md)。

CH3+ 和 X 可分别使用 `scripts/ch3_download.py` 和 `scripts/x_download.py` 的 Python 入口。按各入口说明准备依赖。[CH3+ 下载](downloader.md#ch3-视频与my-safe-zone花絮) · [X 帖子视频](downloader.md#x-帖子视频)

## 接收 Windows 工作稿

- 接收代码时检查内容差异和未跟踪文件。保留 `.gitattributes`，确认 `.command` 文件为 LF 行尾且有执行权限。手工拷贝丢失执行位时，在仓库根目录运行 `chmod +x youtube_download.command`。[跨平台交接](subtitle-workflow.md#cross-platform-sync)
- 原片、分离轨、字幕、书签、字体及本机识别模型单独交接。复用字幕前先核对视频版本、时长及试片的首尾对应关系。
- 新目录命名及 Mac 包装的完整下载仍需在 Mac 实机验证。Windows Git Bash 只覆盖包装语法、参数和退出状态。

## Windows 运行，Mac 审阅

Windows 负责 CUDA 分离、分人和批量听写。Mac 用项目 ZIP、同版原片和带书签的 ASS／SRT 轻量审阅。在 Mac 恢复为新项目后按 SHA-256 重关联媒体，核对字体、画幅和首尾时轴。制作总库随仓库同步；声纹库、账户密钥及整机数据库备份留在 Windows。SE 改稿连同书签和对应的交付基线一起交回。

在已配置 Tailscale 和 SSH 的两台设备间，先看 Windows 启动器显示的端口。下例用 Windows 默认端口 8765，Mac 浏览器访问 [本机 Studio](http://127.0.0.1:8765)。如果 Windows 显示 18765，只需把转发命令末尾的目标端口改为 18765。

```bash
ssh -NT -L 127.0.0.1:8765:127.0.0.1:8765 用户@Windows的Tailscale主机名
```

## MacBook 单机跑 Antigravity + Codex CLI 轻装流水线

对于 **B 类原声清楚的节目 / 专访 / 室内 Vlog**（无需 CUDA 加速的 BS-RoFormer 全片人声分离），MacBook 可按[两段接力](long-video-workflow.md#codex-dispatch)在本机制作。先复用同剧人物、切片并行听译，再分派文本筛查、画面精轴和必要的查证。Gemini 收到清单就回听，核齐结果后再合稿、试烧和交 SE 校对。

1. **必备本地依赖**：确认 `ffmpeg`、`ffprobe`（如 `brew install ffmpeg`）、Python 3.10+ 及 `numpy`（用于 0 ms 音频互相关检验）在 `PATH` 可用。
2. **升级并验证 Codex CLI**：运行 `codex --version` 确认 **≥ 0.175.0**（与桌面版缓存兼容），并用当前账号实测 `codex exec -m gpt-6.2-sol -c model_reasoning_effort=xhigh` 可正常返回。
3. **目录与字体**：节目目录同样遵循 `中文字幕制作/{工作稿,字幕校对,最终交付}`；在 Mac 试烧或压制含微软雅黑／思源宋体的 ASS 时，先抽 1 帧确认字体加载无回退。
4. **A 类重 BGM 素材分工**：需全片 BS-RoFormer 人声分离或批量 GPU 队列时，仍优先在 Windows（RTX 4070）完成分离后再交回 Mac 审阅。详细两段接力命令见[Antigravity 自动联动本机 Codex CLI](long-video-workflow.md#codex-dispatch)。
