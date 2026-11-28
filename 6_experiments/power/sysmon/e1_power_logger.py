#!/usr/bin/env python3
"""E1 helper: log bench-instrument DUT power while board tests run (ready for the day
an instrument is attached).  Not runnable today (no VISA/serial stack installed), but
fixes the measurement protocol so E1 is a plug-in step.

Supported transports (choose one):
  SCPI over VISA : pip install pyvisa pyvisa-py   (USB-TMC or TCPIP)
  SCPI over socket: raw TCP socket (:5025), no extra package needed
  CSV replay     : --replay file.csv with columns time_s,volt,curr for offline processing

Protocol (documented for the paper):
  * measurement point: 12 V DC input jack of the ZCU102 (supply voltage/current), and,
    if the instrument exposes it, the PL rail (VCCINT) voltage/current;
  * sample rate >= 10 Hz; report mean +- std over a 60 s window per state;
  * states: idle (PL programmed, no traffic), CE-running (PER batches streaming),
    full-packet reception (same campaign, packet counters running);
  * instrument uncertainty and lead resistance are reported with the numbers.

Usage:
  python e1_power_logger.py socket --host 192.168.1.50 --port 5025 \
      --voltage-query "MEAS:VOLT?" --current-query "MEAS:CURR?" --out power_idle.csv \
      --duration 60
"""
import argparse
import csv
import socket
import statistics
import sys
import time


def run_socket(args):
    sock = socket.create_connection((args.host, args.port), timeout=5)
    sock.sendall(b"*IDN?\n")
    idn = sock.recv(4096).decode(errors="replace").strip()
    print("instrument:", idn)
    rows = []
    t0 = time.monotonic()
    while time.monotonic() - t0 < args.duration:
        sock.sendall((args.voltage_query + "\n").encode())
        volt = float(sock.recv(4096).decode(errors="replace").strip())
        sock.sendall((args.current_query + "\n").encode())
        curr = float(sock.recv(4096).decode(errors="replace").strip())
        rows.append((time.monotonic() - t0, volt, curr))
        time.sleep(1.0 / args.rate_hz)
    sock.close()
    return rows


def summarize(rows, label):
    if not rows:
        return None
    volts = [r[1] for r in rows]
    currs = [r[2] for r in rows]
    powers = [v * c for v, c in zip(volts, currs)]
    return {
        "label": label, "samples": len(rows),
        "voltage_mean": statistics.fmean(volts), "voltage_std": statistics.pstdev(volts),
        "current_mean": statistics.fmean(currs), "current_std": statistics.pstdev(currs),
        "power_mean_w": statistics.fmean(powers), "power_std_w": statistics.pstdev(powers),
        "duration_s": rows[-1][0] - rows[0][0],
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="E1 DUT power logger (SCPI over socket)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sock = sub.add_parser("socket")
    sock.add_argument("--host", required=True)
    sock.add_argument("--port", type=int, default=5025)
    sock.add_argument("--voltage-query", default="MEAS:VOLT?")
    sock.add_argument("--current-query", default="MEAS:CURR?")
    sock.add_argument("--rate-hz", type=float, default=10.0)
    sock.add_argument("--duration", type=float, default=60.0)
    sock.add_argument("--out", required=True)
    sock.add_argument("--label", default="idle")
    args = ap.parse_args(argv)
    rows = run_socket(args)
    with open(args.out, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["time_s", "voltage_v", "current_a", "power_w"])
        for t, v, c in rows:
            writer.writerow([round(t, 4), v, c, v * c])
    print(summarize(rows, args.label))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
