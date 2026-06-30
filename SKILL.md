---
name: obsidian-to-wechat
description: 将 Obsidian 笔记转化为微信公众号文章。输入笔记标题，通过 Obsidian Skill / CLI 定位笔记，生成微信排版预览，并创建公众号草稿。触发词：发布笔记、发公众号、公众号草稿、preview、draft、发布到公众号。
agent_created: true
---

# Obsidian → 微信公众号

## 概述

输入一篇 Obsidian 笔记的标题，自动完成：找到笔记 → 生成微信排版预览 → 创建公众号草稿。

## 环境

- Python: 系统 `python3`，在 `scripts/venv` 下创建虚拟环境
- 依赖安装: `scripts/venv/bin/pip install -r scripts/requirements.txt`
- 首次使用需创建 venv: `python3 -m venv scripts/venv`
- 公众号配置: `scripts/config.json`（含 `app_id`、`app_secret`、`default_author`）
- Obsidian CLI: `obsidian`（已安装于 `/usr/local/bin/obsidian`）

## 工作流

### 第一步：找到笔记

用 Obsidian CLI 搜索笔记文件名：

```bash
obsidian search query="笔记标题"
```

返回匹配的 `.md` 文件名（相对路径）。同时获取 vault 根路径：

```bash
obsidian vault path
```

拼接得到完整路径：`VAULT_PATH + "/" + 文件名`。

如果有多条匹配结果，用第一条最相关的。

### 第二步：生成预览

```bash
python3 scripts/md2wechat.py preview 笔记完整路径 -o /tmp/preview.html
```

不需要 API 凭证。输出为独立 HTML，模拟微信手机端阅读宽度。
用 `present_files` 把预览 HTML 展示给用户确认。

### 第三步：创建草稿（用户确认预览后执行）

```bash
python3 scripts/md2wechat.py draft 笔记完整路径 --config scripts/config.json
```

上传所有图片到微信素材库、处理封面图、创建草稿。
可选参数：`--cover 封面图路径`、`--author "作者名"`。

### 第四步：发布（需用户明确确认）

```bash
python3 scripts/md2wechat.py publish 笔记完整路径 --config scripts/config.json
```

创建草稿并立即提交发布。发布前必须让用户确认。

## Front Matter

笔记中的 YAML front matter 会被读取：

```yaml
---
title: 文章标题
author: 作者
cover: 封面图.jpg
digest: 自定义摘要
content_source_url: https://example.com
need_open_comment: 1
---
```

- `title`: 覆盖自动提取的标题
- `author`: 覆盖 `config.json` 中的 `default_author`
- `cover`: 封面图（相对于笔记目录的路径或绝对路径）
- `digest`: 自定义摘要（不填则自动从前文截取）

## Obsidian 语法处理

- `![[图片.png]]` 嵌入语法会自动转为标准 Markdown 图片
- 本地图片相对于笔记所在目录解析
- `[[内部链接]]` 会以纯文本形式出现，发布前需手动处理

## 限制

- 标题 ≤ 64 字节（UTF-8）
- 摘要 ≤ 64 字节（UTF-8）
- 内容图片自动压缩到 1 MB 以内
- 封面图自动压缩到 10 MB 以内
