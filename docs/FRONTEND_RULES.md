# FIO 平台前端组件使用规范

## 目的
防止重复出现表格遮挡、按钮大小不一致等 UI 问题。
新增任何前端组件时必须遵循以下规则。

## 规则 1：数据表格

**必须** 使用以下结构：
```html
<div class="fio-table-wrapper">
    <table class="table fio-table">
        <thead>...</thead>
        <tbody>...</tbody>
    </table>
</div>
```

- `fio-table-wrapper` 提供水平滚动，防止列溢出
- `fio-table` 提供 nowrap、hover、padding 等统一样式
- 数值列必须加 `class="col-num"`（等宽字体、右对齐）
- 文本列必须加 `class="col-text"`（自动截断 + 省略号）
- 紧凑列（checkbox、ID）必须加 `class="col-compact"`

**禁止：**
- 直接用 `<table class="table">` 而不加 `fio-table`
- 在 Modal 中使用不带 wrapper 的表格
- 使用 `table-striped`（fio-table 已有 hover 样式）

## 规则 2：按钮

**主操作按钮：** `class="btn fio-btn fio-btn-primary"`
**次要按钮：** `class="btn btn-outline-secondary"`
**危险操作：** `class="btn btn-outline-danger"`

Modal footer 中的按钮会被 CSS 统一为 min-width: 100px。

**禁止：**
- 在同一个 modal-footer 中混用不同大小的按钮
- 使用裸 `<button>` 不加 btn 类

## 规则 3：状态徽章

使用 `.fio-badge` + 颜色后缀：
- 成功/完成: `fio-badge-success`
- 运行中: `fio-badge-primary`
- 警告/部分失败: `fio-badge-warning`
- 失败/危险: `fio-badge-danger`
- 中性/未知: `fio-badge-muted`
- 信息/检查中: `fio-badge-info`

**禁止：** 使用 Bootstrap 原生 `badge bg-*` 类。

## 规则 4：Modal 弹窗

- 标题: `font-size: var(--text-lg)`
- 内容: `font-size: var(--text-sm)`
- 表格: 必须用 `fio-table-wrapper` + `fio-table`
- Footer 按钮: 统一大小（CSS 自动处理）

## 规则 5：JavaScript 中动态生成 HTML

所有 JS 中动态创建的表格/徽章/按钮必须使用上述 class。

检查方法：
```bash
grep -n "innerHTML\|createElement\|badge\|table" templates/*.html | grep -v "{#"
```

## 自动化检查

E2E 测试中的 `test_frontend_critical_bindings` 会检查
关键页面是否使用了正确的 CSS class。
