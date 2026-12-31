# SkillLab · 从构建日志追到抛错函数

构建日志里常有不同请求的同名错误。只保留首尾可能丢掉真正的异常栈，重复扩大读取范围又会把同一行读好几次。SkillLab 将日志索引、按行取证、Python 源码追踪和任务恢复拆成能逐步检查的操作。

[安装与复现](QUICKSTART.md) · [增量扩窗对照](INCREMENTAL.md) · [策略搜索](evolve.py) · [工具路由](lora/hybrid_route.py) · [返回仓库](../README.md)

![同一异常跨过多个窗口时，工作台逐次展示读取区间、匹配行和回传 Token](results/incremental-preview.png)

## 先复核一次实验

在本目录使用 Python 3.12 执行下面两条命令，只需标准库。第一条重放两种回查策略，并运行 7 组边界检查。第二条从保存的记录复算策略与分类结果。

~~~sh
python bench_incremental.py
python audit.py
~~~

要在浏览器暂停和恢复任务，按[上手说明](QUICKSTART.md)准备分词器，再运行 `python server.py --open`。选择「扩窗对照」，依次运行「按需取证」和「增量扩窗」，观察同一异常栈被取回的过程。

## 三个可独立检查的问题

| 实验 | 控制条件与结果 | 复核入口 |
|---|---|---|
| 读到半段栈帧怎么办 | 保存已读行号与末个有效帧。36 组模拟日志中两组均正确定位全部案例，各执行 99 次回查，扫描行数从 4,416 降到 2,496 | [增量实现](incremental.py) · [逐组明细](results/incremental.json) |
| 哪个 Skill 值得保留 | GEPA 使用失败类型驱动的规则生成候选，验证集按定位成功、调用数、错误数与记录长度做 Pareto 筛选。留出 30 题命中 9→28，工具调用 86→109 | [初始策略](results/seed.md) · [选中策略](results/SKILL.md) · [失败样例](results/test.json) |
| 工具应该由谁选 | 规则唯一匹配时直接分流，歧义请求交给 SmolLM2-135M 的 LoRA 适配器。54 条含编号的英文合成指令上，较单用 LoRA，Macro-F1 从 0.721 提升至 0.850，12 条进入模型 | [训练实现](lora/route.py) · [逐条决策](lora/hybrid_audit.json) |

### 两处容易误读的结果

- **压缩消融**　固定其余策略，仅开关栈帧过滤，两组都正确定位 28/30，工具调用均为 109 次。策略文本与工具记录由 29,147 降至 11,412 Token。60.8% 的降幅只适用于该消融对照。[汇总与消融](results/summary.json)
- **适用范围**　网页运行受控的 Python 异常演示。核心执行器使用结构化 Skill 和只读工具，LoRA 是独立的首步选工具实验。GEPA 搜索期间不更新模型权重。隐含意图子集上，混合路由只选对 4/9，低于单用 LoRA 的 6/9。[路由明细](lora/robust_metrics.json)

### 读代码的顺序

1. [执行器](harness.py) 用 SQLite 记录已完成工具、输入指纹和下一步。日志、代码、策略或任务条件变化时拒用旧进度。[断点验证](check.py) 在 5 步任务的 4 个边界分别重开数据库。
2. [工作台服务](server.py) 接收内置案例和策略选择。[取证逻辑](investigator.py) 保留日志快照和行号，对重复错误或缺失证据停止归因。
3. [离线评测](bench_evidence.py) 从真实 Python 异常对象构造标签，背景日志为模拟数据。16 个正例和 3 个负例与增量扩窗的 36 组样本分开统计。

设计参考包括 [DeerFlow 的工具输出预算机制](https://github.com/bytedance/deer-flow/blob/412e1647b03a8581e39594acaf0bd5fa46454660/backend/packages/harness/deerflow/agents/middlewares/tool_output_budget_middleware.py) 和 [GEPA](https://github.com/gepa-ai/gepa)。固定依赖、模型版本、复现条件与可选 LoRA 训练见 [QUICKSTART.md](QUICKSTART.md)。
