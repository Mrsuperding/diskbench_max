# -*- coding: utf-8 -*-
"""PDF 报告生成服务"""
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
import io
from datetime import datetime


class ReportService:
    def __init__(self):
        self.styles = getSampleStyleSheet()

    def generate_task_report(self, task, sub_tasks, scenario=None, baseline=None):
        """生成任务 PDF 报告"""
        buffer = io.BytesIO()
        doc = SimpleDocTemplate(buffer, pagesize=A4,
                                leftMargin=20*mm, rightMargin=20*mm,
                                topMargin=20*mm, bottomMargin=20*mm)
        elements = []

        # 标题
        title_style = ParagraphStyle('Title', parent=self.styles['Title'], fontSize=18)
        elements.append(Paragraph('FIO Performance Test Report', title_style))
        elements.append(Spacer(1, 10*mm))

        # 任务信息
        elements.append(Paragraph('Task Information', self.styles['Heading2']))
        task_data = [
            ['Task Name', task.get('name', '')],
            ['Status', task.get('status', '')],
            ['Created', task.get('created_at', '')],
            ['Started', task.get('started_at', '-')],
            ['Finished', task.get('finished_at', '-')],
        ]
        if scenario:
            task_data.extend([
                ['Scenario', scenario.get('name', '')],
                ['Block Size', scenario.get('bs', '')],
                ['IO Pattern', scenario.get('rw', '')],
                ['IO Depth', str(scenario.get('iodepth', ''))],
                ['Num Jobs', str(scenario.get('numjobs', ''))],
                ['Runtime', str(scenario.get('runtime', '')) + 's'],
            ])

        t = Table(task_data, colWidths=[50*mm, 120*mm])
        t.setStyle(TableStyle([
            ('FONTSIZE', (0, 0), (-1, -1), 9),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
            ('BACKGROUND', (0, 0), (0, -1), colors.Color(0.95, 0.95, 0.95)),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('LEFTPADDING', (0, 0), (-1, -1), 6),
        ]))
        elements.append(t)
        elements.append(Spacer(1, 8*mm))

        # 子任务结果表
        if sub_tasks:
            elements.append(Paragraph('Sub-Task Results', self.styles['Heading2']))
            headers = ['#', 'BS', 'RW', 'QD', 'Device', 'IOPS', 'BW(MB/s)',
                       'Lat Avg(us)', 'P99(us)', 'Status']
            rows = [headers]
            for i, st in enumerate(sub_tasks):
                rows.append([
                    str(i + 1),
                    st.get('fio_bs', '-'),
                    st.get('fio_rw', '-'),
                    str(st.get('fio_iodepth', '-')),
                    st.get('device', ''),
                    str(st.get('iops', '-')),
                    str(st.get('bw', '-')),
                    str(st.get('lat_avg', '-')),
                    str(st.get('lat_99', '-')),
                    st.get('status', ''),
                ])

            t = Table(rows, repeatRows=1)
            t.setStyle(TableStyle([
                ('FONTSIZE', (0, 0), (-1, -1), 8),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
                ('BACKGROUND', (0, 0), (-1, 0), colors.Color(0.2, 0.4, 0.6)),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('ALIGN', (5, 1), (-1, -1), 'RIGHT'),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('LEFTPADDING', (0, 0), (-1, -1), 4),
                ('RIGHTPADDING', (0, 0), (-1, -1), 4),
            ]))
            elements.append(t)
            elements.append(Spacer(1, 8*mm))

        # 基线对比
        if baseline:
            elements.append(Paragraph('Baseline Comparison', self.styles['Heading2']))
            comp_data = [
                ['Metric', 'Current', 'Baseline', 'Change'],
                ['IOPS', str(task.get('total_iops', '-')),
                 str(baseline.get('total_iops', '-')),
                 self._calc_change(task.get('total_iops'), baseline.get('total_iops'))],
                ['BW (MB/s)', str(task.get('total_bw', '-')),
                 str(baseline.get('total_bw', '-')),
                 self._calc_change(task.get('total_bw'), baseline.get('total_bw'))],
                ['Avg Lat (us)', str(task.get('avg_lat', '-')),
                 str(baseline.get('avg_lat', '-')),
                 self._calc_change(task.get('avg_lat'), baseline.get('avg_lat'), lower_better=True)],
                ['P99 (us)', str(task.get('avg_lat_99', '-')),
                 str(baseline.get('avg_lat_99', '-')),
                 self._calc_change(task.get('avg_lat_99'), baseline.get('avg_lat_99'), lower_better=True)],
            ]
            t = Table(comp_data, colWidths=[35*mm, 35*mm, 35*mm, 35*mm])
            t.setStyle(TableStyle([
                ('FONTSIZE', (0, 0), (-1, -1), 9),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
                ('BACKGROUND', (0, 0), (-1, 0), colors.Color(0.2, 0.4, 0.6)),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('ALIGN', (1, 1), (-1, -1), 'RIGHT'),
            ]))
            elements.append(t)

        # 页脚
        elements.append(Spacer(1, 15*mm))
        footer = f'Generated by FIO Performance Testing Platform | {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}'
        elements.append(Paragraph(footer, ParagraphStyle('Footer',
            parent=self.styles['Normal'], fontSize=8, textColor=colors.grey)))

        doc.build(elements)
        buffer.seek(0)
        return buffer

    def _calc_change(self, current, baseline, lower_better=False):
        try:
            c, b = float(current), float(baseline)
            if b == 0:
                return '-'
            pct = (c - b) / b * 100
            arrow = '+' if pct > 0 else ''
            good = (pct < 0) if lower_better else (pct > 0)
            return f'{arrow}{pct:.1f}% {"OK" if good else "!"}'
        except (TypeError, ValueError):
            return '-'
