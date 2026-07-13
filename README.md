# arXiv Watcher

一个面向 Codex 的可视化论文雷达。确定性程序负责 arXiv 抓取、时间过滤、缓存、去重和 PDF 文本抽取；`$arxiv-paper-radar` Skill 负责阅读全文、比较相关工作、评估证据与创新性，并把结构化结果展示在本地 Dashboard。

## 核心能力

- 获取指定领域最近 `24h / 7d / 30d` 的 arXiv 论文。
- 使用 arXiv 分类、包含词、排除词和自定义查询构建高召回候选集。
- 生成最多 30 篇的 Agent 评审池，只对较强候选下载和阅读正文。
- 按相关性、证据、创新性、潜在影响、可复现性、作者弱先验和早期信号评分。
- 显示推荐理由、主要疑点、评审依据和置信度，不把候选分伪装成论文质量。
- 在 Dashboard 中收藏、标记已读或隐藏论文；报告、arXiv 和 PDF 均在新标签打开。
- 配合 Codex Scheduled Tasks 每天运行同一研究流程。

## 安装为 Codex 插件

将 GitHub 仓库添加为插件 Marketplace：

```bash
codex plugin marketplace add Zhenhao526/arxivwatcher --ref main
```

重启 ChatGPT 桌面应用，在 Plugins 中选择 `Zhenhao arXiv Tools`，安装 `arxiv-watcher`。新建一个任务后可直接使用：

```text
Use $arxiv-paper-radar to review the latest DFT papers from the last 24 hours and return the top 10.
```

中文请求同样可以触发 Skill，例如：

```text
使用 $arxiv-paper-radar 搜索近 7 天的 OFDFT 论文，阅读全文后给出最值得阅读的 10 篇。
```

插件定义位于 [`.codex-plugin/plugin.json`](.codex-plugin/plugin.json)，研究流程位于 [`skills/arxiv-paper-radar/`](skills/arxiv-paper-radar/)。

## 独立运行 Dashboard

```bash
git clone https://github.com/Zhenhao526/arxivwatcher.git
cd arxivwatcher
python3 -B dashboard_server.py --host 127.0.0.1 --port 8765
```

打开 `http://127.0.0.1:8765/`。项目要求 Python 3.9+，抓取、缓存、报告和 Dashboard 只使用标准库。

可选安装 `pypdf`，提高没有 `pdftotext` 时的 PDF 抽取成功率：

```bash
python3 -m pip install pypdf
```

可选环境变量：

- `S2_API_KEY`：提高 Semantic Scholar 作者查询的稳定性。
- `OPENAI_API_KEY`：仅供旧的独立 `summarize` 命令使用；通过 Codex Skill 阅读论文不需要再次配置它。
- `OPENAI_MODEL`：覆盖独立总结命令使用的模型。

## Agent 工作流

Skill 按以下顺序工作：

1. 收集候选论文并生成机器可读 JSON。
2. 从标题和摘要快速筛选评审池。
3. 下载 PDF，必要时回退到 arXiv HTML。
4. 阅读核心方法、实验、基线、限制和相关工作。
5. 写入并校验结构化评审 JSON。
6. 按内容评分生成最终 Top N 报告。

为保证交互速度，Dashboard 搜索只使用已有作者指标缓存；Skill 的完整评审流程会按需刷新外部作者数据。作者先验始终只占最终评分的 5%。

评分权重：

```text
30% 个人/领域相关性
20% 证据与方法可靠性
15% 实质创新性
15% 潜在影响
10% 可复现性
 5% 作者相关领域弱先验
 5% 早期外部信号
```

总分由校验程序根据固定权重计算。作者历史引用使用对数缩放、只取前两位高值并封顶，因此不会因为作者数量增加而线性膨胀。

## 每日定时评审

在 Dashboard 左侧选择领域、时间、窗口和数量，点击“生成定时任务”，复制生成的 Codex 提示。然后在 Codex/ChatGPT 桌面应用中创建 Scheduled Task。

例如每天上午 10 点运行：

```text
Use $arxiv-paper-radar every day at 10:00 Asia/Shanghai. Review papers from config.dft.toml published in the last 24 hours. Build a candidate pool, read the strongest papers, save validated reviews, and return the top 10 with basic information, reasons, concerns, and confidence. Keep detailed summaries available on demand.
```

Dashboard 仍会生成 macOS `launchd` 模板作为仅抓取元数据的备用方案；完整的论文阅读与判断应由 Codex Scheduled Task 执行。

## 命令行

生成 20 篇 DFT 候选集：

```bash
python3 arxiv_watcher.py collect --config config.dft.toml --since-hours 24 --top-n 20
```

为一篇论文生成全文评审包：

```bash
python3 arxiv_watcher.py packet 2607.01234 --config config.dft.toml
```

校验并保存 Agent 评审：

```bash
python3 arxiv_watcher.py record-review 2607.01234 \
  --config config.dft.toml \
  --input review-draft.json
```

从候选集生成最终报告：

```bash
python3 arxiv_watcher.py finalize \
  --candidates .arxiv-watcher/candidates/2026-07-13_100000_config.dft.json \
  --top-n 10
```

原有的元数据报告命令仍然可用：

```bash
python3 arxiv_watcher.py run --config config.ofdft.toml --since-hours 168 --top-n 10
```

## 领域配置

领域使用 TOML 文件定义：

```toml
[run]
since_hours = 24
top_n = 10
max_results_per_category = 250
data_dir = "data_dft"
report_dir = "reports_dft"

[[topics]]
name = "dft"
enabled = true
categories = ["physics.chem-ph", "physics.comp-ph", "cond-mat.mtrl-sci"]
include_keywords = ["density functional theory", "dft", "kohn-sham", "ofdft"]
exclude_keywords = ["discrete fourier transform"]
min_keyword_matches = 1
```

内置 DFT、OFDFT、电子结构、量子化学、材料机器学习、催化、电池材料、机器人学习和 LLM Agents 等预设。Dashboard 中创建的自定义领域会保存为 `config.custom-*.toml`。

## 本地数据

以下运行产物默认被 Git 忽略：

- `.arxiv-watcher/candidates/`：候选集。
- `.arxiv-watcher/packets/`：全文评审包。
- `.arxiv-watcher/reviews/`：结构化 Agent 评审。
- `.arxiv-watcher/feedback.json`：收藏、已读和隐藏状态。
- `data*/`：论文元数据、作者指标和 PDF 缓存。
- `reports*/`：候选报告和 Agent 报告。
- `logs/`、`examples/generated/`：定时任务运行产物。

这些文件不会随 Git 推送；跨设备迁移配置和插件代码时保持仓库干净，若需要同步个人阅读状态，可单独备份 `.arxiv-watcher/`。

## 测试

```bash
python3 -m unittest discover -s tests -v
python3 -m py_compile arxiv_watcher.py dashboard_server.py
node --check web/app.js
```

Lucide 图标库以固定版本内置在 `web/` 中，许可证见 `web/lucide.LICENSE`。项目本身采用 MIT License。
