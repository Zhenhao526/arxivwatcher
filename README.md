# arXiv Watcher

一个轻量的本地 arXiv 论文雷达。它可以按你配置的小领域定时抓取最近论文，按“所有作者引用量之和”排序，生成前 N 篇报告，并提供一个本地可视化面板用于即时搜索和生成每日任务模板。

## 功能

- 从 arXiv API 获取指定领域最近 `24h / 7d / 30d` 的论文。
- 用 arXiv 分类和关键词定义小领域，支持内置预设和自定义领域。
- 优先用 Semantic Scholar 查询作者引用量，必要时用 OpenAlex 作者搜索回退。
- 按每篇论文所有作者引用量之和排序，展示前 `5 / 10 / 20` 篇。
- 生成 Markdown 报告，并在 Dashboard 中以 HTML 新标签页打开。
- 支持生成 macOS `launchd` 定时任务模板，例如每天上午 10 点自动跑一次。
- 按需对某篇论文下载 PDF、抽取正文，并生成总结素材；配置 OpenAI API key 后可直接生成中文总结。

> arXiv 本身不提供作者引用量。这里的排序来自 Semantic Scholar / OpenAlex 的作者指标，是一个实用优先级信号，不是严格作者消歧或论文质量判断。

## 环境

- Python 3.9+
- 必需依赖：无，标准库即可运行抓取、排序、报告和 Dashboard
- 可选依赖：`pypdf`，用于更稳地抽取 PDF 文本
- 可选环境变量：
  - `S2_API_KEY`：Semantic Scholar API key，提高稳定性和限额
  - `OPENAI_API_KEY`：用于 `summarize` 命令生成中文总结
  - `OPENAI_MODEL`：覆盖总结模型

安装可选 PDF 解析库：

```bash
python3 -m pip install pypdf
```

## 快速开始

```bash
git clone https://github.com/Zhenhao526/arxivwatcher.git
cd arxivwatcher
python3 -B dashboard_server.py --host 127.0.0.1 --port 8765
```

打开：

```text
http://127.0.0.1:8765/
```

Dashboard 里可以做两件事：

- **每日推送**：选择领域、时间、窗口和数量，生成 macOS `launchd` 模板。
- **即时搜索**：选择领域、数量 `5/10/20`、时间窗口 `24h/7d/30d`，也可以输入额外关键词，按作者引用量总和排序展示。

报告链接、arXiv 链接和 PDF 链接都会在新标签页打开，避免离开当前可视化结果。

## 命令行使用

抓取 DFT 领域近 24 小时论文并输出前 10 篇：

```bash
python3 -B arxiv_watcher.py run --config config.dft.toml --since-hours 24 --top-n 10
```

抓取 OFDFT 领域近 7 天论文并输出前 20 篇：

```bash
python3 -B arxiv_watcher.py run --config config.ofdft.toml --since-hours 168 --top-n 20
```

对某篇论文按需生成总结素材或总结：

```bash
python3 -B arxiv_watcher.py summarize 2607.01234 --config config.dft.toml
```

没有 `OPENAI_API_KEY` 时，总结命令会生成一个可直接交给 Codex/ChatGPT 的总结 prompt；有 key 时会调用 OpenAI Responses API 生成中文总结。

## 领域配置

每个领域是一个 TOML 配置文件，例如：

```toml
[run]
since_hours = 24
top_n = 10
max_results_per_category = 250
exclude_previously_reported = true
data_dir = "data_dft"
report_dir = "reports_dft"
timezone = "Asia/Shanghai"

[[topics]]
name = "dft"
enabled = true
categories = ["physics.chem-ph", "physics.comp-ph", "cond-mat.mtrl-sci"]
include_keywords = ["density functional theory", "dft", "kohn-sham"]
exclude_keywords = ["discrete fourier transform"]
min_keyword_matches = 1
```

建议：

- `categories` 用来高召回抓取 arXiv 分类。
- `include_keywords` 用来把大类缩小到你真正关心的小方向。
- `exclude_keywords` 用来排除同缩写、同名但无关的方向。
- `min_keyword_matches = 0` 可以只按 arXiv 分类抓取，不做关键词过滤。

当前内置预设包括：

- `config.dft.toml`
- `config.ofdft.toml`
- `config.electronic-structure.toml`
- `config.quantum-chemistry.toml`
- `config.materials-ml.toml`
- `config.catalysis.toml`
- `config.battery-materials.toml`
- `config.robot-learning.toml`
- `config.llm-agents.toml`

在 Dashboard 的“自定义领域”里创建的新领域会保存为 `config.custom-*.toml`，之后也会出现在领域下拉框里。

## 每日定时运行

最方便的方式是在 Dashboard 里选择领域和时间，然后点击“生成任务模板”。它会在 `examples/generated/` 下生成一个适配当前机器路径的 `.plist`。

macOS 安装示例：

```bash
mkdir -p ~/Library/LaunchAgents
cp examples/generated/com.local.arxiv-watcher.config-dft.plist ~/Library/LaunchAgents/
launchctl load ~/Library/LaunchAgents/com.local.arxiv-watcher.config-dft.plist
```

如果不使用 Dashboard，也可以参考 `examples/com.local.arxiv-watcher.plist`，把里面的 `/ABSOLUTE/PATH/TO/arxivwatcher` 改成仓库的实际绝对路径。

cron 示例：

```cron
0 10 * * * cd /ABSOLUTE/PATH/TO/arxivwatcher && /usr/bin/python3 -B arxiv_watcher.py run --config config.dft.toml --since-hours 24 --top-n 10
```

## 输出目录

这些目录是本地运行产物，默认已被 `.gitignore` 排除：

- `data*/watcher.sqlite3`：论文、作者指标和已报告记录缓存
- `reports*/*.md`：每次抓取生成的报告
- `reports*/summaries/*.md`：按需生成的论文总结或总结 prompt
- `data*/pdfs/*.pdf`：按需下载的 PDF
- `logs/`：定时任务日志
- `examples/generated/`：Dashboard 生成的本机 launchd 模板

## 排序指标

默认排序分数：

```text
paper_author_citations = sum(author citationCount/cited_by_count for all authors)
```

同分时按论文发布时间倒序。

这个指标会偏向高引用作者或成熟团队，适合先快速捕捉“可能值得读”的新论文。后续可以继续加入主题相关性、代码链接、摘要 novelty、机构白名单、人工反馈等指标。
