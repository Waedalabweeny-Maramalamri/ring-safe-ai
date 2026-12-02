"""يولّد outputs/dashboard.html من outputs/report.json (عربي RTL، بلا مكتبات خارجية).
التشغيل:  python src/make_dashboard.py   ثم افتح outputs/dashboard.html في المتصفح."""
import json, os, html
from datetime import datetime

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
SRC = os.path.join(ROOT, "outputs", "report.json")
OUT = os.path.join(ROOT, "outputs", "dashboard.html")

AR_ISSUE = {"leak": "تسرب", "blockage": "انسداد محتمل", "thermal": "اختلال حراري"}
COLOR = {"CRITICAL": "#c0392b", "HIGH": "#e67e22", "MEDIUM": "#d4ac0d", "LOW": "#2e86c1", "NONE": "#1e8449"}
AR_LEVEL = {"CRITICAL": "حرجة", "HIGH": "عالية", "MEDIUM": "متوسطة", "LOW": "منخفضة", "NONE": "طبيعي"}
e = lambda s: html.escape(str(s))

def card(r):
    if r["status"] == "sensor_fault":
        fm = "، ".join(e(m) for m in r.get("faulty_metrics", []))
        return f'''<div class="card" style="border-top:6px solid #7d3c98">
  <h2>{e(r["segment"])} <span class="badge" style="background:#7d3c98">عطل حساس</span></h2>
  <div class="esc">🔧 قراءات غير موثوقة: لا يُحكم على الأنبوب قبل فحص الحساس</div>
  <p><b>الحساسات المشتبه بها:</b> {fm}</p>
  <p><b>السبب:</b> {e(r.get("reason", ""))}</p>
  <p class="rec"><b>التوصية:</b> {e(r.get("recommendation", "فحص الحساس وصيانته، وعدم اعتبار المقطع سليماً"))}</p>
  <p class="muted">تتطلب موافقة المهندس المختص قبل أي إجراء.</p></div>'''
    if r["status"] == "normal":
        return f'''<div class="card" style="border-top:6px solid {COLOR["NONE"]}">
  <h2>{e(r["segment"])} <span class="badge" style="background:{COLOR["NONE"]}">طبيعي</span></h2>
  <p class="muted">لا توجد انحرافات عن خط الأساس.</p></div>'''
    d, k, c = r["diagnosis"], r["risk"], r["contract"]
    lvl = k["level"]
    alert = '<div class="alert">🚨 تنبيه سلامة عاجل أُرسل فوراً قبل التحقق التعاقدي</div>' if r.get("urgent_alert_sent_first") else ""
    esc = '<div class="esc">👷 تصعيد إلى مهندس مختص</div>' if k.get("needs_human_escalation") else ""
    refs = "".join(f'<li><b>البند {e(x["clause"])}:</b> {e(x["text"])}</li>' for x in c.get("refs", []))
    ok = c.get("covered")
    contract_cls = "good" if ok else "bad"
    sla = f'<p>SLA: استجابة خلال <b>{e(c["sla_hours"])}</b> ساعة</p>' if c.get("valid") and "sla_hours" in c else ""
    opts = "".join(
        f'<tr class="{"best" if i == 0 else ""}"><td>{e(o["option"])}</td><td>{o["direct_cost"]:,}</td>'
        f'<td>{o["downtime_loss"]:,}</td><td><b>{o["total"]:,}</b></td></tr>'
        for i, o in enumerate(r["cost_options"]))
    return f'''<div class="card" style="border-top:6px solid {COLOR.get(lvl, "#888")}">
  <h2>{e(r["segment"])} — {e(AR_ISSUE.get(d["issue"], d["issue"]))}
      <span class="badge" style="background:{COLOR.get(lvl, "#888")}">{AR_LEVEL.get(lvl, lvl)} · {e(lvl)}</span></h2>
  {alert}{esc}
  <p><b>الثقة:</b> {d["confidence"]:.0%} &nbsp;|&nbsp; <b>الدليل:</b> {e(d["evidence"])}</p>
  <div class="contract {contract_cls}"><b>العقد:</b> {e(c.get("contract_id", "—"))} ({e(c.get("contractor", "—"))}) — {e(c["reason"])}</div>
  {sla}
  <details><summary>بنود العقد ذات الصلة</summary><ul>{refs}</ul></details>
  <table><tr><th>الخيار (ريال)</th><th>تكلفة مباشرة</th><th>خسارة التوقف</th><th>الإجمالي</th></tr>{opts}</table>
  <p class="rec"><b>التوصية:</b> {e(r["recommendation"])}</p>
  <p class="muted">تتطلب موافقة المهندس المختص قبل أي إجراء.</p></div>'''

def build(reports):
    n_anom = sum(1 for r in reports if r["status"] == "anomaly")
    n_sens = sum(1 for r in reports if r["status"] == "sensor_fault")
    n_crit = sum(1 for r in reports if r["status"] == "anomaly" and r["risk"]["level"] == "CRITICAL")
    cards = "\n".join(card(r) for r in reports)
    return f'''<!DOCTYPE html><html lang="ar" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>RING-SAFE AI — لوحة المراقبة</title>
<style>
body{{font-family:"Segoe UI",Tahoma,Arial,sans-serif;background:#f4f6f8;color:#1c2833;margin:0}}
header{{background:#17202a;color:#fff;padding:18px 28px}} header h1{{margin:0;font-size:24px}}
header p{{margin:4px 0 0;color:#aeb6bf;font-size:14px}}
.summary{{display:flex;gap:14px;padding:18px 28px;flex-wrap:wrap}}
.stat{{background:#fff;border-radius:10px;padding:12px 22px;box-shadow:0 1px 3px #0002}}
.stat b{{font-size:26px;display:block}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(430px,1fr));gap:18px;padding:0 28px 28px}}
.card{{background:#fff;border-radius:10px;padding:16px 20px;box-shadow:0 1px 4px #0003}}
.card h2{{margin:0 0 10px;font-size:19px}}
.badge{{color:#fff;font-size:13px;padding:3px 10px;border-radius:12px;margin-right:8px;vertical-align:middle}}
.alert{{background:#fdedec;color:#922b21;border:1px solid #e6b0aa;padding:8px 12px;border-radius:6px;margin:8px 0;font-weight:bold}}
.esc{{background:#fef5e7;color:#9c640c;border:1px solid #f5cba7;padding:6px 12px;border-radius:6px;margin:8px 0}}
.contract{{padding:8px 12px;border-radius:6px;margin:8px 0}} .good{{background:#eafaf1}} .bad{{background:#fdedec}}
table{{width:100%;border-collapse:collapse;margin-top:8px;font-size:14px}}
th,td{{border-bottom:1px solid #e5e8e8;padding:6px;text-align:right}} th{{background:#f2f4f4}}
tr.best td{{background:#eafaf1}} .rec{{background:#ebf5fb;padding:8px 12px;border-radius:6px}}
.muted{{color:#7b8794;font-size:13px}} details{{margin:6px 0}} summary{{cursor:pointer;color:#2471a3}}
footer{{padding:14px 28px;color:#7b8794;font-size:13px}}
</style></head><body>
<header><h1>RING-SAFE AI — لوحة مراقبة الأنابيب</h1>
<p>بيانات محاكاة · النظام استشاري ولا ينفذ أي إجراء تشغيلي · آخر تحديث {datetime.now():%Y-%m-%d %H:%M}</p></header>
<div class="summary">
<div class="stat"><b>{len(reports)}</b>مقاطع مراقَبة</div>
<div class="stat"><b>{n_anom}</b>حالات شاذة</div>
<div class="stat" style="color:#c0392b"><b>{n_crit}</b>حالات حرجة</div>
<div class="stat" style="color:#7d3c98"><b>{n_sens}</b>أعطال حساسات</div></div>
<div class="grid">{cards}</div>
<footer>الاستخدام المسؤول: شفافية الأدلة · إشراف بشري إلزامي · لا قرارات مستقلة · ثقة معلنة · قابلية التدقيق (report.json)</footer>
</body></html>'''

if __name__ == "__main__":
    with open(SRC, encoding="utf-8") as f:
        reports = json.load(f)
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(build(reports))
    print("تم إنشاء:", os.path.abspath(OUT))
