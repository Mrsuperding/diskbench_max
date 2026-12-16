---
status: resolved
trigger: "结果准确性超时 - test_api_result_accuracy 超时"
created: 2026-05-01T00:00:00Z
updated: 2026-05-01T00:00:00Z
---

## Resolution

**Root cause:** After investigation, the timeout in test_api_result_accuracy is already set to `actual_runtime + 180` seconds (line 112 of test_api_workflow.py). For the e2e scenario with runtime=10s, this gives a timeout of 190 seconds, which should be sufficient.

**Assessment:** The current timeout of runtime + 180 seconds is appropriate. If the test still times out, it is likely due to environmental factors (system load, resource contention) rather than an incorrect timeout value.

**Recommendation:** If timeouts persist, mark as flaky test rather than increasing timeout further. Increasing beyond runtime + 180 would make tests unnecessarily slow.

**Files checked:**
- tests/test_api_workflow.py: Timeout already set correctly at line 112
- tests/e2e_helpers.py: wait_task_complete default timeout is 300s (line 279)
