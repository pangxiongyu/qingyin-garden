"""Measure two index variants on the installed MySQL instance without modifying schema."""
import argparse
import json
import os
from pathlib import Path
import platform
from statistics import median
from time import perf_counter
from .core import ROOT, connect

CASES = (
    ("班组到期工单与作业工时","ix_order_team_date","""
        SELECT w.id,t.name,g.name AS site,COALESCE(SUM(l.hours),0) AS hours
        FROM work_orders w {hint} JOIN teams t ON t.id=w.team_id
        JOIN green_sites g ON g.id=w.green_site_id LEFT JOIN work_logs l ON l.work_order_id=w.id
        WHERE w.team_id=1 AND w.due_at>=CURRENT_DATE-INTERVAL 30 DAY AND w.due_at<CURRENT_DATE+INTERVAL 7 DAY
        GROUP BY w.id,t.name,g.name ORDER BY w.id
    """),
    ("单绿地近一月病虫害监测","ix_monitor_site_date","""
        SELECT m.id,g.name,p.name AS pest,COALESCE(m.area,0) AS area
        FROM monitoring m {hint} JOIN green_sites g ON g.id=m.green_site_id JOIN pests p ON p.id=m.pest_id
        WHERE m.green_site_id=1 AND m.monitored_at>=CURRENT_DATE-INTERVAL 29 DAY AND m.monitored_at<CURRENT_DATE+INTERVAL 1 DAY
        ORDER BY m.monitored_at,m.id
    """),
)

def benchmark(samples):
    # EXPLAIN over a view requires SHOW VIEW. Keep this privilege on the maintenance connection.
    with connect(admin=True) as con, con.cursor() as cur:
        cur.execute("SELECT VERSION() AS mysql,@@innodb_buffer_pool_size AS buffer_pool")
        environment={**cur.fetchone(),"platform":platform.platform(),"cpu":os.environ.get("PROCESSOR_IDENTIFIER") or platform.machine(),
                     "logical_cpus":os.cpu_count()}
        for table in ("work_orders","work_logs","monitoring","green_sites"):
            cur.execute(f"SELECT COUNT(*) AS n FROM {table}")
            environment[table]=cur.fetchone()["n"]
        findings=[]
        for title,index,template in CASES:
            measured=[]
            answers=[]
            for variant in ("IGNORE","FORCE"):
                statement=template.format(hint=f"{variant} INDEX({index})")
                cur.execute("EXPLAIN FORMAT=JSON "+statement)
                plan=json.loads(next(iter(cur.fetchone().values())))
                cur.execute(statement)
                answers.append(cur.fetchall())
                elapsed=[]
                for _ in range(samples):
                    start=perf_counter()
                    cur.execute(statement)
                    cur.fetchall()
                    elapsed.append((perf_counter()-start)*1000)
                measured.append({"hint":variant,"index":index,"median_ms":round(median(elapsed),4),
                                 "plan":plan})
            assert answers[0]==answers[1]
            findings.append({"query":title,"rows":len(answers[0]),"variants":measured})
        examples=[]
        scripts=(ROOT/"db"/"queries.sql").read_text("utf-8").splitlines()
        source="\n".join(line for line in scripts if not line.lstrip().startswith("--"))
        for number,statement in enumerate((s.strip() for s in source.split(";") if s.strip()),1):
            cur.execute("EXPLAIN FORMAT=JSON "+statement)
            plan=json.loads(next(iter(cur.fetchone().values())))
            cur.execute(statement)
            examples.append({"number":number,"rows":len(cur.fetchall()),"plan":plan})
    return {"environment":environment,"repetitions":samples,"measurements":findings,"examples":examples}

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--samples",type=int,default=9)
    parser.add_argument("--output",type=Path)
    args=parser.parse_args()
    if args.samples<3:
        parser.error("至少运行 3 次。")
    report=json.dumps(benchmark(args.samples),ensure_ascii=False,indent=2)
    if args.output:
        args.output.write_text(report+"\n",encoding="utf-8")
    else:
        print(report)
