"""يولّد بيانات حساسات محاكاة لخمسة مقاطع أنابيب مع أعطال مزروعة."""
import csv, math, random, os
from datetime import datetime, timedelta

random.seed(42)
OUT = os.path.join(os.path.dirname(__file__), "..", "data", "sensor_data.csv")
N = 160          # قراءة لكل مقطع (أول 100 = خط الأساس الطبيعي)
FAULT_START = 140
START = datetime(2026, 12, 1, 6, 0)

BASE = {"temp_c": 55.0, "acoustic_db": 42.0, "vibration_mm_s": 1.8,
        "up_pressure_bar": 62.0, "down_pressure_bar": 60.5, "flow_m3h": 410.0}
NOISE = {"temp_c": 0.8, "acoustic_db": 1.2, "vibration_mm_s": 0.15,
         "up_pressure_bar": 0.4, "down_pressure_bar": 0.4, "flow_m3h": 4.0}
FAULTS = {"S-02": "leak", "S-03": "blockage", "S-04": "thermal"}  # S-01 سليم

rows = []
for seg in ["S-01", "S-02", "S-03", "S-04"]:
    for i in range(N):
        v = {k: random.gauss(BASE[k], NOISE[k]) for k in BASE}
        v["temp_c"] += 1.0 * math.sin(i / 20)
        if i >= FAULT_START:
            k = (i - FAULT_START + 1) / (N - FAULT_START)
            f = FAULTS.get(seg)
            if f == "leak":
                v["down_pressure_bar"] -= 6 * k; v["up_pressure_bar"] -= 2 * k
                v["acoustic_db"] += 14 * k; v["flow_m3h"] -= 40 * k
            elif f == "blockage":
                v["up_pressure_bar"] += 7 * k; v["down_pressure_bar"] -= 4 * k
                v["flow_m3h"] -= 70 * k; v["vibration_mm_s"] += 1.2 * k
            elif f == "thermal":
                v["temp_c"] += 22 * k; v["vibration_mm_s"] += 0.4 * k
        rows.append({"timestamp": (START + timedelta(minutes=i)).isoformat(timespec="minutes"),
                     "segment_id": seg, **{k: round(x, 2) for k, x in v.items()}})

# S-05: أول 150 قراءة طبيعية، ثم تجمّد acoustic_db عند قيمة ثابتة آخر 10 قراءات
# ملاحظة: تُستهلك استدعاءات random هنا بعد S-01..S-04 تماماً، دون تغيير قيمها
N5 = 160          # 150 طبيعي + 10 تجمّد = 160 قراءة
FLATLINE_START5 = 150
# نولّد أول 150 قراءة طبيعية بـ random.gauss
s05_rows_tmp = []
for i in range(N5):
    v = {k: random.gauss(BASE[k], NOISE[k]) for k in BASE}
    v["temp_c"] += 1.0 * math.sin(i / 20)
    s05_rows_tmp.append(v)
# نحفظ قيمة acoustic_db عند القراءة 150 (أول قراءة "متجمدة")
flatline_val = round(s05_rows_tmp[FLATLINE_START5]["acoustic_db"], 2)
for i, v in enumerate(s05_rows_tmp):
    if i >= FLATLINE_START5:
        v["acoustic_db"] = flatline_val   # تجمّد عند نفس القيمة
    rows.append({"timestamp": (START + timedelta(minutes=i)).isoformat(timespec="minutes"),
                 "segment_id": "S-05", **{k: round(x, 2) for k, x in v.items()}})

with open(OUT, "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
    w.writeheader(); w.writerows(rows)
print(f"تم إنشاء {len(rows)} قراءة في {os.path.abspath(OUT)}")
