"""Offline check. Rerun the scan experiment, audit stored metrics and latency samples."""
import csv, gzip, json, math, subprocess, sys
from pathlib import Path
from collections import defaultdict

root=Path(__file__).resolve().parent
def report(file):
    return json.loads((root/file).read_text(encoding="utf8"))

def check(value, message):
    if not value:
        raise ValueError(message)

def main():
    subprocess.run([sys.executable,"-B","SkillLab/audit.py"],cwd=root,check=True)
    experiment=json.loads(subprocess.check_output(
        [sys.executable,"-B","SkillLab/bench_incremental.py"],cwd=root))
    saved=report("SkillLab/results/incremental.json")
    for key in ("prefix","cursor"):
        for field in ("correct","calls","scanned","repeated"):
            check(experiment["totals"][key][field]==saved["totals"][key][field],
                  f"Mismatch in {key}/{field}")
    print("Scanned rows (replayed):",experiment["totals"]["prefix"]["scanned"],
          "->",experiment["totals"]["cursor"]["scanned"])
    latency=defaultdict(list)
    with gzip.open(root/"bench/latency.csv.gz","rt",encoding="ascii") as src:
        for rec in csv.DictReader(src):
            sample=int(rec["latency_ns"])
            latency[int(rec["round"])].append(sample)
            latency[0].append(sample)
    first=report("bench/first-page.json")
    for idx,ref in enumerate([first["aggregate"],*first["rounds"]]):
        values=sorted(latency[idx])
        n=len(values)
        check(n==ref["requests"] and n>0,"Request count")
        check(abs(n/ref["seconds"]-ref["req_s"])<0.0051,"Request rate")
        for q in (50,95,99):
            ms=values[math.ceil(n*q/100)-1]/1e6
            check(round(ms,3)==ref[f"p{q}_ms"],"Latency percentile")
    table=report("NoticeHub/paging-report.json")["api"]
    check(table["unique"]==sum(table["snapshotPageSizes"])==table["migratedPerUser"]
          and table["missing"]==table["duplicates"]==0,"Invalid page report")
    print("Inbox (saved samples):",len(latency[0]),"requests, P95",first["aggregate"]["p95_ms"],"ms")
    print("OK. Use NoticeHub/verify.py and test/paging.cjs for live service checks.")

if __name__=="__main__":
    main()
