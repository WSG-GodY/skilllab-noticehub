"""SmolLM2 135M last-layer Q/V LoRA. CPU implementation for torch 1.9 and low memory.
Loads official BF16 weights layer-by-layer, trains with next-token logits masked to A/B/C.
"""
import sys, os, json, math, random, hashlib, gc
from pathlib import Path
from dataset import tools,ROOT
import torch as t
from torch.nn import functional as F
import numpy as np
from tokenizers import Tokenizer
t.set_num_threads(4)
t.manual_seed(104)
np.random.seed(104)
base=ROOT/'model'
weight=base/'model.safetensors'
with weight.open('rb') as f:
    n=int.from_bytes(f.read(8),'little')
    h=json.loads(f.read(n))
def load(key,ids=None):
    k=h['model.'+key+'.weight']
    assert k['dtype']=='BF16'
    data=np.memmap(str(weight),mode='r',dtype='<u2',offset=8+n+k['data_offsets'][0],shape=tuple(k['shape']))
    sub=data if ids is None else data[ids]
    return t.from_numpy((sub.astype(np.uint32)<<16).view(np.float32))
cfg=json.loads((base/'config.json').read_text())
assert (cfg['hidden_size'],cfg['num_hidden_layers'],cfg['num_key_value_heads'],cfg['rope_theta'],cfg['tie_word_embeddings'])==(576,30,3,100000,True)
tokenizer=Tokenizer.from_file(str(base/'tokenizer.json'))
choices=[tokenizer.encode(i).ids[0] for i in 'ABC']
def encode(req):
    msg='<|im_start|>system\nChoose one tool. A: search logs by keyword. B: read numbered lines. C: locate a function in source code. Reply only A, B or C.<|im_end|>\n<|im_start|>user\n'+req+'<|im_end|>\n<|im_start|>assistant\n'
    return tokenizer.encode(msg).ids
def norm(x,w):return x*t.rsqrt(x.square().mean(-1,keepdim=True)+1e-5)*w
def pos(length):
    a=t.outer(t.arange(length).float(),1.0/100000**(t.arange(0,64,2).float()/64))
    a=t.cat([a,a],-1)
    return a.cos(),a.sin()
def rope(x,cs):
    c,s=cs
    return x*c+t.cat([-x[...,32:],x[...,:32]],-1)*s
def mat(x,W):return F.linear(x,W)
def layer(i):
    return {a.split('.')[-1]:load('layers.'+str(i)+'.'+a) for a in ['input_layernorm','post_attention_layernorm','self_attn.q_proj','self_attn.k_proj','self_attn.v_proj','self_attn.o_proj','mlp.gate_proj','mlp.up_proj','mlp.down_proj']}
def mlp(x,w):
    z=norm(x,w['post_attention_layernorm'])
    return x+mat(F.silu(mat(z,w['gate_proj']))*mat(z,w['up_proj']),w['down_proj'])
def heads(x):return x.reshape(x.size(0),x.size(1),-1,64).transpose(1,2)
def repeat(x):return x.repeat_interleave(3,dim=1)
def block(x,w,cs,mask):
    z=norm(x,w['input_layernorm'])
    q=rope(heads(mat(z,w['q_proj'])),cs)
    k=repeat(rope(heads(mat(z,w['k_proj'])),cs))
    v=repeat(heads(mat(z,w['v_proj'])))
    att=((q@k.transpose(-1,-2))/8+mask).softmax(-1)
    out=(att@v).transpose(1,2).reshape(x.shape)
    return mlp(x+mat(out,w['o_proj']),w)
def features(texts):
    seq=[encode(x) for x in texts]
    L=max(map(len,seq))
    if L>256:raise ValueError('request too long')
    ids=np.array([x+[2]*(L-len(x)) for x in seq])
    x=load('embed_tokens',ids)
    cs=pos(L)
    mask=t.full((L,L),-float('inf')).triu(1)
    for i in range(29):
        w=layer(i)
        for j in range(0,len(seq),6):
            x[j:j+6]=block(x[j:j+6],w,cs,mask)
        if len(seq)>1 and i%7==0:print('Frozen layers',i+1,flush=True)
    return x,t.tensor([len(a)-1 for a in seq])
def init_lora():
    return {name:(t.nn.Parameter(t.randn(8,576)/24),t.nn.Parameter(t.zeros(dim,8))) for name,dim in [('q_proj',576),('v_proj',192)]}
def last(x,idx,w,adapt=None):
    z=norm(x,w['input_layernorm'])
    r=t.arange(len(idx));cs=pos(x.size(1))
    def proj(a,name):
        y=mat(a,w[name])
        if adapt:
            A,B=adapt[name]
            y=y+2*mat(mat(a,A),B)
        return y
    q=rope(heads(proj(z[r,idx].unsqueeze(1),'q_proj')),tuple(p[idx,None,:].unsqueeze(1) for p in cs))
    k=repeat(rope(heads(mat(z,w['k_proj'])),cs))
    v=repeat(heads(proj(z,'v_proj')))
    mask=t.arange(x.size(1))[None,:]>idx[:,None]
    scores=(q@k.transpose(-1,-2))/8
    att=scores.masked_fill(mask[:,None,None,:],-float('inf')).softmax(-1)
    out=(att@v).reshape(len(idx),576)
    top=mlp(x[r,idx]+mat(out,w['o_proj']),w)
    return mat(norm(top,w['norm']),w['labels'])
def evaluate(logits,y):
    pred=logits.argmax(-1)
    cm=t.zeros(3,3,dtype=t.int32)
    for a,b in zip(y,pred):cm[a,b]+=1
    f=2*cm.float().diag()/(cm.sum(1)+cm.sum(0)).float().clamp(min=1)
    return dict(n=len(y),correct=int((pred==y).sum()),macro_f1=round(float(f.mean()),4),matrix=cm.tolist())
def run():
    trainmode=(len(sys.argv)==1)
    if trainmode:
        rows=[json.loads(s) for s in (ROOT/'requests.jsonl').read_text(encoding='utf8').splitlines()]
        assert not {i['template'] for i in rows if i['split']=='train'} & {i['template'] for i in rows if i['split']=='test'}
        texts=[i['request'] for i in rows]
    else:texts=[' '.join(sys.argv[1:])]
    x,idx=features(texts)
    w=layer(29);w['norm']=load('norm');w['labels']=load('embed_tokens',choices)
    if not trainmode:
        d=np.load(str(ROOT/'adapter.npz'),allow_pickle=False)
        ab={k:(t.tensor(d[k+'A']),t.tensor(d[k+'B'])) for k in ('q_proj','v_proj')}
        prob=last(x,idx,w,ab).softmax(1)[0]
        print(json.dumps({'tool':tools[int(prob.argmax())],'prob':prob.tolist()}))
        return
    # Confirm optimized last-token path against the full, causal final block.
    l=x.size(1)
    full=block(x[:3],w,pos(l),t.full((l,l),-float('inf')).triu(1))
    ref=mat(norm(full[t.arange(3),idx[:3]],w['norm']),w['labels'])
    delta=(ref-last(x[:3],idx[:3],w)).abs().max().item()
    assert delta<0.0005,delta
    y=t.tensor([tools.index(i['tool']) for i in rows])
    train=t.tensor([i for i,d in enumerate(rows) if d['split']=='train'])
    test=t.tensor([i for i,d in enumerate(rows) if d['split']=='test'])
    ab=init_lora()
    params=[p for pair in ab.values() for p in pair]
    opt=t.optim.AdamW(params,lr=0.006,weight_decay=0.01)
    losses=[]
    for ep in range(12):
        sums=0
        for b in train[t.randperm(len(train))].split(15):
            logits=last(x[b],idx[b],w,ab)
            loss=F.cross_entropy(logits,y[b])
            opt.zero_grad();loss.backward();t.nn.utils.clip_grad_norm_(params,1.0);opt.step()
            sums+=loss.item()*len(b)
        losses.append(round(sums/len(train),4))
        print(ep,losses[-1],flush=True)
    np.savez(str(ROOT/'adapter.npz'),**{k+n:p.detach().numpy() for k,pair in ab.items() for p,n in zip(pair,'AB')})
    with t.no_grad():
        pre=last(x[test],idx[test],w);post=last(x[test],idx[test],w,ab)
    stats=dict(model='HuggingFaceTB/SmolLM2-135M-Instruct',rank=8,alpha=16,target='model.layers.29.self_attn.{q_proj,v_proj}',params=sum(p.numel() for p in params),epochs=len(losses),train_n=len(train),train_loss=losses,tools=tools,seed=104,torch=t.__version__,sanity_max_diff=delta,base=evaluate(pre,y[test]),lora=evaluate(post,y[test]),scope='3-way restricted next-token prediction, English synthetic requests. Disjoint wording templates, no live tasks.')
    print(stats)
    (ROOT/'metrics.json').write_text(json.dumps(stats,indent=2))
    pred=[dict(rows[a],base=tools[b],lora=tools[c]) for a,b,c in zip(test.tolist(),pre.argmax(-1).tolist(),post.argmax(-1).tolist())]
    (ROOT/'predictions.json').write_text(json.dumps(pred,indent=2))
if __name__=='__main__':run()
