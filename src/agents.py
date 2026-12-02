"""وكلاء RING-SAFE AI: التشخيص، المخاطر، العقود، التكلفة."""
import csv, json, os, re, statistics
from collections import defaultdict
from datetime import date

ROOT = os.path.join(os.path.dirname(__file__), "..")
def _load(p):
    with open(os.path.join(ROOT, p), encoding="utf-8") as f:
        return json.load(f)

CFG = _load("config/thresholds.json")
COSTS = _load("config/costs.json")
METRICS = ["temp_c", "acoustic_db", "vibration_mm_s", "up_pressure_bar", "down_pressure_bar", "flow_m3h"]
AR = {"leak": "تسرب", "blockage": "انسداد محتمل", "thermal": "اختلال حراري"}

_NULL_VALS = {"", "nan", "NA", "null", "none"}

def _safe_float(v):
    """يحوّل السلسلة إلى float؛ القيم الفارغة أو nan/NA/null تُعيد None."""
    if v is None or str(v).strip().lower() in _NULL_VALS:
        return None
    try:
        return float(v)
    except ValueError:
        return None

def load_readings(path=None):
    path = path or os.path.join(ROOT, "data", "sensor_data.csv")
    by = defaultdict(list)
    with open(path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            by[r["segment_id"]].append(
                {k: (_safe_float(v) if k in METRICS else v) for k, v in r.items()}
            )
    return by

# المقاييس المستخدمة في قواعد الكشف (عدا vibration_mm_s)
_DIAGNOSIS_METRICS = ["temp_c", "acoustic_db", "up_pressure_bar", "down_pressure_bar", "flow_m3h"]

def sensor_health(rows):
    """
    يفحص آخر window_rows قراءة ويعيد قائمة بالمقاييس المشتبه بها مع السبب.
    الأسباب المحتملة لكل مقياس:
      (1) قيمة None أو مفقودة
      (2) قيمة خارج النطاق في sensor_ranges
      (3) تجمّد: آخر sensor_flatline_rows قراءة متطابقة تماماً بينما الانحراف
                المعياري لخط الأساس أكبر من صفر
    """
    nw  = CFG["window_rows"]
    nf  = CFG["sensor_flatline_rows"]
    nb  = CFG["baseline_rows"]
    ranges = CFG["sensor_ranges"]
    faulty = []
    win = rows[-nw:]
    for m in METRICS:
        lo, hi = ranges[m]
        # (1) قيمة None أو مفقودة
        if any(r.get(m) is None for r in win):
            faulty.append({"metric": m, "reason": f"قيمة مفقودة في {m} ضمن النافذة الأخيرة"})
            continue
        # (2) خارج النطاق
        if any(not (lo <= r[m] <= hi) for r in win):
            bad = [r[m] for r in win if not (lo <= r[m] <= hi)]
            faulty.append({"metric": m, "reason": f"قيمة خارج المدى [{lo},{hi}] في {m}: {bad[:3]}"})
            continue
        # (3) تجمّد: آخر nf قراءة متطابقة + الأساس له تباين
        base_vals = [r[m] for r in rows[:nb] if r.get(m) is not None]
        if len(base_vals) >= 2 and statistics.pstdev(base_vals) > 0:
            tail = rows[-nf:]
            tail_vals = [r[m] for r in tail if r.get(m) is not None]
            if len(tail_vals) == nf and len(set(tail_vals)) == 1:
                faulty.append({"metric": m, "reason": f"تجمّد حساس: آخر {nf} قراءة متطابقة ({tail_vals[0]}) في {m}"})
    return faulty

def _z(rows, m):
    nb, nw = CFG["baseline_rows"], CFG["window_rows"]
    base = [r[m] for r in rows[:nb]]
    win = [r[m] for r in rows[-nw:]]
    sd = statistics.pstdev(base) or 1e-6
    return (statistics.mean(win) - statistics.mean(base)) / sd

def _spike(rows, m, direction=1):
    """True إذا تجاوزت آخر spike_consecutive قراءات عتبة z_alert."""
    nb = CFG["baseline_rows"]
    n = CFG["spike_consecutive"]
    base = [r[m] for r in rows[:nb]]
    sd = statistics.pstdev(base) or 1e-6
    mu = statistics.mean(base)
    za = CFG["z_alert"]
    tail = [r[m] for r in rows[-n:]]
    if direction > 0:
        return all((v - mu) / sd > za for v in tail)
    return all((v - mu) / sd < -za for v in tail)

# ---------------- 1) وكيل التشخيص ----------------
def diagnosis_agent(seg, rows):
    # --- فحص صحة الحساسات أولاً ---
    faults = sensor_health(rows)
    if faults:
        faulty_metrics = [f["metric"] for f in faults]
        # إذا كان أي مقياس من مقاييس الكشف مشتبهاً به → sensor_fault فوري
        if any(m in _DIAGNOSIS_METRICS for m in faulty_metrics):
            reasons = "؛ ".join(f["reason"] for f in faults if f["metric"] in _DIAGNOSIS_METRICS)
            return {"segment": seg, "status": "sensor_fault",
                    "faulty_metrics": faulty_metrics,
                    "reason": f"قراءة غير موثوقة — {reasons}"}
        # الاهتزاز وحده مشتبه → تابع التشخيص مع تحذير
        sensor_warnings = [f["reason"] for f in faults]
    else:
        sensor_warnings = []

    # حساب z-scores (القيم None تُعطّل الحساب — نستبدلها بقيمة الأساس مؤقتاً)
    nb = CFG["baseline_rows"]
    def _safe_rows_for_z(m):
        base_mean = statistics.mean(r[m] for r in rows[:nb] if r.get(m) is not None) if any(r.get(m) is not None for r in rows[:nb]) else 0
        return [{**r, m: (r[m] if r.get(m) is not None else base_mean)} for r in rows]

    z = {m: _z(_safe_rows_for_z(m), m) for m in METRICS}
    last = rows[-1]
    za, zs = CFG["z_alert"], CFG["z_soft"]
    findings = []
    leak_spike = _spike(rows, "down_pressure_bar", direction=-1) and (
        _spike(rows, "acoustic_db", direction=1) or _spike(rows, "flow_m3h", direction=-1))
    if (z["down_pressure_bar"] < -za and (z["acoustic_db"] > za or z["flow_m3h"] < -zs)) or leak_spike:
        score = min(1, (abs(z["down_pressure_bar"]) + max(z["acoustic_db"], 0)) / 20)
        findings.append(("leak", score, leak_spike,
                         f"هبوط ضغط (z={z['down_pressure_bar']:.1f}) مع ارتفاع صوتي (z={z['acoustic_db']:.1f})"))
    blockage_spike = _spike(rows, "up_pressure_bar", direction=1) and _spike(rows, "flow_m3h", direction=-1)
    if (z["up_pressure_bar"] > za and z["flow_m3h"] < -zs) or blockage_spike:
        score = min(1, (z["up_pressure_bar"] + abs(z["flow_m3h"])) / 20)
        findings.append(("blockage", score, blockage_spike,
                         f"ارتفاع ضغط المدخل (z={z['up_pressure_bar']:.1f}) مع هبوط التدفق (z={z['flow_m3h']:.1f})"))
    thermal_spike = _spike(rows, "temp_c", direction=1)
    if z["temp_c"] > za or last["temp_c"] > CFG["hard_limits"]["temp_c_max"] or thermal_spike:
        score = min(1, max(z["temp_c"], 0) / 12 + (0.4 if last["temp_c"] > CFG["hard_limits"]["temp_c_max"] else 0))
        findings.append(("thermal", score, thermal_spike,
                         f"ارتفاع حرارة (z={z['temp_c']:.1f}, آخر قراءة {last['temp_c']}°م)"))
    if not findings:
        result = {"segment": seg, "status": "normal", "z": z}
        if sensor_warnings:
            result["sensor_warnings"] = sensor_warnings
        return result
    kind, score, spike_flag, why = max(findings, key=lambda x: x[1])
    confidence = round(max(score, 0.5), 2)
    if spike_flag:
        confidence = max(confidence, CFG["spike_confidence_floor"])
    result = {"segment": seg, "status": "anomaly", "issue": kind, "confidence": confidence,
              "spike_triggered": spike_flag, "evidence": why, "z": z, "last_ts": last["timestamp"]}
    if sensor_warnings:
        result["sensor_warnings"] = sensor_warnings
    return result

# ---------------- 2) وكيل تقييم المخاطر ----------------
def risk_agent(d):
    if d["status"] == "normal":
        return {"level": "NONE", "safety_urgent": False, "needs_human_escalation": False}
    c = d["confidence"]; k = d["issue"]
    if k == "leak" and c >= 0.7: lvl = "CRITICAL"
    elif c >= 0.8: lvl = "HIGH"
    elif c >= 0.6: lvl = "MEDIUM"
    else: lvl = "LOW"
    needs_human = c < 0.65 or lvl in ("CRITICAL", "HIGH") or d.get("spike_triggered", False)
    return {"level": lvl, "safety_urgent": lvl == "CRITICAL", "needs_human_escalation": needs_human}

# ---------------- 3) وكيل التحقق من العقود (استرجاع مبسّط RAG) ----------------
def _tok(t): return set(re.findall(r"\w+", t))

def contract_agent(seg, issue, risk_level, today=None):
    today = today or date.today()
    db = _load("data/contracts.json")["contracts"]
    c = next((x for x in db if seg in x["segments"]), None)
    if not c:
        return {"covered": False, "valid": False, "reason": "لا يوجد عقد صيانة مرتبط بهذا المقطع", "refs": []}
    valid = date.fromisoformat(c["valid_from"]) <= today <= date.fromisoformat(c["valid_to"])
    refs, covered, excluded = [], False, False
    q = _tok(AR[issue])
    for cl in c["clauses"]:
        if cl["kind"] in ("coverage", "exclusion") and issue in cl.get("covers", []):
            refs.append({"clause": cl["id"], "text": cl["text"], "score": len(q & _tok(cl["text"]))})
            if cl["kind"] == "coverage": covered = True
            else: excluded = True
        if cl["kind"] in ("sla", "liability"):
            refs.append({"clause": cl["id"], "text": cl["text"], "score": 0})
    sla_key = {"CRITICAL": "critical", "HIGH": "high"}.get(risk_level, "normal") + "_response_hours"
    ok = valid and covered and not excluded
    reason = ("العقد ساري والخدمة مشمولة" if ok else
              "العقد منتهي الصلاحية" if not valid else
              "العطل مستثنى صراحة من العقد" if excluded else "العطل غير مذكور ضمن التغطية")
    return {"contract_id": c["contract_id"], "contractor": c["contractor"], "valid": valid,
            "covered": ok, "reason": reason, "sla_hours": c["sla"][sla_key], "refs": refs}

# ---------------- 4) وكيل تحليل التكلفة ----------------
def cost_agent(issue, contract):
    loss = COSTS["product_loss_per_hour"][issue]; opts = COSTS["options"][issue]; out = []
    h = opts["contractor"]["hours"]
    if contract.get("covered"):
        out.append({"option": "تدخل المقاول (ضمن العقد)", "direct_cost": 0, "downtime_loss": loss * h, "hours": h})
    else:
        out.append({"option": "مقاول بأمر شراء خارج العقد", "direct_cost": opts["contractor"]["cost"], "downtime_loss": loss * h, "hours": h})
    h = opts["in_house"]["hours"]
    out.append({"option": "فريق داخلي", "direct_cost": opts["in_house"]["cost"], "downtime_loss": loss * h, "hours": h})
    h = COSTS["defer_hours"]
    out.append({"option": f"التأجيل {h} ساعة (غير موصى به للحالات الحرجة)", "direct_cost": 0, "downtime_loss": loss * h, "hours": h})
    for o in out: o["total"] = o["direct_cost"] + o["downtime_loss"]
    return sorted(out, key=lambda o: o["total"])
