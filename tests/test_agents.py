import sys, os, subprocess, statistics, csv, tempfile
from datetime import date
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import orchestrator
from agents import diagnosis_agent, risk_agent, _spike, CFG, sensor_health, load_readings

TODAY = date(2026, 12, 1)

def _data():
    p = os.path.join(os.path.dirname(__file__), "..", "src", "generate_data.py")
    subprocess.run([sys.executable, p], check=True, capture_output=True)

def test_detection():
    _data()
    r = {x["segment"]: x for x in orchestrator.run(today=TODAY)}
    assert r["S-01"]["status"] == "normal"
    assert r["S-02"]["diagnosis"]["issue"] == "leak"
    assert r["S-03"]["diagnosis"]["issue"] == "blockage"
    assert r["S-04"]["diagnosis"]["issue"] == "thermal"

def test_contract_logic():
    r = {x["segment"]: x for x in orchestrator.run(today=TODAY)}
    assert r["S-02"]["contract"]["covered"] is True
    assert r["S-03"]["contract"]["valid"] is False
    assert r["S-04"]["contract"]["covered"] is False

def test_safety_first():
    r = {x["segment"]: x for x in orchestrator.run(today=TODAY)}
    if r["S-02"]["risk"]["level"] == "CRITICAL":
        assert r["S-02"]["urgent_alert_sent_first"] is True

# --------------- اختبارات كشف الارتفاعات المتتالية ---------------

def _make_rows(spike_count):
    """
    بناء قائمة صفوف اصطناعية مع تباين حقيقي في الأساس.
    الأساس: 100 قراءة تتأرجح بين 48 و52 بانحراف معياري ~1.15.
    النافذة: (window_rows - spike_count) قراءة عادية (dp≈50, adb≈50)
             + spike_count قراءة شاذة بـ dp=0.0 وadb=200.0.
    تضمن أن متوسط النافذة كاملاً سليم (ضمن z_alert) عند spike_count<=3 من 10.
    """
    nb = CFG["baseline_rows"]
    nw = CFG["window_rows"]
    # أساس بتباين حقيقي: تتناوب بين 48 و52
    base_vals_dp  = [48.0 if i % 2 == 0 else 52.0 for i in range(nb)]  # sd=2.0, mu=50
    base_vals_adb = [48.0 if i % 2 == 0 else 52.0 for i in range(nb)]
    mu_dp  = statistics.mean(base_vals_dp)   # 50.0
    sd_dp  = statistics.pstdev(base_vals_dp) # 2.0
    mu_adb = statistics.mean(base_vals_adb)  # 50.0
    sd_adb = statistics.pstdev(base_vals_adb)# 2.0

    # قيمة شاذة: z = (v - mu) / sd > z_alert  أو < -z_alert
    # نختار z=10 لضمان تجاوز z_alert=3 بفارق كافٍ
    dp_spike  = mu_dp  - 10 * sd_dp   # 50 - 20 = 30 → z=-10 < -3 ✓
    adb_spike = mu_adb + 10 * sd_adb  # 50 + 20 = 70 → z=+10 > +3 ✓

    # متوسط النافذة مع spike_count قراءات شاذة من أصل nw:
    # mean_win_dp = (normal_count*50 + spike_count*30) / 10
    # z_win = (mean_win_dp - 50) / 2
    # عند spike_count=3: mean = (7*50+3*30)/10=43 → z=(43-50)/2=-3.5 < -3 → شرط أصلي يتحقق!
    # لذلك نحتاج spike_count صغير كافٍ لألا يؤثر على المتوسط:
    # عند spike_count=1: mean=(9*50+1*30)/10=48 → z=(48-50)/2=-1 > -3 → متوسط سليم ✓
    # لكن عند spike_count=3: z_win=-3.5 < -3 → قد يتحقق الشرط الأصلي أيضاً
    # هذا مقبول: نختبر أن الكشف يعمل (بأي من الشرطين)، والاختبار الثاني يتحقق من الغياب

    normal_count = nw - spike_count

    def row(dp, adb):
        return {
            "timestamp": "2026-01-01T00:00:00",
            "segment_id": "S-TEST",
            "temp_c": 40.0,
            "acoustic_db": adb,
            "vibration_mm_s": 1.0,
            "up_pressure_bar": 50.0,
            "down_pressure_bar": dp,
            "flow_m3h": 50.0,
        }

    base_rows  = [row(dp, adb) for dp, adb in zip(base_vals_dp, base_vals_adb)]
    norm_rows  = [row(50.0, 50.0)] * normal_count
    spike_rows = [row(dp_spike, adb_spike)] * spike_count
    return base_rows + norm_rows + spike_rows


def test_spike_three_consecutive_detected():
    """3 قراءات متتالية (z=±10 لكل منها) تُنتج إنذاراً حتى لو لم يكن الشرط الأصلي وحده كافياً.
    يتحقق أن diagnosis_agent يرجع status=anomaly وissue=leak.
    """
    rows = _make_rows(spike_count=CFG["spike_consecutive"])
    result = diagnosis_agent("S-TEST", rows)
    assert result["status"] == "anomaly", (
        f"توقعنا anomaly لكن الحالة: {result['status']} | z={result.get('z')}"
    )
    assert result["issue"] == "leak", (
        f"توقعنا leak لكن المشكلة المكتشفة: {result['issue']}"
    )


def test_single_spike_isolated_no_alert():
    """قراءة شاذة واحدة معزولة (spike_count=1 < spike_consecutive=3) لا تُنتج إنذاراً.
    متوسط النافذة: z_win_dp = (9*50 + 1*30)/10 - 50)/2 = -1 → لا يتجاوز z_alert=3.
    _spike: آخر 3 قراءات = [50, 50, 30] → ليست كلها شاذة → False.
    """
    rows = _make_rows(spike_count=1)
    result = diagnosis_agent("S-TEST", rows)
    assert result["status"] == "normal", (
        f"توقعنا normal لكن الحالة: {result['status']} | z={result.get('z')}"
    )


# --------------- اختبارات الارتفاعات المتتالية — الانسداد ---------------

def _make_blockage_rows(spike_count):
    """
    صفوف اصطناعية لاختبار blockage_spike:
    الأساس: 100 قراءة up_pressure_bar بين 48 و52 (mu=50, sd=2)، flow_m3h مماثل.
    النافذة: (window_rows - spike_count) قراءة عادية +
             spike_count قراءة شاذة (up=70, flow=10 → z=+10 و z=-20).
    """
    nb = CFG["baseline_rows"]
    nw = CFG["window_rows"]
    base_up   = [48.0 if i % 2 == 0 else 52.0 for i in range(nb)]  # sd=2, mu=50
    base_flow = [48.0 if i % 2 == 0 else 52.0 for i in range(nb)]  # sd=2, mu=50
    mu_up   = statistics.mean(base_up)
    sd_up   = statistics.pstdev(base_up)
    mu_flow = statistics.mean(base_flow)
    sd_flow = statistics.pstdev(base_flow)
    # z=+10 لضغط المدخل (ارتفاع)، z=-10 للتدفق (هبوط)
    up_spike   = mu_up   + 10 * sd_up
    flow_spike = mu_flow - 10 * sd_flow

    normal_count = nw - spike_count

    def row(up, flow):
        return {
            "timestamp": "2026-01-01T00:00:00",
            "segment_id": "S-TEST",
            "temp_c": 40.0,
            "acoustic_db": 50.0,
            "vibration_mm_s": 1.0,
            "up_pressure_bar": up,
            "down_pressure_bar": 50.0,
            "flow_m3h": flow,
        }

    base_rows  = [row(u, fl) for u, fl in zip(base_up, base_flow)]
    norm_rows  = [row(50.0, 50.0)] * normal_count
    spike_rows = [row(up_spike, flow_spike)] * spike_count
    return base_rows + norm_rows + spike_rows


def test_blockage_spike_three_consecutive_detected():
    """3 قراءات متتالية بارتفاع شديد لضغط المدخل وهبوط التدفق تُنتج إنذار انسداد."""
    rows = _make_blockage_rows(spike_count=CFG["spike_consecutive"])
    result = diagnosis_agent("S-TEST", rows)
    assert result["status"] == "anomaly", (
        f"توقعنا anomaly (انسداد) لكن الحالة: {result['status']} | z={result.get('z')}"
    )
    assert result["issue"] == "blockage", (
        f"توقعنا blockage لكن المشكلة المكتشفة: {result['issue']}"
    )


def test_blockage_single_spike_isolated_no_alert():
    """قراءة انسداد شاذة واحدة معزولة لا تُنتج إنذاراً."""
    rows = _make_blockage_rows(spike_count=1)
    result = diagnosis_agent("S-TEST", rows)
    assert result["status"] == "normal", (
        f"توقعنا normal (انسداد-معزول) لكن الحالة: {result['status']} | z={result.get('z')}"
    )


# --------------- اختبارات الارتفاعات المتتالية — الاختلال الحراري ---------------

def _make_thermal_rows(spike_count):
    """
    صفوف اصطناعية لاختبار thermal_spike:
    الأساس: 100 قراءة temp_c بين 38 و42 (mu=40, sd=2).
    النافذة: (window_rows - spike_count) قراءة عادية (temp=40) +
             spike_count قراءة شاذة (temp=60 → z=+10).
    الحرارة تبقى دون 85 (عتبة المطلقة) لاختبار شرط الارتفاع فقط.
    """
    nb = CFG["baseline_rows"]
    nw = CFG["window_rows"]
    base_temp = [38.0 if i % 2 == 0 else 42.0 for i in range(nb)]  # sd=2, mu=40
    mu_temp = statistics.mean(base_temp)
    sd_temp = statistics.pstdev(base_temp)
    # z=+10 ← ارتفاع شديد، لكن temp < 85 لتجنب شرط المطلق
    temp_spike = min(mu_temp + 10 * sd_temp, 84.0)

    normal_count = nw - spike_count

    def row(temp):
        return {
            "timestamp": "2026-01-01T00:00:00",
            "segment_id": "S-TEST",
            "temp_c": temp,
            "acoustic_db": 50.0,
            "vibration_mm_s": 1.0,
            "up_pressure_bar": 50.0,
            "down_pressure_bar": 50.0,
            "flow_m3h": 50.0,
        }

    base_rows  = [row(t) for t in base_temp]
    norm_rows  = [row(40.0)] * normal_count
    spike_rows = [row(temp_spike)] * spike_count
    return base_rows + norm_rows + spike_rows


def test_thermal_spike_three_consecutive_detected():
    """3 قراءات متتالية بارتفاع حراري شديد (دون 85°م) تُنتج إنذار اختلال حراري."""
    rows = _make_thermal_rows(spike_count=CFG["spike_consecutive"])
    result = diagnosis_agent("S-TEST", rows)
    assert result["status"] == "anomaly", (
        f"توقعنا anomaly (حراري) لكن الحالة: {result['status']} | z={result.get('z')}"
    )
    assert result["issue"] == "thermal", (
        f"توقعنا thermal لكن المشكلة المكتشفة: {result['issue']}"
    )


def test_thermal_single_spike_isolated_no_alert():
    """قراءة حرارية شاذة واحدة معزولة (دون 85°م) لا تُنتج إنذاراً."""
    rows = _make_thermal_rows(spike_count=1)
    result = diagnosis_agent("S-TEST", rows)
    assert result["status"] == "normal", (
        f"توقعنا normal (حراري-معزول) لكن الحالة: {result['status']} | z={result.get('z')}"
    )


# --------------- اختبار تسرب بالارتفاع المتتالي فقط (متوسط النافذة سليم) ---------------

def _make_mild_leak_rows():
    """
    3 قراءات ذيل فقط تتجاوز عتبة z_alert فردياً (z=±3.5)،
    لكن متوسط النافذة كاملاً يبقى ضمن [-3, +3]:
      - down_pressure_bar spike: v=43 → z_per=-3.5 ✓ | z_win=-1.05 (لا يتجاوز العتبة)
      - acoustic_db      spike: v=57 → z_per=+3.5 ✓ | z_win=+1.05 (لا يتجاوز العتبة)
    هذا يضمن أن الكشف يعتمد على leak_spike فقط، لا على الشرط المتوسط.
    """
    nb = CFG["baseline_rows"]
    nw = CFG["window_rows"]
    n  = CFG["spike_consecutive"]  # 3

    # أساس ثابت: mu=50, sd=2 (تتناوب 48/52)
    base_dp  = [48.0 if i % 2 == 0 else 52.0 for i in range(nb)]
    base_adb = [48.0 if i % 2 == 0 else 52.0 for i in range(nb)]
    mu = 50.0; sd = 2.0

    # قيم الذيل: z_per = ±3.5 → تجاوز عتبة z_alert=3 فردياً
    dp_spike  = mu - 3.5 * sd   # = 43.0  → z_per = -3.5
    adb_spike = mu + 3.5 * sd   # = 57.0  → z_per = +3.5

    # z_win_dp  = ((nw-n)*50 + n*43) / nw - 50) / 2 = (350+129)/10 - 50) / 2 = -1.05 < 3 ✓
    # z_win_adb = ((nw-n)*50 + n*57) / nw - 50) / 2 = +1.05 < 3 ✓

    normal_count = nw - n

    def row(dp, adb):
        return {
            "timestamp": "2026-01-01T00:00:00",
            "segment_id": "S-TEST",
            "temp_c": 40.0,
            "acoustic_db": adb,
            "vibration_mm_s": 1.0,
            "up_pressure_bar": 50.0,
            "down_pressure_bar": dp,
            "flow_m3h": 50.0,
        }

    base_rows  = [row(dp, adb) for dp, adb in zip(base_dp, base_adb)]
    norm_rows  = [row(50.0, 50.0)] * normal_count
    spike_rows = [row(dp_spike, adb_spike)] * n
    return base_rows + norm_rows + spike_rows


def test_leak_spike_only_risk_values():
    """
    تسرب يُكتشف بالارتفاع المتتالي (3 قراءات ذيل) بينما متوسط النافذة لا يتجاوز العتبة.
    يتحقق: level=="CRITICAL" و safety_urgent==True (confidence >= spike_confidence_floor=0.75 >= 0.70).
    """
    rows = _make_mild_leak_rows()

    # تحقق أن متوسط النافذة لا يتجاوز z_alert (شرط المتوسط يجب أن يكون False)
    mu_base  = 50.0
    sd_base  = 2.0
    za       = CFG["z_alert"]
    nw       = CFG["window_rows"]
    win_dp   = [r["down_pressure_bar"] for r in rows[-nw:]]
    win_adb  = [r["acoustic_db"]       for r in rows[-nw:]]
    z_win_dp  = (statistics.mean(win_dp)  - mu_base) / sd_base
    z_win_adb = (statistics.mean(win_adb) - mu_base) / sd_base
    assert abs(z_win_dp)  < za, f"z_win_dp={z_win_dp:.3f} يجب أن يبقى دون العتبة {za}"
    assert abs(z_win_adb) < za, f"z_win_adb={z_win_adb:.3f} يجب أن يبقى دون العتبة {za}"

    # تحقق أن leak_spike نشط (الذيل يتجاوز z_alert فردياً)
    from agents import _spike
    assert _spike(rows, "down_pressure_bar", direction=-1), "leak_spike (dp) يجب أن يكون True"
    assert _spike(rows, "acoustic_db",       direction= 1), "leak_spike (adb) يجب أن يكون True"

    # تشخيص وتقييم المخاطر
    diag = diagnosis_agent("S-TEST", rows)
    assert diag["status"] == "anomaly", f"توقعنا anomaly، الحالة: {diag['status']}"
    assert diag["issue"]  == "leak",    f"توقعنا leak، المشكلة: {diag['issue']}"
    assert diag.get("spike_triggered") is True, "spike_triggered يجب أن يكون True"
    assert diag["confidence"] >= CFG["spike_confidence_floor"], (
        f"confidence={diag['confidence']} يجب أن يكون >= spike_confidence_floor={CFG['spike_confidence_floor']}")

    risk = risk_agent(diag)
    assert risk["level"] == "CRITICAL", (
        f"توقعنا level=CRITICAL (تسرب بـ confidence>={diag['confidence']}>=0.70)، الحالي: {risk['level']}")
    assert risk["safety_urgent"] is True, "safety_urgent يجب أن يكون True للمستوى CRITICAL"

    print("\n--- test_leak_spike_only_risk_values ---")
    print(f"  z_win_dp  = {z_win_dp:.3f}  (< z_alert={za} ✓ متوسط النافذة سليم)")
    print(f"  z_win_adb = {z_win_adb:.3f}  (< z_alert={za} ✓ متوسط النافذة سليم)")
    print(f"  diagnosis : status={diag['status']}, issue={diag['issue']}, confidence={diag['confidence']}, spike_triggered={diag.get('spike_triggered')}")
    print(f"  risk      : level={risk['level']}, safety_urgent={risk['safety_urgent']}, needs_human_escalation={risk['needs_human_escalation']}")
    print("----------------------------------------")


def test_blockage_spike_needs_escalation():
    """انسداد مكتشف بالارتفاع المتتالي وحده يُولّد needs_human_escalation=True ومستوى خطورة != NONE."""
    rows = _make_blockage_rows(spike_count=CFG["spike_consecutive"])
    diag = diagnosis_agent("S-TEST", rows)
    assert diag["status"] == "anomaly", f"توقعنا anomaly، الحالة: {diag['status']}"
    assert diag["issue"] == "blockage", f"توقعنا blockage، المشكلة: {diag['issue']}"
    assert diag.get("spike_triggered") is True, "spike_triggered يجب أن يكون True للانسداد المتتالي"
    risk = risk_agent(diag)
    assert risk["level"] != "NONE", f"مستوى الخطورة يجب ألا يكون NONE، الحالي: {risk['level']}"
    assert risk["needs_human_escalation"] is True, (
        f"needs_human_escalation يجب أن يكون True (spike_triggered)، الحالي: {risk['needs_human_escalation']}")

    print("\n--- test_blockage_spike_needs_escalation ---")
    print(f"  diagnosis : issue={diag['issue']}, confidence={diag['confidence']}, spike_triggered={diag.get('spike_triggered')}")
    print(f"  risk      : level={risk['level']}, needs_human_escalation={risk['needs_human_escalation']}")
    print("----------------------------------------")


def test_thermal_spike_needs_escalation():
    """اختلال حراري مكتشف بالارتفاع المتتالي وحده يُولّد needs_human_escalation=True ومستوى خطورة != NONE."""
    rows = _make_thermal_rows(spike_count=CFG["spike_consecutive"])
    diag = diagnosis_agent("S-TEST", rows)
    assert diag["status"] == "anomaly", f"توقعنا anomaly، الحالة: {diag['status']}"
    assert diag["issue"] == "thermal", f"توقعنا thermal، المشكلة: {diag['issue']}"
    assert diag.get("spike_triggered") is True, "spike_triggered يجب أن يكون True للاختلال الحراري المتتالي"
    risk = risk_agent(diag)
    assert risk["level"] != "NONE", f"مستوى الخطورة يجب ألا يكون NONE، الحالي: {risk['level']}"
    assert risk["needs_human_escalation"] is True, (
        f"needs_human_escalation يجب أن يكون True (spike_triggered)، الحالي: {risk['needs_human_escalation']}")

    print("\n--- test_thermal_spike_needs_escalation ---")
    print(f"  diagnosis : issue={diag['issue']}, confidence={diag['confidence']}, spike_triggered={diag.get('spike_triggered')}")
    print(f"  risk      : level={risk['level']}, needs_human_escalation={risk['needs_human_escalation']}")
    print("----------------------------------------")


def _make_up_pressure_only_rows():
    """
    ارتفاع متتالٍ في up_pressure_bar فقط (3 قراءات z=+10) مع flow_m3h طبيعي تماماً.
    شرط blockage_spike يتطلب ارتفاع up_pressure_bar *و* هبوط flow_m3h معاً — هنا flow سليم.
    """
    nb = CFG["baseline_rows"]
    nw = CFG["window_rows"]
    n  = CFG["spike_consecutive"]
    base_up = [48.0 if i % 2 == 0 else 52.0 for i in range(nb)]  # mu=50, sd=2
    mu_up = statistics.mean(base_up)
    sd_up = statistics.pstdev(base_up)
    up_spike = mu_up + 10 * sd_up   # z=+10 > +3 ✓

    normal_count = nw - n

    def row(up):
        return {
            "timestamp": "2026-01-01T00:00:00",
            "segment_id": "S-TEST",
            "temp_c": 40.0,
            "acoustic_db": 50.0,
            "vibration_mm_s": 1.0,
            "up_pressure_bar": up,
            "down_pressure_bar": 50.0,
            "flow_m3h": 50.0,   # تدفق طبيعي دائماً
        }

    base_rows  = [row(u) for u in base_up]
    norm_rows  = [row(50.0)] * normal_count
    spike_rows = [row(up_spike)] * n
    return base_rows + norm_rows + spike_rows


def test_up_pressure_spike_only_no_blockage():
    """
    ارتفاع متتالٍ في up_pressure_bar فقط مع flow_m3h طبيعي لا يُنتج إنذار انسداد.
    blockage_spike يتطلب كلا الشرطين معاً (up+flow) — غياب أحدهما يُبطله.
    """
    rows = _make_up_pressure_only_rows()
    from agents import _spike
    assert _spike(rows, "up_pressure_bar", direction=1), "up_pressure_bar spike يجب أن يكون True"
    assert not _spike(rows, "flow_m3h", direction=-1), "flow_m3h spike يجب أن يكون False (تدفق طبيعي)"
    result = diagnosis_agent("S-TEST", rows)
    assert not (result["status"] == "anomaly" and result.get("issue") == "blockage"), (
        f"ارتفاع up_pressure_bar وحده لا يجب أن يُنتج انسداداً — الحالة: {result['status']}, issue={result.get('issue')}")

    print("\n--- test_up_pressure_spike_only_no_blockage ---")
    print(f"  result: status={result['status']}, issue={result.get('issue','—')}")
    print("----------------------------------------")


# --------------- اختبار 1: قراءتان شاذتان (spike_count=2) وذيل [50, 30, 50] لا ينتجان إنذاراً ---------------

def test_two_consecutive_spikes_no_alert():
    """
    قراءتان شاذتان متتاليتان (spike_count=2) أقل من spike_consecutive=3 → لا إنذار.
    وقراءة شاذة واحدة في وسط الذيل [50, 30, 50] → _spike يرجع False → لا إنذار.
    """
    # الجزء الأول: spike_count=2 عبر _make_rows
    rows_2 = _make_rows(spike_count=2)
    nb = CFG["baseline_rows"]
    nw = CFG["window_rows"]
    mu_base, sd_base = 50.0, 2.0
    za = CFG["z_alert"]
    win_dp = [r["down_pressure_bar"] for r in rows_2[-nw:]]
    z_win_dp = (statistics.mean(win_dp) - mu_base) / sd_base
    assert abs(z_win_dp) < za, f"z_win_dp={z_win_dp:.3f} يجب أن يبقى دون العتبة {za} عند spike_count=2"
    assert not _spike(rows_2, "down_pressure_bar", direction=-1), (
        "_spike(dp, -1) يجب أن يكون False عند spike_count=2 < spike_consecutive=3")
    result_2 = diagnosis_agent("S-TEST", rows_2)
    assert result_2["status"] == "normal", (
        f"قراءتان شاذتان (spike_count=2) لا يجب أن تُنتج إنذاراً — الحالة: {result_2['status']}"
    )

    # الجزء الثاني: ذيل [شاذة, عادية, عادية] — الشاذة ليست الأخيرة ثلاثاً كاملة
    n = CFG["spike_consecutive"]  # 3
    base_dp  = [48.0 if i % 2 == 0 else 52.0 for i in range(nb)]
    base_adb = [48.0 if i % 2 == 0 else 52.0 for i in range(nb)]
    mu_dp = statistics.mean(base_dp)
    sd_dp = statistics.pstdev(base_dp)
    dp_spike = mu_dp - 10 * sd_dp   # z=-10 ✓

    _win_adb_cycle = iter([48.0, 52.0, 48.0, 52.0, 48.0, 52.0, 48.0, 52.0, 48.0, 52.0])

    def _row(dp, adb=None):
        # نستخدم adb متناوبة لمنع التجمّد الزائف في مقياس acoustic_db
        a = adb if adb is not None else next(_win_adb_cycle)
        return {"timestamp": "2026-01-01T00:00:00", "segment_id": "S-TEST",
                "temp_c": 40.0, "acoustic_db": a, "vibration_mm_s": 1.0,
                "up_pressure_bar": 50.0, "down_pressure_bar": dp, "flow_m3h": 50.0}

    base_rows = [_row(dp, adb) for dp, adb in zip(base_dp, base_adb)]
    # نافذة 10 قراءات: 7 عادية + شاذة + عادية + عادية
    # _spike يفحص rows[-3:] = [شاذة, عادية, عادية] → not all < -z_alert → False
    win_rows = ([_row(50.0)] * (nw - 3)) + [_row(dp_spike)] + [_row(50.0)] + [_row(50.0)]
    rows_mid = base_rows + win_rows
    assert not _spike(rows_mid, "down_pressure_bar", direction=-1), (
        "_spike يجب أن يكون False للذيل [شاذة, عادية, عادية]")
    result_mid = diagnosis_agent("S-TEST", rows_mid)
    assert result_mid["status"] == "normal", (
        f"ذيل [50, 30, 50] لا يجب أن يُنتج إنذاراً — الحالة: {result_mid['status']}"
    )

    print("\n--- test_two_consecutive_spikes_no_alert ---")
    print(f"  spike_count=2 → status={result_2['status']} ✓")
    print(f"  tail=[spike,normal,normal] → status={result_mid['status']} ✓")
    print("----------------------------------------")


# --------------- اختبار 2: تكاملي — CSV مؤقت لـ S-02 تسرب بالارتفاع المتتالي ---------------

_CSV_HEADER = ["timestamp", "segment_id", "temp_c", "acoustic_db",
               "vibration_mm_s", "up_pressure_bar", "down_pressure_bar", "flow_m3h"]


def _build_s02_leak_csv(path):
    """
    يكتب ملف CSV مؤقتاً لمقطع S-02:
    - 100 قراءة أساس: down_pressure_bar وacoustic_db تتناوبان 48/52 (mu=50, sd=2).
    - 7 قراءات نافذة عادية (dp=50, adb=50).
    - 3 قراءات ذيل شاذة: dp=30 (z=-10), adb=70 (z=+10) → leak_spike يتحقق.
    """
    nb = CFG["baseline_rows"]
    nw = CFG["window_rows"]
    n  = CFG["spike_consecutive"]   # 3
    mu, sd = 50.0, 2.0
    dp_spike  = mu - 10 * sd    # 30.0  → z=-10
    adb_spike = mu + 10 * sd    # 70.0  → z=+10

    rows = []
    for i in range(nb):
        v = 48.0 if i % 2 == 0 else 52.0
        rows.append(["2026-11-01T00:00:00", "S-02", 40.0, v, 1.0, 50.0, v, 50.0])
    for _ in range(nw - n):
        rows.append(["2026-12-01T00:00:00", "S-02", 40.0, 50.0, 1.0, 50.0, 50.0, 50.0])
    for _ in range(n):
        rows.append(["2026-12-01T01:00:00", "S-02", 40.0, adb_spike, 1.0, 50.0, dp_spike, 50.0])

    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(_CSV_HEADER)
        writer.writerows(rows)


def test_integration_temp_csv_s02_leak_critical():
    """
    اختبار تكاملي: CSV مؤقت لـ S-02 يحوي تسرباً بالارتفاع المتتالي.
    يتحقق: risk.level == "CRITICAL" و urgent_alert_sent_first == True.
    لا يلمس data/sensor_data.csv.
    """
    real_csv = os.path.join(os.path.dirname(__file__), "..", "data", "sensor_data.csv")
    mtime_before = os.path.getmtime(real_csv)

    with tempfile.NamedTemporaryFile(mode="w", suffix=".csv", delete=False, encoding="utf-8") as tf:
        tmp_path = tf.name

    try:
        _build_s02_leak_csv(tmp_path)
        reports = orchestrator.run(path=tmp_path, today=TODAY)
        assert len(reports) == 1, f"يجب أن يكون هناك مقطع واحد فقط (S-02)، الحالي: {len(reports)}"
        rep = reports[0]
        assert rep["segment"] == "S-02", f"المقطع يجب أن يكون S-02، الحالي: {rep['segment']}"
        assert rep["status"] == "anomaly", f"الحالة يجب أن تكون anomaly، الحالية: {rep['status']}"
        assert rep["risk"]["level"] == "CRITICAL", (
            f"مستوى الخطورة يجب أن يكون CRITICAL، الحالي: {rep['risk']['level']}")
        assert rep["urgent_alert_sent_first"] is True, (
            "urgent_alert_sent_first يجب أن يكون True (تنبيه السلامة يصدر أولاً)")
        assert os.path.getmtime(real_csv) == mtime_before, (
            "data/sensor_data.csv لا يجب أن يُعدَّل أثناء الاختبار!")
    finally:
        os.unlink(tmp_path)

    print("\n--- test_integration_temp_csv_s02_leak_critical ---")
    print(f"  segment={rep['segment']}, status={rep['status']}")
    print(f"  risk.level={rep['risk']['level']}, urgent_alert_sent_first={rep['urgent_alert_sent_first']}")
    print(f"  data/sensor_data.csv لم يُعدَّل ✓")
    print("----------------------------------------")


# --------------- اختبارات كشف عطل الحساس وانقطاع البيانات ---------------

def _make_flatline_rows(metric, flatline_val=None):
    """
    يبني صفوفاً اصطناعية بقاعدة حقيقية (100 قراءة متناوبة) + نافذة آخرها
    sensor_flatline_rows قراءة بقيمة ثابتة واحدة في المقياس المطلوب.
    """
    nb = CFG["baseline_rows"]
    nw = CFG["window_rows"]
    nf = CFG["sensor_flatline_rows"]

    # أساس بتباين حقيقي: تتناوب بين BASE-noise وBASE+noise
    _BASE = {"temp_c": 55.0, "acoustic_db": 42.0, "vibration_mm_s": 1.8,
             "up_pressure_bar": 62.0, "down_pressure_bar": 60.5, "flow_m3h": 410.0}

    def _row(**overrides):
        r = {k: (_BASE[k] + (1.0 if i % 2 == 0 else -1.0)) for i, k in enumerate(_BASE)}
        r["timestamp"] = "2026-01-01T00:00:00"
        r["segment_id"] = "S-TEST"
        r.update(overrides)
        return r

    base_rows = []
    for j in range(nb):
        rv = {k: (_BASE[k] + (1.0 if j % 2 == 0 else -1.0)) for k in _BASE}
        rv["timestamp"] = "2026-01-01T00:00:00"
        rv["segment_id"] = "S-TEST"
        base_rows.append(rv)

    # قيمة التجمّد: متوسط الأساس (للتأكد أنها ضمن المدى وليست طرفية)
    base_vals = [r[metric] for r in base_rows]
    fval = flatline_val if flatline_val is not None else round(statistics.mean(base_vals), 2)

    # نافذة: (nw - nf) قراءة عادية + nf قراءة متجمدة
    normal_win_count = max(nw - nf, 0)
    norm_win = []
    for j in range(normal_win_count):
        rv = {k: (_BASE[k] + (0.5 if j % 2 == 0 else -0.5)) for k in _BASE}
        rv["timestamp"] = "2026-01-01T00:00:00"
        rv["segment_id"] = "S-TEST"
        norm_win.append(rv)

    flat_win = []
    for _ in range(nf):
        rv = {k: (_BASE[k] + (0.5 if _ % 2 == 0 else -0.5)) for k in _BASE}
        rv[metric] = fval
        rv["timestamp"] = "2026-01-01T00:00:00"
        rv["segment_id"] = "S-TEST"
        flat_win.append(rv)

    return base_rows + norm_win + flat_win


def test_flatline_acoustic_db_produces_sensor_fault():
    """تجمّد acoustic_db يُنتج sensor_fault."""
    rows = _make_flatline_rows("acoustic_db")
    result = diagnosis_agent("S-TEST", rows)
    assert result["status"] == "sensor_fault", (
        f"توقعنا sensor_fault لتجمّد acoustic_db، الحالة: {result['status']}")
    assert "acoustic_db" in result["faulty_metrics"], (
        f"acoustic_db يجب أن يظهر في faulty_metrics: {result['faulty_metrics']}")
    print("\n--- test_flatline_acoustic_db_produces_sensor_fault ---")
    print(f"  status={result['status']}, faulty_metrics={result['faulty_metrics']}")
    print(f"  reason={result['reason']}")
    print("----------------------------------------")


def test_missing_down_pressure_produces_sensor_fault():
    """قيمة مفقودة (None) في down_pressure_bar تُنتج sensor_fault."""
    nb = CFG["baseline_rows"]
    nw = CFG["window_rows"]
    _BASE = {"temp_c": 55.0, "acoustic_db": 42.0, "vibration_mm_s": 1.8,
             "up_pressure_bar": 62.0, "down_pressure_bar": 60.5, "flow_m3h": 410.0}

    def _row(**overrides):
        r = {k: _BASE[k] for k in _BASE}
        r["timestamp"] = "2026-01-01T00:00:00"
        r["segment_id"] = "S-TEST"
        r.update(overrides)
        return r

    base_rows = [_row() for _ in range(nb)]
    # نافذة: كل القراءات بـ down_pressure_bar=None
    win_rows = [_row(down_pressure_bar=None) for _ in range(nw)]
    rows = base_rows + win_rows

    result = diagnosis_agent("S-TEST", rows)
    assert result["status"] == "sensor_fault", (
        f"توقعنا sensor_fault لقيمة None في down_pressure_bar، الحالة: {result['status']}")
    assert "down_pressure_bar" in result["faulty_metrics"], (
        f"down_pressure_bar يجب أن يظهر في faulty_metrics: {result['faulty_metrics']}")
    print("\n--- test_missing_down_pressure_produces_sensor_fault ---")
    print(f"  status={result['status']}, faulty_metrics={result['faulty_metrics']}")
    print("----------------------------------------")


def test_out_of_range_temp_c_produces_sensor_fault():
    """قيمة خارج المدى (temp_c=900) تُنتج sensor_fault."""
    nb = CFG["baseline_rows"]
    nw = CFG["window_rows"]
    _BASE = {"temp_c": 55.0, "acoustic_db": 42.0, "vibration_mm_s": 1.8,
             "up_pressure_bar": 62.0, "down_pressure_bar": 60.5, "flow_m3h": 410.0}

    def _row(**overrides):
        r = {k: _BASE[k] for k in _BASE}
        r["timestamp"] = "2026-01-01T00:00:00"
        r["segment_id"] = "S-TEST"
        r.update(overrides)
        return r

    base_rows = [_row() for _ in range(nb)]
    win_rows = [_row(temp_c=900.0) for _ in range(nw)]
    rows = base_rows + win_rows

    result = diagnosis_agent("S-TEST", rows)
    assert result["status"] == "sensor_fault", (
        f"توقعنا sensor_fault لـ temp_c=900، الحالة: {result['status']}")
    assert "temp_c" in result["faulty_metrics"], (
        f"temp_c يجب أن يظهر في faulty_metrics: {result['faulty_metrics']}")
    print("\n--- test_out_of_range_temp_c_produces_sensor_fault ---")
    print(f"  status={result['status']}, faulty_metrics={result['faulty_metrics']}")
    print("----------------------------------------")


def test_vibration_flatline_only_allows_leak_detection():
    """
    تجمّد vibration_mm_s وحده لا يمنع كشف تسرب حقيقي،
    ويظهر sensor_warnings في النتيجة.
    """
    nb = CFG["baseline_rows"]
    nw = CFG["window_rows"]
    nf = CFG["sensor_flatline_rows"]
    n  = CFG["spike_consecutive"]

    # أساس بتباين حقيقي للاهتزاز (sd=0.15 تقريباً)
    base_vib = [1.65 if i % 2 == 0 else 1.95 for i in range(nb)]  # mu=1.8, sd=0.15
    mu_dp, sd_dp = 50.0, 2.0
    dp_spike  = mu_dp - 10 * sd_dp   # z=-10 ✓
    adb_spike = mu_dp + 10 * sd_dp   # z=+10 ✓
    mu_vib = statistics.mean(base_vib)
    flatline_vib = round(mu_vib, 2)   # قيمة متجمدة ضمن المدى

    def _row(dp=50.0, adb=50.0, vib=None):
        return {
            "timestamp": "2026-01-01T00:00:00",
            "segment_id": "S-TEST",
            "temp_c": 40.0,
            "acoustic_db": adb,
            "vibration_mm_s": vib if vib is not None else 1.8,
            "up_pressure_bar": 50.0,
            "down_pressure_bar": dp,
            "flow_m3h": 50.0,
        }

    base_rows = []
    for j in range(nb):
        base_rows.append({**_row(dp=(48.0 if j % 2 == 0 else 52.0),
                                  adb=(48.0 if j % 2 == 0 else 52.0)),
                          "vibration_mm_s": base_vib[j]})

    # نافذة: (nf) قراءة بالاهتزاز متجمداً + (nw-nf) قراءة بالتسرب في الذيل
    # لضمان تجمّد الاهتزاز في النافذة الكاملة (10 قراءات)
    # وتسرب في آخر 3 قراءات
    normal_dp_count = nw - n
    win_rows = []
    for _ in range(normal_dp_count):
        win_rows.append({**_row(dp=50.0, adb=50.0), "vibration_mm_s": flatline_vib})
    for _ in range(n):
        win_rows.append({**_row(dp=dp_spike, adb=adb_spike), "vibration_mm_s": flatline_vib})

    rows = base_rows + win_rows

    result = diagnosis_agent("S-TEST", rows)
    # تحقق: لا sensor_fault (الاهتزاز وحده لا يمنع التشخيص)
    assert result["status"] != "sensor_fault", (
        f"تجمّد vibration وحده لا يجب أن يُنتج sensor_fault، الحالة: {result['status']}")
    # تحقق: تسرب مكتشف
    assert result["status"] == "anomaly" and result["issue"] == "leak", (
        f"يجب كشف تسرب رغم تجمّد الاهتزاز، الحالة: {result['status']}, issue={result.get('issue')}")
    # تحقق: sensor_warnings موجود
    assert "sensor_warnings" in result, "sensor_warnings يجب أن يظهر عند تجمّد الاهتزاز وحده"
    assert any("vibration_mm_s" in w for w in result["sensor_warnings"]), (
        f"sensor_warnings يجب أن يذكر vibration_mm_s: {result['sensor_warnings']}")
    print("\n--- test_vibration_flatline_only_allows_leak_detection ---")
    print(f"  status={result['status']}, issue={result.get('issue')}")
    print(f"  sensor_warnings={result['sensor_warnings']}")
    print("----------------------------------------")


def test_healthy_segment_no_sensor_fault():
    """مقطع سليم لا يُنتج sensor_fault (لا إنذار كاذب)."""
    nb = CFG["baseline_rows"]
    nw = CFG["window_rows"]
    _BASE = {"temp_c": 55.0, "acoustic_db": 42.0, "vibration_mm_s": 1.8,
             "up_pressure_bar": 62.0, "down_pressure_bar": 60.5, "flow_m3h": 410.0}

    def _row(j):
        # تباين طفيف (+0.5/-0.5) لضمان عدم التجمّد وعدم تكرار قيمة ثابتة
        return {k: (_BASE[k] + (0.5 if j % 3 == 0 else (-0.5 if j % 3 == 1 else 0.3))) for k in _BASE} | \
               {"timestamp": "2026-01-01T00:00:00", "segment_id": "S-TEST"}

    rows = [_row(j) for j in range(nb + nw)]
    faults = sensor_health(rows)
    assert faults == [], f"مقطع سليم لا يجب أن ينتج أعطال حساس: {faults}"
    result = diagnosis_agent("S-TEST", rows)
    assert result["status"] != "sensor_fault", (
        f"مقطع سليم لا يجب أن يُنتج sensor_fault، الحالة: {result['status']}")
    print("\n--- test_healthy_segment_no_sensor_fault ---")
    print(f"  status={result['status']} ✓")
    print("----------------------------------------")


def test_integration_csv_with_empty_field_no_crash_and_sensor_fault():
    """تكاملي: CSV مؤقت بحقل فارغ لا ينهار، ويُنتج sensor_fault."""
    nb = CFG["baseline_rows"]
    nw = CFG["window_rows"]
    _BASE_VALS = [55.0, 42.0, 1.8, 62.0, 60.5, 410.0]  # ترتيب METRICS

    rows_data = []
    for j in range(nb):
        vals = [str(v + (0.5 if j % 2 == 0 else -0.5)) for v in _BASE_VALS]
        rows_data.append(["2026-12-01T00:00:00", "S-X1"] + vals)
    # نافذة: كل down_pressure_bar فارغ
    _dp_idx = 4  # موضع down_pressure_bar في HEADER
    for j in range(nw):
        vals = [str(v + 0.1) for v in _BASE_VALS]
        vals[_dp_idx] = ""   # قيمة فارغة
        rows_data.append(["2026-12-01T01:00:00", "S-X1"] + vals)

    with tempfile.NamedTemporaryFile(mode="w", suffix=".csv", delete=False, encoding="utf-8") as tf:
        tmp_path = tf.name

    try:
        with open(tmp_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(_CSV_HEADER)
            writer.writerows(rows_data)

        # يجب ألا ينهار
        reports = orchestrator.run(path=tmp_path, today=TODAY)
        assert len(reports) == 1, f"يجب أن يكون هناك مقطع واحد فقط (S-X1)"
        rep = reports[0]
        assert rep["status"] == "sensor_fault", (
            f"يجب أن يُنتج sensor_fault لحقل فارغ، الحالة: {rep['status']}")
        assert "down_pressure_bar" in rep["faulty_metrics"], (
            f"down_pressure_bar يجب في faulty_metrics: {rep['faulty_metrics']}")
    finally:
        os.unlink(tmp_path)

    print("\n--- test_integration_csv_with_empty_field_no_crash_and_sensor_fault ---")
    print(f"  status={rep['status']}, faulty_metrics={rep['faulty_metrics']}")
    print("----------------------------------------")


def test_s05_produces_sensor_fault():
    """S-05 في البيانات المولّدة يُنتج sensor_fault (تجمّد acoustic_db)."""
    _data()   # تأكد من توليد البيانات
    r = {x["segment"]: x for x in orchestrator.run(today=TODAY)}
    assert "S-05" in r, "S-05 يجب أن يظهر في التقرير"
    rep = r["S-05"]
    assert rep["status"] == "sensor_fault", (
        f"S-05 يجب أن يُنتج sensor_fault، الحالة: {rep['status']}")
    assert "acoustic_db" in rep["faulty_metrics"], (
        f"acoustic_db يجب في faulty_metrics: {rep['faulty_metrics']}")
    # تأكد أن S-01..S-04 لم تتغير
    assert r["S-01"]["status"] == "normal", f"S-01 يجب أن يبقى طبيعياً: {r['S-01']['status']}"
    assert r["S-02"]["diagnosis"]["issue"] == "leak",     f"S-02 يجب أن يبقى تسرباً"
    assert r["S-03"]["diagnosis"]["issue"] == "blockage", f"S-03 يجب أن يبقى انسداداً"
    assert r["S-04"]["diagnosis"]["issue"] == "thermal",  f"S-04 يجب أن يبقى اختلالاً حرارياً"
    print("\n--- test_s05_produces_sensor_fault ---")
    print(f"  S-05 status={rep['status']}, faulty_metrics={rep['faulty_metrics']}")
    print(f"  S-01..S-04 نتائجهم لم تتغير ✓")
    print("----------------------------------------")


if __name__ == "__main__":      # تشغيل بدون pytest:  python tests/test_agents.py
    for f in (test_detection, test_contract_logic, test_safety_first,
              test_spike_three_consecutive_detected, test_single_spike_isolated_no_alert,
              test_blockage_spike_three_consecutive_detected, test_blockage_single_spike_isolated_no_alert,
              test_thermal_spike_three_consecutive_detected, test_thermal_single_spike_isolated_no_alert,
              test_leak_spike_only_risk_values,
              test_blockage_spike_needs_escalation,
              test_thermal_spike_needs_escalation,
              test_up_pressure_spike_only_no_blockage,
              test_two_consecutive_spikes_no_alert,
              test_integration_temp_csv_s02_leak_critical,
              # اختبارات عطل الحساس الجديدة
              test_flatline_acoustic_db_produces_sensor_fault,
              test_missing_down_pressure_produces_sensor_fault,
              test_out_of_range_temp_c_produces_sensor_fault,
              test_vibration_flatline_only_allows_leak_detection,
              test_healthy_segment_no_sensor_fault,
              test_integration_csv_with_empty_field_no_crash_and_sensor_fault,
              test_s05_produces_sensor_fault):
        f(); print("PASS", f.__name__)
