#!/usr/bin/env python3
"""给写字机发几条 GRBL 指令并等待执行完毕：python grbl_cmd.py "G0 X10" "G4 P1" ..."""
import sys, time, serial, glob

port = (glob.glob("/dev/cu.usbserial*") + glob.glob("/dev/cu.wchusbserial*"))[0]
s = serial.Serial(port, 115200, timeout=0.5)
time.sleep(0.3); s.read(4096)
for c in sys.argv[1:]:
    s.write((c + "\n").encode())
    while True:
        r = s.readline().decode(errors="ignore").strip()
        if r.startswith(("ok", "error", "ALARM")):
            print(f"{c:28s} -> {r}"); break
while True:  # 等运动真正结束
    s.write(b"?"); time.sleep(0.3)
    r = s.read(300).decode(errors="ignore")
    if "Idle" in r:
        print(r.strip()); break
s.close()
