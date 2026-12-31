# SkillLab & NoticeHub

两个可以在本机运行的开发项目。**SkillLab** 帮开发者从长日志中找回异常证据，**NoticeHub** 帮科研申报人跟踪截止日期变更。两套系统独立运行。

| 项目 | 主要实现 | 从这里开始 |
|---|---|---|
| [SkillLab](SkillLab) · Python Agent Harness | SQLite 检查点、日志增量回查、AST 调用链追踪、GEPA 策略搜索、LoRA 工具路由 | [运行工作台](SkillLab/QUICKSTART.md) · [增量扩窗](SkillLab/INCREMENTAL.md) |
| [NoticeHub](NoticeHub) · Java 全栈 | Spring Boot、Vue 3、事务发件箱、失败补发、快照分页 | [启动与故障演练](NoticeHub/README.md) · [翻页一致性](NoticeHub/PAGING.md) |

## 第一次运行

在仓库根目录执行下面的命令。仅需 Python 3.12 标准库，不请求模型服务。

~~~sh
python check.py
~~~

脚本会实际运行 36 组成对的扩窗实验，使用保存的记录重算定位率、路由 Macro-F1 和收件箱延迟分位数，并检查分页报告的一致性。重新训练和启动 Java 服务的命令放在各项目目录。

## SkillLab　为什么跨窗口的异常栈不必重复读取？

同一个 Python 异常可能横跨几个日志片段。旧策略每次都从头读取，新策略保存上次读到的位置和末个匹配栈帧，下一次只读新范围。36 组模拟日志均得到相同定位结果，回查各 99 次，扫描量从 **4,416 行降至 2,496 行**。统计从事件索引命中后开始。

[![增量回查与原始栈帧](SkillLab/results/incremental-preview.png)](SkillLab)

| 独立实验 | 对照与限制 |
|---|---|
| [Skill 搜索](SkillLab/results/summary.json) | 30 个留出合成任务完整定位 9→28。工具调用 86→109，较高的定位率需要更多取证 |
| [工具路由](SkillLab/lora/robust_metrics.json) | 54 条英文合成指令上，单用 LoRA 与规则优先的混合方案 Macro-F1 分别为 0.721 和 0.850。混合方案有 12 条需模型参与 |
| [中断恢复](SkillLab/results/checks.json) | 在 2 万行日志任务的 4 个步骤边界模拟中断，重开数据库后均未重跑已完成步骤 |

## NoticeHub　用户翻到第二页时，恰好收到了新通知

首次打开列表记住最大入箱编号，续页按时间和编号定位。新消息单独提示，用户主动刷新时再更新快照。在 25 条时间相同的记录上，分 4 页读取，发布新公告与 12 次续页请求并行时，原快照无遗漏和重复。

[![科研项目订阅与日期变更](NoticeHub/界面预览.png)](NoticeHub)

- [可靠投递](NoticeHub/test-report.json)　12 个客户端重复提交同版公告 120 次，仅写入 1 个版本。另一次补发测试中，24 次补发请求只受理 1 次。
- [首屏读压测](bench)　单机 H2、1,200 条站内信、16 并发、每次返回 10 条。三轮共 238,234 次请求，约 **3,970 req/s，P95 8.49 ms**。该数字仅代表本机读接口。
- [浏览器验证](NoticeHub/paging-report.json)　展开列表后收到新公告，当前阅读位置保持不变。切换用户后，迟到的响应未混入新用户收件箱。

项目使用合成样本和演示账号。代码及测试在 AI 辅助下开发。公开内容包含源代码、复现命令与实验记录，模型权重和运行环境由本地准备。
