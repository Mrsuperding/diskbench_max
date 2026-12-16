# 修复混合读写 write 方向 P99=0 的 Bug

## 问题描述

在 FIO 2.x 混合读写（randrw）场景下，write 方向的 P99/P999/P9999 值为 0，而 read 方向正常。

## 根因分析

`latency_parser.py` 的 `_split_directions` 方法中，对最后一个方向（write）的截断逻辑有问题：

```python
# 旧正则
end_match = re.search(r'^\s+lat \(\w+\)\s*:', text, re.MULTILINE)
```

这个正则匹配到了 write 段内部的 **IO latency 行**，而不是预期的 **汇总分布行**。

### FIO 2.x write 段结构

```
write: io=..., bw=..., iops=...
  slat (usec): min=..., max=..., avg=...
  clat (usec): min=..., max=..., avg=...         ← clat 统计行
   lat (usec): min=..., max=..., avg=...          ← IO latency 行（旧正则误匹配这里！）
  clat percentiles (usec):                        ← percentile 在这之后
   | 99.00th=[  876], 99.90th=[ 1368]
  bw (KB  /s): min=..., max=...
lat (usec) : 250=4.18%, 500=44.50%               ← 汇总分布行（应该在这里截断）
```

### 两种 lat 行的区别

| 类型 | 格式 | 特征 |
|------|------|------|
| IO latency 行 | `     lat (usec): min=..., max=..., avg=...` | 包含 min/max/avg，无百分比 |
| 汇总分布行 | `    lat (usec) : 250=4.18%, 500=44.50%` | 包含百分比分布，有 `%` 符号 |

## 修复方案

修改正则表达式，只匹配包含百分比的汇总分布行：

```python
# 新正则
end_match = re.search(r'^\s+lat \(\w+\)\s*:.*\d+\.\d+%', text, re.MULTILINE)
```

**匹配逻辑**：
- `^\s+lat \(\w+\)\s*:` - 匹配 `lat (usec):` 或 `lat (msec):` 开头
- `.*\d+\.\d+%` - 确保行中包含百分比数字（如 `4.18%`）

**效果**：
- `"lat (usec): min=510, max=1383, avg=656.47"` → 不匹配（无百分比）
- `"lat (usec) : 250=4.18%, 500=44.50%"` → 匹配（有百分比）

---

## 改动文件

### services/latency_parser.py

```diff
-                # 找到 "lat (usec) :" 或 "lat (msec) :" 汇总行（不是 clat 行）作为结束
-                # 这一行是总体 latency 分布，在 write 之后
-                end_match = re.search(r'^\s+lat \(\w+\)\s*:', text, re.MULTILINE)
+                # 找到 "lat (usec) :" 或 "lat (msec) :" 汇总行（包含百分比分布）作为结束
+                # 区分两种 lat 行：
+                #   IO latency 行: "     lat (usec): min=..., max=..., avg=..."  无百分比
+                #   汇总分布行:    "    lat (usec) : 250=4.18%, 500=44.50%"      有百分比 %
+                end_match = re.search(r'^\s+lat \(\w+\)\s*:.*\d+\.\d+%', text, re.MULTILINE)
```

---

## 验证结果

### Direct 模式测试（4k_randrw_qd1）

```
[DEBUG] 方向 read: {'iops': 833.0, 'bw': 3.2552734375, 'lat_avg': 450.46, 'lat_p99': 2008.0, 'lat_p999': 13248.0, 'lat_p9999': 13248.0, 'lat_max': 13300.0}
[DEBUG] 方向 write: {'iops': 749.0, 'bw': 2.91806640625, 'lat_avg': 806.02, 'lat_p99': 2008.0, 'lat_p999': 21376.0, 'lat_p9999': 21376.0, 'lat_max': 21256.0}
    [OK] 通过 (10 秒, 最大差异 0.000%)
```

**修复前**：write 方向 `lat_p99=0`

**修复后**：write 方向 `lat_p99=2008.0, lat_p999=21376.0, lat_p9999=21376.0`

### Smoke 测试

```
总计: 1 | 通过: 1 | 失败: 0 | 跳过: 0
结果: [OK] PASS
```

---

## 验证结论

- Bug 已修复，write 方向的 percentile 数据正确解析
- Direct 模式测试通过，最大差异 0.000%
- Smoke 测试通过，6 个页面正常

---

## 遗留风险

无

---

## 后续建议

1. 可考虑增加单元测试覆盖此场景
2. 可考虑对 FIO 3.x 格式也做类似验证
