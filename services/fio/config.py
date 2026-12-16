# -*- coding: utf-8 -*-
"""
FIO platform configuration constants.

Single source of truth for FIO parameters that affect multiple modules
(runner, parser, collector, quality checker, verify scripts).

Changes here automatically propagate to all consumers.
"""

# Histogram coarseness: controls precision vs file size tradeoff
# POC results (60s randrw 64k QD64):
#   c=0: 314MB/8h, P99 dev 0.0%
#   c=1: 162MB/8h, P99 dev 0.5%
#   c=2:  81MB/8h, P99 dev 0.5%, P999 dev 1.6%  <-- SELECTED
#   c=3:  42MB/8h, P99 dev 2.9%, P999 dev 3.2%
#   c=4:  22MB/8h, P99 dev 2.5%, P999 dev 8.0%
FIO_HIST_COARSENESS = 2

# Fidelity thresholds (based on coarseness=2 POC results)
FIDELITY_P99_THRESHOLD = 3.0    # % max deviation for P99
FIDELITY_P999_THRESHOLD = 5.0   # % max deviation for P999

# Log parameters
FIO_LOG_AVG_MSEC = 1000         # --log_avg_msec
FIO_LOG_HIST_MSEC = 1000        # --log_hist_msec
FIO_LOG_WINDOW_VALUE = 'both'   # --log_window_value

# --- iostat monitoring config ---
IOSTAT_ENABLED = True           # master switch
IOSTAT_INTERVAL = 2             # sampling interval in seconds (SSH 往返约 1s，设 2s 避免数据丢失)

# --- FIO deployment config ---
FIO_EXPECTED_VERSION = '3.42'   # expected FIO version
FIO_BINARY_DIR = 'bin'          # local binary directory
FIO_REMOTE_PATH = '/tmp/fio_platform/fio'  # remote deployment path
FIO_DEPLOY_DIR = 'bin/fio_deploy'  # deploy package directory (static+dynamic+rpm/deb)
FIO_REMOTE_DEPLOY_DIR = '/tmp/fio_platform_deploy'  # remote temp deploy dir
FIO_REMOTE_DEPLOY_TAR = '/tmp/fio_platform_deploy.tar.gz'  # remote tar path
