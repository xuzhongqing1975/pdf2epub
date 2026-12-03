# pdf2epub

把「有文字层的 PDF」转成可读的 EPUB：还原段落、章节、注释，并修复 PDF 文字层最常见的两种损坏——

- 词被拆开：`decision making` → `decisionmaking`
- 词被拆成两半：`universities` → `uni versities`

## 依赖（这台 Mac 已装）

- macOS（用到系统自带的拼写检查 NSSpellChecker）
- `pdftotext` / `pdfinfo`（poppler）
- `pandoc`
- `swiftc`（Xcode Command Line Tools）

## 用法

先看它识别出的结构（只读，不改文件）：

```bash
python3 pdf2epub.py 书.pdf --detect-only
```

直接转：

```bash
python3 pdf2epub.py 书.pdf -o 书.epub
```

章节标题被 OCR 弄花了、或页码识别错，就把结构存成配置改一遍再转：

```bash
python3 pdf2epub.py 书.pdf --detect-only --emit-config 我的书.json
# 编辑 我的书.json 里的 title / author / chapters / parts / front_sections
python3 pdf2epub.py 书.pdf -o 书.epub --config 我的书.json
```

`examples/knowledge-and-decisions.json` 是一份改好的样板。

## 它怎么判断

1. `pdftotext -bbox-layout` 取出每个文字块的坐标和字号。
2. 大字号块 = 章节标题；单独一块 `Part I` = 分部；`Chapter N` = 章标记。
3. 文字块 = 段落；跨页时看句末标点和上一行是否排满，判断是不是同一段。
4. `gluefix.py` 用系统拼写检查把粘连词拆开、修明显错字（`existense` → `existence`）。

## 已知边界

- 只适合**有文字层**的 PDF。扫描件要先 OCR（另一套流程）。
- 原书的斜体、加粗会丢（文字层没有样式信息）。
- 印刷版索引不放进 EPUB（页码对不上，放了反而误导）。
- 原扫描本身错字多时，人名、生僻词仍可能有错。
- 只支持 macOS。

## 目录

```
pdf2epub.py      主脚本
gluefix.py       粘连词 / 错字修复
swift/           两个调用系统拼写检查的小工具（首次运行自动编译）
examples/        样板配置
```
