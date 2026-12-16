# -*- coding: utf-8 -*-
"""导出和报告路由"""
import csv
import io
from datetime import datetime
from flask import jsonify, request, Response, send_file
from models import TaskModel, TaskNodeModel, ScenarioModel, BaselineModel, LatencySampleModel
try:
    from services.analytics.report_service import ReportService
except ImportError:
    ReportService = None
from . import tasks_bp


@tasks_bp.route('/api/tasks/<int:task_id>/export', endpoint='api_export_task')
def api_export_task(task_id):
    """导出任务结果为 Excel 或 CSV 文件"""
    fmt = request.args.get('format', 'xlsx')

    task = TaskModel.get_by_id(task_id)
    if not task:
        return jsonify({'success': False, 'message': '任务不存在'}), 404

    sub_tasks = TaskNodeModel.get_by_task_id_lite(task_id)

    if fmt == 'csv':
        output = io.StringIO()
        writer = csv.writer(output)

        writer.writerow(['子任务', '场景', '设备', '秒', '时间戳',
                         'IOPS', 'IOPS_Read', 'IOPS_Write', 'BW(MB/s)', 'BW_Read(MB/s)', 'BW_Write(MB/s)',
                         'Lat_Avg(us)', 'Read_Lat(us)', 'Write_Lat(us)',
                         'P99(us)', 'P99.9(us)', 'P99.99(us)', 'Max(us)'])

        for st in sub_tasks:
            samples = LatencySampleModel.get_samples_by_subtask(task_id, st['id'])

            for d in samples:
                writer.writerow([
                    st.get('id', ''),
                    st.get('scenario_name', ''),
                    st.get('device', ''), d['second'], d['timestamp'],
                    d['iops'], d.get('iops_read', ''), d.get('iops_write', ''),
                    d['bw'], d.get('bw_read', ''), d.get('bw_write', ''),
                    d['lat_avg'], d.get('read_lat', ''), d.get('write_lat', ''),
                    d['lat_p99'], d['lat_p999'], d['lat_p9999'], d['lat_max']
                ])

        csv_bytes = b'\xef\xbb\xbf' + output.getvalue().encode('utf-8')
        response = Response(
            csv_bytes,
            mimetype='text/csv',
            headers={
                'Content-Disposition': f'attachment; filename=task_{task_id}_results.csv'
            }
        )
        return response

    elif fmt == 'xlsx':
        import openpyxl

        wb = openpyxl.Workbook()

        ws_summary = wb.active
        ws_summary.title = '汇总'
        ws_summary.append(['任务名称', task.get('name', '')])
        ws_summary.append(['状态', task.get('status', '')])
        ws_summary.append(['创建时间', task.get('created_at', '')])
        ws_summary.append(['开始时间', task.get('started_at', '')])
        ws_summary.append(['完成时间', task.get('finished_at', '')])
        ws_summary.append([])
        ws_summary.append(['汇总指标'])
        ws_summary.append(['IOPS', task.get('total_iops', '')])
        ws_summary.append(['带宽 (MB/s)', task.get('total_bw', '')])
        ws_summary.append(['平均时延 (us)', task.get('avg_lat', '')])
        ws_summary.append(['TP99 (us)', task.get('avg_lat_99', '')])
        ws_summary.append(['TP99.9 (us)', task.get('avg_lat_999', '')])
        ws_summary.append(['TP99.99 (us)', task.get('avg_lat_9999', '')])
        ws_summary.append(['Max (us)', task.get('avg_lat_max', '')])

        if sub_tasks:
            ws_subtasks = wb.create_sheet('子任务明细')
            ws_subtasks.append(['执行组', '场景', '节点', '设备', '状态',
                               '开始时间', '结束时间',
                               'IOPS', 'IOPS_Read', 'IOPS_Write',
                               'BW(MB/s)', 'BW_Read(MB/s)', 'BW_Write(MB/s)',
                               'Lat_Avg(us)', 'Read_Lat(us)', 'Write_Lat(us)',
                               'TP99(us)', 'TP99.9(us)', 'TP99.99(us)', 'Max(us)',
                               'FIO版本'])
            for st in sub_tasks:
                ws_subtasks.append([
                    st.get('exec_order', 0),
                    st.get('scenario_name', ''),
                    st.get('host', '') or st.get('node_name', ''),
                    st.get('device', ''),
                    st.get('status', ''),
                    st.get('started_at', '') or '',
                    st.get('finished_at', '') or '',
                    st.get('iops', ''),
                    st.get('iops_read', ''),
                    st.get('iops_write', ''),
                    st.get('bw', ''),
                    st.get('bw_read', ''),
                    st.get('bw_write', ''),
                    st.get('lat_avg', ''),
                    st.get('read_lat', ''),
                    st.get('write_lat', ''),
                    st.get('lat_99', ''),
                    st.get('lat_999', ''),
                    st.get('lat_9999', ''),
                    st.get('lat_max', ''),
                    st.get('fio_version', ''),
                ])

        for st in sub_tasks:
            sheet_name = f'{st.get("scenario_name", "unknown")}_{st.get("device", "").replace("/dev/", "")}'
            sheet_name = sheet_name[:31]

            ws = wb.create_sheet(sheet_name)
            ws.append(['秒', '时间戳',
                       'IOPS', 'IOPS_Read', 'IOPS_Write',
                       'BW(MB/s)', 'BW_Read(MB/s)', 'BW_Write(MB/s)',
                       'Lat_Avg(us)', 'Read_Lat(us)', 'Write_Lat(us)',
                       'P99(us)', 'P99.9(us)', 'P99.99(us)', 'Max(us)'])

            samples = LatencySampleModel.get_samples_by_subtask(task_id, st['id'])

            for d in samples:
                ws.append([
                    d['second'], d['timestamp'],
                    d['iops'], d.get('iops_read', ''), d.get('iops_write', ''),
                    d['bw'], d.get('bw_read', ''), d.get('bw_write', ''),
                    d['lat_avg'], d.get('read_lat', ''), d.get('write_lat', ''),
                    d['lat_p99'], d['lat_p999'], d['lat_p9999'], d['lat_max']
                ])

        output = io.BytesIO()
        wb.save(output)
        output.seek(0)

        return send_file(output,
                        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                        as_attachment=True,
                        download_name=f'task_{task_id}_results.xlsx')


@tasks_bp.route('/api/tasks/<int:task_id>/report',
                methods=['GET'], endpoint='api_task_report')
def api_task_report(task_id):
    """生成并下载 PDF 报告"""
    task = TaskModel.get_by_id(task_id)
    if not task:
        return jsonify({'success': False, 'message': '任务不存在'}), 404

    sub_tasks = TaskNodeModel.get_by_task_id_lite(task_id)

    scenario = None
    if task.get('scenario_id'):
        scenario = ScenarioModel.get_by_id(task['scenario_id'])

    baseline_task = None
    bl = BaselineModel.get_baseline_task(task.get('scenario_id', 0))
    if bl and bl['id'] != task_id:
        baseline_task = bl

    rs = ReportService()
    pdf_buffer = rs.generate_task_report(task, sub_tasks, scenario, baseline_task)

    filename = f'FIO_Report_{task["name"]}_{datetime.now().strftime("%Y%m%d")}.pdf'
    return send_file(pdf_buffer, mimetype='application/pdf',
                     as_attachment=True, download_name=filename)
