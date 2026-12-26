#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
对讲机频道监听 — 接收端脚本
==========================================
跑在一台接着 RTL-SDR 的常开电脑 / 树莓派上：
  1. 用 rtl_fm 把对讲机频率解调成音频流；
  2. 每 0.25 秒算一次信号强度，判断"有没有人在讲话"；
  3. 每 2 秒把状态 POST 到云端，网页上就能看到实时状态和历史记录。

用法：
  python radio-monitor.py --freq 433.500 --key 你的管理员密钥
  python radio-monitor.py --freq 433.500 --key 你的密钥 --device 客厅树莓派
  python radio-monitor.py --simulate          # 没有硬件时先看效果

依赖：
  Windows / Linux 都需要先装 rtl-sdr（rtl_fm 命令可用）
  pip install numpy requests
"""

import argparse
import json
import os
import subprocess
import sys
import time

try:
    import numpy as np
except ImportError:
    sys.exit("缺少依赖：pip install numpy requests")

try:
    import requests
except ImportError:
    sys.exit("缺少依赖：pip install numpy requests")

API = "https://timerapi.de5.net"


def log(msg):
    print(time.strftime("[%H:%M:%S] ") + msg, flush=True)


class Detector:
    """自适应门限：先估计噪声底，再按超过噪声的程度判断讲话。"""

    def __init__(self):
        self.floor = None          # 噪声底（dB）
        self.hist = []             # 最近噪声样本
        self.talking = False
        self.quiet_since = 0.0
        self.start_db = 6.0        # 超过噪声底 6dB 判定开始讲话
        self.stop_db = 2.5         # 回落到 2.5dB 以内判定结束
        self.min_hold = 0.6        # 至少持续 0.6 秒才算一次讲话

    def push(self, db):
        """返回 (talking, level_percent)"""
        if self.floor is None:
            self.hist.append(db)
            if len(self.hist) >= 40:
                self.hist = self.hist[-40:]
                self.floor = float(np.percentile(self.hist, 30))
            return False, 0
        snr = db - self.floor
        now = time.time()
        if not self.talking:
            if snr >= self.start_db:
                self.talking = True
                self.quiet_since = 0.0
                # 噪声底慢慢上漂时不至于卡死
                self.hist = [h for h in self.hist if h < db - 1]
        else:
            if snr <= self.stop_db:
                if self.quiet_since == 0.0:
                    self.quiet_since = now
                elif now - self.quiet_since >= self.min_hold:
                    self.talking = False
                    self.quiet_since = 0.0
            else:
                self.quiet_since = 0.0
        # 噪声底缓慢跟踪（只在安静时更新）
        if not self.talking:
            self.hist.append(db)
            self.hist = self.hist[-120:]
            self.floor = 0.98 * self.floor + 0.02 * float(np.percentile(self.hist, 30))
        level = max(0, min(100, round(snr / 22.0 * 100)))
        if self.talking:
            level = max(level, 12)
        return self.talking, level


def read_block(proc, nbytes):
    """从 rtl_fm 的 stdout 读一块 PCM，返回 dBFS。"""
    buf = b""
    while len(buf) < nbytes:
        chunk = proc.stdout.read(nbytes - len(buf))
        if not chunk:
            raise IOError("rtl_fm 已退出")
        buf += chunk
    a = np.frombuffer(buf, dtype=np.int16).astype(np.float32) / 32768.0
    rms = float(np.sqrt(np.mean(a * a)) + 1e-9)
    return 20.0 * np.log10(rms)


def post(api, key, device, freq, level, talking, timeout=4.0):
    payload = {
        "device": device,
        "freq": str(freq),
        "level": int(level),
        "talking": bool(talking),
        "ts": int(time.time() * 1000),
    }
    try:
        r = requests.post(api.rstrip("/") + "/api/radio/push",
                          data=json.dumps(payload),
                          headers={"Content-Type": "application/json", "X-Admin-Key": key},
                          timeout=timeout)
        return r.json()
    except Exception as e:
        log("上报失败：" + str(e))
        return {}


def run_simulate(args, det):
    """没有硬件时：随机讲话，方便先看网页效果。"""
    log("模拟模式：不用硬件，随机产生讲话")
    t = time.time()
    talk_until = 0
    while True:
        now = time.time()
        if now > talk_until and np.random.rand() < 0.02:
            talk_until = now + np.random.uniform(3, 12)
        talking = now < talk_until
        level = int(np.random.uniform(45, 95)) if talking else int(np.random.uniform(2, 10))
        post(args.api, args.key, args.device, args.freq, level, talking)
        time.sleep(2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--freq", default="433.500", help="监听频率，单位 MHz，例如 433.500")
    ap.add_argument("--key", default=os.environ.get("RADIO_KEY", ""), help="管理员密钥（X-Admin-Key）")
    ap.add_argument("--api", default=API, help="后端地址")
    ap.add_argument("--device", default="接收端", help="设备名，显示在网页上")
    ap.add_argument("--gain", default="auto", help="rtl_fm 增益，默认 auto")
    ap.add_argument("--simulate", action="store_true", help="模拟模式，不需要硬件")
    ap.add_argument("--quiet", action="store_true", help="不打印每次状态")
    args = ap.parse_args()

    if not args.key:
        sys.exit("缺少 --key（管理员密钥），或在环境变量 RADIO_KEY 里设置")

    det = Detector()

    if args.simulate:
        run_simulate(args, det)
        return

    cmd = ["rtl_fm", "-f", str(args.freq) + "M", "-M", "fm", "-s", "24000", "-r", "24000",
           "-l", "0", "-A", "fast", "-g", args.gain]
    log("开始监听 " + str(args.freq) + " MHz：" + " ".join(cmd))

    while True:
        proc = None
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    bufsize=0)
            block = int(24000 * 0.25)          # 0.25 秒一块
            nbytes = block * 2                 # s16le 单声道
            last_post = 0.0
            while True:
                db = read_block(proc, nbytes)
                talking, level = det.push(db)
                now = time.time()
                if now - last_post >= 2.0:
                    res = post(args.api, args.key, args.device, args.freq, level, talking)
                    last_post = now
                    if not args.quiet:
                        log("电平 %5.1f dB  噪声底 %5.1f  %s  %s" % (
                            db, det.floor or 0, "讲话中" if talking else "空闲",
                            "上报OK" if res.get("ok") else "上报失败"))
        except KeyboardInterrupt:
            log("已停止")
            break
        except Exception as e:
            log("出错了：" + str(e) + "，3 秒后重试")
            time.sleep(3)
        finally:
            if proc and proc.poll() is None:
                try:
                    proc.terminate()
                except Exception:
                    pass


if __name__ == "__main__":
    main()
