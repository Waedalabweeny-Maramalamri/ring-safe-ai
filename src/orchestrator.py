"""المنسّق: يشغّل الوكلاء بالترتيب ويولّد تقرير للمهندس. (قابل للربط مع watsonx Orchestrate)"""
import json, os
from datetime import datetime
from agents import load_readings, diagnosis_agent, risk_agent, contract_agent, cost_agent, AR, COSTS, sensor_health

def run(path=None, today=None):
    reports = []
    for seg, rows in load_readings(path).items():
        d = diagnosis_agent(seg, rows)
        if d["status"] == "sensor_fault":
            # عطل حساس: لا عقود ولا تكلفة، تصعيد إلزامي لمهندس
            reports.append({
                "segment": seg,
                "status": "sensor_fault",
                "faulty_metrics": d["faulty_metrics"],
                "reason": d["reason"],
                "recommendation": "فحص الحساس وصيانته، وعدم اعتبار المقطع سليماً",
                "human_approval_required": True,
            }); continue
        if d["status"] == "normal":
            reports.append({"segment": seg, "status": "normal"}); continue
        r = risk_agent(d)
        urgent_alert = r["safety_urgent"]   # تنبيه السلامة يصدر قبل أي تحقق تعاقدي
        c = contract_agent(seg, d["issue"], r["level"], today)
        costs = cost_agent(d["issue"], c)
        rec = costs[0]["option"]
        if r["level"] == "CRITICAL":
            rec = "عزل المقطع وفق إجراءات السلامة ثم: " + rec
        reports.append({"segment": seg, "status": "anomaly",
                        "diagnosis": {k: d[k] for k in ("issue", "confidence", "evidence", "last_ts")},
                        "risk": r, "urgent_alert_sent_first": urgent_alert, "contract": c,
                        "cost_options": costs, "recommendation": rec, "human_approval_required": True})
    return reports

def to_markdown(reports):
    L = ["# تقرير RING-SAFE AI", f"_{datetime.now():%Y-%m-%d %H:%M}_", "",
         "> التوصيات استشارية؛ لا يُنفَّذ أي إجراء تشغيلي دون موافقة المهندس المختص.", ""]
    for r in reports:
        if r["status"] == "sensor_fault":
            L += [
                f"## {r['segment']} 🔧 عطل حساس",
                f"- **المقاييس المتأثرة:** {', '.join(r['faulty_metrics'])}",
                f"- **السبب:** {r['reason']}",
                f"- **التوصية:** {r['recommendation']}",
                "- 👷 **تصعيد إلزامي لمهندس مختص — لا يُعتمد على هذا المقطع**",
                "",
            ]; continue
        if r["status"] == "normal":
            L += [f"## {r['segment']} ✅ طبيعي", ""]; continue
        d, k, c = r["diagnosis"], r["risk"], r["contract"]
        L += [f"## {r['segment']} ⚠️ {AR[d['issue']]} — الخطورة: {k['level']}",
              f"- الثقة: {d['confidence']:.0%} | الدليل: {d['evidence']}"]
        if r["urgent_alert_sent_first"]: L.append("- 🚨 **تنبيه سلامة عاجل أُرسل فوراً قبل التحقق التعاقدي**")
        if k["needs_human_escalation"]: L.append("- 👷 تصعيد إلى مهندس مختص")
        L.append(f"- العقد: {c.get('contract_id','—')} ({c.get('contractor','—')}) ← {c['reason']}")
        if "sla_hours" in c and c.get("valid"): L.append(f"- SLA: استجابة خلال {c['sla_hours']} ساعة")
        for ref in c["refs"]: L.append(f"  - البند {ref['clause']}: {ref['text']}")
        L.append(f"- الخيارات ({COSTS['currency']}):")
        for o in r["cost_options"]:
            L.append(f"  - {o['option']}: الإجمالي {o['total']:,} (مباشر {o['direct_cost']:,} + خسارة توقف {o['downtime_loss']:,})")
        L += [f"- **التوصية:** {r['recommendation']}", ""]
    return "\n".join(L)

if __name__ == "__main__":
    reps = run()
    out = os.path.join(os.path.dirname(__file__), "..", "outputs")
    os.makedirs(out, exist_ok=True)
    json.dump(reps, open(os.path.join(out, "report.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    md = to_markdown(reps)
    open(os.path.join(out, "report.md"), "w", encoding="utf-8").write(md)
    print(md)
