# SkillLab 上手与复现

这个实验室回答三个问题。错误究竟出在哪个函数？日志太长时，怎样在有限的工具预算内找回证据？对明确的工具请求，是否每次都需要模型？

所有命令均从仓库下的 **SkillLab** 目录运行。使用个人实验副本，重新执行会更新结果目录和训练输出。测试使用受控的 Python 异常和合成日志，网页只读取内置案例。

## 第一步　不装依赖，先核对报告

使用 Python 3.12 命令行。若系统将解释器命名为 python3，请相应替换。

~~~sh
python audit.py
~~~

脚本只用标准库。从逐条记录重算完整定位率、工具调用数、异常栈匹配数及工具选择的 Macro-F1。压缩一项通过汇总报告比较。最后显示 OK 表示保存的数据相互一致。这一步不会执行搜索、模型训练或回放。

## 第二步　亲自跑完整的工具链

建议用 CPython 3.12 创建独立环境。

~~~sh
python -m venv .venv
~~~

Windows PowerShell 执行 `.\.venv\Scripts\Activate.ps1`，macOS 或 Linux 执行 `source .venv/bin/activate`。也可直接用虚拟环境中的解释器替换下列命令的 python。

~~~sh
python -m pip install -r requirements.txt
python prepare_model.py
python evolve.py
python check.py
python bench_evidence.py
python audit.py
~~~

准备依赖需要访问 PyPI、GitHub 和 Hugging Face。默认只获取约 2.1 MB 的分词器，不下载模型权重。工具链本地运行，无需 API 密钥。若已备好同一版本的文件，用 `python prepare_model.py --from-dir "模型快照目录" --offline` 导入。脚本按文件长度和 SHA-256 校验，遇到同名但内容不同的文件会停止。

| 步骤 | 打开哪些文件 | 可以亲手查什么 |
|---|---|---|
| 策略选择 | [初版](results/seed.md) · [入选版](results/SKILL.md) · [验证记录](results/validation.json) | 对照错误级别、读取半径、函数追踪和栈帧过滤开关 |
| 逐条对照 | [测试记录](results/test.json) · [汇总](results/summary.json) | 找到 test_00 和 test_01，检查超出窗口及间接调用带来的失败 |
| 检查点 | [检查结果](results/checks.json) · [测试代码](check.py) | 在 2 万行合成日志任务的四处暂停并重开数据库，核对只执行剩余步骤 |
| 长日志回查 | [异常记录](results/evidence-cases.json) · [汇总](results/evidence.json) | 比较固定窗口、按需扩窗、截取首尾与全量读取，对照三个无充分证据的案例 |

评分严格匹配错误事件行、栈帧行、目标函数与源码定义行。参考运行中，初始策略命中 9/30，优化后命中 28/30，工具调用从 86 次增至 109 次。保持优化策略的其他参数不动，开启栈帧过滤后仍命中 28/30，策略文本和序列化工具记录从 29,147 降至 11,412 Token。这个对照只衡量记录长度，不预测 API 费用。受控异常实验另有 16 个正例和 3 个负例，标准库版本以及异常消息中的对象地址会影响行号与 Token 数。

## 第三步　演示一条失败任务

~~~sh
python server.py --open
~~~

浏览器访问 http://127.0.0.1:18769/ 。选择配置文件解析失败，先看只保留首尾内容的结果。改选归档回查模式，勾选暂停并运行，刷新网页后继续任务。跳到第 10001 行，检查报错事件与最终抛错帧的距离。再切换到多处同名异常，观察证据不足时如何停止。按 Ctrl+C 关闭服务。

## 可选　用 CPU 重训 LoRA 并验证混合路由

在同一个已准备好核心依赖的环境继续。安装 PyTorch 需要额外磁盘空间，已有兼容的 CPU 版可直接使用。下载脚本只补齐约 269 MB 的基座权重及配置。离线场景在下方准备模型的命令末尾加 `--from-dir "模型快照目录" --offline`。

~~~sh
python -m pip install -r requirements-lora.txt
python prepare_model.py --lora
python lora/dataset.py
python lora/robust_eval.py --prepare
python lora/route.py
python lora/robust_eval.py
python lora/hybrid_route.py --audit
python audit.py
python lora/hybrid_route.py "Search logs for WRITE_73."
~~~

90 条英文训练指令用于微调 SmolLM2-135M-Instruct 末层 Q、V 投影。模型从日志检索、按行读取、源码定位中选一项。规则用训练集词表先判断，有歧义再交给模型。独立的带编号压力测试中，仅用 LoRA 和混合方案分别答对 39/54 和 46/54，混合方案中有 12 条进入模型。另 54 条去编号指令是配对对照，不计入该分母。隐含意图子集上，混合方案只有 4/9，低于单用 LoRA 的 6/9。

参考训练使用 CPU 和 PyTorch 1.9，公开配置面向较新的 Python 环境。随机初始化、框架版本和浮点实现可能导致重训结果不同。如需保留原报告，请在另一份副本运行。可对照 [路由混淆矩阵](lora/robust_metrics.json) 和 [逐条调用记录](lora/hybrid_audit.json)。

## 实现与来源

- [GEPA 固定版本](https://github.com/gepa-ai/gepa/tree/787d151907eaed16c68385b7e00fefbb2b8cf937) 提供搜索接口。候选改动由本项目的错误分类规则生成，使用 24 个训练任务和 12 个验证任务，筛选结束后才运行另 30 个测试任务。三组共用样本生成逻辑。
- [DeerFlow 工具输出预算机制](https://github.com/bytedance/deer-flow/blob/412e1647b03a8581e39594acaf0bd5fa46454660/backend/packages/harness/deerflow/agents/middlewares/tool_output_budget_middleware.py) 提供设计参考。本项目独立实现按行回查，不需要安装完整 DeerFlow。
- [SmolLM2-135M-Instruct 固定快照](https://huggingface.co/HuggingFaceTB/SmolLM2-135M-Instruct/tree/12fd25f77366fa6b3b4b768ec3050bf629380bac) 提供 tokenizer.json、config.json 和 model.safetensors。基座和训练出的适配器均在本机准备。
