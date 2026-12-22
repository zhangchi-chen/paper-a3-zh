# 英文论文的 A3 中文译注

`paper-a3-zh` 是一个 Codex Skill。给它一篇英文论文 PDF，它会按阅读顺序逐页编写中文译注，生成横向 A3 对照版和可编辑的 Markdown 译注。

**左侧保留原页，右侧解释原文。** 页边编号将两侧对应起来。每个定义、定理、引理和图表单独说明。证明按推理步骤展开，交代条件、关键公式和前后联系。译注过长时，下一张 A3 会重复对应的原页。

## 安装

需要 Git、Python 3.10 或更新版本和 Codex。在本地 Python 环境中安装依赖，再把仓库克隆到 Codex 的技能目录。若设置了 `CODEX_HOME`，请改用该目录下的 `skills/paper-a3-zh`。

```sh
python -m pip install "PyMuPDF>=1.26" "matplotlib>=3.8"
git clone https://github.com/zhangchi-chen/paper-a3-zh.git ~/.codex/skills/paper-a3-zh
```

重新启动 Codex，提供英文 PDF 并调用 `$paper-a3-zh`。可指定读者背景和希望展开的部分。默认覆盖全文。

## 交付与核对

- `reading-a3-zh.pdf` 包含对照页、按原页组织的书签和译注中的页间跳转。
- `notes.md` 按原页汇集译注。修订排版时编辑工作目录中的 `notes.json`。
- Codex 负责阅读、撰写和复核。排版脚本在本机运行，检查底本指纹、页序、已登记对象和链接。扫描页和复杂公式需要对照原图核读，行内公式支持 MathText 语法。

[译注与排版流程](SKILL.md)
