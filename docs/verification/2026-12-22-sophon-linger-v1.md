# Linger 第一版优化验证记录

对应 `docs/plans/2026-12-22-sophon-linger-v1.md`。按 A 至 G 执行。Sophon Mind 仅读取本地源码，未启动该服务。Linger 在当前工作树和临时数据目录验证，不写入正式资料库。

| 步骤 | 交付与验证 | 边界 |
|---|---|---|
| A | 任务完成、动态、运行次数、关联和审计同事务。`test_job_receipts.py` 覆盖关联处异常、两次启动恢复、旧轮次、静默、产物失败和巡检失败。首批相关测试 31 项，后补巡检回归 | 不回填历史缺失关联，不保证外部服务恰好执行一次 |
| B | 索引构建暂停与查询阻断分开。检索、向量和精排专项 23 项。首次维度变化测试因阻断后不再直接建库而失败，增加阻断断言并显式走继续索引路径后复跑通过 | 单批坏数据暂停后续建库，有效旧向量可查。鉴权、额度、维度变化等需核对后恢复 |
| C | 研究报告与输入清单同事务。专项 22 项，覆盖多期研究、完整链接、同一地址不同摘录、历史版本与清单写入中断 | 比较的是已成功交付的研究摘录。链接标记不证明观点真实，手工编辑版本不推断来源 |
| D | 按 URL 和新摘录摘要去重，动态核对受影响集合。专项 11 项并用浏览器验证查看、核对和恢复 | 仅对未取消、未归档的持续研究生效。打开收件箱时查看，不单独联网或推送 |
| E | 普通对话操作号、输入冲突校验、单次审批、同事务提交、文件待核与只读对照。首批专项 52 项，集成阶段补充重复提交和旧版备份 | 重新提出请求会分配新操作号。文件核对只比较当前内容，不证明写入者，不自动重写 |
| F | 固定样例测试聊天、工具、结构化输出、向量维度与精排格式。专项 33 项。校验旧目标结果失效，工具调用不实际执行 | 每档案每能力保留最近一次检查，连接失败不一定代表协议不支持。模拟结果不能说明真实模型质量 |
| G | pytest 全量 212 项通过，用时 139.26 秒，1 条 OpenTelemetry 弃用警告。五组 Chrome 场景、变更 Python 文件 Ruff、JS 语法、`git diff --check` 通过。运行时注册的 147 个 HTTP/WS 方法路径与测例附录一致，340 个用例编号唯一 | 各专项有交集，不累加为总数。340 条为测例清单，未逐条人工执行。未执行真实供应商、生产重启或长时压力验收 |

## 复核命令

```bash
.venv/bin/python -m pytest -q -ra
out="$(mktemp -d /tmp/linger-v1.XXXXXX)"
for t in model_roles rerank feed journey execution; do
  PYTHONPATH=. .venv/bin/python "tests/${t}_browser.py" "$out/$t" || exit 1
done
ruff check app.py agent.py budget.py jobs.py core/{report_sources,receipts,capabilities,conversation,model_roles,execution,workflows}.py memory/{rerank,embeddings}.py host_metrics.py maintenance.py recall.py stage3.py storage.py studio.py tests/test_{action_receipts,job_receipts,embeddings,execution,capabilities,report_sources}.py tests/{model_roles,rerank}_browser.py
for f in web/{main,model-roles,feed,studio}.js; do node --check "$f" || exit 1; done
git diff --check
```

## 交付状态

尚未重启已运行的 Linger 实例。新版界面通过 `/api/home` 的 `features` 判断服务端支持，旧进程未加载新版接口时不请求新增功能。上线前应确认没有正在执行的对话、后台及推荐任务，保存与代码相匹配的完整私有数据副本。新表由应用启动时创建。旧逻辑备份可不包含四张新增表，恢复时不继承能力测试结论。
