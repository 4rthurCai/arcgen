# 泛化基准

这三份开发基准在第一次调用智能体生成应用之前固定需求和验收用例，用来检验登录注册样例之外的行为。它们不是网站隐藏测试，也不是独立留出的最终评测集；开发者可以查看它们，但不能把其中的领域数据或文字写进通用智能体。整个目录通过 `export-ignore` 排除于上传 zip。

| 目录 | 场景数 | 主要行为 |
|---|---:|---|
| catalog-filter | 4 | 搜索、分类 AND 筛选、空结果、清除、刷新保留筛选 |
| order-details | 4 | 列表与详情关联、数量金额、深链接、未知 ID |
| profile-preferences | 4 | 单选组与 checkbox、持久化、trim、验证失败不部分写入 |

每个目录包含 `requirements.yaml`、`reference/layout.png`、`tests/*.spec.ts` 和 `seed.py`。需求沿用上游树格式，页面文字、路径和数据均在需求中明确给出；PNG 是低保真布局图，文字需求优先。`render_references.py` 可用仓库 Python 环境重新生成这些图。

初始数据由需求明确要求应用幂等初始化，所以播种脚本刻意为空。若生成应用漏了数据，验收应失败，不能通过测试播种替它补齐。个人偏好测试通过公开 UI 恢复默认值，各场景结束都保存默认配置；整个验收使用一个新数据库、单 worker、零重试。目录和订单只读，无状态清理。

## 生成与验收

只有 `requirements.yaml` 和 `reference/` 应传给生成器；测试和播种脚本留在仓库，避免模型读到验收答案。先用下面的复制命令创建独立输入：

```bash
mkdir -p outputs/benchmarks/catalog-filter-input
cp benchmarks/catalog-filter/requirements.yaml outputs/benchmarks/catalog-filter-input/
cp -R benchmarks/catalog-filter/reference outputs/benchmarks/catalog-filter-input/
```

付费生成须遵守每轮预算，下面不是自动执行授权。命令前缀遵循 AGENTS.md 的 Node 24 与去代理要求。

```bash
# PAID: run at most one full compilation per round.
uv run main.py outputs/benchmarks/catalog-filter-input --output-dir outputs/benchmarks/catalog-filter-run1

# No model calls; installs/builds and runs a browser against a fresh database.
uv run python scripts/evaluate.py \
  --app outputs/benchmarks/catalog-filter-run1 \
  --tests benchmarks/catalog-filter/tests \
  --seed benchmarks/catalog-filter/seed.py \
  --report outputs/benchmarks/catalog-filter-run1-evaluation.json
```

其他基准替换路径名即可。后续把输入/测试提交 SHA、模型、生成次数、验收次数、费用统计、失败归因写进 LOG。生成次数与对同一产物的验收次数必须分开；没有生成应用时不填通过率。第一次生成后不能为迁就产物修改用例，真实的测试错误须说明理由并单独提交。

## 当前验证边界

Round 6 固定基准并完成静态检查。Round 7 对 catalog-filter 完整生成一次，内部流水线 GREEN，但独立验收 0/4，暴露生产初始化缺失；给同一产物手动调用公开播种 API 的对照为 3/4，剩余项揭示提示元素被移除时 `not.toHaveText` 的测试错误。

Round 8 仅修正该断言为不存在带精确错误文本的可访问 status 元素，其余断言和需求不变。原样空播种复验仍为 0/4；播种诊断对照为 4/4。这不是智能体修复，也不能将人为补数据后的数字记为基准通过。四项真实浏览器断言检查确认移除、空 status、不同 status 文本可通过，残留错误消息会失败。Round 6 原测试哈希与 Round 7 原失败结果保留；修正理由和新哈希见 LOG Round 8 及对应摘要。

Round 9 在产物副本手动标注初始化声明并验证通用接线。Round 10 随后用模型自动重跑 API 设计及受影响的后端/交互阶段，不再手工标注或补业务代码，空 seed 验收通过；详细数字见 LOG 和 `docs/results/round10-auto-startup.json`。订单与偏好基准尚未生成；目录基准只有一次原始完整生成和一次受影响阶段的增量生成，不能把复用产物的多次验收当成独立生成稳定性。
