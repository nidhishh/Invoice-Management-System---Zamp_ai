from datetime import datetime, timezone
from time import perf_counter

names=['Intake','Blind Extraction','Independent PDF Verification','Vendor & Duplicate Check','3-Way PO/GRN Match','Price, Tax & History Rules']

def start():
    stages=[dict(name=name,status='pending',duration_ms=0,summary='Waiting') for name in names]
    stages[0].update(status='running',summary='Saving PDF')
    return stages

def finish(stages,index,elapsed,summary,status='passed'):
    stages[index].update(duration_ms=round(max(0,elapsed)*1000,2),summary=summary,status=status)
    if index+1<len(stages):
        stages[index+1].update(status='running',summary='In progress')

def fail(r,message):
    r['status']='Failed'
    for stage in r.get('stages',[]):
        if stage['status']=='running':
            elapsed=datetime.now(timezone.utc)-datetime.fromisoformat(r['events'][-1][0])
            stage.update(status='failed',summary=message,duration_ms=round(elapsed.total_seconds()*1000))
        elif stage['status']=='pending':
            stage.update(status='skipped',summary='Previous stage failed')

def check_stages(r):
    if not r.get('stages') or r['status'] in ('Failed','Processing'): return
    groups=[[],[],[],[],[],[]]
    for c in r.get('checks',[]):
        name=c['name']
        if name.startswith('Reading') or name in ('Invoice date','Goods','Dual-reader check'): i=2
        elif name in ('Supplier','Buyer','Duplicate risk'): i=3
        elif name.startswith(('Order ','Receipt ','Value ')) or name.endswith(('Explicit','Confirmed','Inferred','Capacity','Order and receipt')): i=4
        else: i=5
        groups[i].append(c)
    for i in range(2,6):
        issues=sum(not c['ok'] for c in groups[i])
        summary=f"{issues} to review" if issues else ('Source matched' if i==2 else f"{len(groups[i])} checks passed")
        # Preserve OCR line count inside Stage 3 summary so reviewers see how many lines were read.
        if i==2 and r.get('ocr_rows'):
            summary=f"{len(r['ocr_rows'])} lines · {summary}"
        skipped=i>=4 and not r.get('count')
        r['stages'][i].update(status='skipped' if skipped else 'flagged' if issues else 'passed',
                              summary='No goods rows' if skipped else summary)

