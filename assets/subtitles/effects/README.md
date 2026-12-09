# 贴纸与综艺花字素材

## 人物贴纸

Miu 需要用贴纸代指时，用**歪头、抬脚、头顶三个白问号的毛绒小黄鸭**。这是站子的画面标记，适合放在 Miu 疑惑、愣住或接梗的镜头里。对白里的姓名与称呼仍按[字幕制作约定](../../../docs/subtitle-workflow.md#nickname-style)处理。

| 素材 | 用法与出处 |
| --- | --- |
| [Miu 问号鸭 · 透明 PNG](stickers/miu/puzzled-duck-transparent.png) | 用 ImageGen 参照用户原图制作，保留歪头、抬脚、嘟嘴和三个问号。剪辑时作为透明图层叠加。 |
| [Miu 问号鸭 · 原图](stickers/miu/puzzled-duck-original.png) | 用户于 2026-12-02 提供的指定图片，按原文件保存。角色来自《棉花小兔》第一季第 25 集《迷路的小鸭》。三问号版也见于 2020 年转载合集。 [官方原集](https://www.youtube.com/watch?v=fOUNdKebGMo) · [表情包合集](https://www.sohu.com/a/419388285_120509372) |
| [Miu 同款鸭鸭](stickers/miu/mofy/README.md) | 同一个角色的 12 张表情，含嘟嘴、低头、趴平、瞪眼和哭哭。 |
| [单问号鸭](stickers/miu/single-question-reference.jpg) | 2019 年转载的同款单问号版本。 [转载合集](https://www.sohu.com/a/329676871_100204013) |
| [Lena 小狗候选](stickers/lena-candidates/README.md) | 奶油博美眨眼、白团子偷瞄和奶油犬抿嘴笑三款，适合甜笑、偷乐或接梗的镜头。 |
| [嘟嘴鸭宝宝](stickers/pls-love-ep5/pouty-duck-soft.png) · [蝴蝶结哈士奇](stickers/pls-love-ep5/husky-lilac.png) | 《Pls Love》EP.5 Reaction 实际用过的两张 ImageGen 透明贴纸。可按镜头选用。 |
| [旧哈士奇素材](stickers/husky/README.md) | 保留已收录的七张透明 PNG，供查找旧素材。 |

## 综艺花字

[1080p ASS 预设](presets/variety-1080p.ass)含四组可编辑的示例。可在 Subtitle Edit 打开 ASS，也可复制所需的 `Style:` 和整组 `Dialogue:` 到本期 ASS。按同版原片改起止、坐标、字号和文案。横版 1920×1080 中的小花字可以贴着动作或表情出现，试渲染时看脸、字幕和角标是否有足够间距。

| 示例 | 可复用的动效 |
| --- | --- |
| 双描边弹入「没感觉？！」 | 粉色字芯，小字放大后回落。外描边和内描边分两层，两行一起换字。 |
| 三连疑问 | 三个不同角度的问号依次抬起。Miu 的贴纸自己带问号，配图时可以直接用贴纸。 |
| 笑字蹦出 | 三个「哈」错时跳出。按实际笑声调整间隔和停留。 |
| 重点侧滑「原来如此！」 | 字从侧边滑入，两颗小星可单独移动或删减。 |

预设在本机用微软雅黑、幼圆、华文琥珀和黑体试渲。换机时，在 Subtitle Edit 选已安装且有相应中文字形的字体再试渲染。下面是三个字体上游入口，可按节目风格选用。

| 字体 | 上游 |
| --- | --- |
| 站酷快乐体，圆润的手绘反应字 | [Google Fonts 字体项目](https://github.com/googlefonts/zcool-kuaile) |
| 得意黑，有倾斜感的短标题和强调字 | [atelierAnchor 字体项目](https://github.com/atelier-anchor/smiley-sans) |
| 悠哉字体，轻松的手写旁注 | [霞鹜字体项目](https://github.com/lxgw/yozai-font) |

[查看素材预览](preview.jpg)。

### 竖屏综艺花字

[竖屏 1080×1920 ASS 预设](presets/variety-portrait-1080x1920.ass)收录了 250218 TikTok 直播试渲通过的哈士奇、手势爱心、昵称爱心、贴头计数和护人花字。小号哈士奇沿用《可以爱吗》EP.5 Reaction 的[紫蝴蝶结贴纸](stickers/pls-love-ep5/husky-lilac.png)。贴纸和爱心内嵌为 ASS 绘图，打开预设即可显示。

| 示例时码 | 用法 |
| --- | --- |
| 00:01.15 | 复制两条「哈士奇拆家」和整组「蝴蝶结哈士奇」。改字时同步两条描边文字，移动时让贴纸各色绘图保持同一组坐标。 |
| 00:05.75、00:09.90 | 第一组对齐手势合成，第二组对齐手势向镜头递进。各组爱心错时上浮，可按实际动作改起止。 |
| 00:13.85 | 昵称爱心单独放在画面留白处。校读 SRT 可保留文字爱心。 |
| 00:16.50 | 贴贴数字与小爱心共用一条事件。把 `\move` 的起终点贴近发起者发顶。双向互动合用一个编号，放到两人之间。角色栏与正文一起改编号，删这条即可删整组。 |
| 00:19.20 | 「这就护上了」五字同组淡入，沿用双描边和错落字号。两层文字一起改字与发顶坐标。 |

复用时将整组 `Dialogue:` 与所需 `Style:` 一起复制。跟着动作改 `\pos` 和 `\move`，短间隔事件可缩短停留。试渲规格为竖屏 720×1280 原片、1080×1920 脚本坐标。手机尺寸抽看时关注人物、原片礼物、角标、译注及对白的间距。
