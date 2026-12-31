# NoticeHub · 科研公告订阅与变更通知

申报人需要知道截止日期从哪天变成哪天。发布者需要判断谁应该收到通知、哪次投递失败、补发是否真的送达。项目以 Java 17、Spring Boot 3、Spring JDBC、H2、Quartz 和 Vue 3 实现这两条流程。

[服务端](src/cn/notice/Hub.java) · [Vue 页面](web/main.js) · [分页实验](PAGING.md) · [压测与原始样本](../bench) · [返回仓库](../README.md)

![订阅项目，查看延期前后的日期](界面预览.png)

## 在本机试用

在本目录执行，准备 JDK 17 及以上和 Python 3.12。首次运行从 Maven Central 获取依赖并对照 [SHA-256 清单](jar-sha256.txt) 校验。

~~~powershell
python fetch_lib.py
.\run.cmd
~~~

macOS 或 Linux 在获取依赖后运行以下命令。

~~~sh
mkdir -p build
javac -parameters --release 17 -encoding UTF-8 -cp 'lib/*' -d build src/cn/notice/Hub.java
java -Dfile.encoding=UTF-8 -cp 'build:lib/*' cn.notice.Hub
~~~

在浏览器打开 http://127.0.0.1:18762/ ，按 Ctrl+C 停止服务。默认只绑定本机，数据保存在 data 目录。演示账号用于切换视图，未实现身份认证，请使用模拟数据。

1. 林同学订阅「青年科研种子基金」。发布一版公告，在收件箱核对日期。下一版改动截止日期，观察新旧日期对照。
2. 再次提交相同版本和内容，不会重复发信。同一版本改内容会返回 409。只增加版本号、标题和日期都不变时仍记录版本，跳过通知。
3. 进入「投递管理」，点「模拟投递失败」。观察五次失败，点「人工补发」，等到状态变成「补发已送达」，回收件箱检查唯一一条演练消息。

![受控事务回滚五次后可人工补发](投递管理预览.png)

## 设计取舍与测试

| 问题 | 处理方式 | 本地验证 |
|---|---|---|
| 订阅和发布同时发生 | 发布和订阅修改共用项目行锁。同一事务保存公告和当时的投递名单 | 12 个客户端提交 120 次同版公告，只新增 1 个版本。发布后加入的用户未收到历史消息 |
| 服务重启或入箱失败 | 持久化 Outbox，Quartz 定时扫描，失败后指数退避。收件箱以用户、项目、版本为联合主键 | 强制结束 JVM 再启动，注入两次事务回滚。原有 3 人各收 1 条 |
| 旧补发请求晚到 | 条件更新同时检查失败状态、任务标识、当前轮次。202 表示重新入队，送达状态另查 | 24 次补发受理 1 次，23 次返回 409，最终入箱 1 条。旧轮次再次提交也返回 409 |
| 新消息打乱翻页 | 首屏固定入箱编号上界，按入箱时间和编号复合排序。Vue 保留已展开的列表，切换用户后丢弃迟到响应 | 25 条同毫秒记录分 4 页无漏重，12 次并发续页遇到新发布后快照保持稳定，刷新得到第 26 条 |

项目内的锁会串行化同一热门项目的写入，事务时长随订阅人数增加。分页依赖单机按序提交、只追加的收件箱。外部邮件投递不能与本站数据库共享同一事务。演示只验证站内信。

## 运行回归

下列命令需先完成依赖准备。浏览器验证使用 Node.js、Playwright 和已安装的 Microsoft Edge。脚本另建临时数据库。

~~~sh
python verify.py
npm install --no-save --no-package-lock playwright
node test/web.cjs
node test/paging.cjs
python ../bench/inbox.py
~~~

[并发与故障注入](test-report.json) · [13 项交互验证](浏览器验证.json) · [分页与切换用户](paging-report.json) · [首屏读压测](../bench/first-page.json)

Vue 生产构建随项目提供，见 [Vue 许可证](web/vue-LICENSE.txt)。
