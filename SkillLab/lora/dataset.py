"""Synthetic English routing requests. Freeze whole phrasing families before training."""
from pathlib import Path
import json
ROOT=Path(__file__).resolve().parent
tools=['search_log','read_lines','lookup_symbol']
train=[
["Search logs for {}.","Find all occurrences of {} in the logs.","Which log entries contain {}?","Check the logs for {}.","Locate the message {} in the build log.","Scan the event stream for {}.","Show log entries matching {}.","Where did {} appear in the log?","Filter the latest logs for {}.","Find the error {} in the console output."],
["Read lines {} to {}.","Show the text around line {}.","What happened on line {}?","Open the log at line {}.","Display lines {} through {}.","Give me five lines near line {}.","Print the raw excerpt starting at line {}.","Read log rows {}–{}.","Look at the context of log line {}.","Quote the section at line {}."],
["Find the definition of {}.","Locate the function {} in source.","Where is {} implemented?","Open the Python function {}.","Which file defines {}?","Look up symbol {}.","Navigate to the declaration of {}.","Show the body of {}.","Find the source for method {}.","What code implements {}?"]]
test=[
["Grep for the fragment {} in yesterday's output.","List every record mentioning {}.","Did the trace ever emit {}?","Identify the position of {} in the application logs.","Pull the log hits for keyword {}."],
["Fetch the next few records after line {}.","I need a verbatim snippet at row {}.","Inspect log offsets {} through {}.","Return the neighbors of entry number {}.","Expand the region surrounding log line {}."],
["Take me to the Python implementation of {}.","Resolve the source location of {}.","In which module is {} declared?","Retrieve source lines for the routine called {}.","Trace the definition site of {} in this repository."]]
def generate():
    out=[]
    for split,templates,n in [('train',train,3),('test',test,2)]:
        for label,rows in enumerate(templates):
            for i,s in enumerate(rows):
                for j in range(n):
                    k=i*n+j
                    base=(500 if split=='train' else 7300)+37*k
                    key=(['queue timeout','write rejected','socket closed','cache full','duplicate key','job stopped'] if split=='train' else ['stale lock','invalid slot','retry exhausted','buffer empty','broken pipe'])[k%(6 if split=='train' else 5)]
                    sym=(['load_batch','reset_pool','copy_record','scan_files','add_order','flush_cache'] if split=='train' else ['verify_ticket','notify_subscribers','open_stream','rotate_blob','collect_metrics'])[k%(6 if split=='train' else 5)]
                    val=[key,base,sym][label]
                    out.append(dict(split=split,template=split+str(label)+'-'+str(i),request=s.format(val,base+6),tool=tools[label]))
    assert len(set(d['request'] for d in out))==len(out)
    return out
if __name__=='__main__':
    (ROOT/'requests.jsonl').write_text(''.join(json.dumps(q,ensure_ascii=False)+'\n' for q in generate()),encoding='utf8')
