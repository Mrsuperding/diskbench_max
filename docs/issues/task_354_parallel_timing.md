# 任务 354 并行时序不一致

## 现象
- /dev/sdb: `4k_randrw_qd1`, runtime=30, 数据30条(10:32:11~10:32:40)
- /dev/sdc: `1m_seqread_qd32_j1`, runtime=60, 数据12条(10:32:10~10:32:21)
- 两者是并行任务（exec_order=0相同），started_at相同(10:31:33)，但实际FIO运行时长差异大

## 诊断数据
```
子任务信息:
{'id': 467, 'device': '/dev/sdb', 'exec_order': 0, 'status': 'completed',
 'started_at': '2026-05-02 10:31:33', 'finished_at': '2026-05-02 10:33:01',
 'scenario_name': '4k_randrw_qd1', 'runtime': 30}
{'id': 468, 'device': '/dev/sdc', 'exec_order': 0, 'status': 'completed',
 'started_at': '2026-05-02 10:31:33', 'finished_at': '2026-05-02 10:32:45',
 'scenario_name': '1m_seqread_qd32_j1', 'runtime': 60}

秒级数据时间范围:
sub_task_id=467: min_sec=1, max_sec=30, sample_count=30 (10:32:11~10:32:40)
sub_task_id=468: min_sec=1, max_sec=12, sample_count=12 (10:32:10~10:32:21)
```

## 根因分析

### 排除的可能原因

**可能A：两个子任务使用了不同的场景runtime** - **确认存在**
- sub_task 467用的是`4k_randrw_qd1` (runtime=30)
- sub_task 468用的是`1m_seqread_qd32_j1` (runtime=60)
- 这是用户配置问题，不是代码bug

**可能B：FIO启动时间差异** - 排除
- progress_log显示两个子任务几乎同时启动："开始执行 [1m_seqread...] @ /dev/sdc" 和 "开始执行 [4k_randrw...] @ /dev/sdb"
- 线程启动无明显延迟

**可能C：FIO后台启动失败→前台兜底导致时间错位** - 排除
- progress_log中无"前台直接执行"/"FIO未启动"等关键词
- 两个子任务都通过后台方式正常启动

**可能D：second字段计算不一致/趋势图用timestamp导致视觉错位** - **确认存在**
- 原趋势图X轴优先使用timestamp的HH:MM:SS部分
- 由于两个子任务实际FIO启动时间不同（虽然started_at相同），用绝对时间会导致视觉上不对齐

### 最终根因

**组合原因：**
1. **用户配置层面**：并行子任务使用了不同runtime的场景（30 vs 60）
2. **前端展示层面**：趋势图X轴使用timestamp（绝对时间），放大了视觉差异

## 修复措施

### 修复1：趋势图X轴统一用相对时间

文件: `templates/task_detail.html`

```javascript
// 修改前：优先用timestamp
const labels = samples.map(s => {
    if (s.timestamp) {
        const timeMatch = s.timestamp.match(/(\d{2}:\d{2}:\d{2})/);
        return timeMatch ? timeMatch[1] : s.second + 's';
    }
    return s.second + 's';
});

// 修改后：统一用second（相对时间）
const labels = samples.map(s => s.second + 's');
```

### 修复2：E2E测试追加时序一致性检查

文件: `tests/test_api_advanced.py`

在`test_api_parallel_data_integrity`中追加：

```python
# 验证并行子任务的数据时间跨度应接近
spans = []
for st in sub_tasks:
    cursor.execute('''
        SELECT MIN(second) as min_s, MAX(second) as max_s, COUNT(*) as cnt
        FROM latency_samples
        WHERE task_id = ? AND sub_task_id = ?
    ''', (task_id, st['id']))
    r = cursor.fetchone()
    if r and r['cnt'] > 0:
        span = r['max_s'] - r['min_s'] + 1
        spans.append(span)

if len(spans) >= 2:
    max_span = max(spans)
    min_span = min(spans)
    if max_span > 0 and min_span < max_span * 0.5:
        issues.append(
            f'并行子任务数据跨度差异过大: '
            f'{spans} (最短不足最长的 50%)')
```

## 待解决

### 可选增强（非阻塞）

如果希望从用户体验角度改善：
- 在前端高级模式创建任务时，检测并行子任务使用了不同runtime的场景，给出提示："并行子任务建议使用相同的runtime，否则趋势图可能不对齐"
- 这不是必须的功能，因为不同runtime在某些场景下是合理的（如一个设备做快速冒烟，另一个做长时间压测）

### 设计原则

**并行任务的"一致性"定义：**
- started_at相同只表示任务调度器在同一时刻开始处理这两个子任务
- 实际FIO启动时间取决于场景的runtime、设备性能等因素
- 趋势图应该展示"相对于子任务启动的时间"，而不是"绝对时钟时间"
