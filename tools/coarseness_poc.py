import sys, os, json, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
import paramiko
from services.fio.v3_parser import FioV3Parser, fio_bucket_ranges, calc_percentiles

HOST = '26.165.81.150'
USER = 'wch'
PASS = 'Block@123'
DEVICE = '/dev/sde'
RUNTIME = 60

def run_fio(ssh, coarseness):
    d = f'/tmp/fio_cpoc_c{coarseness}'
    ssh.exec_command(f'rm -rf {d} && mkdir -p {d}')
    time.sleep(0.5)
    cmd = (f'fio --name=poc --filename={DEVICE} --rw=randrw --rwmixread=70 '
           f'--bs=64k --iodepth=64 --runtime={RUNTIME} --time_based --group_reporting '
           f'--write_hist_log={d}/fio_log --log_hist_msec=1000 --log_hist_coarseness={coarseness} '
           f'--write_lat_log={d}/fio_log --write_iops_log={d}/fio_log --write_bw_log={d}/fio_log '
           f'--log_avg_msec=1000 --log_window_value=both '
           f'--output-format=json --output={d}/fio_json.txt --direct=1 --ioengine=libaio')
    print(f'  c={coarseness}: running...', end='', flush=True)
    stdin, stdout, stderr = ssh.exec_command(cmd, timeout=RUNTIME+60)
    stdout.read()
    print(' done')
    stdin, stdout, stderr = ssh.exec_command(f'wc -c < {d}/fio_log_clat_hist.1.log')
    fsize = int(stdout.read().decode().strip() or 0)
    stdin, stdout, stderr = ssh.exec_command(f'cat {d}/fio_log_clat_hist.1.log')
    hist = stdout.read().decode()
    stdin, stdout, stderr = ssh.exec_command(f'cat {d}/fio_json.txt')
    jtext = stdout.read().decode()
    buckets = len(hist.strip().split('\n')[0].split(',')) - 3 if hist.strip() else 0
    return hist, jtext, fsize, buckets

def analyze(c, hist, jtext, fsize, nbuckets):
    jd = json.loads(jtext)
    job = jd['jobs'][0]
    def jp(rw, p): return job.get(rw,{}).get('clat_ns',{}).get('percentile',{}).get(p, 0)/1000
    jr = {99: jp('read','99.000000'), 999: jp('read','99.900000'), 9999: jp('read','99.990000')}
    jw = {99: jp('write','99.000000'), 999: jp('write','99.900000'), 9999: jp('write','99.990000')}
    hs = FioV3Parser.parse_hist_log(hist, coarseness=c, effective_runtime=RUNTIME)
    br = fio_bucket_ranges(coarseness=c)
    n = len(br)
    tr, tw = [0]*n, [0]*n
    for s in hs:
        for i, v in enumerate(s.get('direction_0_counts',[])):
            if i < n: tr[i] += v
        for i, v in enumerate(s.get('direction_1_counts',[])):
            if i < n: tw[i] += v
    rp = calc_percentiles(tr, br, [99, 99.9, 99.99])
    wp = calc_percentiles(tw, br, [99, 99.9, 99.99])
    def dv(a, b): return round(abs(a-b)/b*100, 1) if b > 0 and a else -1
    return {
        'c': c, 'buckets': nbuckets, 'kb': round(fsize/1024,1),
        'mb8h': round(fsize/1024*(8*3600/RUNTIME)/1024, 1),
        'rp99': dv(rp.get(99,0), jr[99]), 'wp99': dv(wp.get(99,0), jw[99]),
        'rp999': dv(rp.get(99.9,0), jr[999]), 'wp999': dv(wp.get(99.9,0), jw[999]),
        'rp9999': dv(rp.get(99.99,0), jr[9999]), 'wp9999': dv(wp.get(99.99,0), jw[9999]),
    }

def main():
    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    ssh.connect(HOST, username=USER, password=PASS)
    print(f'Coarseness POC: {RUNTIME}s randrw 64k QD64 on {DEVICE}')
    results = []
    for c in [0, 1, 2, 3, 4]:
        h, j, fs, nb = run_fio(ssh, c)
        if not h or not j:
            print(f'  c={c}: FAILED'); continue
        r = analyze(c, h, j, fs, nb)
        results.append(r)
    ssh.close()
    print(f'\n c | buckets | 60s KB |  8h MB | R P99% | W P99% | R P999% | W P999% | R P9999% | W P9999%')
    print(f'---+---------+--------+--------+--------+--------+---------+---------+----------+---------')
    for r in results:
        print(f' {r["c"]} | {r["buckets"]:>7} | {r["kb"]:>6} | {r["mb8h"]:>6} | {r["rp99"]:>5.1f}% | {r["wp99"]:>5.1f}% | {r["rp999"]:>6.1f}% | {r["wp999"]:>6.1f}% | {r["rp9999"]:>7.1f}% | {r["wp9999"]:>7.1f}%')
    print(f'\nRecommendation: pick largest coarseness where 8h < 100MB and P99 dev < 5%')

if __name__ == '__main__':
    main()
