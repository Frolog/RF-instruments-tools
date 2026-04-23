
#!/usr/bin/env python3
"""
LAN Full Test – SOCKET SCPI version (for E36441A)
------------------------------------------------
Tests network and communication stability using:
1) Ping (ICMP)
2) ARP / Neighbor table
3) TCP port open check
4) SCPI over RAW TCP SOCKET (port 5025)

No VISA / No VXI-11 / No HiSLIP
"""

import argparse
import csv
import math
import os
import platform
import re
import socket
import subprocess
import sys
import time
from datetime import datetime, timedelta
from typing import Optional, List

# --------------------- Defaults ---------------------
#DEFAULT_IP = "156.141.234.247"
DEFAULT_IP = "10.0.1.26"
DEFAULT_PORT = 5025
DEFAULT_DURATION = "30m"
DEFAULT_PERIOD = "60s"
DEFAULT_TIMEOUT = 5.0
DEFAULT_COUNT = 100
DEFAULT_INTERVAL = 0.2
DEFAULT_APPEND = True

CSV_NAME = r'C:\Users\dev30\Desktop\lan_full_test_socket.csv'
LOGTXT_NAME = r'C:\Users\dev30\Desktop\lan_full_summary_socket.txt'
REPORT_NAME = r'C:\Users\dev30\Desktop\lan_full_report_socket.txt'

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
#Make your script always save next to itself:
#CSV_NAME = os.path.join(BASE_DIR, 'lan_full_test_socket.csv')
#LOGTXT_NAME = os.path.join(BASE_DIR, 'lan_full_summary_socket.txt')
#REPORT_NAME = os.path.join(BASE_DIR, 'lan_full_report_socket.txt')

# --------------------- Utilities ---------------------
def now():
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')

def log_print(msg):
    print(f"[{now()}] {msg}")

def is_windows():
    return platform.system().lower().startswith('win')

def parse_span(s, default_seconds):
    if s is None:
        return default_seconds
    s = s.strip().lower()
    m = re.match(r"^(\d+)([smh]?)$", s)
    if not m:
        return default_seconds
    val = int(m.group(1))
    unit = m.group(2) or 's'
    return val * {'s':1,'m':60,'h':3600}.get(unit,1)

# --------------------- Math helpers ---------------------
def safe_mean(xs):
    return sum(xs) / len(xs) if xs else None

def percentile(xs, p):
    if not xs:
        return None
    xs = sorted(xs)
    k = (len(xs)-1)*(p/100)
    f, c = int(k), min(int(k)+1, len(xs)-1)
    return xs[f] if f==c else xs[f]*(c-k)+xs[c]*(k-f)

# --------------------- Ping ---------------------
def run_ping(ip, count, interval, timeout):
    cmd = ["ping", ip, "-n" if is_windows() else "-c", str(count)]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    rtts = [float(m.group(1))
            for m in re.finditer(r"time[=<]([\d\.]+)\s*ms", proc.stdout)]
    received = len(rtts)
    sent = count
    loss = 100*(sent-received)/sent
    return {
        'rtts': rtts,
        'sent': sent,
        'received': received,
        'loss': loss,
        'min': min(rtts) if rtts else None,
        'avg': safe_mean(rtts),
        'max': max(rtts) if rtts else None
    }

# --------------------- ARP ---------------------
def arp_check(ip):
    try:
        proc = subprocess.run(["arp","-a"], capture_output=True, text=True)
        for l in proc.stdout.splitlines():
            if ip in l:
                return l.strip()
    except:
        pass
    return None

# --------------------- TCP Port ---------------------
def tcp_port_open(ip, port, timeout):
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except:
        return False

# --------------------- SOCKET SCPI ---------------------
def socket_scpi_test(ip, port, timeout, polls, csv_fh, cycle_id, agg):
    try:
        log_print(f"[SOCKET] Connecting to {ip}:{port}")
        s = socket.create_connection((ip, port), timeout=timeout)
        s.settimeout(timeout)

        def send(cmd):
            s.sendall((cmd + "\n").encode())

        def recv():
            return s.recv(4096).decode(errors='ignore').strip()

        send("*CLS")
        send("SYST:REM")

        send("*IDN?")
        idn = recv()
        log_print(f"[SOCKET] *IDN? -> {idn}")
        csv_writer(csv_fh, cycle_id, ip, "socket", "idn", idn)
        agg['socket_ok'] += 1

        for i in range(polls):
            send("*ESR?")
            esr = recv()
            csv_writer(csv_fh, cycle_id, ip, "socket", f"esr_{i+1}", esr)
            if esr.isdigit() and int(esr) != 0:
                agg['esr_nonzero'] += 1
            time.sleep(0.3)

        s.close()
        return True

    except Exception as e:
        log_print(f"[SOCKET] ERROR: {e}")
        agg['socket_errors'] += 1
        return False

# --------------------- CSV ---------------------
HEADER = ["timestamp","cycle_id","ip","phase","metric","value"]

def ensure_csv(file_path, append):
    new = not os.path.exists(file_path) or not append
    f = open(file_path, 'a' if append and not new else 'w', newline='')
    w = csv.writer(f)
    if new:
        w.writerow(HEADER)
    return f

def csv_writer(fh, cycle_id, ip, phase, metric, value):
    csv.writer(fh).writerow(
        [datetime.now().isoformat(), cycle_id, ip, phase, metric, value])
    fh.flush()

# --------------------- Main ---------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ip", default=DEFAULT_IP)
    ap.add_argument("--port", default=DEFAULT_PORT, type=int)
    ap.add_argument("--duration", default=DEFAULT_DURATION)
    ap.add_argument("--period", default=DEFAULT_PERIOD)
    ap.add_argument("--timeout", default=DEFAULT_TIMEOUT, type=float)
    args = ap.parse_args()

    total = parse_span(args.duration, 4*3600)
    period = parse_span(args.period, 60)

    csv_fh = ensure_csv(CSV_NAME, DEFAULT_APPEND)

    agg = {
        'cycles': 0,
        'tcp_open': 0,
        'socket_ok': 0,
        'socket_errors': 0,
        'esr_nonzero': 0,
        'ping_rtts': [],
        'ping_loss_cycles': 0
    }

    end = datetime.now() + timedelta(seconds=total)
    cycle = 0

    while datetime.now() < end:
        cycle += 1
        agg['cycles'] += 1
        log_print(f"=== Cycle {cycle} ===")

        ping = run_ping(args.ip, DEFAULT_COUNT, DEFAULT_INTERVAL, args.timeout)
        csv_writer(csv_fh, cycle, args.ip, "ping", "loss", ping['loss'])
        agg['ping_rtts'] += ping['rtts']
        if ping['loss'] > 0:
            agg['ping_loss_cycles'] += 1

        if tcp_port_open(args.ip, args.port, args.timeout):
            agg['tcp_open'] += 1

        socket_scpi_test(
            args.ip, args.port, args.timeout,
            polls=3, csv_fh=csv_fh,
            cycle_id=cycle, agg=agg
        )

        time.sleep(period)

    log_print("=== TEST COMPLETED ===")

if __name__ == "__main__":
    main()
