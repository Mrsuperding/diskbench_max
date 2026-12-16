MySQL only_full_group_by 模式报错。second 列出现在 SELECT 但不在 GROUP BY 中。直接修复——给非聚合的 second 表达式包裹 MIN()：

Read
task_charts.py
L:393 - 422
问题在第 403 行：(second / ?) * ? as second 不是聚合函数，但 GROUP BY 是 {id_col}, second / ?。MySQL only_full_group_by 要求 SELECT 中非 GROUP BY 列必须用聚合函数包裹。需要用 MIN((second / ?) * ?) as second 或 ANY_VALUE()。

同时检查单子任务路径是否也有同样问题：

Read
task_charts.py
L:297 - 326
两处都有同样的问题。修复：将 (second / ?) * ? as second 改为 MIN((second / ?) * ?) as second，因为同一组内 (second / resolution) * resolution 的值都相同，用 MIN 是安全的。

              cursor.execute(f'''
                  SELECT
                      %s,
-                     (second / ?) * ? as second,
+                     MIN((second / ?) * ?) as second,