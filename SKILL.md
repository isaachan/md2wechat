---
name: obsidian-to-wechat
description: 从“主题和原始素材”开始，与用户共同完成微信公众号文章的完整工作流：在 Obsidian 的“微信公众号”目录下创建英文文章目录，协作写作 `article.md`，讨论并生成插图和 `cover.png`，再生成预览并创建微信公众号草稿。触发词：写公众号、公众号文章、微信公众号、draft、preview、md2wechat、发布到公众号。
agent_created: true
---

# Obsidian → 微信公众号

## 概述

这个 skill 覆盖整条文章生产链，包括主题整理、文章协作写作、正文插图与封面图生成、Markdown 转公众号 HTML 预览、创建微信公众号草稿，以及在用户明确确认后发布：

1. 用户给出主题和原始内容；
2. 在 Obsidian vault 的 `微信公众号/` 下创建英文目录；
3. 与用户协作完成文章，保存为 `article.md`；
4. 讨论插图数量、位置、内容和风格；
5. 生成正文插图；
6. 生成封面图 `cover.png`，并写入 front matter；
7. 生成微信预览并创建公众号草稿。

## 何时使用

当用户表达以下意图时使用本 skill：

- “我要写一篇公众号文章”
- “把这个主题整理成公众号文章”
- “先写，再做配图，再出 draft”
- “把 Obsidian 里的文章发到公众号”

当用户的目标是处理一个现有 `.md` 文件时，也使用这个 skill；此时可按需跳过前面的写作与配图步骤，直接进入预览、draft 或发布流程。

## 阅读量提升 checklist

这份 checklist 用于发布前检查和发布后复盘。它来自对少量文章数据的经验总结，不把单篇阅读量当作因果证据；尤其要区分“曝光少”“点击率低”和“读完后没有传播”。

### 发布前：提高被看见和被点击的概率

- [ ] 明确目标读者：标题、案例和结论都服务于一个具体人群，而不是泛泛讨论 AI。
- [ ] 选题具备至少一个强触发点：近期事件、明确痛点、反常识判断、可复用方法或具体结果。
- [ ] 优先选择有搜索需求和社交讨论空间的关键词；标题中保留读者会主动搜索的产品名、人物名或现象。
- [ ] 标题先说冲突/收益，再补充背景；避免只有抽象概念（如“新时代”“Next Level”）而没有具体问题。
- [ ] 标题让读者能预判“读完得到什么”，必要时加入数字、对比、结论或问题，但不夸大和标题党。
- [ ] 标题控制在公众号兼容范围内，尽量 `<= 64 bytes`，并在手机列表中保证前半句就能独立表达主题。
- [ ] 封面缩略图在列表尺寸下仍然清晰：主体突出、文字少且足够大、与标题形成信息互补，不重复堆字。
- [ ] 开头 3-5 行直接交代背景、冲突和本文结论/收益；不要用过长铺垫消耗点击后的耐心。
- [ ] 正文结构可扫描：小标题、短段落、关键结论、数据来源和例子清楚，适合手机端阅读。
- [ ] 至少提供一个值得转发的“带走点”：判断框架、清单、图表、案例结论或可直接使用的方法。
- [ ] 文中加入自然的互动问题或讨论入口，并确认评论功能等发布设置符合预期。
- [ ] 预览时从列表缩略图、标题、摘要和首屏连续检查，模拟读者在公众号消息流中的点击决策。
- [ ] 选择目标读者更可能在线的发布时间，并为发布后的首轮转发预留时间；不要把刚发布的低阅读量与最终表现混为一谈。

### 发布后：提高扩散并形成可复用经验

- [ ] 发布后尽快分享到最相关的私域/社群/朋友圈，而不是无差别群发；首轮传播应直接触达目标读者。
- [ ] 记录发布时刻、首小时/24小时阅读量、转发、点赞、收藏、评论和新增关注，至少观察 24-72 小时再判断表现。
- [ ] 若阅读量低但转发率/读后互动不错，优先补曝光和分发；若曝光有但阅读低，优先改标题、封面和摘要；若阅读高但传播低，增强可引用结论和转发理由。
- [ ] 对比文章时统一观察窗口（例如发布后 24 小时），同时记录发布时间、渠道、是否有外部转发等干扰因素。
- [ ] 每篇只优先改进 1-2 个变量，避免同时改变标题、封面、发布时间和分发渠道，导致无法判断原因。
- [ ] 把表现最好的标题结构、选题类型、封面构图和发布时间沉淀下来，形成下一篇的可复用模板。

## 目录约定

- Obsidian vault 根路径通过 `obsidian vault path` 获取
- 公众号文章根目录固定为：`<VAULT>/微信公众号`
- 每篇文章单独一个目录，目录名使用英文 kebab-case，来自文章主题
- 文章主文件固定为：`article.md`
- 封面图固定为：`cover.png`
- 正文插图与 `article.md` 平级存放

示例：

```text
微信公众号/
  agent-security/
    article.md
    cover.png
    overview.png
    agent-auth-flow.png
```

## 工作流

### 第一步：接收主题与原始素材

用户可能给你：

- 一个主题
- 一批原始观点、要点、链接、截图、草稿段落
- 或一篇已经写了一半的 Markdown

先明确文章目标和受众，然后进入目录创建。不要先急着生成 draft。

### 第二步：创建文章目录

在 `微信公众号/` 下新建一个英文目录名：

- 目录名来自主题，使用简洁英文短语
- 转成小写 kebab-case
- 不要带日期，除非用户明确要求
- 不要过长，优先 2 到 5 个单词

例如：

- `Agent 安全` -> `agent-security`
- `Vercel 收购 Better Auth` -> `vercel-better-auth-agent-security`

如果目录已存在：

- 优先复用已有目录
- 除非用户明确要求另起新目录

### 第三步：协作写作 `article.md`

在目录下创建或更新 `article.md`。写作时遵守：

- 与用户边讨论边写，不要一次性闭门写完
- 先确定结构，再逐段成稿
- 默认产出适合微信公众号阅读的 Markdown
- 如果用户已有原稿，直接在原稿基础上修改

推荐 front matter：

```yaml
---
title: 文章标题
author: 作者
cover: cover.png
date: YYYY-MM-DD
type: analysis-article
tags:
  - AI
digest: 摘要
---
```

要求：

- `cover: cover.png` 必须存在
- 标题最终最好控制在微信公众号兼容范围内，优先 `<= 64 bytes`
- 如果摘要缺失，可后补

### 第四步：讨论配图方案

在文章基本成型后，和用户讨论：

- 要不要插图
- 需要几张
- 每张图放在哪里
- 每张图表达什么
- 风格是架构图、简笔画、卡通、信息图还是更偏 editorial

默认建议：

- `1` 张封面图
- `2-4` 张正文图

不要先生成大量图片。先让配图方案与文章结构对齐，再按需生成。

### 第五步：生成正文插图

根据讨论结果生成图片，并存到文章目录下。

要求：

- 文件名语义化，例如 `overview.png`、`flow.png`、`constraints.png`
- 图片与 `article.md` 平级
- 生成后按 Obsidian 语法插入，例如：

```md
![[overview.png]]
```

插图位置应服务于阅读节奏，而不是机械平均分布。

### 第六步：生成封面图

封面图单独生成，文件名必须为：

```text
cover.png
```

要求：

- 与 `article.md` 平级
- 风格与文章调性一致
- front matter 中必须包含：

```yaml
cover: cover.png
```

如果用户对风格不满意，允许生成多个候选版本，再把选中的版本复制为 `cover.png`。

### 第七步：生成预览

先生成本地预览：

```bash
python3 scripts/md2wechat.py preview 笔记完整路径 -o /tmp/preview.html
```

优先使用 skill 自带虚拟环境：

```bash
scripts/venv/bin/python scripts/md2wechat.py preview ...
```

输出为独立 HTML，模拟微信手机端阅读宽度。用户要看版式时，把预览路径告诉用户。

### 第八步：创建公众号草稿

确认文章和图片都就绪后，创建 draft：

```bash
scripts/venv/bin/python scripts/md2wechat.py draft 笔记完整路径 --config scripts/config.json
```

如需显式指定封面，可追加：

```bash
--cover 封面图路径
```

成功后告知用户：

- 草稿已创建
- 对应 `media_id`
- 去公众号后台草稿箱检查

### 第九步：发布

只有在用户明确要求发布时才执行：

```bash
scripts/venv/bin/python scripts/md2wechat.py publish 笔记完整路径 --config scripts/config.json
```

没有用户明确确认，不要直接发布。

## Obsidian CLI

查 vault：

```bash
obsidian vault path
```

搜索已有文章：

```bash
obsidian search query="主题或标题"
```

当用户只给主题、不知道文件位置时，用以上命令定位或确认是否已有文章目录。

## 预览与草稿命令

推荐使用 skill 自带 venv，避免系统 Python 缺依赖：

```bash
scripts/venv/bin/python scripts/md2wechat.py preview <article.md绝对路径> -o /tmp/preview.html
scripts/venv/bin/python scripts/md2wechat.py draft <article.md绝对路径> --config scripts/config.json
scripts/venv/bin/python scripts/md2wechat.py publish <article.md绝对路径> --config scripts/config.json
```

## 图像工作约定

- 正文图先讨论再生成
- 封面图与正文图分开思考，不要直接复用
- 文件命名稳定，便于反复迭代
- 当用户要求改风格时，生成新候选图并保留旧图，直到用户确认替换

## Front Matter 处理

YAML front matter 会被脚本读取：

```yaml
---
title: 文章标题
author: 作者
cover: cover.png
digest: 自定义摘要
content_source_url: https://example.com
need_open_comment: 1
---
```

说明：

- `title`: 发布标题，建议尽量短
- `author`: 覆盖 `config.json` 中默认作者
- `cover`: 封面图路径，优先写相对路径 `cover.png`
- `digest`: 自定义摘要；不填则自动截取前文

## Obsidian 语法处理

- `![[图片.png]]` 会自动转为标准图片
- 本地图片相对于笔记所在目录解析
- `[[内部链接]]` 会以纯文本形式出现，发布前需手动检查是否需要改写

## 常见问题

### 标题过长

微信公众号接口通常对标题字节数敏感。若脚本提示超过限制：

- 优先缩短标题
- 再重新生成 draft

### 白名单 IP

如果创建 draft 时报：

```text
invalid ip ... not in whitelist
```

说明当前出口 IP 不在公众号后台白名单，需要用户先处理，再重试。

### 封面未生效

如果脚本提示未指定封面并退回使用正文首图：

- 检查 front matter 是否有 `cover: cover.png`
- 检查 `cover.png` 是否与 `article.md` 平级
- 必要时重新生成 draft

## 默认行为

除非用户明确要求跳过，否则按以下顺序执行：

1. 创建文章目录
2. 写 `article.md`
3. 讨论并生成图片
4. 补全 front matter
5. 生成预览
6. 创建 draft

当用户明确要求“生成 draft”时，可直接进入草稿流程，不必执行前面的写作和配图步骤。
